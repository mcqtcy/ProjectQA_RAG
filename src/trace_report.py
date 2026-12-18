# -*- coding: utf-8 -*-
"""网关 Trace JSONL 聚合报表（纯标准库）。

读取 gateway_trace.jsonl，按 provider 聚合请求数、成功率、延迟、Token 与成本估算，
输出 JSON 或文本；web_ui 的 /traces.json 与 /traces 也复用这里的 summarize_trace。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from gateway import DEFAULT_TRACE  # noqa: E402


def _pct(sorted_values, p):
    if not sorted_values:
        return 0.0
    k = min(len(sorted_values) - 1, int(round((p / 100.0) * (len(sorted_values) - 1))))
    return round(float(sorted_values[k]), 2)


def read_trace_rows(path):
    rows = []
    if not path or not os.path.exists(path):
        return rows
    with open(path, encoding="utf-8", errors="ignore") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if isinstance(obj, dict):
                rows.append(obj)
    return rows


def summarize_trace(path=None):
    path = path or os.environ.get("RAG_GATEWAY_TRACE") or DEFAULT_TRACE
    rows = read_trace_rows(path)
    total = len(rows)
    ok = sum(1 for r in rows if r.get("ok"))
    latencies = sorted(float(r.get("latency_ms") or 0.0) for r in rows)
    retries = sum(1 for r in rows if int(r.get("attempt") or 1) > 1)
    fallbacks = sum(1 for r in rows if r.get("fallback_from"))
    rate_limited = sum(1 for r in rows if r.get("error") == "local_rate_limit")
    prompt_tokens = sum(int(r.get("prompt_tokens_est") or 0) for r in rows)
    completion_tokens = sum(int(r.get("completion_tokens_est") or 0) for r in rows)
    cost = sum(float(r.get("cost_estimate") or 0.0) for r in rows)

    by_provider = {}
    for r in rows:
        name = r.get("provider") or "unknown"
        p = by_provider.setdefault(name, {
            "requests": 0, "ok": 0, "failures": 0, "latencies": [],
            "prompt_tokens_est": 0, "completion_tokens_est": 0,
            "cost_estimate": 0.0, "last_error": "",
        })
        p["requests"] += 1
        if r.get("ok"):
            p["ok"] += 1
        else:
            p["failures"] += 1
            if r.get("error"):
                p["last_error"] = str(r["error"])[:200]
        p["latencies"].append(float(r.get("latency_ms") or 0.0))
        p["prompt_tokens_est"] += int(r.get("prompt_tokens_est") or 0)
        p["completion_tokens_est"] += int(r.get("completion_tokens_est") or 0)
        p["cost_estimate"] += float(r.get("cost_estimate") or 0.0)

    provider_summary = {}
    for name, p in sorted(by_provider.items()):
        lats = sorted(p.pop("latencies"))
        p["avg_latency_ms"] = round(sum(lats) / len(lats), 2) if lats else 0.0
        p["p95_latency_ms"] = _pct(lats, 95)
        p["success_rate_pct"] = round(p["ok"] * 100.0 / p["requests"], 2) if p["requests"] else 0.0
        p["cost_estimate"] = round(p["cost_estimate"], 6)
        provider_summary[name] = p

    recent_errors = [
        {
            "ts": r.get("ts"), "trace_id": r.get("trace_id"), "provider": r.get("provider"),
            "http_status": r.get("http_status"), "attempt": r.get("attempt"),
            "error": str(r.get("error") or "")[:200],
        }
        for r in rows if not r.get("ok")
    ][-8:]

    return {
        "path": path,
        "total": total,
        "ok": ok,
        "failures": total - ok,
        "success_rate_pct": round(ok * 100.0 / total, 2) if total else 0.0,
        "retries": retries,
        "fallbacks": fallbacks,
        "rate_limited": rate_limited,
        "prompt_tokens_est_total": prompt_tokens,
        "completion_tokens_est_total": completion_tokens,
        "total_tokens_est_total": prompt_tokens + completion_tokens,
        "cost_estimate_total": round(cost, 6),
        "latency_ms": {
            "avg": round(sum(latencies) / len(latencies), 2) if latencies else 0.0,
            "p50": _pct(latencies, 50),
            "p95": _pct(latencies, 95),
            "max": round(latencies[-1], 2) if latencies else 0.0,
        },
        "by_provider": provider_summary,
        "recent_errors": recent_errors,
    }


def render_text(summary):
    lines = [
        "网关 Trace 聚合报表",
        "路径: %s" % summary["path"],
        "总调用: %d  成功: %d  失败: %d  成功率: %.2f%%" % (
            summary["total"], summary["ok"], summary["failures"], summary["success_rate_pct"]),
        "重试: %d  降级: %d  本地限流: %d  Token估算: %d  成本估算: %.6f" % (
            summary["retries"], summary["fallbacks"], summary["rate_limited"],
            summary["total_tokens_est_total"], summary["cost_estimate_total"]),
        "延迟ms: avg=%(avg)s p50=%(p50)s p95=%(p95)s max=%(max)s" % summary["latency_ms"],
    ]
    if summary["by_provider"]:
        lines.append("按 provider:")
        for name, p in summary["by_provider"].items():
            lines.append("  %s: 调用=%d 成功率=%.2f%% 平均延迟=%.2fms P95=%.2fms token=%d 成本=%.6f" % (
                name, p["requests"], p["success_rate_pct"], p["avg_latency_ms"],
                p["p95_latency_ms"], p["prompt_tokens_est"] + p["completion_tokens_est"],
                p["cost_estimate"]))
    if summary["recent_errors"]:
        lines.append("最近错误:")
        for e in summary["recent_errors"]:
            lines.append("  %s %s HTTP=%s %s" % (
                e.get("ts"), e.get("provider"), e.get("http_status"), e.get("error")))
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description="网关 Trace JSONL 聚合报表")
    parser.add_argument("--path", default=None, help="Trace JSONL 路径（默认 RAG_GATEWAY_TRACE 或内置默认路径）")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args(argv)
    summary = summarize_trace(args.path)
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print(render_text(summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
