# -*- coding: utf-8 -*-
"""智能体轨迹评测：python eval/agent_eval.py [--verbose] [--only A1,A3]

评的是 agent/agent.py 这条工具调用链路，不是单条答案的对错。每条任务采一次
真实轨迹（模型自己决定调什么工具、几轮），然后按 rubric 判五个维度：

1. 任务完成：关键事实是否出现在最终答案里
2. 工具选择：该用的工具有没有用上（多用了不扣分，少用扣）
3. 重复调用：同一工具同一参数是否被重复调用（系统提示里明令禁止）
4. 轮数：是否触到 MAX_TURNS 上限
5. 无依据声称：护栏 fact_guard 是否在轨迹中拦截过

会真实调用模型（glm-4-flash），每条任务 10~40 秒。结果写入
eval/agent_report.md 与 eval/agent_report.json，同一次运行内可复现，
跨运行因模型采样会有波动，所以只报告本次观测值、不做跨轮对比。
"""
import sys

sys.stdout.reconfigure(encoding="utf-8")

import argparse
import contextlib
import io
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "agent"))

from agent import run_agent, fact_guard, MAX_TURNS  # noqa: E402

TASKS = os.path.join(HERE, "agent_tasks.jsonl")
REPORT_MD = os.path.join(HERE, "agent_report.md")
REPORT_JSON = os.path.join(HERE, "agent_report.json")


def load_tasks():
    out = []
    with open(TASKS, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def dup_pairs(trace):
    """同工具同参数被调用两次以上的组数。参数排序后比较，避免键序不同漏判。"""
    seen = {}
    for t in trace:
        key = (t["tool"], json.dumps(t["args"], ensure_ascii=False, sort_keys=True))
        seen[key] = seen.get(key, 0) + 1
    return sum(1 for v in seen.values() if v > 1)


def norm(s):
    """去掉空格再比：模型写「24张」、原文写「24 张」，实质是同一个事实。"""
    return s.replace(" ", "").replace("\u3000", "")


def evaluate(task, answer, trace, guard_hits):
    used = [t["tool"] for t in trace]
    ok_tool = all(x in used for x in task["tools"])
    a = norm(answer)
    miss_pt = [p for p in task["points"] if norm(p) not in a]
    bad = [w for w in task["forbid"] if norm(w).lower() in a.lower()]
    done = (not miss_pt) and (not bad)
    return {
        "id": task["id"], "type": task["type"], "q": task["q"],
        "answer": answer[:400],
        "tools": used, "turns": max([t["turn"] for t in trace]) if trace else 0,
        "calls": len(trace), "dups": dup_pairs(trace),
        "tool_ok": ok_tool, "miss_points": miss_pt, "forbid_hit": bad,
        "done": done, "guard": guard_hits,
        "claims": len(fact_guard(answer, trace)),
        "hit_max": "达到最大轮数" in answer,
    }


def pct(a, b):
    return "%.1f%%" % (100.0 * a / b) if b else "—"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="", help="只跑指定编号，逗号分隔")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()

    tasks = load_tasks()
    if args.only:
        keep = {x.strip() for x in args.only.split(",") if x.strip()}
        tasks = [t for t in tasks if t["id"] in keep]

    rows = []
    for t in tasks:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            answer, trace = run_agent(t["q"], verbose=True, source="eval")
        log = buf.getvalue()
        guard = log.count("[护栏拦截]")
        r = evaluate(t, answer, trace, guard)
        rows.append(r)
        if args.verbose:
            print("=== %s %s" % (r["id"], r["q"]))
            print("  工具：%s ｜ 轮数 %d ｜ 调用 %d 次 ｜ 重复 %d" % (
                "、".join(r["tools"]) or "无", r["turns"], r["calls"], r["dups"]))
            if r["miss_points"]:
                print("  未答到：%s" % "、".join(r["miss_points"]))
            if r["forbid_hit"]:
                print("  出现不该有的内容：%s" % "、".join(r["forbid_hit"]))
            print("  结论：%s" % ("完成" if r["done"] else "未完成"))
        else:
            print("%s %s ｜ %s" % (r["id"], "完成" if r["done"] else "未完成", r["q"]))

    n = len(rows)
    done = sum(1 for r in rows if r["done"])
    tool_ok = sum(1 for r in rows if r["tool_ok"])
    dup_task = sum(1 for r in rows if r["dups"])
    guard_sum = sum(r["guard"] for r in rows)
    claims = sum(1 for r in rows if r["claims"])
    hitmax = sum(1 for r in rows if r["hit_max"])
    turns_avg = sum(r["turns"] for r in rows) / max(1, n)
    calls_avg = sum(r["calls"] for r in rows) / max(1, n)
    zero_tool = sum(1 for r in rows if not r["tools"])

    print("\n任务 %d 条 ｜ 单条上限 %d 轮" % (n, MAX_TURNS))
    print("任务完成        %s（%d/%d）" % (pct(done, n), done, n))
    print("工具选择正确    %s（%d/%d）" % (pct(tool_ok, n), tool_ok, n))
    print("平均轮数        %.1f" % turns_avg)
    print("平均工具调用    %.1f 次" % calls_avg)
    print("零工具任务      %d 条" % zero_tool)
    print("出现重复调用    %d 条" % dup_task)
    print("护栏触发        %d 次" % guard_sum)
    print("终答仍有隐患    %d 条" % claims)
    print("触到轮数上限    %d 条" % hitmax)

    payload = {
        "generated_by": "eval/agent_eval.py",
        "model": "glm-4-flash",
        "max_turns": MAX_TURNS,
        "metrics": {
            "n": n, "done": done, "tool_ok": tool_ok,
            "turns_avg": round(turns_avg, 2), "calls_avg": round(calls_avg, 2),
            "zero_tool": zero_tool, "dup_task": dup_task,
            "guard": guard_sum, "claims": claims, "hit_max": hitmax,
        },
        "detail": rows,
    }
    with open(REPORT_JSON, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)

    render_md(payload)
    print("\n已写入 eval/agent_report.md、eval/agent_report.json")


