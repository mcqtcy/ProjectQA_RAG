# -*- coding: utf-8 -*-
"""RAG 核心：中文切片 + 稀疏检索（BM25 / TF-IDF）。全部只用标准库，不依赖任何框架。

设计取舍：
- 不用 LangChain：语料只有一百多条切片，框架的抽象层会让"每一步发生了什么"变模糊；
  这里每一步都能逐行读、逐个数值验证。
- 中文不引第三方分词库，改用字符二元组（bigram）+ ASCII 词。"阈值校准"切成
  阈值/值校/校准，配合 idf 权重，检索够用。
- 打分留了两套实现（TF-IDF 余弦 / BM25），是为了能拿同一批问题做对比、说清为什么换：
  TF-IDF 不做长度归一化，长切片因为词多而虚高；BM25 用 k1/b 压住长度影响。
"""
import hashlib
import json
import math
import os
import re
from collections import Counter

MAX_CHUNK = 380      # 单个切片最大字符数（超过的段落硬切，但表格例外，见下）
MIN_CHUNK = 30
OVERLAP = 80         # 超长段落硬切时的重叠字符
TITLE_BOOST = 2      # 标题面包屑的 token 权重（重复计入，让"D-002"这类编号能命中）

K1 = 1.2
B = 0.75

_ASCII = re.compile(r"[a-z0-9_][a-z0-9_.\-]*")
_CJK = re.compile(r"[\u4e00-\u9fff]+")
_HEAD = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_WS = re.compile(r"[ \t]+")

# 只在查询侧剔除：这些词在文档里极少出现，idf 奇高，会把真正的关键词压掉
QUERY_STOP = [
    "为什么", "什么", "怎么", "怎样", "如何", "多少", "哪些", "哪个", "哪里",
    "是否", "是不是", "能不能", "可不可以", "一共", "分别", "主要", "请问",
    "一下", "这个", "那个", "应该",
]


def tokenize(text):
    """中文 bigram + 英文/数字词。返回 token 列表。"""
    t = text.lower()
    toks = []
    for m in _ASCII.finditer(t):
        w = m.group()
        if len(w) >= 2:
            toks.append("w:" + w)
    for m in _CJK.finditer(t):
        s = m.group()
        if len(s) == 1:
            toks.append("c:" + s)
        else:
            toks.extend("c:" + s[i:i + 2] for i in range(len(s) - 1))
    return toks


def query_tokens(text):
    """查询侧分词：先删疑问词，再走同一套 bigram。"""
    for w in QUERY_STOP:
        text = text.replace(w, " ")
    return tokenize(text)


def split_sections(md):
    """按 Markdown 标题切段，返回 [(面包屑, 正文), ...]。

    面包屑保留标题层级，例如 "缺陷记录 > D-002 请求体大小校验 ..."，
    标题里的信息也参与检索（"D-002"这种编号靠它命中）。
    """
    stack = []
    out = []
    buf = []

    def flush():
        if not buf:
            return
        body = "\n".join(buf).strip()
        if body:
            out.append((" > ".join(t for _, t in stack), body))
        del buf[:]

    for line in md.splitlines():
        m = _HEAD.match(line)
        if m:
            flush()
            lvl = len(m.group(1))
            while stack and stack[-1][0] >= lvl:
                stack.pop()
            stack.append((lvl, m.group(2).strip()))
        else:
            buf.append(line)
    flush()
    return out


def is_table(p):
    """整段都是 Markdown 表格行。表格一旦被切开，表头和数据就分家，检索必挂。"""
    lines = [l for l in p.splitlines() if l.strip()]
    return len(lines) >= 2 and all(l.strip().startswith("|") for l in lines)


