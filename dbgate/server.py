# -*- coding: utf-8 -*-
"""dbgate HTTP 服务：统一入口，Bearer 令牌认证；X-Branch 请求头切到指定分支。"""
import argparse
import json
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from gateway import (AuthError, ForbiddenError, Gateway, GatewayError, NotFoundError,
                     ValidationError)

MAX_BODY = 64 * 1024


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
            ident = self._identity()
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
