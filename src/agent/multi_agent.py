# -*- coding: utf-8 -*-
"""多 Agent 协作：Planner 拆解 -> DocWorker / DBWorker 分头取证 -> Synthesizer 汇总 -> Verifier 复核。

与 agent.py 的单 Agent 区别：
- 单 Agent：一个模型拿着两个工具自己决定调谁、调几轮（agent.py）。
- 多 Agent：五个角色各是一次独立模型调用，各有职责与输出契约：
    Planner     只拆子任务，不答题；
    DocWorker   只拿得到 search_docs；
    DBWorker    只拿得到 query_banana_db；
    Synthesizer 只准用 Worker 交回的材料写答案；
    Verifier    先跑确定性 fact_guard，再用 LLM 审稿，不过就打回重写（最多 1 轮）。
- 每次交接记进 handoffs（谁把什么交给谁），工具调用进 trace，整条链落 run_log。

只用 Python 标准库；llm 可注入，离线单测不联网。
用法：
    cd src/agent
    python multi_agent.py "质检报告里为什么把面积阈值定到0.92，另外面积超过0.92的框有几张"
    python multi_agent.py --verbose "..."
"""
import json
import os
import re
import ssl
import sys
import time
import urllib.error
import urllib.request

sys.stdout.reconfigure(encoding="utf-8")

from tools import TOOL_SCHEMAS, run_tool  # noqa: E402
from agent import fact_guard  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from ask import load_cfg  # noqa: E402

try:
    from agent.run_log import record as record_run  # noqa: E402
except ImportError:
    from run_log import record as record_run  # noqa: E402

MAX_WORKER_TURNS = 3
MAX_REVISIONS = 1

DOC_SCHEMAS = [TOOL_SCHEMAS[0]]
DB_SCHEMAS = [TOOL_SCHEMAS[1]]

SYSTEM_PLANNER = (
    "你是多 Agent 协作里的规划者（Planner），只负责拆解任务，不直接回答问题。\n"
    "系统里有两类 Worker：\n"
    "- doc：检索项目文档（13 份：质检报告、标注规范、缺陷记录、改动记录、数据库说明等），"
    "回答“为什么、规则、流程、缺陷现象”等文档类问题。\n"
    "- db：查询香蕉数据集 SQLite（旧库 data/banana.db：104 张图 / 104 个框，是 104 张自采库的历史快照，不代表当前 923 张数据集现状），"
    "回答“几张、多少个、占比、均值、分位数、是否均衡”等统计数字问题。\n"
    "要求：只输出一个 JSON 对象，不要解释，不要 markdown 代码块。格式：\n"
    '{"subtasks":[{"agent":"doc","goal":"给 doc Worker 的一句话任务"},'
    '{"agent":"db","goal":"给 db Worker 的一句话任务"}]}\n'
    "- 每类最多 1 条；与问题无关的 Worker 不要派；两个都无关就返回 {\"subtasks\":[]}。"
)

SYSTEM_DOC_WORKER = (
    "你是多 Agent 协作里的文档研究员（DocWorker），只能使用工具 search_docs，禁止凭印象回答。\n"
    "职责：围绕分到的子任务检索项目文档，交回可核验的事实材料。\n"
    "要求：\n"
    "1. 先调用 search_docs 取证（最多 3 轮）；拿到能回答子任务的内容就收尾；\n"
    "2. 最终输出不超过 200 字的要点清单，每条写明出处（文件名 > 小节），保留原文里的关键数字（阈值、比率、数量）；\n"
    "3. 只写工具返回里出现过的事实和数字，查不到就写“文档未提及”；\n"
    "4. 不要写最终回答，只交材料。"
)

