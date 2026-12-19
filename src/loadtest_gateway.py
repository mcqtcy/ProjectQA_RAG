# -*- coding: utf-8 -*-
"""多模型网关并发压测（纯标准库，本地假上游，不联网、不下载）。

给 gateway.LLMGateway 压四个场景，输出客户端视角 P50/P95/P99、QPS、成功率，
以及网关自身的重试 / 降级 / 熔断跳过 / 令牌桶限流计数，用于回答「高并发、低延迟、
降级与限流到底表现如何」，而不是凭感觉说"扛得住"。

运行（在 src/ 下）：
  python loadtest_gateway.py --out ../ops/loadtest/report_2026-12-19.md --json ../ops/loadtest/report_2026-12-19.json
"""
import argparse
import json
import math
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import gateway  # noqa: E402

CN_TZ = timezone(timedelta(hours=8))


class FakeUpstream:
    """本地假上游：可配置固定延迟、确定性失败（每 N 次失败 1 次或永远失败）。"""

    def __init__(self, latency_ms=20.0, fail_every=0, always_fail=False, fail_status=500):
        self.latency_ms = latency_ms
        self.fail_every = fail_every
        self.always_fail = always_fail
        self.fail_status = fail_status
        self._lock = threading.Lock()
        self.calls = 0

        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                if n:
                    self.rfile.read(n)
                with outer._lock:
                    outer.calls += 1
                    seq = outer.calls
                if outer.latency_ms:
                    time.sleep(outer.latency_ms / 1000.0)
                failed = outer.always_fail or (outer.fail_every and seq % outer.fail_every == 0)
                try:
                    if failed:
                        raw = json.dumps({"error": "injected_%d" % outer.fail_status}).encode("utf-8")
                        self.send_response(outer.fail_status)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(raw)))
                        self.end_headers()
                        self.wfile.write(raw)
                    else:
                        raw = json.dumps({"choices": [{"message": {"content": "ok-%d" % seq}}]}).encode("utf-8")
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(raw)))
                        self.end_headers()
                        self.wfile.write(raw)
                except Exception:  # noqa: BLE001
                    pass

        class Server(ThreadingHTTPServer):
            daemon_threads = True
            request_queue_size = 256

        self.srv = Server(("127.0.0.1", 0), Handler)
        self.url = "http://127.0.0.1:%d/v1" % self.srv.server_address[1]
        # poll_interval 调小：默认 0.5s 会让首批并发请求在 select 上空等，导致假的尾延迟
        self.thread = threading.Thread(target=self.srv.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        self.thread.start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


def pct(values, p):
    if not values:
        return 0.0
    vals = sorted(values)
    k = min(len(vals) - 1, max(0, int(math.ceil(p / 100.0 * len(vals))) - 1))
    return round(vals[k], 2)


def _provider(name, url, model):
    return {"name": name, "base_url": url, "model": model, "api_key": "k-%s" % name}


def run_scenario(name, providers, total=160, concurrency=16, trace_path=None, **gw_kwargs):
    """并发调用网关 complete()，返回场景汇总（含客户端延迟分布与网关指标快照）。"""
    metrics = gateway.GatewayMetrics()
    gw_kwargs.setdefault("max_retries", 1)
    gw_kwargs.setdefault("backoff_s", 0.005)
    gw_kwargs.setdefault("timeout_s", 3)
    gw = gateway.LLMGateway(providers=providers, trace_path=trace_path or os.devnull, metrics=metrics, **gw_kwargs)

    def one(i):
        t0 = time.perf_counter()
        try:
            out = gw.complete("问题%d：请说明选课审批状态机" % i, "审批流 DRAFT→PENDING→APPROVED/REJECTED/WITHDRAWN")
            ok = out is not None
        except Exception:  # noqa: BLE001
            ok = False
        return (time.perf_counter() - t0) * 1000.0, ok

    wall0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=concurrency) as ex:
        results = list(ex.map(one, range(total)))
    wall = time.perf_counter() - wall0
    lat = [r[0] for r in results]
    ok = sum(1 for r in results if r[1])
    snap = metrics.snapshot()
    return {
        "name": name,
        "total": total,
        "concurrency": concurrency,
        "success": ok,
        "failed": total - ok,
        "successRatePct": round(ok * 100.0 / total, 1) if total else 0.0,
        "durationS": round(wall, 3),
        "qps": round(total / wall, 1) if wall > 0 else 0.0,
        "clientLatencyMs": {
            "avg": round(sum(lat) / len(lat), 2) if lat else 0.0,
            "p50": pct(lat, 50), "p95": pct(lat, 95), "p99": pct(lat, 99),
            "max": round(max(lat), 2) if lat else 0.0,
        },
        "gateway": snap,
        "circuits": gw.circuit_snapshot(),
    }


