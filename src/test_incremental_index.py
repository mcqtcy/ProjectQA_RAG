# -*- coding: utf-8 -*-
"""增量索引单元测试：python -m unittest test_incremental_index -v

覆盖：无变更全部复用 / 修改一个文件只重切该文件 / 新增文件 / 删除文件 /
增量结果与全量重建的切片与 idf 完全一致 / 旧索引没有 doc_hashes 时退化为全量重建。
"""
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from rag_core import build_index  # noqa: E402


class IncrementalIndexTest(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self._write("a.md", "# 文档A\n\n选课时间冲突检查在提交时进行，同一时间段内不允许重复选择，冲突时接口直接返回 409 状态码。\n")
        self._write("b.md", "# 文档B\n\n血弹击杀按实际耗血返还生命值，每次开枪都会扣掉自身三点生命，清波时再回复百分之八的最大生命。\n")

    def tearDown(self):
        self.tmp.cleanup()

    def _write(self, name, text):
        with open(os.path.join(self.dir, name), "w", encoding="utf-8") as f:
            f.write(text)

    def _slim(self, idx):
        return ([(c["source"], c["crumb"], c["text"], c["tf"], c["len"]) for c in idx["chunks"]],
                idx["idf"], idx["meta"]["chunks"], idx["meta"]["files"])

    def test_unchanged_reuses_all(self):
        base = build_index(self.dir)
        inc = build_index(self.dir, prev_index=base)
        self.assertEqual(inc["meta"]["rebuilt_files"], [])
        self.assertEqual(sorted(inc["meta"]["reused_files"]), ["a.md", "b.md"])
        self.assertEqual(inc["meta"]["removed_files"], [])
        self.assertEqual(self._slim(inc), self._slim(base))
        self.assertEqual(len(inc["meta"]["doc_hashes"]), 2)

    def test_modified_only_rebuilds_one_file(self):
        base = build_index(self.dir)
        self._write("a.md", "# 文档A\n\n选课时间冲突检查已移动到审批阶段，并新增了节次校验，星期几与起止节次都要逐项比对，冲突时返回 409。\n")
        inc = build_index(self.dir, prev_index=base)
        full = build_index(self.dir)
        self.assertEqual(inc["meta"]["rebuilt_files"], ["a.md"])
        self.assertEqual(inc["meta"]["reused_files"], ["b.md"])
        self.assertEqual(self._slim(inc), self._slim(full))
        texts = [c["text"] for c in inc["chunks"] if c["source"] == "a.md"]
        self.assertTrue(any("节次校验" in t for t in texts))
        self.assertFalse(any("提交时进行" in t for t in texts))

    def test_added_file_is_built(self):
        base = build_index(self.dir)
        self._write("c.md", "# 文档C\n\n新增文档：接口返回 415 表示 Content-Type 不支持，只有 image 类型与二进制流才允许进入图片解析流程。\n")
        inc = build_index(self.dir, prev_index=base)
        full = build_index(self.dir)
        self.assertEqual(inc["meta"]["rebuilt_files"], ["c.md"])
        self.assertEqual(sorted(inc["meta"]["reused_files"]), ["a.md", "b.md"])
        self.assertEqual(self._slim(inc), self._slim(full))
        self.assertEqual(inc["meta"]["files"], 3)

    def test_removed_file_is_dropped(self):
        base = build_index(self.dir)
        os.remove(os.path.join(self.dir, "b.md"))
        inc = build_index(self.dir, prev_index=base)
        full = build_index(self.dir)
        self.assertEqual(inc["meta"]["removed_files"], ["b.md"])
        self.assertEqual(inc["meta"]["rebuilt_files"], [])
        self.assertEqual(inc["meta"]["reused_files"], ["a.md"])
        self.assertEqual(self._slim(inc), self._slim(full))
        self.assertFalse(any(c["source"] == "b.md" for c in inc["chunks"]))

    def test_legacy_index_without_hashes_falls_back_to_full(self):
        base = build_index(self.dir)
        for k in ("doc_hashes", "incremental", "rebuilt_files", "reused_files", "removed_files"):
            base["meta"].pop(k, None)
        inc = build_index(self.dir, prev_index=base)
        self.assertEqual(sorted(inc["meta"]["rebuilt_files"]), ["a.md", "b.md"])
        self.assertEqual(inc["meta"]["reused_files"], [])
        self.assertEqual(self._slim(inc), self._slim(base))

    def test_changed_doc_hash_differs(self):
        base = build_index(self.dir)
        self.assertNotEqual(base["meta"]["doc_hashes"]["a.md"], base["meta"]["doc_hashes"]["b.md"])
        self._write("b.md", "# 文档B\n\n血弹击杀按实际耗血返还生命值，并保留 1.35 倍返还系数，免费枪的成本记为零，返还只剩保底七点。\n")
        inc = build_index(self.dir, prev_index=base)
        self.assertNotEqual(inc["meta"]["doc_hashes"]["b.md"], base["meta"]["doc_hashes"]["b.md"])
        self.assertEqual(inc["meta"]["rebuilt_files"], ["b.md"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