SYSTEM_DB_WORKER = (
    "你是多 Agent 协作里的数据查询员（DBWorker），只能使用工具 query_banana_db，禁止心算或推算。\n"
    "职责：围绕分到的子任务查询香蕉数据集 SQLite，交回可核验的数字材料。\n"
    "要求：\n"
    "1. 先调用 query_banana_db 取证（最多 3 轮）；拿到能回答子任务的数字就收尾；\n"
    "2. 最终输出不超过 200 字的要点清单：原始数字、行列照抄工具返回，不要换算、不要四舍五入改写成新数；\n"
    "3. 查不到就写“数据未查到”；\n"
    "4. 不要写最终回答，只交材料。"
)

SYSTEM_SYNTH = (
    "你是多 Agent 协作里的汇总者（Synthesizer）。你只能使用 DocWorker 与 DBWorker 交回的材料回答用户问题。\n"
    "铁律：\n"
    "- 答案中的每个数字、事实都必须原样来自材料，不许换算、推算或补充材料外的内容；\n"
    "- 材料为空或没有相关内容时，只回答“现有资料没有记录这个问题。”；\n"
    "- 涉及数字时写明来自数据查询工具，涉及规则/原因时写明来自哪份文档；\n"
    "- 简洁分点回答，不超过 300 字。"
)

SYSTEM_VERIFIER = (
    "你是多 Agent 协作里的审核者（Verifier），只审稿不回答问题。\n"
    "对照用户问题、工具材料和草稿，检查三件事：\n"
    "1. 草稿里每个数字和事实是否都能在材料里找到出处；\n"
    "2. 是否回答了问题的每一问；\n"
    "3. 是否有推算、改写、编造或前后矛盾。\n"
    '只输出 JSON：{"verdict":"pass" 或 "revise","issues":["具体问题，最多 3 条"]}\n'
    "只有发现明确无出处、漏答或矛盾才 revise；拿不准的一律 pass。"
)


def _ssl_context():
    """优先用 certifi 根证书（Windows 上系统根证书偶尔不被 urllib 认）。"""
    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def _chat(messages, tools=None, temperature=0.1, timeout=90):
    """通用模型调用（OpenAI 兼容接口，返回 message 字典；失败返回 {"error": ...}）。"""
    cfg = load_cfg()
    key = cfg.get("api_key")
    if not key:
        return {"error": "没读到 api_key，请在 llm_config.json 里填，或设 RAG_API_KEY"}
    payload = {"model": cfg.get("model", "glm-4-flash"), "temperature": temperature, "messages": messages}
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"
    url = cfg.get("base_url", "").rstrip("/") + "/chat/completions"
    for attempt in range(3):
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + key},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context()) as r:
                data = json.loads(r.read().decode("utf-8"))
            return data["choices"][0]["message"]
        except urllib.error.HTTPError as e:
            body = ""
            try:
                body = e.read().decode("utf-8", "ignore")[:200]
            except Exception:
                pass
            if e.code in (429, 500, 502, 503) and attempt < 2:
                time.sleep(2 * (attempt + 1))
                continue
            return {"error": "HTTP %s %s %s" % (e.code, e.reason, body)}
        except Exception as e:
            if attempt < 2:
                time.sleep(2 * (attempt + 1))
                continue
            return {"error": "调用失败：%s" % e}
    return {"error": "多次重试后仍失败"}


def _extract_json(text):
    """从模型输出里抠出第一个完整 JSON 对象（容忍 ```json 代码块与前后废话）。"""
    if not text or not isinstance(text, str):
        return None
    s = text.strip()
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", s, re.S)
    cand = m.group(1) if m else None
    if cand is None:
        start, end = s.find("{"), s.rfind("}")
        if start != -1 and end > start:
            cand = s[start : end + 1]
    if not cand:
        return None
    try:
        return json.loads(cand)
    except Exception:
        try:
            return json.loads(cand.replace("，", ","))
        except Exception:
            return None


