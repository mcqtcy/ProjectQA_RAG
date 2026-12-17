# -*- coding: utf-8 -*-
"""性能诊断：慢操作汇总、EXPLAIN QUERY PLAN、索引前后对照基准。"""
import json
import os
import sqlite3
import tempfile
import time


def slow_report(gw, threshold_ms=None):
    """按 (op, table) 汇总审计日志，并列出超过阈值的慢操作与拒绝次数。"""
    thr = gw.slow_ms if threshold_ms is None else threshold_ms
    with gw.pool.acquire() as conn:
        groups = conn.execute(
            "SELECT op, table_name, COUNT(*) AS n, ROUND(AVG(ms), 3) AS avg_ms, "
            "ROUND(MAX(ms), 3) AS max_ms, "
            "SUM(CASE WHEN ms >= ? THEN 1 ELSE 0 END) AS slow "
            "FROM audit_log WHERE ok = 1 GROUP BY op, table_name ORDER BY max_ms DESC",
            (thr,),
        ).fetchall()
        slow = conn.execute(
            "SELECT ts, tenant_id, role, op, table_name, ROUND(ms, 3) AS ms "
            "FROM audit_log WHERE ok = 1 AND ms >= ? ORDER BY ms DESC LIMIT 10",
            (thr,),
        ).fetchall()
        denied = conn.execute(
            "SELECT COUNT(*) FROM audit_log WHERE ok = 0").fetchone()[0]
    return {
        "threshold_ms": thr,
        "groups": [dict(r) for r in groups],
        "slow": [dict(r) for r in slow],
        "denied": denied,
    }


def explain(db_path, sql, params=()):
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute("EXPLAIN QUERY PLAN " + sql, params).fetchall()
    finally:
        conn.close()
    return [r["detail"] for r in rows]


def bench_index(rows=5000, tenants=50, runs=200):
    """在临时库里对比建索引前后：执行计划 + 200 次查询的中位 / P95 耗时。"""
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "bench.db")
        conn = sqlite3.connect(path)
        try:
            conn.execute(
                "CREATE TABLE app_items(id INTEGER PRIMARY KEY AUTOINCREMENT, "
                "tenant_id TEXT NOT NULL, title TEXT NOT NULL, "
                "done INTEGER NOT NULL DEFAULT 0)")
            conn.executemany(
                "INSERT INTO app_items(tenant_id, title) VALUES(?,?)",
                [("t%d" % (i % tenants), "item-%05d" % i) for i in range(rows)])
            conn.commit()
            sql = "SELECT id, title FROM app_items WHERE tenant_id=? AND title=?"
            params = ("t7", "item-%05d" % 7)
            plan_before = [r[3] for r in conn.execute("EXPLAIN QUERY PLAN " + sql, params)]

            def measure():
                costs = []
                for _ in range(runs):
                    t0 = time.perf_counter()
                    conn.execute(sql, params).fetchall()
                    costs.append((time.perf_counter() - t0) * 1000)
                costs.sort()
                return {"median_ms": round(costs[len(costs) // 2], 4),
                        "p95_ms": round(costs[int(len(costs) * 0.95)], 4)}

            before = measure()
            conn.execute("CREATE INDEX idx_items_tenant_title ON app_items(tenant_id, title)")
            conn.commit()
            plan_after = [r[3] for r in conn.execute("EXPLAIN QUERY PLAN " + sql, params)]
            after = measure()
        finally:
            conn.close()
    return {
        "rows": rows, "runs": runs,
        "plan_before": plan_before, "plan_after": plan_after,
        "before": before, "after": after,
    }


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--bench", action="store_true")
    ap.add_argument("--explain", action="store_true")
    ap.add_argument("--db")
    args = ap.parse_args()
    if args.bench:
        print(json.dumps(bench_index(), ensure_ascii=False, indent=2))
    elif args.explain and args.db:
        print("\n".join(explain(
            args.db, "SELECT * FROM app_items WHERE tenant_id=? AND title=? ORDER BY id",
            ("t1", "item-1"))))
    else:
        ap.print_help()