def build_scenarios():
    """场景配置：每个场景自建假上游，跑完关闭。返回 (servers, run)，run() 负责清理。"""
    servers = []

    def _srv(**kw):
        s = FakeUpstream(**kw)
        servers.append(s)
        return s

    s_ok = _srv(latency_ms=20)
    s_flaky = _srv(latency_ms=20, fail_every=4)   # 每 4 次失败 1 次（25% 5xx）
    s_down = _srv(latency_ms=5, always_fail=True)
    s_backup_a = _srv(latency_ms=25)
    s_backup_b = _srv(latency_ms=25)
    s_backup_c = _srv(latency_ms=25)
    s_rl = _srv(latency_ms=10)

    scenarios = [
        ("基线：单模型健康（20ms 上游延迟）",
         [_provider("primary", s_ok.url, "mock-primary")],
         dict(total=160, concurrency=16, max_retries=0)),
        ("主模型 25% 5xx：重试 + 降级到备用",
         [_provider("primary", s_flaky.url, "mock-primary"), _provider("backup", s_backup_a.url, "mock-backup")],
         dict(total=160, concurrency=16, max_retries=1, failure_threshold=50)),
        ("主模型全故障：熔断打开后跳过主模型、全量走备用",
         [_provider("primary", s_down.url, "mock-primary"), _provider("backup", s_backup_b.url, "mock-backup")],
         dict(total=160, concurrency=16, max_retries=0, failure_threshold=3, cooldown_s=30)),
        ("令牌桶限流：10 请求/秒、突发 5，20 并发 × 80 请求",
         [_provider("primary", s_rl.url, "mock-primary")],
         dict(total=80, concurrency=20, max_retries=0, rate_per_sec=10, rate_burst=5)),
    ]
    return servers, scenarios


