# -*- coding: utf-8 -*-
"""dbgate 离线单测：迁移、认证、权限、租户隔离、连接池、任务、记忆、分支、备份恢复、诊断、HTTP。"""
import contextlib
import http.client
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from backup import backup, restore, verify, RestoreError  # noqa: E402
from diagnose import bench_index, explain, slow_report  # noqa: E402
from gateway import (AuthError, ConflictError, ConnectionPool, ForbiddenError,  # noqa: E402
                     Gateway, NotFoundError, PoolTimeoutError, ValidationError)
from migrate import MigrationError, apply_migrations  # noqa: E402
from server import make_server  # noqa: E402

MIG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "migrations")


class GatewayTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="dbgate_")
        self.db = os.path.join(self.tmp, "gw.db")
        self.gw = Gateway(self.db, pool_size=4, timeout=2.0)
        self.gw.create_tenant("acme", "Acme")
        self.gw.create_tenant("globex", "Globex")
        self.raw_admin = self.gw.issue_token("acme", "admin")
        self.raw_app = self.gw.issue_token("acme", "app")
        self.raw_agent = self.gw.issue_token("acme", "agent")
        self.raw_app_b = self.gw.issue_token("globex", "app")
        self.admin = self.gw.authenticate(self.raw_admin)
        self.app = self.gw.authenticate(self.raw_app)
        self.agent = self.gw.authenticate(self.raw_agent)
        self.app_b = self.gw.authenticate(self.raw_app_b)

    def tearDown(self):
        self.gw.close()
        shutil.rmtree(self.tmp, ignore_errors=True)


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="dbgate_mig_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_apply_once_then_skip(self):
        conn = sqlite3.connect(os.path.join(self.tmp, "a.db"))
        first = apply_migrations(conn, MIG)
        self.assertEqual(first, ["001_init.sql", "002_indexes.sql", "003_task_queue.sql"])
        second = apply_migrations(conn, MIG)
        self.assertEqual(second, [])
        rows = conn.execute("SELECT version, checksum FROM schema_migrations ORDER BY version").fetchall()
        self.assertEqual([r[0] for r in rows], ["001_init.sql", "002_indexes.sql", "003_task_queue.sql"])
        self.assertEqual(len(rows[0][1]), 64)
        conn.close()

    def test_checksum_detects_tampering(self):
        mig = os.path.join(self.tmp, "mig")
        shutil.copytree(MIG, mig)
        conn = sqlite3.connect(os.path.join(self.tmp, "b.db"))
        apply_migrations(conn, mig)
        with open(os.path.join(mig, "001_init.sql"), "a", encoding="utf-8") as f:
            f.write("\n-- changed\n")
        with self.assertRaises(MigrationError):
            apply_migrations(conn, mig)
        conn.close()

    def test_failed_migration_rolls_back(self):
        mig = os.path.join(self.tmp, "badmig")
        os.makedirs(mig)
        with open(os.path.join(mig, "001_bad.sql"), "w", encoding="utf-8") as f:
            f.write("CREATE TABLE half_done(id INTEGER PRIMARY KEY);\n"
                    "INSERT INTO no_such_table VALUES (1);\n")
        conn = sqlite3.connect(os.path.join(self.tmp, "c.db"), isolation_level=None)
        with self.assertRaises(MigrationError):
            apply_migrations(conn, mig)
        tables = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='half_done'")]
        self.assertEqual(tables, [])
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0], 0)
        conn.close()