def split_blocks(body):
    """先按空行切段，再把"表格"和"正文"拆成独立块。

    这里踩过一个坑：表格后面紧跟正文、中间没有空行时，两者会粘成一段，
    按字数硬切正好把表格尾部（往往就是关键那几行）切掉。
    """
    blocks = []
    for para in re.split(r"\n\s*\n", body):
        para = _WS.sub(" ", para.replace("\t", " "))
        tbl, txt = [], []
        for ln in para.splitlines():
            if ln.strip().startswith("|"):
                if txt:
                    blocks.append("\n".join(txt))
                    txt = []
                tbl.append(ln)
            else:
                if tbl:
                    blocks.append("\n".join(tbl))
                    tbl = []
                txt.append(ln)
        if tbl:
            blocks.append("\n".join(tbl))
        if txt:
            blocks.append("\n".join(txt))
    return [b.strip() for b in blocks if b.strip()]


def chunk_body(body):
    """块聚合到 MAX_CHUNK；超长块硬切并留 OVERLAP，但表格整块保留。"""
    chunks = []
    cur = ""
    for p in split_blocks(body):
        if len(p) > MAX_CHUNK:
            if cur:
                chunks.append(cur)
                cur = ""
            if is_table(p):
                chunks.append(p)     # 表格不切：宁可这一片超长，也不能把表头和数据分开
                continue
            step = MAX_CHUNK - OVERLAP
            i = 0
            while i < len(p):
                chunks.append(p[i:i + MAX_CHUNK])
                i += step
            continue
        if len(cur) + len(p) + 1 <= MAX_CHUNK:
            cur = (cur + "\n" + p).strip()
        else:
            if cur:
                chunks.append(cur)
            cur = p
    if cur:
        chunks.append(cur)
    return [c for c in chunks if len(c) >= MIN_CHUNK]


def _chunks_for_file(fn, md):
    """把一个 markdown 文件切成按标题分段的切片列表（不含 id）。"""
    out = []
    for crumb, body in split_sections(md):
        for c in chunk_body(body):
            body_toks = tokenize(c)
            head_toks = tokenize(crumb)
            tf = Counter(body_toks)
            tf.update(head_toks * TITLE_BOOST)
            out.append({
                "id": len(out),
                "source": fn,
                "crumb": crumb,
                "text": c,
                "tf": dict(tf),
                "len": sum(tf.values()),
            })
    return out


def build_index(corpus_dir, prev_index=None):
    """读语料目录下所有 .md，切片并统计词频。README.md 是目录说明，不进语料。

    prev_index 不为 None 时走增量：按文件内容 sha256 比对，未改的文件直接复用旧切片，
    只重切新增/变更的文件，删除已不存在的文件；df/idf 仍按全量切片重算。
    前提是切片参数（MAX_CHUNK / OVERLAP / TITLE_BOOST）没变，否则请全量重建。
    """
    files = sorted(f for f in os.listdir(corpus_dir)
                   if f.lower().endswith(".md") and f.lower() != "readme.md")
    docs = {}
    for fn in files:
        with open(os.path.join(corpus_dir, fn), "rb") as f:
            raw = f.read()
        docs[fn] = (raw.decode("utf-8"), hashlib.sha256(raw).hexdigest())

    prev_hashes = {}
    prev_by_src = {}
    if prev_index is not None:
        prev_hashes = prev_index.get("meta", {}).get("doc_hashes", {}) or {}
        for c in prev_index.get("chunks", []):
            prev_by_src.setdefault(c["source"], []).append(c)

    chunks = []
    rebuilt, reused = [], []
    for fn in files:
        md, h = docs[fn]
        if prev_index is not None and fn in prev_by_src and prev_hashes.get(fn) == h:
            reused.append(fn)
            chunks.extend(dict(c) for c in prev_by_src[fn])
        else:
            rebuilt.append(fn)
            chunks.extend(_chunks_for_file(fn, md))
    removed = sorted(set(prev_by_src) - set(docs)) if prev_index is not None else []
    for i, c in enumerate(chunks):
        c["id"] = i

    n = len(chunks)
    df = Counter()
    for c in chunks:
        df.update(c["tf"].keys())
    idf = {t: math.log((n - v + 0.5) / (v + 0.5) + 1.0) for t, v in df.items()}
    avg_len = sum(c["len"] for c in chunks) / max(1, n)

    meta = {
        "chunks": n, "files": len(files), "vocab": len(df),
        "avg_len": round(avg_len, 2), "max_chunk": MAX_CHUNK,
        "title_boost": TITLE_BOOST,
        "doc_hashes": {fn: docs[fn][1] for fn in files},
    }
    if prev_index is not None:
        meta["incremental"] = True
        meta["rebuilt_files"] = rebuilt
        meta["reused_files"] = reused
        meta["removed_files"] = removed

    return {"meta": meta, "idf": idf, "chunks": chunks}


