# -*- coding: utf-8 -*-
"""向量检索通道：embedding-3 生成切片向量，余弦相似度取 top-k。

rag_core 保持零依赖、纯离线（分词、倒排、BM25、余弦都在本地算），这一层单独负责
调接口、存向量、做 KNN。两层返回结构一致 [(得分, 切片), ...]，评测复用同一套指标。

用法：
    python vector_search.py --build                 # 建向量库，落 vectors.json
    python vector_search.py --query "阈值为什么调到0.92" --k 3
"""

import sys

sys.stdout.reconfigure(encoding="utf-8")

import argparse
import array
import base64
import json
import os
import time
import urllib.error
import urllib.request

from ask import load_cfg
from rag_core import load_index, search, query_tokens, _bm25, _tfidf

HERE = os.path.dirname(os.path.abspath(__file__))
INDEX = os.path.join(HERE, "index.json")
VEC = os.path.join(HERE, "vectors.json")
EMBED_MODEL = os.environ.get("RAG_EMBED_MODEL", "embedding-3")
BATCH = 16


def _embed_request(url, key, model, texts):
    body = json.dumps({"model": model, "input": texts}).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={
        "Authorization": "Bearer " + key,
        "Content-Type": "application/json",
    })
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                data = json.loads(r.read().decode("utf-8"))
            rows = sorted(data["data"], key=lambda d: d["index"])
            return [row["embedding"] for row in rows], data.get("usage", {})
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", "ignore")
            if e.code in (429, 500, 502, 503) and attempt < 3:
                time.sleep(2 ** attempt)
                continue
            raise RuntimeError("HTTP %d %s" % (e.code, raw[:300]))
    raise RuntimeError("embedding 请求失败")


def embed(texts, model=EMBED_MODEL, verbose=False):
    cfg = load_cfg()
    key = cfg.get("api_key") or ""
    if not key:
        raise RuntimeError("未配置 api_key：填 llm_config.json 或设 RAG_API_KEY")
    url = cfg["base_url"].rstrip("/") + "/embeddings"
    vectors, tokens = [], 0
    for i in range(0, len(texts), BATCH):
        part = texts[i:i + BATCH]
        got, usage = _embed_request(url, key, model, part)
        vectors.extend(got)
        tokens += usage.get("total_tokens", 0)
        if verbose:
            print("  批次 %d-%d / %d ｜累计 token %d" % (i + 1, i + len(part), len(texts), tokens))
    return vectors, tokens


def _norm(v):
    s = sum(x * x for x in v) ** 0.5 or 1.0
    return [x / s for x in v]


def _pack(v):
    return base64.b64encode(array.array("f", v).tobytes()).decode("ascii")


def _unpack(s):
    a = array.array("f")
    a.frombytes(base64.b64decode(s))
    return a


def build(index_path=INDEX, out=VEC, model=EMBED_MODEL):
    index = load_index(index_path)
    chunks = index["chunks"]
    print("切片 %d 条，模型 %s" % (len(chunks), model))
    vectors, tokens = embed([c["text"] for c in chunks], model, verbose=True)
    if len({len(v) for v in vectors}) != 1:
        raise RuntimeError("同批次向量维度不一致")
    store = {"model": model, "dim": len(vectors[0]), "count": len(vectors), "chunks": {}}
    for c, v in zip(chunks, vectors):
        store["chunks"][str(c["id"])] = _pack(_norm(v))
    with open(out, "w", encoding="utf-8") as f:
        json.dump(store, f)
    print("已写 %s ｜维度 %d ｜%d 条 ｜消耗 %d token ｜%.1f KB" % (
        os.path.basename(out), store["dim"], store["count"], tokens,
        os.path.getsize(out) / 1024.0))


def load_vectors(path=VEC):
    if not os.path.exists(path):
        raise RuntimeError("缺少 %s，先跑 python vector_search.py --build" % path)
    with open(path, encoding="utf-8") as f:
        store = json.load(f)
    store["chunks"] = {k: _unpack(v) for k, v in store["chunks"].items()}
    return store


def _cosine_top(index, qvec, store, k):
    scored = []
    for c in index["chunks"]:
        v = store["chunks"].get(str(c["id"]))
        if v is None:
            continue
        s = sum(a * b for a, b in zip(qvec, v))
        if s > 0:
            scored.append((s, c))
    scored.sort(key=lambda x: -x[0])
    return scored[:k]


_QUERY_CACHE = {}


def _query_vector(text, store):
    """同一条问题在 vec 与 vec-fused 两路里只调一次接口。"""
    key = (store["model"], text)
    if key not in _QUERY_CACHE:
        _QUERY_CACHE[key] = _norm(embed([text], store["model"])[0][0])
    return _QUERY_CACHE[key]


def search_vec(index, query, k=3, store=None):
    """只用向量一路。返回结构与 rag_core.search 一致。"""
    store = store or load_vectors()
    return _cosine_top(index, _query_vector(query, store), store, k)


def search_fused(index, query, k=3, store=None):
    """BM25 与向量两路，各自按 max 归一化后等权相加。"""
    store = store or load_vectors()
    qvec = _query_vector(query, store)
    lex = search(index, query, 50, mode="bm25")
    vec = _cosine_top(index, qvec, store, 50)
    cand = {}
    for tag, res in (("lex", lex), ("vec", vec)):
        if not res:
            continue
        top = res[0][0] or 1.0
        for s, c in res:
            slot = cand.setdefault(c["id"], {"c": c, "s": 0.0})
            slot["s"] += 0.5 * (s / top)
    scored = sorted(((v["s"], v["c"]) for v in cand.values()), key=lambda x: -x[0])
    return scored[:k]


def search_rrf(index, query, k=3, store=None, pool=50, rrf_k=60):
    """RRF（Reciprocal Rank Fusion）：BM25 + TF-IDF + 向量三路按名次融合。

    score = Σ 1 / (rrf_k + rank)，只看各路名次、不看原始分数量纲，
    避免 BM25 十几分和余弦 0.5 直接相加时被量纲大的那路吃掉。
    """
    store = store or load_vectors()
    qvec = _query_vector(query, store)
    qt = query_tokens(query)
    channels = (
        _bm25(index, qt, pool),
        _tfidf(index, qt, pool),
        _cosine_top(index, qvec, store, pool),
    )
    fused = {}
    for res in channels:
        for rank, (_, c) in enumerate(res, 1):
            slot = fused.setdefault(c["id"], {"c": c, "s": 0.0})
            slot["s"] += 1.0 / (rrf_k + rank)
    scored = sorted(((v["s"], v["c"]) for v in fused.values()), key=lambda x: -x[0])
    return scored[:k]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--build", action="store_true", help="建向量库")
    ap.add_argument("--query", help="单条查询")
    ap.add_argument("--k", type=int, default=3)
    args = ap.parse_args()

    if args.build:
        build()
        return
    if not args.query:
        ap.print_help()
        return

    index = load_index(INDEX)
    store = load_vectors()
    print("查询：%s\n" % args.query)
    for tag, res in (("向量", _cosine_top(index, _norm(embed([args.query], store["model"])[0][0]), store, args.k)),
                     ("BM25+向量", search_fused(index, args.query, args.k, store)),
                     ("三路 RRF", search_rrf(index, args.query, args.k, store))):
        print("== %s top-%d ==" % (tag, args.k))
        for s, c in res:
            print("  %.4f  %s ｜ %s ｜ %s" % (s, c["source"], c["crumb"], c["text"][:50].replace("\n", " ")))
        print()


if __name__ == "__main__":
    main()
