# -*- coding: utf-8 -*-
import os
import tempfile
import unittest

import qa_kb


class TestQaKb(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._old_path = qa_kb.INDEX_PATH
        cls.tmpdir = tempfile.TemporaryDirectory()
        qa_kb.INDEX_PATH = os.path.join(cls.tmpdir.name, "index.json")
        qa_kb.ensure_index(rebuild=True)

    @classmethod
    def tearDownClass(cls):
        qa_kb.INDEX_PATH = cls._old_path
        cls.tmpdir.cleanup()

    def test_index_built_from_real_corpus(self):
        index = qa_kb.ensure_index()
        self.assertEqual(index["meta"]["files"], 5)
        self.assertGreaterEqual(index["meta"]["chunks"], 10)

    def test_ask_defect_question_hits_defect_doc(self):
        result = qa_kb.ask("选课时间冲突校验为什么失效？", k=3)
        self.assertTrue(result["hits"])
        self.assertEqual(result["hits"][0]["source"], "01-coursehub-defect-conflict.md")
        self.assertIn("ScoreMapper", result["answer"])

    def test_ask_concurrency_question_hits_design_doc(self):
        result = qa_kb.ask("并发选课怎么保证只有一个人成功？", k=3)
        self.assertEqual(result["hits"][0]["source"], "03-coursehub-concurrency-backend.md")
        self.assertIn("课程行锁", result["answer"])
        self.assertTrue(any("for update" in h["text"] for h in result["hits"]))

    def test_ask_ai_case_question_hits_banana_doc(self):
        result = qa_kb.ask("大模型生成了多少条测试用例？", k=3)
        self.assertEqual(result["hits"][0]["source"], "04-banana-testing-and-ai-cases.md")
        self.assertIn("12", result["answer"])

    def test_ask_unknown_returns_no_hits(self):
        result = qa_kb.ask("zzzzqqqqxxxxyyyy", k=3)
        self.assertEqual(result["hits"], [])
        self.assertIn("没有检索到", result["answer"])

    def test_eval_all_questions_recall_and_keywords(self):
        result = qa_kb.evaluate(k=3)
        self.assertEqual(result["total"], 10)
        self.assertEqual(result["recall_at_k"], 1.0, result["details"])
        self.assertEqual(result["top1_source_accuracy"], 1.0, result["details"])
        self.assertEqual(result["keyword_hit_rate"], 1.0, result["details"])


if __name__ == "__main__":
    unittest.main()