def _bm25(index, q_tokens, k):
    idf = index["idf"]
    avg = index["meta"]["avg_len"] or 1.0
    q_terms = list(dict.fromkeys(q_tokens))     # 去重，避免重复词拉分
    scored = []
    for c in index["chunks"]:
        tf = c["tf"]
        dl = c["len"]
        s = 0.0
        for t in q_terms:
            f = tf.get(t)
            if not f:
                continue
            denom = f + K1 * (1 - B + B * dl / avg)
            s += idf.get(t, 0.0) * f * (K1 + 1) / denom
        if s > 0:
            scored.append((s, c))
    scored.sort(key=lambda x: -x[0])
    return scored[:k]


def _tfidf(index, q_tokens, k):
    n = index["meta"]["chunks"]
    idf = index["idf"]

    def vec(tf):
        v = {t: (1.0 + math.log(f)) * idf.get(t, 0.0) for t, f in tf.items()}
        norm = math.sqrt(sum(x * x for x in v.values())) or 1.0
        return {t: x / norm for t, x in v.items()}

    qv = vec(Counter(q_tokens))
    scored = []
    for c in index["chunks"]:
        cv = vec(c["tf"])
        s = sum(w * cv.get(t, 0.0) for t, w in qv.items())
        if s > 0:
            scored.append((s, c))
    scored.sort(key=lambda x: -x[0])
    return scored[:k]


def _hybrid(index, q_tokens, k):
    """两路召回按 max 归一化后等权相加。单看一路都会漏，融合能互补：

    - TF-IDF 余弦：对"某些词只出现在一小撮切片里"特别敏感，编号类查询强
    - BM25：压住长切片，对反复出现的词更稳

    两路的量纲不一样（余弦在 0~1，BM25 可以到十几），必须先归一化再相加，
    否则等于只用 BM25。
    """
    cand = {}
    for tag, fn in (("a", _tfidf), ("b", _bm25)):
        res = fn(index, q_tokens, 50)
        if not res:
            continue
        top = res[0][0] or 1.0
        for s, c in res:
            slot = cand.setdefault(c["id"], {"c": c, "s": 0.0})
            slot["s"] += 0.5 * (s / top)
    scored = sorted(((v["s"], v["c"]) for v in cand.values()), key=lambda x: -x[0])
    return scored[:k]


# 列举型问句触发词与表格提权系数，详见 docs/重排说明.md
ENUM_MARKERS = ("分别", "哪些", "有哪些", "哪几条", "都有什么", "都有哪")
TABLE_BOOST = 1.4
RERANK_POOL = 12


def is_enum_query(query):
    return any(w in query for w in ENUM_MARKERS)


def is_table_chunk(chunk):
    return chunk["text"].lstrip().startswith("|")


def search(index, query, k=3, mode="hybrid"):
    """检索 top-k，返回 [(得分, 切片), ...]。
    mode: hybrid | bm25 | tfidf | rerank（先 hybrid 召回再按结构重排）"""
    qt = query_tokens(query)
    if mode == "tfidf":
        return _tfidf(index, qt, k)
    if mode == "bm25":
        return _bm25(index, qt, k)
    if mode == "rerank":
        # 扩大召回池，列举问句下把表格切片提权后重排；判据与评测金标解耦
        hits = list(_hybrid(index, qt, RERANK_POOL))
        if is_enum_query(query):
            hits = [(s * TABLE_BOOST if is_table_chunk(c) else s, c) for s, c in hits]
            hits.sort(key=lambda x: -x[0])
        return hits[:k]
    return _hybrid(index, qt, k)


def save_index(index, path):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(index, f, ensure_ascii=False, indent=1)


def load_index(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)
