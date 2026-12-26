# -*- coding: utf-8 -*-
"""流式问答（/ask/stream + call_llm_stream）的单元测试与本地端到端测试。

不联网：起一个本地假上游（OpenAI 兼容 /v1/chat/completions，SSE 返回），
验证请求格式（stream=true、Bearer key、model）、增量拼接、来源标注、
无 key 兜底、上游 500 兜底、空问题参数校验。

运行（在 src/ 下）：
    python -m unittest test_stream.py -v
"""
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import ask          # noqa: E402
import web_ui       # noqa: E402
from agent import run_log  # noqa: E402

MOCK_CHUNKS = ["根据", "项目文档，", "阈值从 0.80 调到 0.92。"]


class MockLLM(BaseHTTPRequestHandler):
    """假上游：记录请求，按 mode 返回 SSE 增量 / HTTP 500。"""

    mode = "ok"
    requests = []

    def log_message(self, fmt, *args):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(n).decode("utf-8"))
        type(self).requests.append({
            "path": self.path,
            "auth": self.headers.get("Authorization"),
            "body": body,
        })
        if self.path != "/v1/chat/completions":
            self.send_response(404)
            self.end_headers()
            return
        if type(self).mode == "error500":
            self.send_response(500)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"error":"upstream boom"}')
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.end_headers()
        self.wfile.write(b": keep-alive\n\n")
        frames = [
            {"choices": [{"delta": {"role": "assistant"}}]},
            *({"choices": [{"delta": {"content": c}}]} for c in MOCK_CHUNKS),
            {"choices": [{"delta": {}, "finish_reason": "stop"}]},
        ]
        for f in frames:
            self.wfile.write(("data: %s\n\n" % json.dumps(f, ensure_ascii=False)).encode("utf-8"))
            self.wfile.flush()
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


def parse_events(text):
    """把 SSE 响应体解析成 [(event, data_dict), ...]"""
    out = []
    for block in text.split("\n\n"):
        if not block.strip():
            continue
        ev, data = "", ""
        for line in block.split("\n"):
            if line.startswith("event:"):
                ev = line[6:].strip()
            elif line.startswith("data:"):
                data += line[5:].strip()
        if data:
            out.append((ev, json.loads(data)))
    return out


class StreamTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.llm = ThreadingHTTPServer(("127.0.0.1", 0), MockLLM)
        cls.llm_port = cls.llm.server_address[1]
        threading.Thread(target=cls.llm.serve_forever, daemon=True).start()
        cls.web = ThreadingHTTPServer(("127.0.0.1", 0), web_ui.Handler)
        cls.web_port = cls.web.server_address[1]
        threading.Thread(target=cls.web.serve_forever, daemon=True).start()
        cls.base = "http://127.0.0.1:%d" % cls.web_port

    @classmethod
    def tearDownClass(cls):
        cls.web.shutdown()
        cls.web.server_close()
        cls.llm.shutdown()
        cls.llm.server_close()

    def setUp(self):
        self._env = dict(os.environ)
        MockLLM.mode = "ok"
        MockLLM.requests = []
        os.environ["RAG_API_KEY"] = "test-key"
        os.environ["RAG_BASE_URL"] = "http://127.0.0.1:%d/v1" % self.llm_port
        os.environ["RAG_MODEL"] = "mock-model"
        os.environ.pop("RAG_DISABLE_LLM", None)
        self._log_tmp = tempfile.TemporaryDirectory()
        self._old_log = run_log.LOG
        run_log.LOG = os.path.join(self._log_tmp.name, "run_log.jsonl")

    def tearDown(self):
        run_log.LOG = self._old_log
        self._log_tmp.cleanup()
        os.environ.clear()
        os.environ.update(self._env)

    def post(self, q, mode="hybrid"):
        data = urllib.parse.urlencode({"q": q, "mode": mode}).encode("utf-8")
        req = urllib.request.Request(
            self.base + "/ask/stream", data=data, method="POST",
            headers={"Content-Type": "application/x-www-form-urlencoded"})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.status, r.headers.get("Content-Type", ""), r.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            return e.code, e.headers.get("Content-Type", ""), e.read().decode("utf-8")

    # ---------- call_llm_stream：请求格式与增量解析 ----------

    def test_llm_stream_request_and_chunks(self):
        got = "".join(ask.call_llm_stream("为什么调阈值", "上下文"))
        self.assertEqual(got, "".join(MOCK_CHUNKS))
        self.assertEqual(len(MockLLM.requests), 1)
        req = MockLLM.requests[0]
        self.assertEqual(req["path"], "/v1/chat/completions")
        self.assertEqual(req["auth"], "Bearer test-key")
        body = req["body"]
        self.assertIs(body.get("stream"), True)
        self.assertEqual(body["model"], "mock-model")
        self.assertEqual(body["messages"][0]["role"], "system")
        self.assertIn("为什么调阈值", body["messages"][1]["content"])

    def test_llm_stream_no_key_returns_empty(self):
        os.environ["RAG_DISABLE_LLM"] = "1"
        self.assertEqual(list(ask.call_llm_stream("q", "ctx")), [])
        self.assertEqual(MockLLM.requests, [])

    # ---------- /ask/stream 端到端（SSE） ----------

    def test_stream_endpoint_llm(self):
        status, ct, text = self.post("为什么把阈值从0.80调到0.92")
        self.assertEqual(status, 200)
        self.assertIn("text/event-stream", ct)
        events = parse_events(text)
        names = [e for e, _ in events]
        self.assertEqual(names[0], "meta")
        self.assertEqual(names[-1], "done")
        meta = events[0][1]
        self.assertEqual(len(meta["sources"]), 3)
        self.assertTrue(meta["stream"])
        self.assertTrue(meta["sources"][0]["text"])   # 依据卡片带原文摘录
        deltas = [d["text"] for e, d in events if e == "delta"]
        full = "".join(deltas)
        self.assertTrue(full.startswith("".join(MOCK_CHUNKS)))
        self.assertIn("依据：", full)
        done = events[-1][1]
        self.assertEqual(done["generator"], "llm")
        self.assertEqual(done["chars"], len(full))
        self.assertGreaterEqual(done["elapsed_ms"], 0)

    def test_stream_endpoint_fallback_when_disabled(self):
        os.environ["RAG_DISABLE_LLM"] = "1"
        status, ct, text = self.post("为什么把阈值从0.80调到0.92")
        self.assertEqual(status, 200)
        self.assertIn("text/event-stream", ct)
        events = parse_events(text)
        full = "".join(d["text"] for e, d in events if e == "delta")
        self.assertIn("原文片段", full)
        self.assertIn("依据", full)
        self.assertEqual(events[-1][1]["generator"], "extractive")
        deltas = [d for e, d in events if e == "delta"]
        self.assertGreater(len(deltas), 3)       # 抽取式按 48 字分块发送

    def test_stream_endpoint_fallback_when_upstream_500(self):
        MockLLM.mode = "error500"
        status, ct, text = self.post("为什么把阈值从0.80调到0.92")
        self.assertEqual(status, 200)
        events = parse_events(text)
        self.assertEqual(events[-1][1]["generator"], "extractive")
        self.assertEqual(len(MockLLM.requests), 1)   # 非 429 不重试

    def test_stream_endpoint_empty_question_json_error(self):
        status, ct, text = self.post("   ")
        self.assertEqual(status, 200)
        self.assertIn("application/json", ct)
        self.assertIn("error", json.loads(text))

    def test_stream_endpoint_unknown_mode_falls_back(self):
        status, ct, text = self.post("为什么把阈值从0.80调到0.92", mode="no_such_mode")
        self.assertEqual(status, 200)
        events = parse_events(text)
        self.assertEqual(events[0][1]["mode"], "融合（TF-IDF+BM25）")

    def post_ask(self, q, mode="hybrid"):
        data = urllib.parse.urlencode({"q": q, "mode": mode}).encode("utf-8")
        req = urllib.request.Request(
            self.base + "/ask", data=data, method="POST",
            headers={"Content-Type": "application/x-www-form-urlencoded"})
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.headers.get("Content-Type", ""), r.read().decode("utf-8")

    def test_refusal_hides_evidence_on_both_endpoints(self):
        """拒答时 /ask 与 /ask/stream 都不返回切片正文，且 status/reason/coverage 一致。"""
        _, _, ok_text = self.post_ask("为什么把阈值从0.80调到0.92")
        ok = json.loads(ok_text)
        snippet = ok["selected"][0]["text"][:30]
        self.assertTrue(snippet)

        status, ct, ask_text = self.post_ask("Python的GIL是什么")
        self.assertEqual(status, 200)
        self.assertIn("application/json", ct)
        d = json.loads(ask_text)
        self.assertEqual(d["status"], "refused")
        self.assertEqual(d["selected"], [])
        self.assertEqual(d["compare"], {"tfidf": [], "bm25": [], "hybrid": []})
        self.assertEqual(d["evidence"], [])
        self.assertIn("reason", d["refused"])
        self.assertIn("coverage", d["refused"])
        self.assertNotIn(snippet, ask_text)

        status, ct, stream_text = self.post("Python的GIL是什么")
        self.assertEqual(status, 200)
        self.assertIn("text/event-stream", ct)
        events = parse_events(stream_text)
        meta, done = events[0][1], events[-1][1]
        self.assertEqual(meta["status"], "refused")
        self.assertEqual(done["status"], "refused")
        self.assertEqual(meta["reason"], done["reason"])
        self.assertEqual(meta["coverage"], done["coverage"])
        self.assertEqual(d["refused"]["reason"], meta["reason"])
        self.assertEqual(d["refused"]["coverage"], meta["coverage"])
        self.assertEqual(meta["sources"], [])
        self.assertTrue("".join(x["text"] for e, x in events if e == "delta"))
        self.assertNotIn(snippet, stream_text)

    def test_ok_stream_has_status_and_null_refusal_fields(self):
        status, ct, text = self.post("为什么把阈值从0.80调到0.92")
        self.assertEqual(status, 200)
        events = parse_events(text)
        for ev in (events[0][1], events[-1][1]):
            self.assertEqual(ev["status"], "ok")
            self.assertIsNone(ev["reason"])
            self.assertIsNone(ev["coverage"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
