# -*- coding: utf-8 -*-
"""检索效果评测：python eval_rag.py [--mode bm25|tfidf] [--k 3] [--verbose]

questions.jsonl 当前 120 条问题（历史从 20 条扩到 40 条，2026-12-23 扩到 92 条，2026-12-26 扩到 120 条），每条标了"该命中哪些文件"和"答案里必须出现的字符串"，算两种指标：
- 文档命中 Doc@k：top-k 里有切片来自预期文件 —— 说明检索找对地方了
- 答案命中 Ans@k：top-k 里有切片同时是预期文件、又包含关键词 —— 说明找到能回答的那段
只要 Ans 不达标，后面接多好的模型都白搭，所以先量这个。
"""
import sys

sys.stdout.reconfigure(encoding="utf-8")

import argparse
import json
import os

from rag_core import load_index, search

HERE = os.path.dirname(os.path.abspath(__file__))
INDEX = os.path.join(HERE, "index.json")
QS = os.path.join(HERE, "questions.jsonl")


def evaluate(rows, idx, mode, k, searcher=None):
    doc1 = ans1 = doc3 = ans3 = 0
    mrr = 0.0
    detail = []
    for r in rows:
        hits = searcher(idx, r["q"], k) if searcher else search(idx, r["q"], k, mode=mode)
        srcs = r["src"] if isinstance(r["src"], list) else [r["src"]]
        kw = r["kw"].lower()
        d_rank = a_rank = None
        for i, (_, c) in enumerate(hits, 1):
            if c["source"] in srcs:
                if d_rank is None:
                    d_rank = i
                if kw in c["text"].lower() and a_rank is None:
                    a_rank = i
        doc1 += d_rank == 1
        doc3 += d_rank is not None
        ans1 += a_rank == 1
        ans3 += a_rank is not None
        if a_rank:
            mrr += 1.0 / a_rank
        detail.append((r["q"], d_rank, a_rank,
                       hits[0][1]["source"] if hits else "-"))
    n = len(rows)
    return {
        "mode": mode, "n": n,
        "doc1": doc1, "doc3": doc3, "ans1": ans1, "ans3": ans3,
        "mrr": mrr / n, "detail": detail,
    }


def pct(a, b):
    return "%.1f%%" % (100.0 * a / b)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", default="hybrid", choices=["bm25", "tfidf", "hybrid"])
    ap.add_argument("--k", type=int, default=3)
    ap.add_argument("--verbose", action="store_true")
    ap.add_argument("--compare", action="store_true", help="两种打分方式一起跑")
    ap.add_argument("--vec", action="store_true", help="并入向量与 BM25+向量 两路（需先建 vectors.json）")
    ap.add_argument("--rerank", action="store_true", help="并入结构重排一路（列举问句提升表格切片）")
    ap.add_argument("--rrf", action="store_true", help="并入 BM25+TF-IDF+向量 三路 RRF（需先建 vectors.json）")
    ap.add_argument("--expand", action="store_true", help="并入同义扩展+结构重排一路")
    args = ap.parse_args()

    idx = load_index(INDEX)
    rows = []
    with open(QS, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))

    modes = ["tfidf", "bm25", "hybrid"] if args.compare else [args.mode]
    searchers = {}
    store = None
    if args.rerank:
        from rerank import rerank
        searchers["rerank"] = lambda i, q, k: rerank(i, q, k)
        modes = modes + ["rerank"]
    if args.expand:
        from rerank import rerank
        from query_expand import expand_query
        searchers["rerank+expand"] = lambda i, q, k: rerank(i, expand_query(q), k)
        modes = modes + ["rerank+expand"]
    if args.vec or args.rrf:
        from vector_search import load_vectors, search_fused, search_vec, search_rrf
        store = store or load_vectors()
        searchers["vec"] = lambda i, q, k: search_vec(i, q, k, store)
        searchers["vec-fused"] = lambda i, q, k: search_fused(i, q, k, store)
        searchers["rrf"] = lambda i, q, k: search_rrf(i, q, k, store)
        modes = modes + ["vec", "vec-fused", "rrf"]
        if args.rrf:
            print("RRF 参数：pool=50，rrf_k=60（只看名次，不调任何单条权重）")
    print("切片 %d 条 ｜ 问题 %d 条 ｜ top-%d\n" % (idx["meta"]["chunks"], len(rows), args.k))

    results = []
    for m in modes:
        r = evaluate(rows, idx, m, args.k, searchers.get(m))
        results.append(r)
        if args.verbose:
            print("== %s ==" % m)
            for q, dr, ar, top1 in r["detail"]:
                tag = "答案" if ar == 1 else ("文档" if dr == 1 else "未中")
                print("  [%s] %s" % (tag, q))
            print()

    print("%-8s %-10s %-10s %-10s %-10s %s" % ("打分", "Doc@1", "Doc@" + str(args.k),
                                               "Ans@1", "Ans@" + str(args.k), "MRR"))
    for r in results:
        print("%-8s %-10s %-10s %-10s %-10s %.3f" % (
            r["mode"],
            pct(r["doc1"], r["n"]), pct(r["doc3"], r["n"]),
            pct(r["ans1"], r["n"]), pct(r["ans3"], r["n"]), r["mrr"]))

    if args.compare:
        base = results[0]
        print()
        for r in results[1:]:
            print("%s → %s：Ans@%d %s → %s（%+.0f 个百分点），MRR %.3f → %.3f" % (
                base["mode"], r["mode"], args.k,
                pct(base["ans3"], base["n"]), pct(r["ans3"], r["n"]),
                100.0 * (r["ans3"] - base["ans3"]) / base["n"], base["mrr"], r["mrr"]))
        by_mode = {r["mode"]: r for r in results}
        if "hybrid" in by_mode and "rerank" in by_mode:
            h, r = by_mode["hybrid"], by_mode["rerank"]
            print("\n重排对照（相对 hybrid，只看重排层带来的变化）：")
            print("  Ans@%d %s → %s，MRR %.3f → %.3f" % (
                args.k, pct(h["ans3"], h["n"]), pct(r["ans3"], r["n"]),
                h["mrr"], r["mrr"]))
            rescued = [d for d in r["detail"] if d[2] is not None]
            lost = [d for d in h["detail"] if d[2] is not None
                    and any(x[0] == d[0] and x[2] is None for x in r["detail"])]
            if lost:
                print("  重排后反而漏掉 %d 条：" % len(lost))
                for q, dr, ar, top1 in lost:
                    print("    %s" % q)
            print("  其余指标（Doc@1/Doc@3/Ans@1）均不下降：%s" % (
                "是" if (r["doc1"] >= h["doc1"] and r["doc3"] >= h["doc3"]
                         and r["ans1"] >= h["ans1"]) else "否"))
        best = max(results, key=lambda r: (r["ans3"], r["mrr"]))
        miss = [d for d in best["detail"] if d[2] is None]
        if miss:
            print("\n%s 仍未命中 %d 条：" % (best["mode"], len(miss)))
            for q, dr, ar, top1 in miss:
                print("  %s ｜ top1=%s" % (q, top1))


if __name__ == "__main__":
    main()
