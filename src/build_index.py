# -*- coding: utf-8 -*-
"""建索引：python build_index.py [--incremental]

--incremental：读取现有 index.json，按文件内容 sha256 只重切变更/新增的文件，
未改的文件复用旧切片，删除的文件移除。切片参数没变时才可用。
"""
import sys

sys.stdout.reconfigure(encoding="utf-8")

import argparse
import os
from rag_core import build_index, load_index, save_index

HERE = os.path.dirname(os.path.abspath(__file__))
CORPUS = os.path.join(HERE, "corpus")
OUT = os.path.join(HERE, "index.json")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--incremental", action="store_true", help="增量：只重切变更/新增文件")
    args = ap.parse_args()

    prev = None
    if args.incremental and os.path.exists(OUT):
        prev = load_index(OUT)
    idx = build_index(CORPUS, prev_index=prev)
    save_index(idx, OUT)
    m = idx["meta"]
    print("切片 %d 条，来自 %d 个文件，词表 %d 维" % (m["chunks"], m["files"], m["vocab"]))
    if prev is not None:
        print("增量：重建 %d 个文件 %s；复用 %d 个；删除 %d 个 %s" % (
            len(m.get("rebuilt_files", [])), m.get("rebuilt_files", []),
            len(m.get("reused_files", [])), len(m.get("removed_files", [])),
            m.get("removed_files", [])))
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
