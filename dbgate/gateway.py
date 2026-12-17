# -*- coding: utf-8 -*-
"""AI 原生数据网关（SQLite 版，纯标准库）。

统一入口：所有访问都带令牌，先认证再按角色 + 表 + 操作判权限，
数据表一律按令牌所属租户过滤；附带连接池、任务状态机、记忆（版本 + TTL）、
数据库分支与审计日志。
"""
import contextlib
import hashlib
import json
import os
import queue
import re
import secrets
import sqlite3
import threading
import time
from collections import namedtuple
from pathlib import Path

from migrate import apply_migrations

Identity = namedtuple("Identity", "tenant role")

_IDENT = re.compile(r"^[a-z_][a-z0-9_]*$")
_BRANCH = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_TENANT = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_TASK_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_MEM_KEY = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")

# 带 tenant_id 的数据表：读写都自动按令牌租户隔离
TENANT_TABLES = {"app_items", "agent_tasks", "agent_memory"}

ROLE_PERMISSIONS = {
    "admin": {
        "app_items": {"select", "insert", "update", "delete"},
        "agent_tasks": {"select", "insert", "update", "delete"},
        "agent_memory": {"select", "insert", "update", "delete"},
        "tokens": {"select"},
        "tenants": {"select"},
        "audit_log": {"select"},
    },
    "app": {
        "app_items": {"select", "insert", "update", "delete"},
        "agent_tasks": {"select", "insert", "update"},
        "agent_memory": {"select", "insert", "delete"},
    },
    "agent": {
        "app_items": {"select"},
        "agent_tasks": {"select", "insert", "update"},
        "agent_memory": {"select", "insert", "delete"},
    },
}

TASK_STATUSES = ("pending", "running", "done", "failed")
TASK_TRANSITIONS = {
    "pending": {"running", "failed"},
    "running": {"done", "failed"},
    "done": set(),
    "failed": set(),
}


class GatewayError(Exception):
    status = 500
    code = "internal_error"

    def __init__(self, message, status=None, code=None):
        super().__init__(message)
        if status is not None:
            self.status = status
        if code is not None:
            self.code = code


class AuthError(GatewayError):
    status = 401
    code = "unauthorized"


class ForbiddenError(GatewayError):
    status = 403
    code = "forbidden"


class ValidationError(GatewayError):
    status = 400
    code = "invalid_request"


class NotFoundError(GatewayError):
    status = 404
    code = "not_found"


class ConflictError(GatewayError):
    status = 409
    code = "conflict"


class PoolTimeoutError(GatewayError):
    status = 503
    code = "pool_timeout"