def parse_plan(text, question):
    """解析 Planner 输出。JSON 不合法就退回“两个 Worker 都派”。

    返回 [{"agent": "doc"|"db", "goal": str}, ...]；合法且为空列表表示无需取证。
    """
    obj = _extract_json(text)
    fallback = [{"agent": "doc", "goal": question}, {"agent": "db", "goal": question}]
    if not isinstance(obj, dict) or not isinstance(obj.get("subtasks"), list):
        return fallback
    out, seen = [], set()
    for it in obj["subtasks"]:
        if not isinstance(it, dict):
            continue
        ag = str(it.get("agent", "")).strip().lower()
        goal = str(it.get("goal", "")).strip()
        if ag in ("doc", "db") and goal and ag not in seen:
            out.append({"agent": ag, "goal": goal[:200]})
            seen.add(ag)
    return out


def _run_worker(role, goal, question, llm, max_turns=MAX_WORKER_TURNS):
    """跑一个专职 Worker 的工具循环。只给它自己那一类工具的 schema，越权调用直接拒绝。"""
    schemas = DOC_SCHEMAS if role == "doc" else DB_SCHEMAS
    allowed = {s["function"]["name"] for s in schemas}
    system = SYSTEM_DOC_WORKER if role == "doc" else SYSTEM_DB_WORKER
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": "用户原始问题：%s\n分给你的子任务：%s" % (question, goal)},
    ]
    trace, turns = [], 0
    for _ in range(max_turns):
        turns += 1
        msg = llm(messages, tools=schemas)
        if not isinstance(msg, dict):
            msg = {"error": "模型返回为空"}
        if "error" in msg:
            return {"summary": "（%s Worker 调用失败：%s）" % (role, msg["error"]), "trace": trace, "turns": turns}
        calls = msg.get("tool_calls") or []
        if not calls:
            summary = (msg.get("content") or "").strip()
            return {"summary": summary or "（%s Worker 没有给出材料）" % role, "trace": trace, "turns": turns}
        messages.append(msg)
        for call in calls:
            fn = call.get("function") or {}
            name = fn.get("name", "")
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except Exception:
                args = {}
            if name not in allowed:
                result = "[工具错误] %s Worker 无权使用工具：%s" % (role, name)
            else:
                result = run_tool(name, args)
                trace.append({"agent": role + "_worker", "tool": name, "args": args, "result": result})
            messages.append({"role": "tool", "tool_call_id": call.get("id"), "content": result})
    return {"summary": "（%s Worker 在 %d 轮内未收尾，只有工具返回可用）" % (role, max_turns),
            "trace": trace, "turns": turns}


def _material_text(workers):
    parts = []
    for role, title in (("doc", "文档研究员（DocWorker）材料"), ("db", "数据查询员（DBWorker）材料")):
        w = workers.get(role)
        if w:
            parts.append("【%s】\n%s" % (title, w["summary"]))
        else:
            parts.append("【%s】\n（未分派）" % title)
    return "\n\n".join(parts)


def _synthesize(llm, question, materials, draft=None, feedback=None):
    user = "用户问题：%s\n\n两位 Worker 交回的材料：\n%s" % (question, materials)
    if draft and feedback:
        user += "\n\n上一版草稿：\n%s\n\n审核意见（必须逐条修正，不要新增材料外的内容）：\n%s\n请输出修正后的最终答案。" % (
            draft,
            feedback,
        )
    msg = llm(
        [{"role": "system", "content": SYSTEM_SYNTH}, {"role": "user", "content": user}],
        tools=None,
    )
    if not isinstance(msg, dict):
        return None, "模型返回为空"
    if "error" in msg:
        return None, msg["error"]
    return (msg.get("content") or "").strip(), None


