# -*- coding: utf-8 -*-
"""Mini Agent：GLM 自己决定调工具、看结果、再决定下一步，直到能回答。

用法：
    python agent/agent.py "rotten类AP为什么是0，查一下数据"
    python agent/agent.py --verbose "..."     # 打印完整工具轨迹

和 RAG 的区别：RAG 是"检索→生成"固定流程；这里是模型决定调哪个工具、
调几轮，工具结果回填后它再判断够不够，够了才给最终答案。
只用标准库，工具只有只读的检索和查询，不给模型删改数据的能力。
"""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

sys.stdout.reconfigure(encoding="utf-8")

from tools import TOOL_SCHEMAS, run_tool  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from ask import load_cfg  # noqa: E402

try:
    from agent.run_log import record as record_run  # noqa: E402
except ImportError:
    from run_log import record as record_run  # noqa: E402

MAX_TURNS = 6
GUARD_MAX = 2

SYSTEM = (
    "你是项目助手，有且只有两个工具：search_docs(查文档)、query_banana_db(查数据库数字)。\n"
    "铁律：\n"
    "- 答案里的每一句话都必须能在工具返回里找到出处；工具没返回的内容一律不许写。\n"
    "- 用户问了几件事就必须分别查证几件，缺哪件就先调对应工具，绝不靠推测补全。\n"
    "- 禁止推算：不许从分位数推数量、不许从百分比推张数、不许编造“没有”的结论。\n"
    "- 数字保持工具返回的原始精度，不能四舍五入或改写法（如原文 23.1% 不能写成 23%，原文 8 张就写 8 张）；涉及“为什么改/前后变化”的问题，必须成对写出调整前后的关键数值，原文是百分数就写百分数，不要用“20% 多”这类约数代替。\n"
    "- 问“分别是什么、有哪些、几条、清单”时，search_docs 的 top_k 至少传 5，一次拿全再作答；问几件事就逐条回答，收尾前对照问题检查是否每问都有明确结论。\n"
"- 回答格式：先直接回答；只要用到统计或对比数字，结尾加一行“依据：...”，把工具返回里的原始数字和百分比原样抄进去（不要用“多/约”概括）。\n"
    "- 同一工具相同参数不重复调用。查完确认够了才回答，并写明依据来自哪个工具。\n"
)