def render_markdown(results, meta):
    lines = [
        "# 多模型网关并发压测报告",
        "",
        "| 项 | 值 |",
        "|---|---|",
        "| 生成时间 | %s |" % meta["generated_at"],
        "| 压测对象 | `src/gateway.py` 的 `LLMGateway`（主备降级 / 重试 / 熔断 / 令牌桶限流 / 超时预算） |",
        "| 上游 | 本地假上游 HTTP 服务（可控延迟与确定性 5xx），**不调用真实大模型、不联网** |",
        "| 客户端口径 | 线程池并发调用 `complete()`，记录每次调用墙钟延迟与是否拿到回答；额外看网关内部指标快照 |",
        "",
        "## 一、场景总览",
        "",
        "| 场景 | 并发 × 总数 | 成功率 | QPS | 客户端 P50 | 客户端 P95 | 客户端 P99 | 最大延迟 | 重试 | 降级 | 熔断跳过 | 限流拒绝 |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in results:
        g = r["gateway"]
        c = r["clientLatencyMs"]
        lines.append("| %s | %d × %d | %.1f%% | %.1f | %.1f ms | %.1f ms | %.1f ms | %.1f ms | %d | %d | %d | %d |" % (
            r["name"], r["concurrency"], r["total"], r["successRatePct"], r["qps"],
            c["p50"], c["p95"], c["p99"], c["max"],
            g["retries_total"], g["fallbacks_total"], g["circuit_skips_total"], g["rate_limited_total"]))
    lines += ["", "## 二、逐场景明细", ""]
    for r in results:
        g = r["gateway"]
        lines += [
            "### %s" % r["name"],
            "",
            "- 请求：%d 条，并发 %d，耗时 %.3fs，成功 %d / 失败 %d（成功率 %.1f%%），QPS %.1f" % (
                r["total"], r["concurrency"], r["durationS"], r["success"], r["failed"],
                r["successRatePct"], r["qps"]),
            "- 客户端延迟：均值 %.1f ms，P50 %.1f / P95 %.1f / P99 %.1f / 最大 %.1f ms" % (
                r["clientLatencyMs"]["avg"], r["clientLatencyMs"]["p50"], r["clientLatencyMs"]["p95"],
                r["clientLatencyMs"]["p99"], r["clientLatencyMs"]["max"]),
            "- 网关内部：请求 %d、成功 %d、失败 %d、错误率 %.2f%%；重试 %d、降级 %d、熔断跳过 %d、限流拒绝 %d" % (
                g["requests_total"], g["success_total"], g["failures_total"], g["error_rate_pct"],
                g["retries_total"], g["fallbacks_total"], g["circuit_skips_total"], g["rate_limited_total"]),
            "- 按 provider：`%s`" % json.dumps(g["by_provider"], ensure_ascii=False),
            "- 熔断器状态：`%s`" % json.dumps(r["circuits"], ensure_ascii=False),
            "",
        ]
    lines += [
        "## 三、口径与边界",
        "",
        "- 以上是**本地假上游 + 进程内网关 + 单机 16 线程**的数字：验证的是网关层（重试/降级/熔断/限流）在并发下的行为与开销，不代表真实模型推理吞吐，也不能外推线上容量。",
        "- 延迟由客户端墙钟计时（含 python 线程调度与本地回环），P50/P95/P99 为排序后最近秩取值；只跑 1 轮，同一场景重跑会有小幅波动。",
        "- 场景 2 的 25% 故障用确定性计数（每第 4 次返回 500）而非随机；场景 3 熔断阈值调为 3（默认 5）以便在 160 次请求内观察到打开后的跳过；场景 4 令牌桶为单进程内存实现（10/s、突发 5）。",
        "- Trace 写到系统空设备（`os.devnull`），不污染仓库；`GatewayMetrics` 是进程内窗口（默认最近 1000 次延迟样本）。",
        "- 真实模型调用下的延迟分布、限流精度与多实例共享熔断/限流状态未在本报告验证。",
        "",
    ]
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description="多模型网关并发压测（本地假上游）")
    ap.add_argument("--out", help="Markdown 报告路径")
    ap.add_argument("--json", dest="json_out", help="JSON 报告路径")
    args = ap.parse_args(argv)
    servers, scenarios = build_scenarios()
    results = []
    try:
        for name, providers, kw in scenarios:
            r = run_scenario(name, providers, trace_path=os.devnull, **kw)
            r["label"] = name
            results.append(r)
            print("%-46s 成功 %3d/%3d  QPS %6.1f  P50 %6.1fms  P95 %6.1fms  重试 %d 降级 %d 熔断跳过 %d 限流 %d" % (
                name, r["success"], r["total"], r["qps"], r["clientLatencyMs"]["p50"],
                r["clientLatencyMs"]["p95"], r["gateway"]["retries_total"], r["gateway"]["fallbacks_total"],
                r["gateway"]["circuit_skips_total"], r["gateway"]["rate_limited_total"]))
    finally:
        for s in servers:
            s.close()
    meta = {"generated_at": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S")}
    md = render_markdown(results, meta)
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(md)
    if args.json_out:
        os.makedirs(os.path.dirname(os.path.abspath(args.json_out)), exist_ok=True)
        with open(args.json_out, "w", encoding="utf-8") as f:
            json.dump({"meta": meta, "results": results}, f, ensure_ascii=False, indent=2)
    return 0


if __name__ == "__main__":
    sys.exit(main())
