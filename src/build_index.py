# -*- coding: utf-8 -*-
"""建索引：python build_index.py"""
import sys

sys.stdout.reconfigure(encoding="utf-8")

import os
from rag_core import build_index, save_index

HERE = os.path.dirname(os.path.abspath(__file__))
CORPUS = os.path.join(HERE, "corpus")
OUT = os.path.join(HERE, "index.json")


def main():
    idx = build_index(CORPUS)
    save_index(idx, OUT)
    m = idx["meta"]
    print("切片 %d 条，来自 %d 个文件，词表 %d 维" % (m["chunks"], m["files"], m["vocab"]))
    per_file = {}
    for c in idx["chunks"]:
        per_file[c["source"]] = per_file.get(c["source"], 0) + 1
    for fn, n in sorted(per_file.items()):
        print("  %-32s %d" % (fn, n))
    longest = max(len(c["text"]) for c in idx["chunks"])
    avg = sum(len(c["text"]) for c in idx["chunks"]) / max(1, len(idx["chunks"]))
    print("切片长度：平均 %.0f 字，最长 %d 字" % (avg, longest))
    print("索引已写入 %s" % OUT)


if __name__ == "__main__":
    main()