def call_model(messages):
    """带工具定义的模型调用，返回 message（可能是 tool_calls）。"""
    cfg = load_cfg()
    key = cfg["api_key"]
    if not key:
        return {"error": "没读到 api_key，请在 llm_config.json 里填，或设 RAG_API_KEY"}
    payload = {
        "model": cfg["model"],
        "temperature": 0.1,
        "messages": messages,
        "tools": TOOL_SCHEMAS,
        "tool_choice": "auto",
    }
    for attempt in range(3):
        req = urllib.request.Request(
            cfg["base_url"].rstrip("/") + "/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + key},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=90) as r:
                data = json.loads(r.read().decode("utf-8"))
            return data["choices"][0]["message"]
        except urllib.error.HTTPError as e:
            body = ""
            try:
                body = e.read().decode("utf-8", "ignore")[:300]
            except Exception:
                pass
            if e.code == 429 and attempt < 2:
                time.sleep(3 * (attempt + 1))
                continue
            return {"error": "HTTP %s %s %s" % (e.code, e.reason, body)}
        except Exception as e:
            return {"error": "调用失败：%s" % e}
    return {"error": "多次重试后仍失败"}


def _extract_numbers(text):
    """抽取答案中的数字（含小数与千分位），用于结果级核验。"""
    nums = []
    for tok in "".join(ch if ch.isdigit() or ch in ".," else " " for ch in text).split():
        tok = tok.strip(".,")
        try:
            nums.append(float(tok.replace(",", "")))
        except ValueError:
            continue
    return nums


def _number_in_results(num, trace):
    """核对某数字是否出现在任一工具返回文本中（容忍整数/小数与千分位写法差异）。"""
    variants = {str(int(num)) if num == int(num) else ("%g" % num)}
    variants.add("{:,.0f}".format(num) if num == int(num) else "{:,.2f}".format(num))
    for t in trace:
        result = t.get("result") or ""
        result_flat = result.replace(",", "").replace(" ", "")
        for v in variants:
            if v in result or v.replace(",", "") in result_flat:
                return True
    return False


def fact_guard(answer, trace):
    """确定性护栏（v2）：调用级 + 结果级双重校验。

    v1（调用级）：答案声称了某类事实，但工具轨迹里没有对应调用，就打回补查。
    v2（结果级）：答案里出现的数字必须能在某个工具返回文本中找到，
                 拦住"查了工具但引用了轨迹里不存在的数字"这类幻觉——
                 这是 v1 拦不住的缺口（实测 8 条轨迹失败集中在数字引用）。
    两级都只用可验证的轨迹做硬校验，不依赖模型自觉。
    """
    used = {t["tool"] for t in trace}
    problems = []
    if any(w in answer for w in ("数据库", "查询", "框有", "实际超过")) and "query_banana_db" not in used:
        problems.append("你声称了数据库里的数字，但工具轨迹里没有 query_banana_db 调用。请先调用它拿到真实数字，再回答。")
    if any(w in answer for w in ("文档", "报告", "脚本", "质检", "规则")) and "search_docs" not in used:
        problems.append("你引用了文档内容，但工具轨迹里没有 search_docs 调用。请先检索文档，再回答。")
    if not problems and trace:
        vague = re.search(r"(?:约|大约|大概)\s*\d+(?:\.\d+)?\s*%|\d+(?:\.\d+)?\s*%\s*(?:多|左右)", answer)
        if vague:
            problems.append(
                "结果级核验未通过：答案用了约数（%s），请直接引用工具返回里的原始数字/百分比，不要用“多/约”概括。"
                % vague.group(0))
    if not problems and trace:
        bad = [n for n in _extract_numbers(answer)
               if not _number_in_results(n, trace)]
        # 全部数字都可溯源才放行；有任何一个查无出处都打回，并列出具体数字
        if bad:
            shown = "、".join(("%g" % n) for n in bad[:5])
            problems.append(
                "结果级核验未通过：答案中的数字（%s）在本次工具返回里都找不到出处。"
                "请重新核对工具返回内容，只引用轨迹里真实出现过的数字，不要推算或改写。" % shown)
    return problems


def run_agent(question, verbose=True, source="cli"):
    """跑一次 agent，并把这次运行落一条埋点。评测脚本传 source="eval" 区分来源。"""
    import time

    started = time.time()
    messages = [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": question},
    ]
    trace = []
    guard_hits = 0
    turns_done = 0

    def finish(answer, status):
        record_run({
            "kind": "agent", "source": source, "question": question, "mode": "agent",
            "elapsed_ms": int((time.time() - started) * 1000),
            "hits": len(trace), "turns": turns_done, "guard": guard_hits,
            "tools": [t["tool"] for t in trace],
            "status": status, "answer_head": answer,
        })
        return answer, trace

    for turn in range(1, MAX_TURNS + 1):
        turns_done = turn
        if verbose:
            print("--- 第 %d 轮：模型决策中 ---" % turn)
        msg = call_model(messages)
        if "error" in msg:
            return finish("模型调用失败：%s" % msg["error"], "error")

        calls = msg.get("tool_calls") or []
        if not calls:
            answer = (msg.get("content") or "").strip()
            # 护栏：答案声称的事实没有对应工具调用，打回补查，不让幻觉直接交付
            problems = fact_guard(answer, trace)
            if problems and turn <= MAX_TURNS - 1:
                guard_hits += 1
                if verbose:
                    print("  [护栏拦截] %s" % " ".join(problems))
                messages.append(msg)
                messages.append({"role": "user", "content": "校验未通过：" + " ".join(problems)})
                continue
            if verbose:
                print("--- 模型认为信息够了，给出最终答案 ---")
            return finish(answer or "（模型没有给出回答）", "ok")

        # 把带 tool_calls 的 assistant 消息原样放回上下文，再回填每个工具结果
        messages.append(msg)
        for call in calls:
            fn = call.get("function", {})
            name = fn.get("name", "")
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except Exception:
                args = {}
            tool_result = run_tool(name, args)
            trace.append({"turn": turn, "tool": name, "args": args, "result": tool_result})
            if verbose:
                print("  调用工具：%s(%s)" % (name, json.dumps(args, ensure_ascii=False)))
                print("  工具返回：%s" % tool_result.replace("\n", " | ")[:400])
            messages.append({
                "role": "tool",
                "tool_call_id": call.get("id"),
                "content": tool_result,
            })
    return finish("达到最大轮数（%d），仍未给出最终答案。" % MAX_TURNS, "error")


def main():
    args = sys.argv[1:]
    verbose = "--verbose" in args
    args = [a for a in args if a != "--verbose"]
    question = " ".join(args).strip()
    if not question:
        print('用法：python agent/agent.py "你的问题"')
        print('     python agent/agent.py --verbose "你的问题"')
        return
    print("问：%s\n" % question)
    answer, trace = run_agent(question, verbose)
    print("\n=== 最终答案 ===\n%s" % answer)
    print("\n=== 工具调用轨迹：共 %d 次 ===" % len(trace))
    for t in trace:
        print("第%d轮 %s(%s)" % (t["turn"], t["tool"], json.dumps(t["args"], ensure_ascii=False)))
    print("\n本次运行已记入 agent/data/run_log.jsonl")


if __name__ == "__main__":
    main()
