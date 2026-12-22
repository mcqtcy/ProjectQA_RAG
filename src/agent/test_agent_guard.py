# -*- coding: utf-8 -*-
"""Agent 异常兜底与护栏单元测试（纯标准库 unittest，无外部依赖、不消耗 API）。

运行：
    cd ProjectQA_RAG/src/agent && python -m unittest test_agent_guard.py -v
"""
import json
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import agent  # noqa: E402


class TestAgentGuard(unittest.TestCase):
    def test_fact_guard_blocks_ungrounded_db_claim(self):
        problems = agent.fact_guard("数据库显示共有0张超大框。", trace=[])
        self.assertEqual(len(problems), 1)
        self.assertIn("query_banana_db", problems[0])

    def test_fact_guard_blocks_ungrounded_doc_claim(self):
        problems = agent.fact_guard("根据文档报告，共有6条质检规则。", trace=[])
        self.assertEqual(len(problems), 1)
        self.assertIn("search_docs", problems[0])

    def test_fact_guard_passes_when_tools_called(self):
        trace = [
            {"turn": 1, "tool": "search_docs", "args": {"query": "质检"}, "result": "...质检规则共6条..."},
            {"turn": 1, "tool": "query_banana_db", "args": {"sql": "SELECT 1"}, "result": "..."},
        ]
        problems = agent.fact_guard("根据文档和数据库查询，共有6条规则。", trace=trace)
        self.assertEqual(problems, [])

    # ===== v2 结果级核验（数字必须能在工具返回文本中找到）=====

    def test_fact_guard_v2_blocks_number_not_in_tool_results(self):
        """查了工具但答案引用了轨迹里不存在的数字——v1 拦不住，v2 拦住。"""
        trace = [
            {"turn": 1, "tool": "query_banana_db", "args": {"sql": "SELECT COUNT(*)"}, "result": "查询结果：8"},
        ]
        problems = agent.fact_guard("经数据库查询，共有13张超大框。", trace=trace)
        self.assertEqual(len(problems), 1)
        self.assertIn("结果级核验未通过", problems[0])
        self.assertIn("13", problems[0])

        vague = agent.fact_guard("质检文档报告里阈值调过后误报率是20%多。", trace=[
            {"turn": 1, "tool": "search_docs", "args": {}, "result": "阈值 0.80 占比 23.1%，0.92 占比 7.7%"},
        ])
        self.assertTrue(any("约数" in p for p in vague), vague)

    def test_fact_guard_v2_passes_number_present_in_results(self):
        trace = [
            {"turn": 1, "tool": "query_banana_db", "args": {"sql": "SELECT COUNT(*)"}, "result": "COUNT(*)=128"},
        ]
        problems = agent.fact_guard("数据库查询显示共128条切片。", trace=trace)
        self.assertEqual(problems, [])

    def test_fact_guard_v2_tolerates_number_formatting(self):
        """千分位与整数/小数写法差异不误杀。"""
        trace = [
            {"turn": 1, "tool": "query_banana_db", "args": {}, "result": "total: 9,876 张"},
        ]
        problems = agent.fact_guard("数据库查询显示总数为9876张。", trace=trace)
        self.assertEqual(problems, [])

    def test_fact_guard_v2_ignores_non_fact_numbers(self):
        """答案不含数字时结果级核验直接放行。"""
        trace = [{"turn": 1, "tool": "search_docs", "args": {}, "result": "阈值校准说明..."}]
        problems = agent.fact_guard("根据文档说明，阈值校准流程可信。", trace=trace)
        self.assertEqual(problems, [])

    @patch("agent.record_run")
    @patch("agent.call_model")
    def test_agent_intercepts_hallucination_then_recovers(self, mock_call, mock_rec):
        mock_call.side_effect = [
            {"role": "assistant", "content": "数据库显示超标图片为0张。"},
            {
                "role": "assistant",
                "tool_calls": [{
                    "id": "tc_1",
                    "function": {"name": "query_banana_db", "arguments": json.dumps({"sql": "SELECT COUNT(*) FROM boxes"})},
                }],
            },
            {"role": "assistant", "content": "经数据库查询，超标图片数量已核实。"},
        ]
        ans, trace = agent.run_agent("超标图片有几张", verbose=False, source="test")
        self.assertIn("已核实", ans)
        self.assertEqual(len(trace), 1)
        self.assertEqual(trace[0]["tool"], "query_banana_db")
        mock_rec.assert_called_once()
        self.assertEqual(mock_rec.call_args[0][0]["guard"], 1)

    @patch("agent.record_run")
    @patch("agent.call_model")
    def test_agent_handles_bad_tool_args_gracefully(self, mock_call, mock_rec):
        mock_call.side_effect = [
            {
                "role": "assistant",
                "tool_calls": [{
                    "id": "tc_bad",
                    "function": {"name": "search_docs", "arguments": "{broken_json"},
                }],
            },
            {"role": "assistant", "content": "参数有误，无法得出结论。"},
        ]
        ans, trace = agent.run_agent("查一下接口", verbose=False, source="test")
        self.assertEqual(len(trace), 1)
        self.assertEqual(trace[0]["args"], {})
        self.assertIn("无法得出结论", ans)

    @patch("agent.record_run")
    @patch("agent.call_model")
    def test_agent_stops_at_max_turns(self, mock_call, mock_rec):
        mock_call.return_value = {
            "role": "assistant",
            "tool_calls": [{
                "id": "tc_loop",
                "function": {"name": "search_docs", "arguments": json.dumps({"query": "循环测试"})},
            }],
        }
        ans, trace = agent.run_agent("无限循环测试", verbose=False, source="test")
        self.assertIn("达到最大轮数", ans)
        self.assertEqual(len(trace), agent.MAX_TURNS)
        self.assertEqual(mock_rec.call_args[0][0]["status"], "error")

    @patch("agent.record_run")
    @patch("agent.call_model")
    def test_agent_handles_model_error(self, mock_call, mock_rec):
        mock_call.return_value = {"error": "HTTP 504 Gateway Timeout"}
        ans, trace = agent.run_agent("超时测试", verbose=False, source="test")
        self.assertIn("模型调用失败", ans)
        self.assertEqual(trace, [])
        self.assertEqual(mock_rec.call_args[0][0]["status"], "error")

    def test_search_docs_returns_full_rule_list(self):
        """A5 回归：六条规则表格不能被 300 字截断截没，默认 top_k 一次带全。"""
        import tools

        out = tools.tool_search_docs("6条质检规则分别是什么")
        for word in ("空标注", "坐标越界", "超小框", "超大框", "同类重复", "类别不均衡"):
            self.assertIn(word, out)


if __name__ == "__main__":
    unittest.main()
