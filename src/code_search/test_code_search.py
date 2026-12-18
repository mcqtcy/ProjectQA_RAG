# -*- coding: utf-8 -*-
"""code_search 离线单测（纯标准库 unittest，不联网、不依赖外部仓库，用临时 Java 文件）。

    cd ProjectQA_RAG/src/code_search && python -m unittest test_code_search.py -v
"""
import sys

sys.stdout.reconfigure(encoding="utf-8")

import os
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import code_search as cs  # noqa: E402

ACONTROLLER = """package demo.web;

import demo.service.AService;

/**
 * 选课控制器
 */
public class AController {
    private AService service;

    /** 提交选课申请，校验通过后返回单号 */
    public String submit(String sid) {
        String no = service.apply(sid);
        return no;
    }

    /** 查询我的申请列表 */
    public String myList(String sid) {
        return service.list(sid);
    }
}
"""

ASERVICE = """package demo.service;

import demo.mapper.AMapper;

public class AService {
    private AMapper mapper;

    /** 时间冲突校验后写入申请单，生成审批待办 */
    public String apply(String sid) {
        checkConflict(sid);
        return mapper.insert(sid);
    }

    private void checkConflict(String sid) {
        int n = sid.length();
    }

    /** 按学生查申请单 */
    public String list(String sid) {
        return mapper.selectBySid(sid);
    }
}
"""

AMAPPER = """package demo.mapper;

public interface AMapper {
    int insert(String sid);
    String selectBySid(String sid);
}
"""


class CodeSearchTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = cls.tmp.name
        files = {
            os.path.join("demo", "web", "AController.java"): ACONTROLLER,
            os.path.join("demo", "service", "AService.java"): ASERVICE,
            os.path.join("demo", "mapper", "AMapper.java"): AMAPPER,
        }
        for rel, src in files.items():
            path = os.path.join(root, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write(src)
        cls.index = cs.build_index(root)
        cls.searcher = cs.CodeSearcher(cls.index)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_tokenize_camel_and_chinese_bigram(self):
        toks = cs.tokenize("EnrollApplyService 审批状态机")
        for t in ("enroll", "apply", "service", "审批", "批状", "状态", "态机"):
            self.assertIn(t, toks)
        self.assertNotIn("static", cs.tokenize("public static void"))

    def test_build_counts(self):
        self.assertEqual(self.index["files"], 3)
        self.assertEqual(self.index["classes"], 3)
        syms = set(self.index["symbols"].keys())
        self.assertEqual(syms, {"AController.submit", "AController.myList", "AService.apply",
                                "AService.list", "AService.checkConflict", "AMapper.insert",
                                "AMapper.selectBySid"})
        # 接口方法声明也进索引，且行号指向声明行
        ch = self.searcher.by_id[self.index["symbols"]["AMapper.insert"]]
        self.assertTrue(ch.get("interface"))
        self.assertEqual(ch["start"], ch["end"])

    def test_query_chinese_doc_comment(self):
        hits = self.searcher.search("提交 选课申请", top_k=3)
        self.assertTrue(hits)
        self.assertEqual(hits[0]["symbol"], "AController.submit")

    def test_query_identifiers_and_doc(self):
        hits = self.searcher.search("时间冲突 校验", top_k=3)
        self.assertTrue(hits)
        self.assertEqual(hits[0]["symbol"], "AService.apply")
        hits2 = self.searcher.search("AController", top_k=5)
        self.assertEqual({h["symbol"] for h in hits2[:2]}, {"AController.submit", "AController.myList"})

    def test_empty_query_and_no_hit(self):
        self.assertEqual(self.searcher.search(""), [])
        self.assertEqual(self.searcher.search("zzzznonexistent"), [])

    def test_callers_across_files(self):
        callers = self.searcher.callers("AService.apply")
        self.assertEqual([c["symbol"] for c in callers], ["AController.submit"])
        # 接口实现被调用：AService.apply 里 mapper.insert(sid) 通过字段类型解析到 AMapper.insert
        ins_callers = self.searcher.callers("AMapper.insert")
        self.assertEqual([c["symbol"] for c in ins_callers], ["AService.apply"])

    def test_callees_cross_file_and_self(self):
        callees = {c["symbol"] for c in self.searcher.callees("AController.submit")}
        self.assertIn("AService.apply", callees)
        callees2 = {c["symbol"] for c in self.searcher.callees("AService.apply")}
        self.assertIn("AService.checkConflict", callees2)
        self.assertIn("AMapper.insert", callees2)

    def test_external_calls_recorded(self):
        ext = self.index["external"].get(self.index["symbols"]["AService.checkConflict"], [])
        self.assertIn("length", ext)

    def test_missing_root_raises(self):
        with self.assertRaises(FileNotFoundError):
            cs.build_index(os.path.join(self.tmp.name, "nope"))


if __name__ == "__main__":
    unittest.main()