def _verify(llm, question, materials, draft):
    """LLM 审稿（只给结论与问题清单；解析失败按 pass 处理，避免误拦）。"""
    user = "用户问题：%s\n\n工具材料：\n%s\n\n待审草稿：\n%s" % (question, materials[:3500], draft)
    msg = llm(
        [{"role": "system", "content": SYSTEM_VERIFIER}, {"role": "user", "content": user}],
        tools=None,
    )
    if not isinstance(msg, dict) or "error" in msg:
        return {"verdict": "pass", "issues": [], "parse_error": True}
    obj = _extract_json(msg.get("content") or "")
    if not isinstance(obj, dict) or obj.get("verdict") not in ("pass", "revise"):
        return {"verdict": "pass", "issues": [], "parse_error": True}
    issues = [str(x) for x in (obj.get("issues") or []) if str(x).strip()][:3]
    verdict = "revise" if obj["verdict"] == "revise" and issues else "pass"
    return {"verdict": verdict, "issues": issues, "parse_error": False}


def run_multi_agent(question, verbose=False, source="cli", llm=None, max_worker_turns=MAX_WORKER_TURNS, record=True):
    """跑一次多 Agent 协作，返回结构化结果（含 handoffs / trace / verifier）。"""
    llm = llm or _chat
    started = time.time()
    calls = {"n": 0}

    def call(messages, tools=None):
        calls["n"] += 1
        try:
            return llm(messages, tools=tools)
        except Exception as e:  # 注入的 llm 抛异常也不让整条链崩
            return {"error": str(e)}

    def say(text):
        if verbose:
            print(text)

    handoffs, trace, workers = [], [], {}

    # 1) Planner 拆解
    plan_msg = call(
        [{"role": "system", "content": SYSTEM_PLANNER}, {"role": "user", "content": "用户问题：%s" % question}],
        tools=None,
    )
    if isinstance(plan_msg, dict) and "error" in plan_msg:
        plan = [{"agent": "doc", "goal": question}, {"agent": "db", "goal": question}]
        say("  [Planner 调用失败，退回默认分工] %s" % plan_msg["error"])
    else:
        plan = parse_plan((plan_msg or {}).get("content", ""), question)
    say("  [Planner] 子任务：%s" % json.dumps(plan, ensure_ascii=False))
    for st in plan:
        handoffs.append({"from": "planner", "to": st["agent"] + "_worker", "note": st["goal"]})

    # 2) Worker 分头取证（各自独立上下文、各自只有一类工具）
    for st in plan:
        role = st["agent"]
        res = _run_worker(role, st["goal"], question, call, max_worker_turns)
        workers[role] = res
        trace.extend(res["trace"])
        handoffs.append({"from": role + "_worker", "to": "synthesizer", "note": res["summary"][:80]})
        say("  [%s Worker] %d 轮 / %d 次工具调用 / 材料：%s"
            % (role, res["turns"], len(res["trace"]), res["summary"].replace("\n", " ")[:120]))

    materials = _material_text(workers)

    # 3) Synthesizer 汇总
    handoffs.append({"from": "synthesizer", "to": "verifier", "note": "提交初稿待审"})
    draft, err = _synthesize(call, question, materials)
    if err:
        answer, status = "模型调用失败：%s" % err, "error"
        verifier = {"verdict": "pass", "issues": [], "llm_verdict": "skipped"}
        result = {
            "question": question, "plan": plan, "workers": {k: v["summary"] for k, v in workers.items()},
            "draft": "", "answer": answer, "trace": trace, "handoffs": handoffs,
            "verifier": verifier, "unresolved": [], "revised": False, "guard_hits": 0,
            "status": status, "llm_calls": calls["n"], "elapsed_ms": int((time.time() - started) * 1000),
        }
        if record:
            _record(result, source)
        return result

    # 4) Verifier：确定性护栏 + LLM 审稿
    problems = fact_guard(draft, trace)
    if problems:
        say("  [确定性护栏] %s" % " ".join(problems))
    llm_ver = _verify(call, question, materials, draft)
    issues = list(problems)
    if llm_ver["verdict"] == "revise":
        unless_seen = [x for x in llm_ver["issues"] if x not in issues]
        issues.extend(unless_seen)
    say("  [Verifier] 确定性 %d 项 / LLM：%s" % (len(problems), llm_ver["verdict"]))
    guard_hits = 1 if issues else 0
    revised = False
    answer = draft
    unresolved = []

    # 5) 不过就重写一轮（最多 MAX_REVISIONS 轮），重写后只再过确定性护栏
    rounds = 0
    while issues and rounds < MAX_REVISIONS:
        rounds += 1
        handoffs.append({"from": "verifier", "to": "synthesizer", "note": "打回重写：" + "；".join(issues)[:120]})
        new_answer, err = _synthesize(call, question, materials, draft=answer, feedback="；".join(issues))
        if err:
            unresolved = issues
            break
        revised = True
        answer = new_answer
        unresolved = fact_guard(answer, trace)
        if unresolved:
            guard_hits += 1
            say("  [重写后仍有问题] %s" % " ".join(unresolved))
        else:
            say("  [重写通过]")
        issues = unresolved

    # 6) 空计划且材料为空时，按契约只回“未记录”；LLM 不听话时兜底收口
    if not plan and not trace and re.search(r"(文档|报告|数据库|查询|规则|脚本)", answer or ""):
        answer = "现有资料没有记录这个问题。"

    result = {
        "question": question,
        "plan": plan,
        "workers": {k: v["summary"] for k, v in workers.items()},
        "draft": draft,
        "answer": answer or "（模型没有给出回答）",
        "trace": trace,
        "handoffs": handoffs,
        "verifier": {
            "deterministic_issues": list(problems),
            "llm_verdict": llm_ver["verdict"],
            "llm_issues": llm_ver["issues"],
            "parse_error": llm_ver.get("parse_error", False),
        },
        "unresolved": unresolved,
        "revised": revised,
        "guard_hits": guard_hits,
        "status": "ok",
        "llm_calls": calls["n"],
        "elapsed_ms": int((time.time() - started) * 1000),
    }
    if record:
        _record(result, source)
    return result


