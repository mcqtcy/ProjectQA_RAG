# -*- coding: utf-8 -*-
"""多 Agent 协作链路的离线单测（纯标准库 unittest，不联网、不调真实模型、不读写真实索引/数据库）。

    cd ProjectQA_RAG/src/agent && python -m unittest test_multi_agent.py -v
"""
import sys

sys.stdout.reconfigure(encoding="utf-8")

import json
import os
import unittest
from unittest.mock import patch

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import multi_agent  # noqa: E402

DOC_RESULT = (
    "[检索结果]\n1. banana_质检报告.md > 阈值校准 (相似度 0.900)\n"
    "   阈值从0.80调到0.92，误报从23.1%降到7.7%"
)
DB_RESULT = "[查询结果] 面积超过0.92的框数量（直接给计数）\nover_092 | total\n8 | 104\n共 1 行"
PLAN_BOTH = json.dumps({"subtasks": [{"agent": "doc", "goal": "查阈值调整原因"}, {"agent": "db", "goal": "查超过0.92的框数"}]})
PLAN_DOC = json.dumps({"subtasks": [{"agent": "doc", "goal": "查阈值调整原因"}]})
PLAN_EMPTY = json.dumps({"subtasks": []})

DRAFT_OK = "面积超过0.92的框有8张（数据查询结果）；阈值调整原因见质检报告。"
DRAFT_FABRICATED = "面积超过0.92的框有999张（数据查询结果）。"

DOC_SUMMARY = "阈值从0.80调到0.92，误报从23.1%降到7.7%（banana_质检报告.md > 阈值校准）"
DB_SUMMARY = "面积超过0.92的框：8 张（共 104 张）"


def _tool_call(call_id, name, args):
    return {"role": "assistant", "content": "", "tool_calls": [
        {"id": call_id, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}},
    ]}


class FakeLLM:
    """按 system prompt 识别角色，按脚本回话；并记录每次调用的 tools schema 供断言。"""

    def __init__(self, plan=PLAN_BOTH, drafts=None, verdicts=None,
                 doc_summary=DOC_SUMMARY, db_summary=DB_SUMMARY,
                 doc_loop=False, doc_tool="search_docs", error_roles=()):
        self.plan = plan
        self.drafts = list(drafts or [DRAFT_OK])
        self.verdicts = list(verdicts or [json.dumps({"verdict": "pass", "issues": []})])
        self.doc_summary = doc_summary
        self.db_summary = db_summary
        self.doc_loop = doc_loop
        self.doc_tool = doc_tool
        self.error_roles = set(error_roles)
        self.calls = []
        self.worker_calls = {"doc": 0, "db": 0}
        self.synth_calls = []
        self.verify_calls = 0

    def __call__(self, messages, tools=None):
        system = messages[0]["content"]
        self.calls.append({"system": system, "messages": messages, "tools": tools})
        role = None
        for name, kw in (("planner", "规划者"), ("doc", "文档研究员"), ("db", "数据查询员"),
                         ("synth", "汇总者"), ("verify", "审核者")):
            if kw in system:
                role = name
                break
        if role in self.error_roles:
            return {"error": "fake failure in " + role}
        if role == "planner":
            return {"content": self.plan}
        if role == "verify":
            self.verify_calls += 1
            text = self.verdicts.pop(0) if self.verdicts else json.dumps({"verdict": "pass", "issues": []})
            return {"content": text}
        if role == "synth":
            self.synth_calls.append(messages[-1]["content"])
            text = self.drafts.pop(0) if len(self.drafts) > 1 else self.drafts[0]
            return {"content": text}
        if role in ("doc", "db"):
            self.worker_calls[role] += 1
            if role == "doc" and self.doc_loop:
                return _tool_call("c-loop", "search_docs", {"query": "阈值"})
            if self.worker_calls[role] == 1:
                if role == "doc":
                    return _tool_call("c1", self.doc_tool, {"query": "阈值 0.92"})
                return _tool_call("c2", "query_banana_db", {"intent": "count_above_threshold"})
            return {"content": self.doc_summary if role == "doc" else self.db_summary}
        return {"content": ""}