class AuthPermissionTests(GatewayTestBase):
    def test_token_auth_and_revoke(self):
        with self.assertRaises(AuthError):
            self.gw.authenticate("dbg_not_a_real_token")
        with self.assertRaises(AuthError):
            self.gw.authenticate("")
        self.assertEqual(self.app, ("acme", "app"))
        self.assertEqual(self.gw.revoke_token(self.raw_app_b), 1)
        with self.assertRaises(AuthError):
            self.gw.authenticate(self.raw_app_b)
        with self.gw.pool.acquire() as conn:
            hashes = [r[0] for r in conn.execute("SELECT token_hash FROM tokens").fetchall()]
        self.assertNotIn(self.raw_app, hashes)
        self.assertTrue(all(len(h) == 64 for h in hashes))

    def test_role_matrix(self):
        with self.assertRaises(ForbiddenError):
            self.gw.query(self.agent, "app_items", "insert", values={"title": "x"})
        with self.assertRaises(ForbiddenError):
            self.gw.query(self.agent, "tokens", "select")
        with self.assertRaises(ForbiddenError):
            self.gw.query(self.app, "audit_log", "select")
        with self.assertRaises(ForbiddenError):
            self.gw.query(self.admin, "tokens", "delete", where={"role": "app"})
        r = self.gw.query(self.admin, "audit_log", "select", limit=5)
        self.assertIsInstance(r, list)

    def test_tenant_isolation(self):
        self.gw.query(self.app, "app_items", "insert", values={"title": "A的任务"})
        bid = self.gw.query(self.app_b, "app_items", "insert", values={"title": "B的任务"})["id"]
        rows_a = self.gw.query(self.app, "app_items", "select")
        rows_b = self.gw.query(self.app_b, "app_items", "select")
        self.assertEqual([r["title"] for r in rows_a], ["A的任务"])
        self.assertEqual([r["title"] for r in rows_b], ["B的任务"])
        self.assertEqual(rows_a[0]["tenant_id"], "acme")
        with self.assertRaises(ForbiddenError):
            self.gw.query(self.app, "app_items", "select", where={"tenant_id": "globex"})
        with self.assertRaises(ForbiddenError):
            self.gw.query(self.app, "app_items", "insert",
                          values={"title": "越权", "tenant_id": "globex"})
        # 按主键改 / 删别的租户的行：条件里自动拼了本租户，影响 0 行
        self.assertEqual(
            self.gw.query(self.app, "app_items", "update", values={"title": "篡改"}, where={"id": bid})["updated"], 0)
        self.assertEqual(
            self.gw.query(self.app, "app_items", "delete", where={"id": bid})["deleted"], 0)
        self.assertEqual(
            self.gw.query(self.app_b, "app_items", "select", where={"id": bid})[0]["title"], "B的任务")

    def test_update_delete_need_where_and_validate_columns(self):
        self.gw.query(self.app, "app_items", "insert", values={"title": "一"})
        with self.assertRaises(ValidationError):
            self.gw.query(self.app, "app_items", "update", values={"done": 1}, where=None)
        with self.assertRaises(ValidationError):
            self.gw.query(self.app, "app_items", "delete", where={})
        with self.assertRaises(ValidationError):
            self.gw.query(self.app, "app_items", "update", values={"nope": 1}, where={"id": 1})
        with self.assertRaises(ForbiddenError):
            self.gw.query(self.app, "app_items", "update", values={"tenant_id": "globex"}, where={"id": 1})

    def test_injection_and_bad_args_rejected(self):
        bad_calls = [
            ("app_items; DROP TABLE app_items", "select", None, None, None, None),
            ("app_items", "select", {"title; --": "x"}, None, None, None),
            ("app_items", "select", None, None, 0, None),
            ("app_items", "select", None, None, 501, None),
            ("app_items", "select", None, None, True, None),
            ("app_items", "select", None, None, None, "id; DROP TABLE app_items"),
            ("app_items", "select", None, None, None, "nope"),
            ("app_items", "drop", None, None, None, None),
        ]
        for table, op, where, values, limit, order_by in bad_calls:
            with self.assertRaises(ValidationError, msg=(table, op, where, limit, order_by)):
                self.gw.query(self.app, table, op, where=where, values=values,
                              limit=limit, order_by=order_by)


