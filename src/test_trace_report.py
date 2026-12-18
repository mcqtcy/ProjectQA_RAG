# -*- coding: utf-8 -*-
import json
import os
import tempfile
import unittest

import trace_report


class TestTraceReport(unittest.TestCase):
    def test_missing_file_returns_empty_summary(self):
        summary = trace_report.summarize_trace(os.path.join(tempfile.gettempdir(), "no_such_trace_xyz.jsonl"))
        self.assertEqual(summary["total"], 0)
        self.assertEqual(summary["success_rate_pct"], 0.0)
        self.assertEqual(summary["by_provider"], {})
        self.assertIn("总调用: 0", trace_report.render_text(summary))

    def test_summarize_mixed_trace(self):
        rows = [
            {"ts": "2026-12-18T10:00:00+08:00", "trace_id": "t1", "kind": "chat", "provider": "primary",
             "model": "m1", "ok": False, "http_status": 429, "attempt": 1, "fallback_from": None,
             "latency_ms": 100.0, "prompt_tokens_est": 10, "completion_tokens_est": 0,
             "total_tokens_est": 10, "cost_estimate": 0.00001, "error": "HTTP 429"},
            {"ts": "2026-12-18T10:00:01+08:00", "trace_id": "t1", "kind": "chat", "provider": "primary",
             "model": "m1", "ok": True, "http_status": 200, "attempt": 2, "fallback_from": None,
             "latency_ms": 300.0, "prompt_tokens_est": 10, "completion_tokens_est": 20,
             "total_tokens_est": 30, "cost_estimate": 0.00002, "error": ""},
            {"ts": "2026-12-18T10:00:02+08:00", "trace_id": "t2", "kind": "stream", "provider": "backup",
             "model": "m2", "ok": True, "http_status": 200, "attempt": 1, "fallback_from": "primary",
             "latency_ms": 200.0, "prompt_tokens_est": 5, "completion_tokens_est": 5,
             "total_tokens_est": 10, "cost_estimate": 0.00001, "error": ""},
            {"ts": "2026-12-18T10:00:03+08:00", "trace_id": "t3", "kind": "chat",
             "provider": "gateway-ratelimit", "model": "", "ok": False, "http_status": 0,
             "attempt": 0, "fallback_from": None, "latency_ms": 0.0, "prompt_tokens_est": 8,
             "completion_tokens_est": 0, "total_tokens_est": 8, "cost_estimate": 0.0,
             "error": "local_rate_limit"},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "trace.jsonl")
            with open(path, "w", encoding="utf-8") as f:
                for r in rows:
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")
                f.write("not-json\n")
            s = trace_report.summarize_trace(path)
        self.assertEqual(s["total"], 4)
        self.assertEqual(s["ok"], 2)
        self.assertEqual(s["failures"], 2)
        self.assertEqual(s["success_rate_pct"], 50.0)
        self.assertEqual(s["retries"], 1)
        self.assertEqual(s["fallbacks"], 1)
        self.assertEqual(s["rate_limited"], 1)
        self.assertEqual(s["total_tokens_est_total"], 58)
        self.assertEqual(s["by_provider"]["primary"]["requests"], 2)
        self.assertEqual(s["by_provider"]["primary"]["failures"], 1)
        self.assertEqual(s["by_provider"]["backup"]["success_rate_pct"], 100.0)
        self.assertEqual(s["by_provider"]["gateway-ratelimit"]["last_error"], "local_rate_limit")
        self.assertEqual(len(s["recent_errors"]), 2)
        text = trace_report.render_text(s)
        self.assertIn("总调用: 4", text)
        self.assertIn("primary", text)


if __name__ == "__main__":
    unittest.main()