class MultiAgentTest(unittest.TestCase):
    def setUp(self):
        self.tool_calls = []

        def fake_run_tool(name, args):
            self.tool_calls.append((name, args))
            return DOC_RESULT if name == "search_docs" else DB_RESULT

        self.p_run = patch.object(multi_agent, "run_tool", side_effect=fake_run_tool)
        self.p_rec = patch.object(multi_agent, "record_run")
        self.run_tool = self.p_run.start()
        self.record = self.p_rec.start()

    def tearDown(self):
        self.p_run.stop()
        self.p_rec.stop()

    # ---------- 计划解析 ----------
    def test_parse_plan_valid_and_fenced(self):
        fenced = "```json\n" + PLAN_BOTH + "\n```"
        self.assertEqual(
            multi_agent.parse_plan(fenced, "q"),
            [{"agent": "doc", "goal": "查阈值调整原因"}, {"agent": "db", "goal": "查超过0.92的框数"}],
        )

    def test_parse_plan_garbage_falls_back_to_both_workers(self):
        plan = multi_agent.parse_plan("我觉得应该查文档", "原问题")
        self.assertEqual([p["agent"] for p in plan], ["doc", "db"])
        self.assertTrue(all(p["goal"] == "原问题" for p in plan))

    def test_parse_plan_empty_subtasks_means_no_worker(self):
        self.assertEqual(multi_agent.parse_plan(PLAN_EMPTY, "q"), [])

    def test_parse_plan_dedupes_and_drops_unknown_agent(self):
        raw = json.dumps({"subtasks": [
            {"agent": "doc", "goal": "一"}, {"agent": "doc", "goal": "二"},
            {"agent": "web", "goal": "三"}, {"agent": "db", "goal": ""},
        ]})
        self.assertEqual(multi_agent.parse_plan(raw, "q"), [{"agent": "doc", "goal": "一"}])

    # ---------- 正常链路 ----------
    def test_happy_path_both_workers_and_handoffs(self):
        fake = FakeLLM()
        res = multi_agent.run_multi_agent("阈值为什么调到0.92，另外超过0.92的框有几张", llm=fake, record=True)
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["answer"], DRAFT_OK)
        self.assertEqual({t["tool"] for t in res["trace"]}, {"search_docs", "query_banana_db"})
        pairs = [(h["from"], h["to"]) for h in res["handoffs"]]
        for pair in [("planner", "doc_worker"), ("planner", "db_worker"),
                     ("doc_worker", "synthesizer"), ("db_worker", "synthesizer"),
                     ("synthesizer", "verifier")]:
            self.assertIn(pair, pairs)
        self.assertFalse(res["revised"])
        self.assertEqual(res["guard_hits"], 0)
        self.assertEqual(res["unresolved"], [])
        self.assertEqual(res["llm_calls"], 7)  # planner + doc×2 + db×2 + synth + verify
        # 记录落库字段
        row = self.record.call_args[0][0]
        self.assertEqual(row["kind"], "agent")
        self.assertEqual(row["mode"], "multi_agent")
        self.assertEqual(row["hits"], len(res["trace"]))
        self.assertEqual(row["turns"], res["llm_calls"])
        self.assertEqual(set(row["tools"]), {"search_docs", "query_banana_db"})

    def test_workers_only_receive_their_own_tool_schema(self):
        fake = FakeLLM()
        multi_agent.run_multi_agent("q", llm=fake)
        for c in fake.calls:
            if c["tools"] is None:
                continue
            names = [t["function"]["name"] for t in c["tools"]]
            if "文档研究员" in c["system"]:
                self.assertEqual(names, ["search_docs"])
            elif "数据查询员" in c["system"]:
                self.assertEqual(names, ["query_banana_db"])
            else:
                self.fail("非 Worker 角色不应带 tools")
        # 每个 Worker 都先调工具、再交材料
        self.assertEqual(fake.worker_calls, {"doc": 2, "db": 2})
        self.assertEqual([n for n, _ in self.tool_calls], ["search_docs", "query_banana_db"])

    def test_doc_only_plan_skips_db_worker(self):
        fake = FakeLLM(plan=PLAN_DOC, drafts=["阈值从0.80调到0.92，误报从23.1%降到7.7%（出处：质检报告）。"])
        res = multi_agent.run_multi_agent("阈值为什么调到0.92", llm=fake)
        self.assertEqual(res["plan"], [{"agent": "doc", "goal": "查阈值调整原因"}])
        self.assertEqual(list(res["workers"].keys()), ["doc"])
        self.assertEqual([t["tool"] for t in res["trace"]], ["search_docs"])
        self.assertIn("（未分派）", fake.synth_calls[0])
        self.assertEqual(res["answer"], "阈值从0.80调到0.92，误报从23.1%降到7.7%（出处：质检报告）。")
        self.assertEqual(res["guard_hits"], 0)

    def test_empty_plan_refusal_has_no_tools(self):
        fake = FakeLLM(plan=PLAN_EMPTY, drafts=["现有资料没有记录这个问题。"])
        res = multi_agent.run_multi_agent("训练模型用的显卡是什么型号", llm=fake)
        self.assertEqual(res["trace"], [])
        self.assertEqual(res["workers"], {})
        self.assertEqual(res["answer"], "现有资料没有记录这个问题。")
        row = self.record.call_args[0][0]
        self.assertEqual(row["tools"], [])

    # ---------- Verifier / 打回重写 ----------
    def test_llm_verifier_revise_triggers_one_rewrite(self):
        fake = FakeLLM(
            drafts=[DRAFT_OK, "阈值调至0.92后误报降到7.7%，超过0.92的框有8张（数据查询工具）；原因见质检报告。"],
            verdicts=[json.dumps({"verdict": "revise", "issues": ["没有回答阈值调整的原因"]})],
        )
        res = multi_agent.run_multi_agent("q", llm=fake)
        self.assertTrue(res["revised"])
        self.assertEqual(len(fake.synth_calls), 2)
        self.assertIn("审核意见", fake.synth_calls[1])
        self.assertEqual(res["answer"], "阈值调至0.92后误报降到7.7%，超过0.92的框有8张（数据查询工具）；原因见质检报告。")
        self.assertEqual(res["guard_hits"], 1)
        self.assertEqual(res["unresolved"], [])
        self.assertIn(("verifier", "synthesizer"), [(h["from"], h["to"]) for h in res["handoffs"]])

    def test_fabricated_number_caught_even_if_llm_verifier_passes(self):
        fake = FakeLLM(drafts=[DRAFT_FABRICATED, DRAFT_OK])
        res = multi_agent.run_multi_agent("q", llm=fake)
        self.assertEqual(fake.verify_calls, 1)
        self.assertEqual(res["verifier"]["llm_verdict"], "pass")  # LLM 审稿放行了，但确定性护栏仍拦下
        self.assertTrue(res["verifier"]["deterministic_issues"])
        self.assertTrue(any("999" in s for s in res["verifier"]["deterministic_issues"]))
        self.assertTrue(res["revised"])
        self.assertEqual(res["answer"], DRAFT_OK)
        self.assertEqual(res["unresolved"], [])

    def test_unresolved_issues_are_reported_not_hidden(self):
        # 两版草稿都编数字：重写一轮后仍不过，如实记录 unresolved
        fake = FakeLLM(drafts=[DRAFT_FABRICATED, DRAFT_FABRICATED])
        res = multi_agent.run_multi_agent("q", llm=fake)
        self.assertTrue(res["revised"])
        self.assertTrue(res["unresolved"])
        self.assertTrue(any("999" in s for s in res["unresolved"]))
        self.assertGreaterEqual(res["guard_hits"], 2)
        self.assertEqual(res["status"], "ok")

    # ---------- 边界 ----------
    def test_worker_cannot_call_other_roles_tool(self):
        fake = FakeLLM(plan=PLAN_DOC, doc_tool="query_banana_db",
                       drafts=["现有资料没有记录这个问题。"])
        res = multi_agent.run_multi_agent("q", llm=fake)
        self.assertEqual(self.tool_calls, [])  # 越权工具没有被执行
        self.assertEqual(res["trace"], [])
        doc_calls = [c for c in fake.calls if "文档研究员" in c["system"]]
        self.assertEqual(len(doc_calls), 2)  # 第一次提越权工具被拒，第二次交材料
        tool_msgs = [m for m in doc_calls[1]["messages"] if m.get("role") == "tool"]
        self.assertTrue(tool_msgs and "无权使用工具" in tool_msgs[0]["content"])

    def test_worker_loop_stops_at_turn_limit(self):
        fake = FakeLLM(plan=PLAN_DOC, doc_loop=True, drafts=["现有资料没有记录这个问题。"])
        res = multi_agent.run_multi_agent("q", llm=fake, max_worker_turns=2)
        self.assertEqual(fake.worker_calls["doc"], 2)
        self.assertIn("2 轮内未收尾", res["workers"]["doc"])
        self.assertEqual(res["status"], "ok")

    def test_synth_error_returns_error_status_without_raising(self):
        fake = FakeLLM(error_roles={"synth"})
        res = multi_agent.run_multi_agent("q", llm=fake)
        self.assertEqual(res["status"], "error")
        self.assertIn("模型调用失败", res["answer"])
        self.assertEqual(self.record.call_args[0][0]["status"], "error")

    def test_llm_exception_is_caught(self):
        def boom(messages, tools=None):
            raise RuntimeError("network down")

        res = multi_agent.run_multi_agent("q", llm=boom)
        self.assertEqual(res["status"], "error")
        self.assertIn("network down", res["answer"])

    def test_planner_error_falls_back_to_both_workers(self):
        fake = FakeLLM(error_roles={"planner"})
        res = multi_agent.run_multi_agent("q", llm=fake)
        self.assertEqual([p["agent"] for p in res["plan"]], ["doc", "db"])
        self.assertEqual(res["status"], "ok")

    def test_scripted_limit_exactly_one_revision(self):
        # 即使 verifier 第二次仍要 revise，也只重写一轮，不进入死循环
        fake = FakeLLM(drafts=[DRAFT_OK, DRAFT_OK], verdicts=[
            json.dumps({"verdict": "revise", "issues": ["问题一"]}),
            json.dumps({"verdict": "revise", "issues": ["问题二"]}),
        ])
        res = multi_agent.run_multi_agent("q", llm=fake)
        self.assertEqual(len(fake.synth_calls), 2)
        self.assertEqual(fake.verify_calls, 1)
        self.assertEqual(multi_agent.MAX_REVISIONS, 1)


if __name__ == "__main__":
    unittest.main()
