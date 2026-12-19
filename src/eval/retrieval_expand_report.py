# -*- coding: utf-8 -*-
"""检索评测扩集对照：旧 20 条 vs 新增 20 条 vs 全量 40 条。

用法：python eval/retrieval_expand_report.py
读出 eval/questions_20_v1.jsonl（旧 20）与 questions.jsonl（全量 40，前 20 与旧集一致），
对 tfidf / bm25 / hybrid / rerank 四种策略分别算 Doc@1/Doc@3/Ans@1/Ans@3/MRR，
写 eval/retrieval_expand_report.md 与 .json。不调外部模型，只用标准库。
"""
import sys

sys.stdout.reconfigure(encoding="utf-8")

import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import eval_rag  # noqa: E402
from rag_core import load_index  # noqa: E402
from rerank import rerank  # noqa: E402

INDEX = os.path.join(ROOT, "index.json")
OLD = os.path.join(HERE, "questions_20_v1.jsonl")
FULL = os.path.join(ROOT, "questions.jsonl")
OUT_MD = os.path.join(HERE, "retrieval_expand_report.md")
OUT_JSON = os.path.join(HERE, "retrieval_expand_report.json")


def load_rows(path):
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def main():
    idx = load_index(INDEX)
    old = load_rows(OLD)
    full = load_rows(FULL)
    new = full[len(old):]
    searchers = {"rerank": lambda i, q, k: rerank(i, q, k)}
    modes = ["tfidf", "bm25", "hybrid", "rerank"]
    groups = [("旧 20 条", old), ("新增 20 条", new), ("全量 40 条", full)]

    report = {"index_chunks": idx["meta"]["chunks"], "groups": {}}
    lines = ["# 检索评测扩集对照（旧 20 → 全量 40）", "",
             "> 生成：`python eval/retrieval_expand_report.py`；语料切片 %d 条。"
             "旧 20 条存档在 `eval/questions_20_v1.jsonl`，全量 40 条在 `questions.jsonl`。"
             % idx["meta"]["chunks"], "",
             "| 题组 | 策略 | Doc@1 | Doc@3 | Ans@1 | Ans@3 | MRR |",
             "|---|---|---|---|---|---|---|"]
    for gname, rows in groups:
        report["groups"][gname] = {}
        for m in modes:
            r = eval_rag.evaluate(rows, idx, m, 3, searchers.get(m))
            n = r["n"]

            def pc(x):
                return "%.1f%%" % (100.0 * x / n)

            report["groups"][gname][m] = {
                "n": n, "doc1": r["doc1"], "doc3": r["doc3"], "ans1": r["ans1"],
                "ans3": r["ans3"], "mrr": round(r["mrr"], 4),
                "miss": [d[0] for d in r["detail"] if d[2] is None],
            }
            lines.append("| %s | %s | %s | %s | %s | %s | %.3f |" % (
                gname, m, pc(r["doc1"]), pc(r["doc3"]), pc(r["ans1"]), pc(r["ans3"]), r["mrr"]))
    lines.append("")
    lines.append("## 未命中（Ans@3 为空）的题")
    lines.append("")
    for gname, rows in groups[1:]:
        for m in ("hybrid", "rerank"):
            miss = report["groups"][gname][m]["miss"]
            lines.append("- %s / %s：%s" % (gname, m, "；".join(miss) if miss else "无"))
    lines.append("")
    with open(OUT_MD, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=1)
    print("\n".join(lines))


if __name__ == "__main__":
    main()