def render_md(p):
    m, d = p["metrics"], p["detail"]
    body = []
    for r in d:
        body.append("<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%d</td><td>%d</td>"
                    "<td>%s</td><td>%d</td><td>%s</td></tr>" % (
                        r["id"], r["q"],
                        "、".join(r["tools"]) or "无",
                        "是" if r["done"] else "否",
                        r["turns"], r["calls"],
                        str(r["dups"]) + ("（有）" if r["dups"] else ""),
                        r["guard"],
                        "、" .join(r["miss_points"] + r["forbid_hit"]) or "—"))
    table = ("<table><tr><th>编号</th><th>任务</th><th>调用工具</th><th>完成</th><th>轮数</th>"
             "<th>调用</th><th>重复</th><th>护栏</th><th>没答到/不该有</th></tr>"
             + "".join(body) + "</table>")

    md = TEMPLATE
    reps = {
        "@@n@@": str(m["n"]),
        "@@max_turns@@": str(p["max_turns"]),
        "@@model@@": p["model"],
        "@@done@@": "%s（%d/%d）" % (pct(m["done"], m["n"]), m["done"], m["n"]),
        "@@tool@@": "%s（%d/%d）" % (pct(m["tool_ok"], m["n"]), m["tool_ok"], m["n"]),
        "@@turns@@": "%.1f" % m["turns_avg"],
        "@@calls@@": "%.1f" % m["calls_avg"],
        "@@zero@@": str(m["zero_tool"]),
        "@@dup@@": str(m["dup_task"]),
        "@@guard@@": str(m["guard"]),
        "@@claims@@": str(m["claims"]),
        "@@hitmax@@": str(m["hit_max"]),
        "@@table@@": table,
    }
    for k, v in reps.items():
        md = md.replace(k, v)
    with open(REPORT_MD, "w", encoding="utf-8") as f:
        f.write(md)


TEMPLATE = """# 智能体轨迹评测报告

由 `eval/agent_eval.py` 生成，原始数据在 `eval/agent_report.json`。模型 `@@model@@`，单任务上限 @@max_turns@@ 轮。

## 一、判分口径

| 维度 | 判法 |
|---|---|
| 任务完成 | 关键事实全部出现在最终答案，且没有出现不该有的内容（如编造显卡型号） |
| 工具选择 | 该用的工具都出现在轨迹里；多调工具不扣分，少调用即失败 |
| 重复调用 | 同一工具同一参数被调用两次以上，记一条 |
| 轮数 | 是否触到 @@max_turns@@ 轮上限仍未收敛 |
| 无依据声称 | 护栏在轨迹中拦截的次数；终答仍带隐患的单独计数 |

## 二、指标

| 指标 | 值 |
|---|---|
| 任务完成率 | @@done@@ |
| 工具选择正确率 | @@tool@@ |
| 平均轮数 | @@turns@@ |
| 平均工具调用 | @@calls@@ 次 |
| 零工具任务 | @@zero@@ 条 |
| 出现重复调用 | @@dup@@ 条 |
| 护栏触发 | @@guard@@ 次 |
| 终答仍有隐患 | @@claims@@ 条 |
| 触到轮数上限 | @@hitmax@@ 条 |

## 三、逐条明细

@@table@@
"""


if __name__ == "__main__":
    main()