class TaskMemoryTests(GatewayTestBase):
    def test_task_lifecycle(self):
        t = self.gw.create_task(self.agent, "qa_bot", {"q": "阈值为什么调到0.92"}, task_id="task_001")
        self.assertEqual(t["status"], "pending")
        with self.assertRaises(ValidationError):
            self.gw.set_task_status(self.agent, "task_001", "weird")
        with self.assertRaises(ConflictError):
            self.gw.set_task_status(self.agent, "task_001", "done")
        self.assertEqual(self.gw.set_task_status(self.agent, "task_001", "running")["from"], "pending")
        self.assertEqual(self.gw.set_task_status(self.agent, "task_001", "done")["to"], "done")
        with self.assertRaises(ConflictError):
            self.gw.set_task_status(self.agent, "task_001", "failed")
        with self.assertRaises(ConflictError):
            self.gw.create_task(self.agent, "qa_bot", task_id="task_001")
        with self.assertRaises(NotFoundError):
            self.gw.get_task(self.app_b, "task_001")
        self.assertEqual(self.gw.get_task(self.agent, "task_001")["status"], "done")

    def test_finish_task_atomic_with_memory(self):
        self.gw.create_task(self.agent, "qa_bot", task_id="task_010")
        self.gw.set_task_status(self.agent, "task_010", "running")
        res = self.gw.finish_task(self.agent, "task_010", {"answer": "0.92"},
                                  memory={"last_q": "阈值", "turns": 3})
        self.assertEqual(res["memory_versions"], {"last_q": 1, "turns": 1})
        task = self.gw.get_task(self.agent, "task_010")
        self.assertEqual(task["status"], "done")
        self.assertEqual(task["result"], {"answer": "0.92"})
        self.assertEqual(self.gw.memory_get(self.agent, "qa_bot", "turns")["value"], 3)

        # 第二条任务：记忆里带非法 key，任务状态和记忆必须一起回滚
        self.gw.create_task(self.agent, "qa_bot", task_id="task_011")
        self.gw.set_task_status(self.agent, "task_011", "running")
        with self.assertRaises(ValidationError):
            self.gw.finish_task(self.agent, "task_011", {"answer": "x"},
                                memory={"ok_key": 1, "bad key!": 2})
        task = self.gw.get_task(self.agent, "task_011")
        self.assertEqual(task["status"], "running")
        self.assertIsNone(task["result"])
        with self.assertRaises(NotFoundError):
            self.gw.memory_get(self.agent, "qa_bot", "ok_key")

    def test_memory_version_ttl_and_isolation(self):
        self.assertEqual(self.gw.memory_put(self.agent, "qa_bot", "k1", {"v": 1})["version"], 1)
        self.assertEqual(self.gw.memory_put(self.agent, "qa_bot", "k1", {"v": 2})["version"], 2)
        got = self.gw.memory_get(self.agent, "qa_bot", "k1")
        self.assertEqual(got["value"], {"v": 2})
        self.assertEqual(got["version"], 2)
        with self.assertRaises(NotFoundError):
            self.gw.memory_get(self.app_b, "qa_bot", "k1")
        with self.assertRaises(ValidationError):
            self.gw.memory_put(self.agent, "qa_bot", "k2", 1, ttl=0)
        with self.assertRaises(ValidationError):
            self.gw.memory_put(self.agent, "qa_bot", "bad key!", 1)
        with self.assertRaises(ValidationError):
            self.gw.memory_put(self.agent, "qa_bot", "k3", object())
        self.gw.memory_put(self.agent, "qa_bot", "temp", "soon", ttl=0.05)
        self.assertEqual(len(self.gw.memory_list(self.agent, "qa_bot")), 2)
        time.sleep(0.08)
        with self.assertRaises(NotFoundError):
            self.gw.memory_get(self.agent, "qa_bot", "temp")
        self.assertEqual([m["key"] for m in self.gw.memory_list(self.agent, "qa_bot", prefix="k")], ["k1"])
        self.assertEqual(self.gw.memory_delete(self.agent, "qa_bot", "k1")["deleted"], 1)


