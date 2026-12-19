# -*- coding: utf-8 -*-
"""网关并发压测脚本的离线自测（unittest，本地假上游，不联网）。运行（src/ 下）：
    python -m unittest test_loadtest_gateway.py -v
"""
import os
import unittest

import loadtest_gateway as LT


def prov(name, srv):
    return {"name": name, "base_url": srv.url, "model": "mock-" + name, "api_key": "k-" + name}


class LoadtestTest(unittest.TestCase):
    def setUp(self):
        self.servers = []

    def tearDown(self):
        for s in self.servers:
            s.close()

    def srv(self, **kw):
        s = LT.FakeUpstream(**kw)
        self.servers.append(s)
        return s

    def test_percentile_nearest_rank(self):
        vals = [1.0, 2.0, 3.0, 4.0, 100.0]
        self.assertEqual(LT.pct(vals, 50), 3.0)
        self.assertEqual(LT.pct(vals, 95), 100.0)
        self.assertEqual(LT.pct([], 50), 0.0)

    def test_baseline_all_success(self):
        a = self.srv(latency_ms=1)
        r = LT.run_scenario("基线", [prov("primary", a)], total=8, concurrency=4, max_retries=0,
                            trace_path=os.devnull)
        self.assertEqual(r["success"], 8)
        self.assertEqual(r["successRatePct"], 100.0)
        self.assertEqual(r["gateway"]["retries_total"], 0)
        self.assertEqual(r["gateway"]["fallbacks_total"], 0)
        self.assertGreaterEqual(r["qps"], 1.0)

    def test_fallback_when_primary_always_fails(self):
        bad = self.srv(latency_ms=0, always_fail=True)
        good = self.srv(latency_ms=0)
        r = LT.run_scenario("降级", [prov("primary", bad), prov("backup", good)], total=6, concurrency=2,
                            max_retries=0, failure_threshold=50, trace_path=os.devnull)
        self.assertEqual(r["success"], 6)
        self.assertGreaterEqual(r["gateway"]["fallbacks_total"], 6)
        self.assertGreaterEqual(r["gateway"]["failures_total"], 6)

    def test_circuit_opens_and_skips_primary(self):
        bad = self.srv(latency_ms=0, always_fail=True)
        good = self.srv(latency_ms=0)
        r = LT.run_scenario("熔断", [prov("primary", bad), prov("backup", good)], total=8, concurrency=1,
                            max_retries=0, failure_threshold=2, cooldown_s=30, trace_path=os.devnull)
        self.assertEqual(r["success"], 8)
        self.assertGreater(r["gateway"]["circuit_skips_total"], 0)
        self.assertEqual(r["circuits"]["primary"]["state"], "open")

    def test_rate_limit_rejects_over_capacity(self):
        a = self.srv(latency_ms=0)
        r = LT.run_scenario("限流", [prov("primary", a)], total=20, concurrency=4, max_retries=0,
                            rate_per_sec=0.0001, rate_burst=2, trace_path=os.devnull)
        g = r["gateway"]
        self.assertLessEqual(r["success"], 2)
        self.assertEqual(r["success"] + g["rate_limited_total"], 20)
        self.assertGreaterEqual(g["rate_limited_total"], 18)

    def test_report_markdown_sections(self):
        a = self.srv(latency_ms=0)
        r = LT.run_scenario("基线：单模型健康", [prov("primary", a)], total=4, concurrency=2,
                            max_retries=0, trace_path=os.devnull)
        md = LT.render_markdown([r], {"generated_at": "2026-12-19 13:00:00"})
        for kw in ("场景总览", "逐场景明细", "口径与边界", "基线：单模型健康", "P50"):
            self.assertIn(kw, md)


if __name__ == "__main__":
    unittest.main()