class ConnectionPool:
    """固定大小的连接池；借出计入 in_use，归还前回滚未提交事务。"""

    def __init__(self, db_path, size=4, timeout=5.0):
        self.db_path = str(db_path)
        self.size = size
        self.timeout = timeout
        self._q = queue.LifoQueue(maxsize=size)
        self._lock = threading.Lock()
        self._in_use = 0
        self._closed = False
        for _ in range(size):
            self._q.put(self._new_conn())

    def _new_conn(self):
        conn = sqlite3.connect(
            self.db_path, timeout=self.timeout, check_same_thread=False, isolation_level=None
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    @contextlib.contextmanager
    def acquire(self, timeout=None):
        if self._closed:
            raise GatewayError("连接池已关闭", code="pool_closed")
        t = self.timeout if timeout is None else timeout
        try:
            conn = self._q.get(timeout=t)
        except queue.Empty:
            raise PoolTimeoutError("连接池等待超过 %.2fs（上限 %d 条）" % (t, self.size))
        with self._lock:
            self._in_use += 1
        try:
            yield conn
        finally:
            try:
                if conn.in_transaction:
                    conn.rollback()
            except sqlite3.Error:
                pass
            with self._lock:
                self._in_use -= 1
            self._q.put(conn)

    @property
    def stats(self):
        with self._lock:
            used = self._in_use
        return {"size": self.size, "in_use": used, "idle": self.size - used}

    def close(self):
        self._closed = True
        while True:
            try:
                c = self._q.get_nowait()
            except queue.Empty:
                break
            try:
                c.close()
            except sqlite3.Error:
                pass


class Gateway:
    def __init__(self, db_path, pool_size=4, timeout=5.0, migrations=True,
                 migrations_dir=None, slow_ms=50.0, branch_dir=None):
        self.db_path = str(db_path)
        self.slow_ms = slow_ms
        if migrations:
            conn = sqlite3.connect(self.db_path)
            try:
                conn.execute("PRAGMA journal_mode=WAL")
                apply_migrations(conn, migrations_dir)
            finally:
                conn.close()
        self.pool = ConnectionPool(self.db_path, pool_size, timeout)
        self.branches_dir = (
            Path(branch_dir) if branch_dir
            else Path(self.db_path).resolve().parent / (Path(self.db_path).stem + "_branches")
        )
        self._branch_gateways = {}
        self._closed = False

    # ---------- 租户与令牌 ----------
    def create_tenant(self, tenant_id, name=None):
        if not _TENANT.match(tenant_id or ""):
            raise ValidationError("租户 ID 需为小写字母数字或 _-（1-32 位）")
        try:
            with self.pool.acquire() as conn:
                conn.execute(
                    "INSERT INTO tenants(id, name, created_at) VALUES(?,?,?)",
                    (tenant_id, name or tenant_id, time.time()),
                )
        except sqlite3.IntegrityError as exc:
            raise ConflictError("租户已存在：%s" % tenant_id) from exc

    def issue_token(self, tenant_id, role="app"):
        if role not in ROLE_PERMISSIONS:
            raise ValidationError("未知角色：%s" % role)
        raw = "dbg_" + secrets.token_urlsafe(24)
        h = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        try:
            with self.pool.acquire() as conn:
                conn.execute(
                    "INSERT INTO tokens(token_hash, tenant_id, role, created_at) VALUES(?,?,?,?)",
                    (h, tenant_id, role, time.time()),
                )
        except sqlite3.IntegrityError as exc:
            raise ValidationError("租户不存在：%s" % tenant_id) from exc
        return raw

    def revoke_token(self, raw_token):
        h = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
        with self.pool.acquire() as conn:
            cur = conn.execute("DELETE FROM tokens WHERE token_hash=?", (h,))
        return cur.rowcount

    def authenticate(self, raw_token):
        if not raw_token or not isinstance(raw_token, str):
            raise AuthError("缺少访问令牌")
        h = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
        try:
            with self.pool.acquire() as conn:
                row = conn.execute(
                    "SELECT tenant_id, role FROM tokens WHERE token_hash=?", (h,)
                ).fetchone()
        except sqlite3.Error as exc:
            raise GatewayError("认证查询失败：%s" % exc, status=503, code="db_unavailable") from exc
        if row is None:
            raise AuthError("令牌无效或已吊销")
        return Identity(row["tenant_id"], row["role"])

    # ---------- 权限与审计 ----------
    def _check(self, identity, table, op, where=None):
        if not isinstance(table, str) or not _IDENT.match(table):
            raise ValidationError("表名不合法")
        allowed = ROLE_PERMISSIONS.get(identity.role, {}).get(table)
        if allowed is None or op not in allowed:
            raise ForbiddenError("角色 %s 不允许对 %s 执行 %s" % (identity.role, table, op))
        if isinstance(where, dict) and "tenant_id" in where and where["tenant_id"] != identity.tenant:
            raise ForbiddenError("不能访问其他租户的数据")

    def _audit(self, identity, op, table, ok, error, ms, conn=None):
        params = (
            time.time(),
            getattr(identity, "tenant", None),
            getattr(identity, "role", None),
            op or "?",
            table or "?",
            1 if ok else 0,
            (error or "")[:300] or None,
            round(ms, 3),
        )
        sql = ("INSERT INTO audit_log(ts, tenant_id, role, op, table_name, ok, error, ms) "
               "VALUES(?,?,?,?,?,?,?,?)")
        try:
            if conn is not None:
                conn.execute(sql, params)
            else:
                with self.pool.acquire() as c:
                    c.execute(sql, params)
        except Exception:
            # 审计写失败不影响业务返回；调用方看的是主操作结果
            pass

    @staticmethod
    def _columns(conn, table):
        rows = conn.execute("PRAGMA table_info(%s)" % table).fetchall()
        return {r["name"] for r in rows}

    def _where_sql(self, identity, table, where, cols, required=False):
        if where is None:
            where = {}
        if not isinstance(where, dict):
            raise ValidationError("where 需为 dict")
        if required and not where:
            raise ValidationError("update/delete 必须带 where 条件")
        parts, params = [], []
        if table in TENANT_TABLES:
            parts.append("tenant_id = ?")
            params.append(identity.tenant)
        for k, v in where.items():
            if not isinstance(k, str) or k not in cols:
                raise ValidationError("where 字段不存在：%s" % k)
            if v is None:
                parts.append("%s IS NULL" % k)
            else:
                parts.append("%s = ?" % k)
                params.append(v)
        return " AND ".join(parts), params

    # ---------- 通用数据访问 ----------
    def query(self, identity, table, op, where=None, values=None, limit=None, order_by=None):
        t0 = time.perf_counter()
        op = (op or "").lower()
        err = None
        try:
            if op not in ("select", "insert", "update", "delete"):
                raise ValidationError("不支持的 op：%s" % op)
            self._check(identity, table, op, where)
            with self.pool.acquire() as conn:
                if op == "select":
                    return self._select(conn, identity, table, where, limit, order_by)
                if op == "insert":
                    return self._insert(conn, identity, table, values)
                if op == "update":
                    return self._update(conn, identity, table, values, where)
                return self._delete(conn, identity, table, where)
        except GatewayError as exc:
            err = exc
            raise
        except sqlite3.Error as exc:
            err = GatewayError("数据库错误：%s" % exc, status=503, code="db_error")
            raise err from exc
        finally:
            self._audit(identity, op or "?", table or "?",
                        err is None, None if err is None else str(err),
                        (time.perf_counter() - t0) * 1000)

    def _select(self, conn, identity, table, where, limit, order_by):
        cols = self._columns(conn, table)
        clause, params = self._where_sql(identity, table, where, cols)
        sql = "SELECT * FROM %s" % table
        if clause:
            sql += " WHERE " + clause
        if order_by is not None:
            if not isinstance(order_by, str) or not order_by:
                raise ValidationError("order_by 不合法")
            desc = order_by.startswith("-")
            name = order_by[1:] if desc else order_by
            if name not in cols:
                raise ValidationError("order_by 字段不存在：%s" % name)
            sql += " ORDER BY %s %s" % (name, "DESC" if desc else "ASC")
        lim = 100 if limit is None else limit
        if isinstance(lim, bool) or not isinstance(lim, int) or lim < 1 or lim > 500:
            raise ValidationError("limit 取值 1-500")
        sql += " LIMIT ?"
        params.append(lim)
        return [dict(r) for r in conn.execute(sql, params).fetchall()]

    def _insert(self, conn, identity, table, values):
        if not isinstance(values, dict) or not values:
            raise ValidationError("values 不能为空")
        values = dict(values)
        if "tenant_id" in values and values["tenant_id"] != identity.tenant:
            raise ForbiddenError("不能写入其他租户的数据")
        cols = self._columns(conn, table)
        if table in TENANT_TABLES:
            values["tenant_id"] = identity.tenant
        now = time.time()
        for ts in ("created_at", "updated_at"):
            if ts in cols and ts not in values:
                values[ts] = now
        for k in values:
            if k not in cols:
                raise ValidationError("未知字段：%s" % k)
        keys = list(values.keys())
        sql = "INSERT INTO %s (%s) VALUES (%s)" % (
            table, ",".join(keys), ",".join("?" for _ in keys))
        cur = conn.execute(sql, [values[k] for k in keys])
        return {"id": cur.lastrowid}

    def _update(self, conn, identity, table, values, where):
        if not isinstance(values, dict) or not values:
            raise ValidationError("values 不能为空")
        if "tenant_id" in values:
            raise ForbiddenError("不能修改 tenant_id")
        cols = self._columns(conn, table)
        for k in values:
            if k not in cols:
                raise ValidationError("未知字段：%s" % k)
        if table in TENANT_TABLES and "updated_at" in cols and "updated_at" not in values:
            values = dict(values)
            values["updated_at"] = time.time()
        clause, params = self._where_sql(identity, table, where, cols, required=True)
        sql = "UPDATE %s SET %s WHERE %s" % (
            table, ", ".join("%s = ?" % k for k in values), clause)
        cur = conn.execute(sql, list(values.values()) + params)
        return {"updated": cur.rowcount}

    def _delete(self, conn, identity, table, where):
        cols = self._columns(conn, table)
        clause, params = self._where_sql(identity, table, where, cols, required=True)
        cur = conn.execute("DELETE FROM %s WHERE %s" % (table, clause), params)
        return {"deleted": cur.rowcount}

    # ---------- Agent 任务状态 ----------
    def create_task(self, identity, agent, payload=None, task_id=None):
        t0 = time.perf_counter()
        err = None
        try:
            self._check(identity, "agent_tasks", "insert")
            if not agent or not isinstance(agent, str) or len(agent) > 64:
                raise ValidationError("agent 不能为空且不超过 64 字符")
            tid = task_id or ("task_" + secrets.token_hex(8))
            if not _TASK_ID.match(tid):
                raise ValidationError("task_id 不合法")
            body = None if payload is None else json.dumps(payload, ensure_ascii=False)
            now = time.time()
            try:
                with self.pool.acquire() as conn:
                    conn.execute(
                        "INSERT INTO agent_tasks(id, tenant_id, agent, status, payload, "
                        "created_at, updated_at) VALUES(?,?,?,?,?,?,?)",
                        (tid, identity.tenant, agent, "pending", body, now, now),
                    )
            except sqlite3.IntegrityError as exc:
                raise ConflictError("任务 ID 已存在：%s" % tid) from exc
            return {"id": tid, "tenant_id": identity.tenant, "agent": agent,
                    "status": "pending", "payload": payload, "attempts": 0,
                    "max_attempts": 3}
        except GatewayError as exc:
            err = exc
            raise
        finally:
            self._audit(identity, "insert", "agent_tasks", err is None,
                        None if err is None else str(err),
                        (time.perf_counter() - t0) * 1000)

    @staticmethod
    def _task_row(conn, identity, task_id):
        row = conn.execute(
            "SELECT * FROM agent_tasks WHERE id=? AND tenant_id=?",
            (task_id, identity.tenant),
        ).fetchone()
        if row is None:
            raise NotFoundError("任务不存在：%s" % task_id)
        return dict(row)

    def get_task(self, identity, task_id):
        t0 = time.perf_counter()
        err = None
        try:
            self._check(identity, "agent_tasks", "select")
            with self.pool.acquire() as conn:
                row = self._task_row(conn, identity, task_id)
            row["payload"] = json.loads(row["payload"]) if row["payload"] else None
            row["result"] = json.loads(row["result"]) if row["result"] else None
            row["checkpoint"] = json.loads(row["checkpoint"]) if row["checkpoint"] else None
            return row
        except GatewayError as exc:
            err = exc
            raise
        finally:
            self._audit(identity, "select", "agent_tasks", err is None,
                        None if err is None else str(err),
                        (time.perf_counter() - t0) * 1000)

    def set_task_status(self, identity, task_id, to):
        t0 = time.perf_counter()
        err = None
        try:
            self._check(identity, "agent_tasks", "update")
            if to not in TASK_STATUSES:
                raise ValidationError("未知状态：%s" % to)
            with self.pool.acquire() as conn:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    row = self._task_row(conn, identity, task_id)
                    cur = row["status"]
                    if to not in TASK_TRANSITIONS.get(cur, set()):
                        raise ConflictError("不允许的状态流转：%s → %s" % (cur, to))
                    conn.execute(
                        "UPDATE agent_tasks SET status=?, updated_at=? WHERE id=? AND tenant_id=?",
                        (to, time.time(), task_id, identity.tenant),
                    )
                    conn.execute("COMMIT")
                except Exception:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK")
                    raise
            return {"id": task_id, "from": cur, "to": to}
        except GatewayError as exc:
            err = exc
            raise
        finally:
            self._audit(identity, "update", "agent_tasks", err is None,
                        None if err is None else str(err),
                        (time.perf_counter() - t0) * 1000)

    def finish_task(self, identity, task_id, result, memory=None):
        """同一个事务里：任务置 done + 写入结果 + 写记忆；记忆不合法则整体回滚。"""
        t0 = time.perf_counter()
        err = None
        try:
            self._check(identity, "agent_tasks", "update")
            if memory is not None and not isinstance(memory, dict):
                raise ValidationError("memory 需为 dict")
            now = time.time()
            versions = {}
            with self.pool.acquire() as conn:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    row = self._task_row(conn, identity, task_id)
                    if row["status"] != "running":
                        raise ConflictError("只有 running 的任务能完成，当前是 %s" % row["status"])
                    raw_result = json.dumps(result, ensure_ascii=False)
                    conn.execute(
                        "UPDATE agent_tasks SET status='done', result=?, updated_at=? "
                        "WHERE id=? AND tenant_id=?",
                        (raw_result, now, task_id, identity.tenant),
                    )
                    for k, v in (memory or {}).items():
                        versions[k] = self._memory_upsert(conn, identity, row["agent"], k, v, None, now)
                    conn.execute("COMMIT")
                except Exception:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK")
                    raise
            return {"id": task_id, "status": "done", "memory_versions": versions}
        except GatewayError as exc:
            err = exc
            raise
        finally:
            self._audit(identity, "update", "agent_tasks", err is None,
                        None if err is None else str(err),
                        (time.perf_counter() - t0) * 1000)

    # ---------- Agent 任务队列：领取、租约、断点续跑、重试 ----------
    def claim_task(self, identity, worker, agent=None, lease=30.0, limit=1):
        """原子领取 pending 任务：BEGIN IMMEDIATE 下按创建顺序取，标记 worker 与租约。

        同一任务不会被两个 worker 同时领到；attempts 在领取时 +1，超过
        max_attempts 的不再领取。返回领到的任务列表（含 payload / checkpoint）。
        """
        t0 = time.perf_counter()
        err = None
        try:
            self._check(identity, "agent_tasks", "update")
            if not isinstance(worker, str) or not _TASK_ID.match(worker):
                raise ValidationError("worker 需为 1-64 位字母数字或 _-")
            if isinstance(lease, bool) or not isinstance(lease, (int, float)) or not 1 <= lease <= 3600:
                raise ValidationError("lease 需为 1-3600 秒")
            if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 50:
                raise ValidationError("limit 需为 1-50 的整数")
            if agent is not None and (not isinstance(agent, str) or not _TASK_ID.match(agent)):
                raise ValidationError("agent 不合法")
            now = time.time()
            claimed = []
            with self.pool.acquire() as conn:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    sql = ("SELECT * FROM agent_tasks WHERE tenant_id=? AND status='pending' "
                           "AND attempts < max_attempts AND (leased_until IS NULL OR leased_until<=?)")
                    params = [identity.tenant, now]
                    if agent is not None:
                        sql += " AND agent=?"
                        params.append(agent)
                    sql += " ORDER BY created_at, id LIMIT ?"
                    params.append(limit)
                    rows = conn.execute(sql, params).fetchall()
                    for row in rows:
                        conn.execute(
                            "UPDATE agent_tasks SET status='running', worker=?, leased_until=?, "
                            "attempts=attempts+1, updated_at=? WHERE id=? AND tenant_id=? "
                            "AND status='pending'",
                            (worker, now + lease, now, row["id"], identity.tenant),
                        )
                        if conn.execute("SELECT changes()").fetchone()[0] != 1:
                            raise ConflictError("任务被其他 worker 抢先领取：%s" % row["id"])
                        item = dict(row)
                        item["status"] = "running"
                        item["worker"] = worker
                        item["attempts"] = row["attempts"] + 1
                        item["payload"] = json.loads(row["payload"]) if row["payload"] else None
                        item["checkpoint"] = json.loads(row["checkpoint"]) if row["checkpoint"] else None
                        claimed.append(item)
                    conn.execute("COMMIT")
                except Exception:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK")
                    raise
            return {"claimed": claimed, "count": len(claimed)}
        except GatewayError as exc:
            err = exc
            raise
        finally:
            self._audit(identity, "claim", "agent_tasks", err is None,
                        None if err is None else str(err),
                        (time.perf_counter() - t0) * 1000)

    def renew_lease(self, identity, task_id, worker, lease=30.0):
        """持 worker 令牌续租；租约已到期或非本人持有则 409，防止脑裂后续跑。"""
        t0 = time.perf_counter()
        err = None
        try:
            self._check(identity, "agent_tasks", "update")
            if isinstance(lease, bool) or not isinstance(lease, (int, float)) or not 1 <= lease <= 3600:
                raise ValidationError("lease 需为 1-3600 秒")
            if not isinstance(worker, str) or not _TASK_ID.match(worker):
                raise ValidationError("worker 不合法")
            now = time.time()
            with self.pool.acquire() as conn:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    row = self._task_row(conn, identity, task_id)
                    if row["status"] != "running":
                        raise ConflictError("只有 running 的任务能续租，当前是 %s" % row["status"])
                    if row["worker"] != worker:
                        raise ConflictError("任务不属于该 worker")
                    if row["leased_until"] is None or row["leased_until"] < now:
                        raise ConflictError("租约已到期，不能续租")
                    until = now + lease
                    conn.execute(
                        "UPDATE agent_tasks SET leased_until=?, updated_at=? WHERE id=? AND tenant_id=?",
                        (until, now, task_id, identity.tenant),
                    )
                    conn.execute("COMMIT")
                except Exception:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK")
                    raise
            return {"id": task_id, "leased_until": until}
        except GatewayError as exc:
            err = exc
            raise
        finally:
            self._audit(identity, "renew", "agent_tasks", err is None,
                        None if err is None else str(err),
                        (time.perf_counter() - t0) * 1000)

    def save_checkpoint(self, identity, task_id, checkpoint, worker=None):
        """把长任务的中间进度落到库里；下次领取时原样带回，不丢已完成步骤。"""
        t0 = time.perf_counter()
        err = None
        try:
            self._check(identity, "agent_tasks", "update")
            if checkpoint is not None and not isinstance(checkpoint, dict):
                raise ValidationError("checkpoint 需为 dict")
            raw = json.dumps(checkpoint, ensure_ascii=False) if checkpoint is not None else None
            if raw and len(raw) > 64 * 1024:
                raise ValidationError("checkpoint 超过 64KB")
            now = time.time()
            with self.pool.acquire() as conn:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    row = self._task_row(conn, identity, task_id)
                    if row["status"] != "running":
                        raise ConflictError("只有 running 的任务能存进度，当前是 %s" % row["status"])
                    if worker is not None and row["worker"] != worker:
                        raise ConflictError("任务不属于该 worker")
                    if worker is not None and (row["leased_until"] is None or row["leased_until"] < now):
                        raise ConflictError("租约已到期，不能写进度")
                    conn.execute(
                        "UPDATE agent_tasks SET checkpoint=?, updated_at=? WHERE id=? AND tenant_id=?",
                        (raw, now, task_id, identity.tenant),
                    )
                    conn.execute("COMMIT")
                except Exception:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK")
                    raise
            return {"id": task_id, "checkpoint": checkpoint}
        except GatewayError as exc:
            err = exc
            raise
        finally:
            self._audit(identity, "checkpoint", "agent_tasks", err is None,
                        None if err is None else str(err),
                        (time.perf_counter() - t0) * 1000)

    def fail_task(self, identity, task_id, error="", worker=None):
        """失败回队：attempts 未到上限回 pending 保留 checkpoint；到上限转 failed。"""
        t0 = time.perf_counter()
        err = None
        try:
            self._check(identity, "agent_tasks", "update")
            if not isinstance(error, str):
                raise ValidationError("error 需为字符串")
            now = time.time()
            with self.pool.acquire() as conn:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    row = self._task_row(conn, identity, task_id)
                    if row["status"] != "running":
                        raise ConflictError("只有 running 的任务能失败，当前是 %s" % row["status"])
                    if worker is not None and row["worker"] != worker:
                        raise ConflictError("任务不属于该 worker")
                    exhausted = row["attempts"] >= row["max_attempts"]
                    conn.execute(
                        "UPDATE agent_tasks SET status=?, worker=NULL, leased_until=NULL, "
                        "last_error=?, updated_at=? WHERE id=? AND tenant_id=?",
                        ("failed" if exhausted else "pending", error[:500], now, task_id, identity.tenant),
                    )
                    conn.execute("COMMIT")
                except Exception:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK")
                    raise
            return {"id": task_id, "status": "failed" if exhausted else "pending",
                    "attempts": row["attempts"], "max_attempts": row["max_attempts"],
                    "checkpoint": json.loads(row["checkpoint"]) if row["checkpoint"] else None}
        except GatewayError as exc:
            err = exc
            raise
        finally:
            self._audit(identity, "fail", "agent_tasks", err is None,
                        None if err is None else str(err),
                        (time.perf_counter() - t0) * 1000)

    def expire_leases(self, identity):
        """扫描本租户租约过期的 running 任务，回收为 pending（保留 checkpoint）。"""
        t0 = time.perf_counter()
        err = None
        try:
            self._check(identity, "agent_tasks", "update")
            now = time.time()
            with self.pool.acquire() as conn:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    rows = conn.execute(
                        "SELECT id, attempts, max_attempts FROM agent_tasks WHERE tenant_id=? "
                        "AND status='running' AND leased_until IS NOT NULL AND leased_until<?",
                        (identity.tenant, now),
                    ).fetchall()
                    ids = []
                    for row in rows:
                        status = "failed" if row["attempts"] >= row["max_attempts"] else "pending"
                        conn.execute(
                            "UPDATE agent_tasks SET status=?, worker=NULL, leased_until=NULL, "
                            "last_error=?, updated_at=? WHERE id=? AND tenant_id=?",
                            (status, "租约到期回收", now, row["id"], identity.tenant),
                        )
                        ids.append({"id": row["id"], "status": status})
                    conn.execute("COMMIT")
                except Exception:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK")
                    raise
            return {"expired": ids, "count": len(ids)}
        except GatewayError as exc:
            err = exc
            raise
        finally:
            self._audit(identity, "expire", "agent_tasks", err is None,
                        None if err is None else str(err),
                        (time.perf_counter() - t0) * 1000)

    def list_tasks(self, identity, status=None, agent=None, limit=100):
        """按租户列任务，供管理台展示队列；状态与 agent 过滤都在 SQL 里拼。"""
        t0 = time.perf_counter()
        err = None
        try:
            self._check(identity, "agent_tasks", "select")
            if status is not None and status not in TASK_STATUSES:
                raise ValidationError("未知状态：%s" % status)
            if agent is not None and (not isinstance(agent, str) or not _TASK_ID.match(agent)):
                raise ValidationError("agent 不合法")
            if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 500:
                raise ValidationError("limit 需为 1-500")
            sql = "SELECT * FROM agent_tasks WHERE tenant_id=?"
            params = [identity.tenant]
            if status is not None:
                sql += " AND status=?"
                params.append(status)
            if agent is not None:
                sql += " AND agent=?"
                params.append(agent)
            sql += " ORDER BY created_at, id LIMIT ?"
            params.append(limit)
            with self.pool.acquire() as conn:
                rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
            for row in rows:
                for k in ("payload", "result", "checkpoint"):
                    row[k] = json.loads(row[k]) if row[k] else None
            return {"tasks": rows, "count": len(rows)}
        except GatewayError as exc:
            err = exc
            raise
        finally:
            self._audit(identity, "list", "agent_tasks", err is None,
                        None if err is None else str(err),
                        (time.perf_counter() - t0) * 1000)

    # ---------- Agent 记忆 ----------
    def _memory_upsert(self, conn, identity, agent, key, value, ttl, now):
        if not isinstance(key, str) or not _MEM_KEY.match(key):
            raise ValidationError("memory key 需为 1-64 位字母数字或 _.:-")
        expires = None
        if ttl is not None:
            if isinstance(ttl, bool) or not isinstance(ttl, (int, float)) or ttl <= 0:
                raise ValidationError("ttl 必须是正数（秒）")
            expires = now + float(ttl)
        try:
            raw = json.dumps(value, ensure_ascii=False)
        except (TypeError, ValueError) as exc:
            raise ValidationError("value 不能序列化为 JSON") from exc
        if len(raw) > 64 * 1024:
            raise ValidationError("value 超过 64KB")
        row = conn.execute(
            "INSERT INTO agent_memory(tenant_id, agent, key, value, version, expires_at, updated_at) "
            "VALUES(?,?,?,?,1,?,?) "
            "ON CONFLICT(tenant_id, agent, key) DO UPDATE SET "
            "value=excluded.value, version=agent_memory.version+1, "
            "expires_at=excluded.expires_at, updated_at=excluded.updated_at "
            "RETURNING version",
            (identity.tenant, agent, key, raw, expires, now),
        ).fetchone()
        return row[0]

    def memory_put(self, identity, agent, key, value, ttl=None):
        t0 = time.perf_counter()
        err = None
        try:
            self._check(identity, "agent_memory", "insert")
            if not agent or not isinstance(agent, str) or len(agent) > 64:
                raise ValidationError("agent 不能为空且不超过 64 字符")
            with self.pool.acquire() as conn:
                version = self._memory_upsert(conn, identity, agent, key, value, ttl, time.time())
            return {"agent": agent, "key": key, "version": version}
        except GatewayError as exc:
            err = exc
            raise
        finally:
            self._audit(identity, "insert", "agent_memory", err is None,
                        None if err is None else str(err),
                        (time.perf_counter() - t0) * 1000)

    def memory_get(self, identity, agent, key):
        t0 = time.perf_counter()
        err = None
        try:
            self._check(identity, "agent_memory", "select")
            with self.pool.acquire() as conn:
                row = conn.execute(
                    "SELECT key, value, version, expires_at FROM agent_memory "
                    "WHERE tenant_id=? AND agent=? AND key=?",
                    (identity.tenant, agent, key),
                ).fetchone()
                if row is None:
                    raise NotFoundError("记忆不存在：%s" % key)
                if row["expires_at"] is not None and row["expires_at"] <= time.time():
                    conn.execute(
                        "DELETE FROM agent_memory WHERE tenant_id=? AND agent=? AND key=?",
                        (identity.tenant, agent, key),
                    )
                    raise NotFoundError("记忆已过期：%s" % key)
            return {"key": row["key"], "value": json.loads(row["value"]),
                    "version": row["version"], "expires_at": row["expires_at"]}
        except GatewayError as exc:
            err = exc
            raise
        finally:
            self._audit(identity, "select", "agent_memory", err is None,
                        None if err is None else str(err),
                        (time.perf_counter() - t0) * 1000)

    def memory_list(self, identity, agent, prefix=None):
        self._check(identity, "agent_memory", "select")
        now = time.time()
        with self.pool.acquire() as conn:
            rows = conn.execute(
                "SELECT key, value, version, expires_at FROM agent_memory "
                "WHERE tenant_id=? AND agent=? AND (expires_at IS NULL OR expires_at > ?) "
                "ORDER BY key",
                (identity.tenant, agent, now),
            ).fetchall()
        out = []
        for r in rows:
            if prefix is not None and not r["key"].startswith(prefix):
                continue
            out.append({"key": r["key"], "value": json.loads(r["value"]),
                        "version": r["version"], "expires_at": r["expires_at"]})
        return out

    def memory_delete(self, identity, agent, key):
        t0 = time.perf_counter()
        err = None
        try:
            self._check(identity, "agent_memory", "delete")
            with self.pool.acquire() as conn:
                cur = conn.execute(
                    "DELETE FROM agent_memory WHERE tenant_id=? AND agent=? AND key=?",
                    (identity.tenant, agent, key),
                )
            return {"deleted": cur.rowcount}
        except GatewayError as exc:
            err = exc
            raise
        finally:
            self._audit(identity, "delete", "agent_memory", err is None,
                        None if err is None else str(err),
                        (time.perf_counter() - t0) * 1000)

    # ---------- 数据库分支 ----------
    def _branch_path(self, name):
        return self.branches_dir / (name + ".db")

    def create_branch(self, name, source="main"):
        if not isinstance(name, str) or not _BRANCH.match(name) or name == "main":
            raise ValidationError("分支名需为小写字母数字或 _-（1-32 位），不能叫 main")
        target = self._branch_path(name)
        if target.exists():
            raise ConflictError("分支已存在：%s" % name)
        if source == "main":
            src_gw = self
        else:
            if not isinstance(source, str) or not _BRANCH.match(source) or source == "main":
                raise ValidationError("source 分支名不合法")
            src_gw = self.open_branch(source)
        self.branches_dir.mkdir(parents=True, exist_ok=True)
        with src_gw.pool.acquire() as conn:
            dst = sqlite3.connect(str(target))
            try:
                conn.backup(dst)
                dst.execute("PRAGMA journal_mode=WAL")
            finally:
                dst.close()
        return {"name": name, "source": source, "created_at": time.time()}

    def open_branch(self, name):
        if not isinstance(name, str) or not _BRANCH.match(name) or name == "main":
            raise ValidationError("分支名不合法")
        path = self._branch_path(name)
        if not path.exists():
            raise NotFoundError("分支不存在：%s" % name)
        gw = self._branch_gateways.get(name)
        if gw is None or gw._closed:
            gw = Gateway(str(path), pool_size=2, timeout=self.pool.timeout,
                         migrations=False, slow_ms=self.slow_ms, branch_dir=self.branches_dir)
            self._branch_gateways[name] = gw
        return gw

    def list_branches(self):
        if not self.branches_dir.exists():
            return []
        out = []
        for f in sorted(self.branches_dir.glob("*.db")):
            st = f.stat()
            out.append({"name": f.stem, "size": st.st_size, "updated_at": st.st_mtime})
        return out

    def drop_branch(self, name):
        if not isinstance(name, str) or not _BRANCH.match(name) or name == "main":
            raise ValidationError("分支名不合法")
        path = self._branch_path(name)
        if not path.exists():
            raise NotFoundError("分支不存在：%s" % name)
        gw = self._branch_gateways.pop(name, None)
        if gw is not None:
            gw.close()
        for suffix in ("", "-wal", "-shm"):
            p = Path(str(path) + suffix)
            if p.exists():
                try:
                    p.unlink()
                except OSError:
                    pass
        return {"dropped": name}

    def close(self):
        if self._closed:
            return
        self._closed = True
        for gw in list(self._branch_gateways.values()):
            gw.close()
        self._branch_gateways.clear()
        self.pool.close()