class PoolBackupBranchTests(GatewayTestBase):
    def test_pool_concurrency(self):
        self.assertEqual(self.gw.pool.stats, {"size": 4, "in_use": 0, "idle": 4})
        errors = []

        def worker(n):
            try:
                for i in range(40):
                    self.gw.query(self.app, "app_items", "insert",
                                  values={"title": "t%d-%d" % (n, i)})
            except Exception as exc:  # 收集线程里的异常
                errors.append(repr(exc))

        threads = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        rows = self.gw.query(self.app, "app_items", "select", limit=500)
        self.assertEqual(len(rows), 320)
        self.assertEqual(self.gw.pool.stats, {"size": 4, "in_use": 0, "idle": 4})

    def test_pool_timeout(self):
        pool = ConnectionPool(self.db, size=1, timeout=0.15)
        try:
            with pool.acquire():
                with self.assertRaises(PoolTimeoutError):
                    with pool.acquire():
                        pass
            self.assertEqual(pool.stats, {"size": 1, "in_use": 0, "idle": 1})
        finally:
            pool.close()

    def test_backup_restore_and_tamper(self):
        for i in range(3):
            self.gw.query(self.app, "app_items", "insert", values={"title": "备份前%d" % i})
        bdir = os.path.join(self.tmp, "backups")
        m = backup(self.db, bdir)
        self.assertEqual(m["integrity"], "ok")
        self.assertEqual(m["rows"]["app_items"], 3)
        self.assertTrue(os.path.exists(m["path"]))
        self.assertTrue(os.path.exists(os.path.join(bdir, os.path.splitext(m["file"])[0] + ".json")))
        for i in range(2):
            self.gw.query(self.app, "app_items", "insert", values={"title": "备份后%d" % i})
        self.assertEqual(len(self.gw.query(self.app, "app_items", "select")), 5)
        r = restore(self.db, m["path"], expect_sha256=m["sha256"])
        self.assertEqual(r["rows"]["app_items"], 3)
        titles = [x["title"] for x in self.gw.query(self.app, "app_items", "select")]
        self.assertEqual(titles, ["备份前0", "备份前1", "备份前2"])
        self.assertTrue(verify(m["path"], os.path.join(bdir, os.path.splitext(m["file"])[0] + ".json"))["ok"])
        # 篡改过的快照：哈希对不上，拒绝恢复
        bad = os.path.join(self.tmp, "tampered.db")
        shutil.copyfile(m["path"], bad)
        with open(bad, "ab") as f:
            f.write(b"garbage")
        with self.assertRaises(RestoreError):
            restore(self.db, bad, expect_sha256=m["sha256"])
        # 截断一半的快照：完整性校验过不了
        broken = os.path.join(self.tmp, "broken.db")
        with open(m["path"], "rb") as src, open(broken, "wb") as dst:
            dst.write(src.read(os.path.getsize(m["path"]) // 2))
        self.assertFalse(verify(broken)["ok"])
        with self.assertRaises(RestoreError):
            restore(self.db, broken)

    def test_branch_isolation_and_cleanup(self):
        self.gw.query(self.app, "app_items", "insert", values={"title": "主线"})
        b = self.gw.create_branch("exp1")
        self.assertEqual(b["source"], "main")
        self.assertEqual([x["name"] for x in self.gw.list_branches()], ["exp1"])
        bgw = self.gw.open_branch("exp1")
        ident = bgw.authenticate(self.raw_app)  # 令牌随分支快照带过去
        self.assertEqual(len(bgw.query(ident, "app_items", "select")), 1)
        bgw.query(ident, "app_items", "insert", values={"title": "分支里加的"})
        self.assertEqual(len(bgw.query(ident, "app_items", "select")), 2)
        main_rows = self.gw.query(self.app, "app_items", "select")
        self.assertEqual([x["title"] for x in main_rows], ["主线"])
        with self.assertRaises(ConflictError):
            self.gw.create_branch("exp1")
        for bad in ("main", "../evil", "BadName", ""):
            with self.assertRaises(ValidationError):
                self.gw.create_branch(bad)
        self.gw.drop_branch("exp1")
        self.assertEqual(self.gw.list_branches(), [])
        with self.assertRaises(NotFoundError):
            self.gw.open_branch("exp1")
        with self.assertRaises(NotFoundError):
            self.gw.drop_branch("exp1")

    def test_audit_log_and_slow_report(self):
        self.gw.query(self.app, "app_items", "insert", values={"title": "正常"})
        with self.assertRaises(ForbiddenError):
            self.gw.query(self.agent, "app_items", "insert", values={"title": "越权"})
        logs = self.gw.query(self.admin, "audit_log", "select", order_by="-id", limit=20)
        self.assertTrue(any(r["ok"] == 1 and r["table_name"] == "app_items" for r in logs))
        denied = [r for r in logs if r["ok"] == 0]
        self.assertTrue(denied and "不允许" in denied[0]["error"])
        rep = slow_report(self.gw, threshold_ms=0)
        self.assertTrue(rep["groups"])
        self.assertTrue(rep["slow"])
        self.assertGreaterEqual(rep["denied"], 1)
        rep_hi = slow_report(self.gw, threshold_ms=999999)
        self.assertEqual(rep_hi["slow"], [])
        self.assertEqual(sum(g["slow"] for g in rep_hi["groups"]), 0)

    def test_explain_and_index_bench(self):
        plan = explain(self.db, "SELECT * FROM app_items WHERE tenant_id=? AND title=?", ("t1", "x"))
        self.assertTrue(any("idx_items_tenant_title" in p for p in plan), plan)
        res = bench_index(rows=2000, runs=40)
        self.assertTrue(any("SCAN" in p for p in res["plan_before"]), res["plan_before"])
        self.assertTrue(any("SEARCH" in p and "idx_items_tenant_title" in p for p in res["plan_after"]),
                        res["plan_after"])


class HttpTests(GatewayTestBase):
    def setUp(self):
        super().setUp()
        self.srv = make_server(self.gw, "127.0.0.1", 0)
        self.port = self.srv.server_address[1]
        self.th = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.th.start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.th.join(timeout=3)
        super().tearDown()

    def req(self, method, path, body=None, token=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        h = {"Content-Type": "application/json"}
        if token:
            h["Authorization"] = "Bearer " + token
        if headers:
            h.update(headers)
        payload = None if body is None else json.dumps(body).encode("utf-8")
        conn.request(method, path, body=payload, headers=h)
        resp = conn.getresponse()
        data = json.loads(resp.read().decode("utf-8"))
        conn.close()
        return resp.status, data

    def test_http_auth_flow(self):
        code, data = self.req("GET", "/health")
        self.assertEqual(code, 200)
        self.assertEqual(data["status"], "ok")
        code, data = self.req("POST", "/v1/items", {"title": "x"})
        self.assertEqual((code, data["error"]), (401, "unauthorized"))
        code, data = self.req("POST", "/v1/items", {"title": "x"}, token=self.raw_agent)
        self.assertEqual((code, data["error"]), (403, "forbidden"))
        code, data = self.req("POST", "/v1/items", {"title": "写一条"}, token=self.raw_app)
        self.assertEqual(code, 201)
        code, data = self.req("GET", "/v1/items", token=self.raw_app)
        self.assertEqual([x["title"] for x in data["items"]], ["写一条"])
        code, data = self.req("GET", "/no/such/route", token=self.raw_app)
        self.assertEqual(code, 404)

    def test_http_task_and_memory(self):
        code, t = self.req("POST", "/v1/tasks", {"agent": "qa_bot", "payload": {"q": "阈值"}},
                           token=self.raw_agent)
        self.assertEqual((code, t["status"]), (201, "pending"))
        tid = t["id"]
        code, r = self.req("POST", "/v1/tasks/%s/status" % tid, {"status": "done"}, token=self.raw_agent)
        self.assertEqual((code, r["error"]), (409, "conflict"))
        code, r = self.req("POST", "/v1/tasks/%s/status" % tid, {"status": "running"}, token=self.raw_agent)
        self.assertEqual(code, 200)
        code, r = self.req("POST", "/v1/tasks/%s/finish" % tid,
                           {"result": {"answer": "0.92"}, "memory": {"last_q": "阈值"}},
                           token=self.raw_agent)
        self.assertEqual((code, r["memory_versions"]), (200, {"last_q": 1}))
        code, m = self.req("GET", "/v1/memory/last_q?agent=qa_bot", token=self.raw_agent)
        self.assertEqual((code, m["value"]), (200, "阈值"))
        code, m = self.req("GET", "/v1/memory/last_q?agent=qa_bot", token=self.raw_app_b)
        self.assertEqual(code, 404)

    def test_http_branch_routing(self):
        self.req("POST", "/v1/items", {"title": "主线"}, token=self.raw_app)
        code, r = self.req("POST", "/v1/branches", {"name": "exp1"}, token=self.raw_app)
        self.assertEqual((code, r["error"]), (403, "forbidden"))
        code, r = self.req("POST", "/v1/branches", {"name": "exp1"}, token=self.raw_admin)
        self.assertEqual((code, r["name"]), (201, "exp1"))
        code, r = self.req("POST", "/v1/items", {"title": "分支"}, token=self.raw_app,
                           headers={"X-Branch": "exp1"})
        self.assertEqual(code, 201)
        code, main = self.req("GET", "/v1/items", token=self.raw_app)
        code, br = self.req("GET", "/v1/items", token=self.raw_app, headers={"X-Branch": "exp1"})
        self.assertEqual([x["title"] for x in main["items"]], ["主线"])
        self.assertEqual(sorted(x["title"] for x in br["items"]), ["主线", "分支"])
        code, r = self.req("DELETE", "/v1/branches/exp1", token=self.raw_admin)
        self.assertEqual(code, 200)
        code, r = self.req("GET", "/v1/items", token=self.raw_app, headers={"X-Branch": "exp1"})
        self.assertEqual((code, r["error"]), (404, "not_found"))


class AdminApiTests(GatewayTestBase):
    """管理后台：静态页面 + admin API（签发/吊销令牌、通用查询、慢操作、审计）。"""

    def setUp(self):
        super().setUp()
        self.srv = make_server(self.gw, "127.0.0.1", 0)
        self.port = self.srv.server_address[1]
        self.th = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.th.start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.th.join(timeout=3)
        super().tearDown()

    def req(self, method, path, body=None, token=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        h = {"Content-Type": "application/json"}
        if token:
            h["Authorization"] = "Bearer " + token
        payload = None if body is None else json.dumps(body).encode("utf-8")
        conn.request(method, path, body=payload, headers=h)
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8")
        conn.close()
        try:
            data = json.loads(raw)
        except ValueError:
            data = raw
        return resp.status, data

    def test_admin_page_and_overview(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("GET", "/admin")
        resp = conn.getresponse()
        html = resp.read().decode("utf-8")
        conn.close()
        self.assertEqual(resp.status, 200)
        self.assertIn("dbgate · 数据网关管理台", html)
        self.assertIn("/v1/admin/overview", html)
        code, data = self.req("GET", "/v1/admin/overview", token=self.raw_app)
        self.assertEqual((code, data["error"]), (403, "forbidden"))
        code, data = self.req("GET", "/v1/admin/overview", token=self.raw_admin)
        self.assertEqual(code, 200)
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["tables"]["tenants"], 2)
        self.assertIn("size", data["pool"])

    def test_token_issue_and_revoke_via_admin_api(self):
        code, data = self.req("POST", "/v1/admin/tokens",
                              {"tenant_id": "acme", "role": "app"}, token=self.raw_admin)
        self.assertEqual(code, 201)
        raw = data["token"]
        self.assertTrue(raw.startswith("dbg_"))
        code, _ = self.req("GET", "/v1/items", token=raw)
        self.assertEqual(code, 200)
        code, data = self.req("POST", "/v1/admin/tokens/revoke",
                              {"token": raw}, token=self.raw_admin)
        self.assertEqual((code, data["revoked"]), (200, 1))
        code, data = self.req("GET", "/v1/items", token=raw)
        self.assertEqual((code, data["error"]), (401, "unauthorized"))

    def test_admin_query_and_diagnostics(self):
        code, data = self.req("POST", "/v1/admin/query",
                              {"table": "app_items", "op": "insert",
                               "values": {"title": "后台写入"}}, token=self.raw_admin)
        self.assertEqual(code, 200)
        rid = data["rows"]["id"]
        code, data = self.req("POST", "/v1/admin/query",
                              {"table": "app_items", "op": "select",
                               "where": {"id": rid}}, token=self.raw_admin)
        self.assertEqual(code, 200)
        self.assertEqual(data["rows"][0]["title"], "后台写入")
        self.assertEqual(data["rows"][0]["tenant_id"], "acme")
        code, data = self.req("GET", "/v1/admin/audit?limit=20", token=self.raw_admin)
        self.assertEqual(code, 200)
        self.assertTrue(data["audit"])
        code, data = self.req("GET", "/v1/admin/slow?threshold=0", token=self.raw_admin)
        self.assertEqual(code, 200)
        self.assertTrue(data["groups"])
        code, data = self.req("GET", "/v1/admin/slow?threshold=abc", token=self.raw_admin)
        self.assertEqual((code, data["error"]), (400, "invalid_request"))

    def test_tenants_endpoint_counts_tokens(self):
        code, data = self.req("GET", "/v1/admin/tenants", token=self.raw_admin)
        self.assertEqual(code, 200)
        by_id = {r["id"]: r for r in data["tenants"]}
        self.assertEqual(by_id["acme"]["token_count"], 3)  # admin/app/agent
        self.assertEqual(by_id["globex"]["token_count"], 1)


class TaskQueueTests(GatewayTestBase):
    @contextlib.contextmanager
    def pool_acquire(self):
        with self.gw.pool.acquire() as conn:
            yield conn

    def setUp(self):
        super().setUp()
        self.srv = make_server(self.gw, "127.0.0.1", 0)
        self.port = self.srv.server_address[1]
        self.th = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.th.start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.th.join(timeout=3)
        super().tearDown()

    def req(self, method, path, body=None, token=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        h = {"Content-Type": "application/json"}
        if token:
            h["Authorization"] = "Bearer " + token
        if headers:
            h.update(headers)
        payload = None if body is None else json.dumps(body).encode("utf-8")
        conn.request(method, path, body=payload, headers=h)
        resp = conn.getresponse()
        data = json.loads(resp.read().decode("utf-8"))
        conn.close()
        return resp.status, data

    def test_claim_is_atomic_and_fifo(self):
        ids = []
        for i in range(4):
            ids.append(self.gw.create_task(self.agent, "qa", {"n": i})["id"])
        a = self.gw.claim_task(self.agent, "bot_1", lease=5, limit=2)
        b = self.gw.claim_task(self.agent, "bot_2", lease=5, limit=2)
        self.assertEqual([t["id"] for t in a["claimed"]], ids[:2])
        self.assertEqual([t["id"] for t in b["claimed"]], ids[2:])
        self.assertEqual(self.gw.claim_task(self.agent, "bot_3", lease=5)["count"], 0)
        for t in a["claimed"] + b["claimed"]:
            self.assertEqual(t["status"], "running")
            self.assertEqual(t["attempts"], 1)
        self.assertEqual(self.gw.get_task(self.agent, ids[0])["worker"], "bot_1")

    def test_concurrent_claim_no_duplicate(self):
        ids = [self.gw.create_task(self.agent, "qa", {"n": i})["id"] for i in range(12)]
        got = []
        lock = threading.Lock()

        def run(worker):
            for _ in range(6):
                r = self.gw.claim_task(self.agent, worker, lease=30, limit=1)
                for t in r["claimed"]:
                    with lock:
                        got.append(t["id"])

        threads = [threading.Thread(target=run, args=("bot_%d" % i,)) for i in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted(got), sorted(ids))
        self.assertEqual(len(set(got)), len(ids))

    def test_checkpoint_survives_fail_and_requeue(self):
        tid = self.gw.create_task(self.agent, "qa", {"q": "x"})["id"]
        self.gw.claim_task(self.agent, "bot_1", lease=5)
        self.gw.save_checkpoint(self.agent, tid, {"step": 2, "done": ["retrieve"]}, worker="bot_1")
        r = self.gw.fail_task(self.agent, tid, "上游超时", worker="bot_1")
        self.assertEqual(r["status"], "pending")
        self.assertEqual(r["checkpoint"], {"step": 2, "done": ["retrieve"]})
        again = self.gw.claim_task(self.agent, "bot_2", lease=5)
        self.assertEqual(again["claimed"][0]["checkpoint"], {"step": 2, "done": ["retrieve"]})
        self.assertEqual(again["claimed"][0]["attempts"], 2)
        self.assertEqual(self.gw.get_task(self.agent, tid)["last_error"], "上游超时")

    def test_fail_to_limit_then_failed_and_no_reclaim(self):
        tid = self.gw.create_task(self.agent, "qa")["id"]
        for i in range(3):
            r = self.gw.claim_task(self.agent, "bot", lease=5)
            self.assertEqual(r["count"], 1)
            out = self.gw.fail_task(self.agent, tid, "第%d次失败" % (i + 1), worker="bot")
            self.assertEqual(out["status"], "pending" if i < 2 else "failed")
        self.assertEqual(self.gw.claim_task(self.agent, "bot", lease=5)["count"], 0)
        self.assertEqual(self.gw.get_task(self.agent, tid)["status"], "failed")

    def test_lease_renew_and_expire_recycle(self):
        tid = self.gw.create_task(self.agent, "qa")["id"]
        self.gw.claim_task(self.agent, "bot_1", lease=1)
        # 直接把租约改到过去，模拟 worker 卡死后到期（无需真的等 1 秒）
        with self.pool_acquire() as conn:
            conn.execute("UPDATE agent_tasks SET leased_until=? WHERE id=?", (time.time() - 1, tid))
        with self.assertRaises(ConflictError):
            self.gw.renew_lease(self.agent, tid, "bot_2", lease=5)
        with self.assertRaises(ConflictError):
            self.gw.renew_lease(self.agent, tid, "bot_1", lease=5)
        out = self.gw.expire_leases(self.agent)
        self.assertEqual(out["count"], 1)
        self.assertEqual(out["expired"][0]["status"], "pending")
        again = self.gw.claim_task(self.agent, "bot_2", lease=30)
        self.assertEqual(again["claimed"][0]["attempts"], 2)
        self.assertEqual(self.gw.expire_leases(self.agent)["count"], 0)

    def test_checkpoint_validation_and_tenant_isolation(self):
        tid = self.gw.create_task(self.agent, "qa")["id"]
        self.gw.claim_task(self.agent, "bot_1", lease=5)
        with self.assertRaises(ValidationError):
            self.gw.save_checkpoint(self.agent, tid, ["bad"], worker="bot_1")
        with self.assertRaises(ConflictError):
            self.gw.save_checkpoint(self.agent, tid, {"a": 1}, worker="bot_2")
        with self.assertRaises(NotFoundError):
            self.gw.get_task(self.app_b, tid)  # 另一个租户看不到本租户任务
        self.assertEqual(self.gw.claim_task(self.app_b, "bot", lease=5)["count"], 0)
        self.assertEqual(self.gw.list_tasks(self.app_b)["count"], 0)
        self.assertEqual(self.gw.list_tasks(self.agent, status="running")["count"], 1)

    def test_http_queue_endpoints(self):
        code, data = self.req("POST", "/v1/tasks",
                              {"agent": "qa", "payload": {"q": 1}}, token=self.raw_agent)
        self.assertEqual(code, 201)
        tid = data["id"]
        code, data = self.req("POST", "/v1/tasks/claim",
                              {"worker": "bot", "lease": 5}, token=self.raw_agent)
        self.assertEqual((code, data["count"]), (200, 1))
        code, data = self.req("POST", "/v1/tasks/" + tid + "/checkpoint",
                              {"worker": "bot", "checkpoint": {"step": 1}}, token=self.raw_agent)
        self.assertEqual((code, data["checkpoint"]), (200, {"step": 1}))
        code, data = self.req("POST", "/v1/tasks/" + tid + "/renew",
                              {"worker": "bot", "lease": 10}, token=self.raw_agent)
        self.assertEqual(code, 200)
        code, data = self.req("POST", "/v1/tasks/" + tid + "/fail",
                              {"worker": "bot", "error": "x"}, token=self.raw_agent)
        self.assertEqual((code, data["status"]), (200, "pending"))
        code, data = self.req("GET", "/v1/tasks?status=pending", token=self.raw_agent)
        self.assertEqual((code, data["count"]), (200, 1))
        self.assertEqual(data["tasks"][0]["checkpoint"], {"step": 1})
        code, data = self.req("POST", "/v1/tasks/expire", {}, token=self.raw_agent)
        self.assertEqual((code, data["count"]), (200, 0))
        code, data = self.req("POST", "/v1/tasks/claim",
                              {"worker": "bad name"}, token=self.raw_agent)
        self.assertEqual((code, data["error"]), (400, "invalid_request"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
