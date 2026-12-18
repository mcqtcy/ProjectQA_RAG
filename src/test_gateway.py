# -*- coding: utf-8 -*-
"""LLM 多模型网关单测（unittest，本地假上游，不联网）。

覆盖：Token 估算、旧配置兼容、429 退避重试、5xx 降级、超时降级、
流式 429 重试与降级、Trace JSONL 字段、Prometheus 指标、ask.py 接入。

运行（在 src/ 下）：
    python -m unittest test_gateway.py -v
"""
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import gateway  # noqa: E402
import ask       # noqa: E402


class MockState:
    def __init__(self):
        self.script = []
        self.requests = []


def make_provider_server(name, state):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def do_POST(self):
            n = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(n).decode("utf-8"))
            state.requests.append({
                "path": self.path,
                "auth": self.headers.get("Authorization"),
                "body": body,
            })
            action = state.script.pop(0) if state.script else {"status": 200, "content": "默认回答"}
            if action.get("sleep"):
                time.sleep(action["sleep"])
            status = int(action.get("status", 200))
            if status != 200:
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                try:
                    self.wfile.write(json.dumps({"error": action.get("error", "boom")}).encode("utf-8"))
                except Exception:
                    pass
                return
            content = action.get("content", "ok")
            if body.get("stream"):
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.end_headers()
                try:
                    for piece in action.get("chunks") or [content[:2], content[2:]]:
                        frame = {"choices": [{"delta": {"content": piece}}]}
                        self.wfile.write(("data: %s\n\n" % json.dumps(frame, ensure_ascii=False)).encode("utf-8"))
                        self.wfile.flush()
                    self.wfile.write(b"data: [DONE]\n\n")
                    self.wfile.flush()
                except Exception:
                    pass
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.end_headers()
            payload = {"choices": [{"message": {"content": content}}]}
            try:
                self.wfile.write(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
            except Exception:
                pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, "http://127.0.0.1:%d/v1" % srv.server_address[1]


class GatewayTest(unittest.TestCase):
    def setUp(self):
        self._env = dict(os.environ)
        for k in ("RAG_USE_GATEWAY", "RAG_PROVIDERS_JSON", "RAG_DISABLE_LLM",
                  "RAG_API_KEY", "RAG_BASE_URL", "RAG_MODEL", "RAG_CONFIG",
                  "RAG_GATEWAY_TRACE", "RAG_GATEWAY_BACKOFF", "RAG_GATEWAY_TIMEOUT",
                  "RAG_GATEWAY_MAX_RETRIES"):
            os.environ.pop(k, None)
        self.tmp = tempfile.TemporaryDirectory()
        self.trace = os.path.join(self.tmp.name, "trace.jsonl")
        self.state_a = MockState()
        self.state_b = MockState()
        self.srv_a, self.url_a = make_provider_server("A", self.state_a)
        self.srv_b, self.url_b = make_provider_server("B", self.state_b)
        self.metrics = gateway.GatewayMetrics()
        self.providers = [
            {"name": "primary", "base_url": self.url_a, "model": "mock-a", "api_key": "k-a"},
            {"name": "backup", "base_url": self.url_b, "model": "mock-b", "api_key": "k-b"},
        ]

    def tearDown(self):
        for s in (self.srv_a, self.srv_b):
            s.shutdown()
            s.server_close()
        self.tmp.cleanup()
        os.environ.clear()
        os.environ.update(self._env)

    def gw(self, max_retries=2, backoff_s=0.01, timeout_s=2):
        return gateway.LLMGateway(providers=[dict(p) for p in self.providers], trace_path=self.trace,
                                  max_retries=max_retries, backoff_s=backoff_s, timeout_s=timeout_s,
                                  metrics=self.metrics)

    def trace_rows(self):
        with open(self.trace, encoding="utf-8") as f:
            return [json.loads(line) for line in f if line.strip()]

    def test_estimate_tokens(self):
        self.assertEqual(gateway.estimate_tokens(""), 0)
        self.assertEqual(gateway.estimate_tokens("你好abcd"), 3)   # 2 CJK + 4/4
        self.assertGreater(gateway.estimate_tokens("a" * 100), 20)

    def test_legacy_single_provider_config_and_disable(self):
        cfg_path = os.path.join(self.tmp.name, "llm_config.json")
        with open(cfg_path, "w", encoding="utf-8") as f:
            json.dump({"api_key": "legacy-key", "base_url": "https://example.com/v1",
                       "model": "legacy-model"}, f)
        os.environ["RAG_CONFIG"] = cfg_path
        provs, opts = gateway.load_gateway_config()
        self.assertEqual(len(provs), 1)
        self.assertEqual(provs[0]["model"], "legacy-model")
        self.assertEqual(provs[0]["api_key"], "legacy-key")
        self.assertFalse(gateway.gateway_enabled())
        os.environ["RAG_DISABLE_LLM"] = "1"
        provs2, _ = gateway.load_gateway_config()
        self.assertEqual(provs2, [])

    def test_complete_retries_429_then_succeeds(self):
        self.state_a.script = [{"status": 429}, {"status": 200, "content": "重试成功"}]
        self.state_b.script = [{"status": 200, "content": "不应走到备用"}]
        out = self.gw().complete("问题", "上下文")
        self.assertEqual(out, "重试成功")
        self.assertEqual(len(self.state_a.requests), 2)
        self.assertEqual(len(self.state_b.requests), 0)
        rows = self.trace_rows()
        self.assertEqual(len(rows), 2)
        self.assertFalse(rows[0]["ok"])
        self.assertEqual(rows[0]["http_status"], 429)
        self.assertTrue(rows[1]["ok"])
        self.assertEqual(rows[1]["attempt"], 2)
        snap = self.metrics.snapshot()
        self.assertEqual(snap["requests_total"], 2)
        self.assertEqual(snap["success_total"], 1)
        self.assertEqual(snap["failures_total"], 1)
        self.assertEqual(snap["retries_total"], 1)
        self.assertEqual(snap["fallbacks_total"], 0)
        self.assertGreater(snap["prompt_tokens_est_total"], 0)
        self.assertGreater(snap["completion_tokens_est_total"], 0)

    def test_complete_falls_back_on_500(self):
        self.state_a.script = [{"status": 500, "error": "primary down"}]
        self.state_b.script = [{"status": 200, "content": "备用回答"}]
        out = self.gw(max_retries=0).complete("问题", "上下文")
        self.assertEqual(out, "备用回答")
        self.assertEqual(len(self.state_a.requests), 1)
        self.assertEqual(len(self.state_b.requests), 1)
        rows = self.trace_rows()
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1]["provider"], "backup")
        self.assertEqual(rows[1]["fallback_from"], "primary")
        self.assertEqual(rows[1]["model"], "mock-b")
        snap = self.metrics.snapshot()
        self.assertEqual(snap["fallbacks_total"], 1)
        self.assertEqual(snap["by_provider"]["backup"]["ok"], 1)
        self.assertEqual(snap["by_provider"]["primary"]["fail"], 1)

    def test_complete_falls_back_on_timeout(self):
        self.state_a.script = [{"sleep": 0.8, "status": 200, "content": "太慢"}]
        self.state_b.script = [{"status": 200, "content": "超时降级成功"}]
        out = self.gw(max_retries=0, timeout_s=0.2).complete("问题", "上下文")
        self.assertEqual(out, "超时降级成功")
        rows = self.trace_rows()
        self.assertFalse(rows[0]["ok"])
        self.assertEqual(rows[0]["http_status"], 0)
        self.assertTrue(rows[1]["ok"])
        self.assertEqual(rows[1]["fallback_from"], "primary")

    def test_complete_all_fail_returns_none(self):
        self.state_a.script = [{"status": 500}]
        self.state_b.script = [{"status": 503}]
        out = self.gw(max_retries=0).complete("问题", "上下文")
        self.assertIsNone(out)
        self.assertEqual(self.metrics.snapshot()["failures_total"], 2)

    def test_stream_retries_429_then_streams(self):
        self.state_a.script = [{"status": 429}, {"status": 200, "chunks": ["流式", "回答"]}]
        got = "".join(self.gw().stream("问题", "上下文"))
        self.assertEqual(got, "流式回答")
        self.assertEqual(len(self.state_a.requests), 2)
        body = self.state_a.requests[0]["body"]
        self.assertIs(body.get("stream"), True)
        self.assertEqual(self.state_a.requests[0]["auth"], "Bearer k-a")
        rows = self.trace_rows()
        self.assertEqual(rows[0]["http_status"], 429)
        self.assertTrue(rows[1]["ok"])
        self.assertEqual(rows[1]["kind"], "stream")
        self.assertEqual(rows[1]["answer_chars"], 4)

    def test_stream_falls_back_to_backup(self):
        self.state_a.script = [{"status": 500}]
        self.state_b.script = [{"status": 200, "chunks": ["备用", "流"]}]
        got = "".join(self.gw(max_retries=0).stream("问题", "上下文"))
        self.assertEqual(got, "备用流")
        rows = self.trace_rows()
        self.assertEqual(rows[1]["provider"], "backup")
        self.assertEqual(rows[1]["fallback_from"], "primary")
        self.assertEqual(self.metrics.snapshot()["fallbacks_total"], 1)

    def test_metrics_prometheus_contains_gateway_series(self):
        self.state_a.script = [{"status": 200, "content": "指标"}]
        self.gw().complete("问题", "上下文")
        text = self.metrics.prometheus()
        self.assertIn("llm_gateway_requests_total 1", text)
        self.assertIn('llm_gateway_requests_by_provider{provider="primary"} 1', text)
        self.assertIn("llm_gateway_prompt_tokens_est_total", text)
        self.assertIn('llm_gateway_latency_ms{quantile="p95"}', text)

    def test_circuit_breaker_state_machine(self):
        now = [100.0]
        cb = gateway.CircuitBreaker(failure_threshold=2, cooldown_s=10, clock=lambda: now[0])
        self.assertTrue(cb.allow())
        cb.record_failure()
        self.assertEqual(cb.state, "closed")
        cb.record_failure()
        self.assertEqual(cb.state, "open")
        self.assertFalse(cb.allow())
        now[0] += 11
        self.assertTrue(cb.allow())          # 冷却结束 → 放行一个半开探测
        self.assertEqual(cb.state, "half_open")
        self.assertFalse(cb.allow())         # 半开期间只允许一个探测
        cb.record_success()
        self.assertEqual(cb.state, "closed")
        self.assertTrue(cb.allow())

    def test_gateway_opens_circuit_and_skips_failing_provider(self):
        self.state_a.script = [{"status": 500}, {"status": 500}]
        gw = gateway.LLMGateway(
            providers=[dict(p) for p in self.providers], trace_path=self.trace,
            max_retries=0, backoff_s=0.01, timeout_s=1, metrics=self.metrics,
            failure_threshold=2, cooldown_s=30)
        self.assertEqual(gw.complete("问题", "上下文"), "默认回答")
        self.assertEqual(gw.complete("问题", "上下文"), "默认回答")
        self.assertEqual(len(self.state_a.requests), 2)
        self.assertEqual(gw.circuits["primary"].state, "open")
        self.assertEqual(gw.complete("问题", "上下文"), "默认回答")
        self.assertEqual(len(self.state_a.requests), 2)   # 第三次跳过 primary
        self.assertEqual(len(self.state_b.requests), 3)
        snap = self.metrics.snapshot()
        self.assertEqual(snap["circuit_skips_total"], 1)
        self.assertEqual(gw.circuit_snapshot()["primary"]["state"], "open")

    def test_rate_limit_rejects_second_call(self):
        self.state_a.script = [{"status": 200, "content": "第一次"}]
        gw = gateway.LLMGateway(
            providers=[dict(p) for p in self.providers], trace_path=self.trace,
            max_retries=0, backoff_s=0.01, timeout_s=1, metrics=self.metrics,
            rate_per_sec=0.001, rate_burst=1)
        self.assertEqual(gw.complete("问题", "上下文"), "第一次")
        self.assertIsNone(gw.complete("问题", "上下文"))
        self.assertEqual(len(self.state_a.requests), 1)
        self.assertEqual(len(self.state_b.requests), 0)
        rows = self.trace_rows()
        self.assertEqual(rows[-1]["error"], "local_rate_limit")
        self.assertEqual(rows[-1]["provider"], "gateway-ratelimit")
        snap = self.metrics.snapshot()
        self.assertEqual(snap["rate_limited_total"], 1)
        self.assertIn("llm_gateway_rate_limited_total 1", self.metrics.prometheus())

    def test_timeout_budget_stops_retries_and_fallback(self):
        self.state_a.script = [{"sleep": 0.3, "status": 200, "content": "太慢"}]
        gw = gateway.LLMGateway(
            providers=[dict(p) for p in self.providers], trace_path=self.trace,
            max_retries=0, backoff_s=0.01, timeout_s=2, metrics=self.metrics,
            budget_s=0.05)
        started = time.time()
        self.assertIsNone(gw.complete("问题", "上下文"))
        self.assertLess(time.time() - started, 0.25)
        self.assertEqual(len(self.state_a.requests), 1)
        self.assertEqual(len(self.state_b.requests), 0)
        rows = self.trace_rows()
        self.assertTrue(any(r["error"] == "timeout_budget_exhausted" for r in rows), rows)

    def test_get_gateway_caches_instance_until_config_changes(self):
        gateway.reset_gateway_cache()
        os.environ["RAG_USE_GATEWAY"] = "1"
        os.environ["RAG_PROVIDERS_JSON"] = json.dumps([
            {"name": "primary", "base_url": self.url_a, "model": "mock-a", "api_key": "k-a"}])
        try:
            g1 = gateway.get_gateway()
            g2 = gateway.get_gateway()
            self.assertIs(g1, g2)
            gateway.reset_gateway_cache()
            g3 = gateway.get_gateway()
            self.assertIsNot(g1, g3)
        finally:
            gateway.reset_gateway_cache()

    def test_ask_routes_through_gateway_when_enabled(self):
        self.state_a.script = [{"status": 200, "content": "经网关的回答"}]
        os.environ["RAG_USE_GATEWAY"] = "1"
        os.environ["RAG_GATEWAY_TRACE"] = self.trace
        os.environ["RAG_PROVIDERS_JSON"] = json.dumps([
            {"name": "primary", "base_url": self.url_a, "model": "mock-a", "api_key": "k-a"}])
        try:
            self.assertTrue(ask._use_gateway())
            self.assertEqual(ask.call_llm("问题", "上下文"), "经网关的回答")
            self.assertEqual(len(self.state_a.requests), 1)
            self.assertTrue(self.trace_rows()[0]["ok"])
        finally:
            for k in ("RAG_USE_GATEWAY", "RAG_GATEWAY_TRACE", "RAG_PROVIDERS_JSON"):
                os.environ.pop(k, None)


if __name__ == "__main__":
    unittest.main(verbosity=2)
