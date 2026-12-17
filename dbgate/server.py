# -*- coding: utf-8 -*-
"""dbgate HTTP 服务：统一入口，Bearer 令牌认证；X-Branch 请求头切到指定分支。"""
import argparse
import json
import os
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from diagnose import slow_report
from gateway import (AuthError, ForbiddenError, Gateway, GatewayError, NotFoundError,
                     ValidationError)

MAX_BODY = 64 * 1024
COUNT_TABLES = ("tenants", "tokens", "app_items", "agent_tasks", "agent_memory",
                "audit_log", "schema_migrations")


def table_counts(gw):
    out = {}
    with gw.pool.acquire() as conn:
        for t in COUNT_TABLES:
            out[t] = conn.execute("SELECT COUNT(*) FROM %s" % t).fetchone()[0]
    return out


class Handler(BaseHTTPRequestHandler):
    server_version = "dbgate/1.0"

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_html(self, code, text):
        body = text.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _identity(self):
        auth = self.headers.get("Authorization", "")
        if not auth.startswith("Bearer "):
            raise AuthError("缺少 Bearer 令牌")
        return self.server.gw.authenticate(auth[7:].strip())

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_BODY:
            raise GatewayError("请求体超过 64KB", status=413, code="payload_too_large")
        if n == 0:
            return {}
        raw = self.rfile.read(n)
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            raise ValidationError("请求体不是合法 JSON")
        if not isinstance(data, dict):
            raise ValidationError("请求体需为 JSON 对象")
        return data

    def _handle(self, method):
        try:
            parsed = urllib.parse.urlsplit(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            parts = [urllib.parse.unquote(p) for p in parsed.path.strip("/").split("/") if p]
            gw = self.server.gw
            if method == "GET" and parts == ["health"]:
                return self._send(200, {"status": "ok", "pool": gw.pool.stats, "version": "1.0"})
            # 管理页是静态页面，不鉴权；页面里的所有数据接口都要 admin Bearer 令牌
            if method == "GET" and parts == ["admin"]:
                page = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web.html")
                with open(page, encoding="utf-8") as f:
                    return self._send_html(200, f.read())
            ident = self._identity()
            if len(parts) >= 2 and parts[0] == "v1" and parts[1] == "admin":
                if ident.role != "admin":
                    raise ForbiddenError("只有 admin 能用管理接口")
                if method == "GET" and parts == ["v1", "admin", "overview"]:
                    return self._send(200, {"status": "ok", "pool": gw.pool.stats,
                                            "tables": table_counts(gw),
                                            "branches": gw.list_branches()})
                if method == "GET" and parts == ["v1", "admin", "tenants"]:
                    rows = gw.query(ident, "tenants", "select", limit=100, order_by="id")
                    tokens = gw.query(ident, "tokens", "select", limit=500, order_by="created_at")
                    by_tenant = {}
                    for t in tokens:
                        by_tenant[t["tenant_id"]] = by_tenant.get(t["tenant_id"], 0) + 1
                    for r in rows:
                        r["token_count"] = by_tenant.get(r["id"], 0)
                    return self._send(200, {"tenants": rows})
                if method == "POST" and parts == ["v1", "admin", "tokens"]:
                    body = self._body()
                    raw = gw.issue_token(body.get("tenant_id"), body.get("role", "app"))
                    return self._send(201, {"token": raw, "tenant_id": body.get("tenant_id"),
                                            "role": body.get("role", "app")})
                if method == "POST" and parts == ["v1", "admin", "tokens", "revoke"]:
                    body = self._body()
                    if not body.get("token"):
                        raise ValidationError("缺少 token")
                    return self._send(200, {"revoked": gw.revoke_token(body["token"])})
                if method == "GET" and parts == ["v1", "admin", "slow"]:
                    try:
                        threshold = float((qs.get("threshold") or [gw.slow_ms])[0])
                    except ValueError:
                        raise ValidationError("threshold 不是数字")
                    return self._send(200, slow_report(gw, threshold))
                if method == "GET" and parts == ["v1", "admin", "audit"]:
                    try:
                        limit = int((qs.get("limit") or [50])[0])
                    except ValueError:
                        raise ValidationError("limit 不是数字")
                    rows = gw.query(ident, "audit_log", "select", limit=min(max(limit, 1), 500),
                                    order_by="-id")
                    return self._send(200, {"audit": rows})
                if method == "POST" and parts == ["v1", "admin", "query"]:
                    body = self._body()
                    table = body.get("table")
                    op = body.get("op", "select")
                    where = body.get("where")
                    values = body.get("values")
                    lim = body.get("limit")
                    if lim is not None:
                        try:
                            lim = int(lim)
                        except (TypeError, ValueError):
                            raise ValidationError("limit 不是数字")
                    return self._send(200, {"rows": gw.query(ident, table, op, where=where,
                                                             values=values, limit=lim,
                                                             order_by=body.get("order_by"))})
                raise NotFoundError("没有这个管理接口：%s %s" % (method, parsed.path))
            if parts and parts[0] == "v1":
                if len(parts) >= 2 and parts[1] == "branches":
                    if ident.role != "admin":
                        raise ForbiddenError("只有 admin 能管理分支")
                    if method == "GET" and parts == ["v1", "branches"]:
                        return self._send(200, {"branches": gw.list_branches()})
                    if method == "POST" and parts == ["v1", "branches"]:
                        body = self._body()
                        return self._send(201, gw.create_branch(body.get("name"), body.get("source") or "main"))
                    if method == "DELETE" and len(parts) == 3:
                        return self._send(200, gw.drop_branch(parts[2]))
                    raise NotFoundError("没有这个接口：%s %s" % (method, parsed.path))
                branch = self.headers.get("X-Branch")
                if branch:
                    gw = gw.open_branch(branch)
                if method == "GET" and parts == ["v1", "items"]:
                    rows = gw.query(ident, "app_items", "select", where=None, limit=100, order_by="-id")
                    return self._send(200, {"items": rows})
                if method == "POST" and parts == ["v1", "items"]:
                    body = self._body()
                    title = body.get("title")
                    if not isinstance(title, str) or not title.strip():
                        raise ValidationError("title 不能为空")
                    r = gw.query(ident, "app_items", "insert",
                                 values={"title": title.strip(), "done": int(bool(body.get("done", 0)))})
                    return self._send(201, {"id": r["id"]})
                if method == "POST" and parts == ["v1", "tasks"]:
                    body = self._body()
                    r = gw.create_task(ident, body.get("agent"), body.get("payload"), body.get("task_id"))
                    return self._send(201, r)
                if method == "GET" and parts == ["v1", "tasks"]:
                    return self._send(200, gw.list_tasks(
                        ident, status=qs.get("status", [None])[0],
                        agent=qs.get("agent", [None])[0],
                        limit=int(qs.get("limit", ["100"])[0])))
                if method == "POST" and parts == ["v1", "tasks", "claim"]:
                    body = self._body()
                    return self._send(200, gw.claim_task(
                        ident, body.get("worker"), body.get("agent"),
                        body.get("lease", 30.0), body.get("limit", 1)))
                if method == "POST" and parts == ["v1", "tasks", "expire"]:
                    return self._send(200, gw.expire_leases(ident))
                if len(parts) == 3 and parts[:2] == ["v1", "tasks"] and method == "GET":
                    return self._send(200, gw.get_task(ident, parts[2]))
                if len(parts) == 4 and parts[:2] == ["v1", "tasks"] and method == "POST":
                    body = self._body()
                    if parts[3] == "status":
                        return self._send(200, gw.set_task_status(ident, parts[2], body.get("status")))
                    if parts[3] == "finish":
                        if "result" not in body:
                            raise ValidationError("缺少 result")
                        return self._send(200, gw.finish_task(ident, parts[2], body["result"], body.get("memory")))
                    if parts[3] == "checkpoint":
                        return self._send(200, gw.save_checkpoint(
                            ident, parts[2], body.get("checkpoint"), body.get("worker")))
                    if parts[3] == "renew":
                        return self._send(200, gw.renew_lease(
                            ident, parts[2], body.get("worker"), body.get("lease", 30.0)))
                    if parts[3] == "fail":
                        return self._send(200, gw.fail_task(
                            ident, parts[2], body.get("error", ""), body.get("worker")))
                if len(parts) == 3 and parts[:2] == ["v1", "memory"]:
                    agent = (qs.get("agent") or [""])[0]
                    if not agent:
                        raise ValidationError("缺少 agent 查询参数")
                    if method == "GET":
                        return self._send(200, gw.memory_get(ident, agent, parts[2]))
                    if method == "PUT":
                        body = self._body()
                        if "value" not in body:
                            raise ValidationError("缺少 value")
                        return self._send(200, gw.memory_put(ident, agent, parts[2], body["value"], body.get("ttl")))
                    if method == "DELETE":
                        return self._send(200, gw.memory_delete(ident, agent, parts[2]))
            raise NotFoundError("没有这个接口：%s %s" % (method, parsed.path))
        except GatewayError as exc:
            return self._send(exc.status, {"error": exc.code, "message": str(exc)})
        except Exception as exc:  # 兜底：不把堆栈返给调用方
            return self._send(500, {"error": "internal_error", "message": str(exc)[:200]})

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def do_PUT(self):
        self._handle("PUT")

    def do_DELETE(self):
        self._handle("DELETE")


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, gw):
        super().__init__(addr, Handler)
        self.gw = gw


def make_server(gw, host="127.0.0.1", port=0):
    return Server((host, port), gw)


def init_demo(gw):
    """建两个租户和演示令牌，返回明文令牌（只打印这一次）。"""
    out = {}
    for tenant in ("acme", "globex"):
        try:
            gw.create_tenant(tenant, tenant.title())
        except Exception:
            pass
        out[tenant] = {
            "admin": gw.issue_token(tenant, "admin"),
            "app": gw.issue_token(tenant, "app"),
            "agent": gw.issue_token(tenant, "agent"),
        }
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="dbgate_data/gateway.db")
    ap.add_argument("--port", type=int, default=8770)
    ap.add_argument("--init-demo", action="store_true")
    args = ap.parse_args()
    gw = Gateway(args.db)
    if args.init_demo:
        print(json.dumps(init_demo(gw), ensure_ascii=False, indent=2))
    srv = make_server(gw, "127.0.0.1", args.port)
    print("dbgate listening on http://127.0.0.1:%d  db=%s" % (srv.server_address[1], args.db))
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
        gw.close()
