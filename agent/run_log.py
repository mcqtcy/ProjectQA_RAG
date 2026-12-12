# -*- coding: utf-8 -*-
"""运行埋点：把问答检索与 Agent 轨迹写成 JSONL，供本地看板读取。

只用 Python 标准库。每次运行追加一行，不做覆盖；字段固定，便于统计。
日志文件不进 git（见 .gitignore），代码与看板进 git。

用法：
    from run_log import record, read, summary
    record({"kind": "query", "question": "...", "mode": "hybrid", "elapsed_ms": 12})
    rows = read(limit=50)
    stat = summary(rows)
"""
import json
import os
import threading

sys_lock = threading.Lock()

HERE = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(HERE, "data", "run_log.jsonl")

FIELDS = (
    "kind",            # query | agent
    "ts",              # ISO 时间，本地时区
    "source",          # web | cli | eval
    "question",
    "mode",            # query: 检索策略；agent: "agent"
    "elapsed_ms",      # 全程耗时（含模型调用）
    "hits",            # query: 命中切片数；agent: 工具调用次数
    "turns",           # agent: 对话轮数
    "guard",           # agent: 护栏拦截次数
    "tools",           # agent: 工具名列表
    "status",          # ok | empty | error
    "answer_head",     # 答案前 80 字，去掉换行
)


def record(row):
    """追加一条运行记录。缺失字段补空，未知字段丢弃，保证日志结构稳定。"""
    from datetime import datetime

    clean = {k: ("" if k not in row or row[k] is None else row[k]) for k in FIELDS}
    clean["ts"] = row.get("ts") or datetime.now().astimezone().isoformat(timespec="seconds")
    clean["question"] = str(clean["question"])[:200]
    clean["answer_head"] = " ".join(str(clean["answer_head"]).split())[:80]
    if isinstance(clean["tools"], (list, tuple)):
        clean["tools"] = list(dict.fromkeys(str(t) for t in clean["tools"]))
    with sys_lock:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(clean, ensure_ascii=False) + "\n")
    return clean


def read(limit=50):
    """读最近 limit 条，按时间倒序。日志不存在时返回空列表。"""
    if not os.path.exists(LOG):
        return []
    with open(LOG, encoding="utf-8") as f:
        rows = []
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return rows[::-1][:limit]


def summary(rows=None):
    """聚合看板指标。rows 为空时从日志读全量。"""
    if rows is None:
        rows = read(limit=100000)
    q = [r for r in rows if r.get("kind") == "query"]
    a = [r for r in rows if r.get("kind") == "agent"]
    modes = {}
    for r in q:
        m = r.get("mode") or "unknown"
        modes[m] = modes.get(m, 0) + 1
    elapsed = [r.get("elapsed_ms", 0) for r in q + a if isinstance(r.get("elapsed_ms", 0), (int, float))]

    def pct(part, whole):
        return round(part * 100.0 / whole, 1) if whole else 0.0

    return {
        "total": len(rows),
        "query": len(q),
        "agent": len(a),
        "modes": modes,
        "avg_elapsed_ms": round(sum(elapsed) / len(elapsed), 1) if elapsed else 0,
        "empty_query": sum(1 for r in q if r.get("status") == "empty"),
        "empty_rate": pct(sum(1 for r in q if r.get("status") == "empty"), len(q)),
        "error": sum(1 for r in rows if r.get("status") == "error"),
        "guard_total": sum(r.get("guard", 0) for r in a if isinstance(r.get("guard", 0), int)),
        "agent_tool_calls": sum(r.get("hits", 0) for r in a if isinstance(r.get("hits", 0), int)),
        "agent_done": sum(1 for r in a if r.get("status") == "ok"),
    }
