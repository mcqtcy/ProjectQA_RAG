# -*- coding: utf-8 -*-
"""测试知识库 / 缺陷检索 Demo（纯标准库，复用 rag_core 的切片与混合检索）。

用途：把项目真实的测试计划、用例、缺陷记录、AI 辅助用例与网关观测文档建成小知识库，
支持命令行问答与命中评测（Recall@3 / Top1 命中来源 / 关键词命中率），
面向“AI 优化测试知识库、用例库、缺陷库”这类使用场景。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SRC_DIR = os.path.dirname(HERE)
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from rag_core import build_index, load_index, save_index, search  # noqa: E402

CORPUS_DIR = os.path.join(HERE, "corpus")
INDEX_PATH = os.path.join(HERE, "index.json")
QUESTIONS_PATH = os.path.join(HERE, "questions.jsonl")


def ensure_index(rebuild=False):
    if rebuild or not os.path.exists(INDEX_PATH):
        index = build_index(CORPUS_DIR)
        save_index(index, INDEX_PATH)
        return index
    return load_index(INDEX_PATH)


def ask(query, k=3, rebuild=False):
    index = ensure_index(rebuild=rebuild)
    hits = search(index, query, k=k, mode="rerank")
    results = []
    for score, chunk in hits:
        results.append({
            "score": round(float(score), 4),
            "source": chunk["source"],
            "crumb": chunk["crumb"],
            "text": chunk["text"],
        })
    if not results:
        return {"query": query, "answer": "知识库中没有检索到相关记录。", "hits": []}
    top = results[0]
    answer = "【%s / %s】\n%s" % (top["source"], top["crumb"], top["text"])
    return {"query": query, "answer": answer, "hits": results}


def load_questions(path=QUESTIONS_PATH):
    items = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                items.append(json.loads(line))
    return items


def evaluate(k=3, rebuild=False):
    index = ensure_index(rebuild=rebuild)
    questions = load_questions()
    details = []
    source_hits = top1_hits = keyword_hits = 0
    for item in questions:
        query = item["query"]
        expect_source = item.get("expect_source")
        expect_keywords = item.get("expect_keywords", [])
        hits = search(index, query, k=k, mode="rerank")
        hit_sources = [c["source"] for _, c in hits]
        hit_texts = "\n".join(c["text"] for _, c in hits)
        if expect_source and expect_source in hit_sources:
            source_hits += 1
        top1_ok = bool(hits) and hits[0][1]["source"] == expect_source
        if top1_ok:
            top1_hits += 1
        kw_ok = all(kw in hit_texts for kw in expect_keywords)
        if kw_ok:
            keyword_hits += 1
        details.append({
            "query": query,
            "expect_source": expect_source,
            "top1_source": hits[0][1]["source"] if hits else None,
            "top1_ok": top1_ok,
            "keywords_ok": kw_ok,
            "missing_keywords": [kw for kw in expect_keywords if kw not in hit_texts],
        })
    total = len(questions) or 1
    return {
        "total": len(questions),
        "k": k,
        "recall_at_k": round(source_hits / total, 4),
        "top1_source_accuracy": round(top1_hits / total, 4),
        "keyword_hit_rate": round(keyword_hits / total, 4),
        "details": details,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="ProjectQA_RAG 测试知识库/缺陷检索 Demo")
    parser.add_argument("--build", action="store_true", help="重建知识库索引")
    parser.add_argument("--ask", help="查询问题")
    parser.add_argument("--eval", action="store_true", help="跑评测集")
    parser.add_argument("-k", type=int, default=3, help="返回条数")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args(argv)

    if args.build:
        index = ensure_index(rebuild=True)
        print("index built:", index["meta"])
    if args.ask:
        result = ask(args.ask, k=args.k, rebuild=args.build)
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print(result["answer"])
            for i, h in enumerate(result["hits"], 1):
                print("  #%d %.4f %s / %s" % (i, h["score"], h["source"], h["crumb"]))
    if args.eval:
        result = evaluate(k=args.k, rebuild=args.build)
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print("total=%d Recall@%d=%.4f Top1=%.4f KeywordHit=%.4f" % (
                result["total"], result["k"], result["recall_at_k"],
                result["top1_source_accuracy"], result["keyword_hit_rate"]))
            for d in result["details"]:
                print(("  OK " if d["top1_ok"] and d["keywords_ok"] else "  !! "), d["query"],
                      "->", d["top1_source"], "missing=", d["missing_keywords"])
        if not (result["recall_at_k"] == 1.0 and result["keyword_hit_rate"] == 1.0):
            return 1
    if not (args.build or args.ask or args.eval):
        parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
