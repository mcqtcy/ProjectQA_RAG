# -*- coding: utf-8 -*-
"""极简指标采集（纯标准库，零第三方依赖）。

给 web_ui.py 挂 /health 与 /metrics（Prometheus 文本格式）：
运维侧不用装任何采集器，curl 一下就能看活没活、错了多少、慢不慢。

设计取舍：
- 只统计本进程内的请求，重启即清零；不落库，避免"为了看指标去写库"引入新的故障点。
- 延迟保留最近 1000 条（滚动窗口），长跑不会把内存吃满。
- 计数用一把锁保护，ThreadingHTTPServer 是多线程的，不加锁会丢计数。
"""
from __future__ import annotations

import threading
import time

WINDOW = 1000


class Metrics:
    def __init__(self, window: int = WINDOW):
        self._lock = threading.Lock()
        self._window = window
        self._start = time.time()
        self.total = 0
        self.errors = 0
        self.by_path: dict[str, int] = {}
        self.by_status: dict[str, int] = {}
        self.latencies: list[float] = []

    def record(self, path: str, status: int, elapsed_ms: float) -> None:
        with self._lock:
            self.total += 1
            if status >= 400:
                self.errors += 1
            self.by_path[path] = self.by_path.get(path, 0) + 1
            key = str(status)
            self.by_status[key] = self.by_status.get(key, 0) + 1
            self.latencies.append(elapsed_ms)
            if len(self.latencies) > self._window:
                del self.latencies[: len(self.latencies) - self._window]

    def snapshot(self) -> dict:
        with self._lock:
            lat = sorted(self.latencies)

            def pct(p: float) -> float:
                if not lat:
                    return 0.0
                k = min(len(lat) - 1, int(round((p / 100.0) * (len(lat) - 1))))
                return round(lat[k], 2)

            return {
                "uptime_s": round(time.time() - self._start, 1),
                "total_requests": self.total,
                "error_requests": self.errors,
                "error_rate_pct": round(self.errors * 100.0 / self.total, 2) if self.total else 0.0,
                "by_path": dict(self.by_path),
                "by_status": dict(self.by_status),
                "latency_ms": {
                    "p50": pct(50), "p90": pct(90), "p95": pct(95), "p99": pct(99),
                    "max": round(lat[-1], 2) if lat else 0.0,
                    "samples": len(lat),
                },
            }

    def prometheus(self) -> str:
        s = self.snapshot()
        lines = [
            "# HELP http_requests_total 本进程累计 HTTP 请求数",
            "# TYPE http_requests_total counter",
            "http_requests_total %d" % s["total_requests"],
            "# HELP http_errors_total 状态码 >= 400 的请求数",
            "# TYPE http_errors_total counter",
            "http_errors_total %d" % s["error_requests"],
            "# HELP http_request_duration_ms 请求延迟分位（毫秒）",
            "# TYPE http_request_duration_ms gauge",
        ]
        for k in ("p50", "p90", "p95", "p99", "max"):
            lines.append('http_request_duration_ms{quantile="%s"} %s' % (k, s["latency_ms"][k]))
        for path, n in sorted(s["by_path"].items()):
            lines.append('http_requests_by_path{path="%s"} %d' % (path, n))
        for code, n in sorted(s["by_status"].items()):
            lines.append('http_responses_total{status="%s"} %d' % (code, n))
        lines.append("# HELP process_uptime_seconds 进程启动至今秒数")
        lines.append("# TYPE process_uptime_seconds gauge")
        lines.append("process_uptime_seconds %s" % s["uptime_s"])
        return "\n".join(lines) + "\n"


METRICS = Metrics()