def _record(result, source):
    """落一条 run_log（沿用 agent 的字段口径：kind=agent, mode=multi_agent）。"""
    try:
        record_run({
            "kind": "agent",
            "source": source,
            "question": result["question"],
            "mode": "multi_agent",
            "elapsed_ms": result["elapsed_ms"],
            "hits": len(result["trace"]),
            "turns": result["llm_calls"],
            "guard": result["guard_hits"],
            "tools": [t["tool"] for t in result["trace"]],
            "status": result["status"],
            "answer_head": result["answer"],
        })
    except Exception:
        pass


def main():
    args = sys.argv[1:]
    verbose = "--verbose" in args
    args = [a for a in args if a != "--verbose"]
    question = " ".join(args).strip()
    if not question:
        print('用法：python agent/multi_agent.py "你的问题"')
        return
    print("问：%s\n" % question)
    result = run_multi_agent(question, verbose=verbose)
    print("\n=== 交接记录（%d 次）===" % len(result["handoffs"]))
    for h in result["handoffs"]:
        print("  %s -> %s：%s" % (h["from"], h["to"], h["note"]))
    print("\n=== 工具调用（共 %d 次）===" % len(result["trace"]))
    for t in result["trace"]:
        print("  [%s] %s(%s)" % (t["agent"], t["tool"], json.dumps(t["args"], ensure_ascii=False)))
    print("\n=== Verifier ===")
    print("  " + json.dumps(result["verifier"], ensure_ascii=False))
    print("  重写：%s；未解决问题：%d 条" % (result["revised"], len(result["unresolved"])))
    print("\n=== 最终答案 ===\n%s" % result["answer"])
    print("\n模型调用 %d 次，耗时 %d ms，已记入 agent/data/run_log.jsonl"
          % (result["llm_calls"], result["elapsed_ms"]))


if __name__ == "__main__":
    main()
