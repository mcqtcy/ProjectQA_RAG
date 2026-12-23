# -*- coding: utf-8 -*-
"""低分拒答护栏（纯标准库，与检索模式解耦）。

两个信号，任一不过就拒答：
1. 未知英文/数字词：问句里出现索引词表没有的 ASCII 词（如 GIL、Kubernetes），
   说明文档多半没写过；
2. IDF 加权覆盖度：问句 token 按 idf 加权，在 top-k 切片的并集里能覆盖多少。
   覆盖度低于阈值（默认 0.18）就认为证据不足。

覆盖度只做字面检查，同义改写可能拉低分数；阈值故意取保守值，
宁可少拒答，也不要把能回答的问题拒掉。拒答结果统一带最佳覆盖度，便于排查。
"""
from rag_core import query_tokens

REFUSE_MIN_COVERAGE = 0.18
UNKNOWN_ASCII_RATIO = 0.66   # 保留字段，兼容旧配置
# 语料里用中文写项目名，问句里用英文项目名不算未知词
PROJECT_ALIASES = {"coursehub", "kcsj", "bloodbullet", "banana", "bananavision"}


def evidence(index, query, hits):
    """返回 {'coverage': float, 'unknown_ascii': [...], 'unknown_ratio': float}"""
    idf = index.get("idf", {})
    max_idf = max(idf.values()) if idf else 1.0
    toks = list(dict.fromkeys(query_tokens(query)))
    if not toks:
        return {"coverage": 0.0, "unknown_ascii": [], "unknown_ratio": 1.0}
    vocab = set()
    for _, c in hits:
        vocab.update(c.get("tf", {}).keys())
    total = sum(idf.get(t, max_idf) for t in toks) or 1.0
    matched = sum(idf.get(t, max_idf) for t in toks if t in vocab)
    ascii_toks = [t[2:] for t in toks if t.startswith("w:")]
    unknown_ascii = [w for w in ascii_toks
                     if ("w:" + w) not in idf and w not in PROJECT_ALIASES]
    ascii_ratio = (len(unknown_ascii) / len(ascii_toks)) if ascii_toks else 0.0
    return {
        "coverage": matched / total,
        "unknown_ascii": unknown_ascii,
        "unknown_ratio": ascii_ratio,
    }


def should_refuse(index, query, hits, min_coverage=REFUSE_MIN_COVERAGE):
    """证据不足返回 (True, 原因, 详情)；能回答返回 (False, '', 详情)。"""
    if not hits:
        return True, "no_hits", {"coverage": 0.0}
    ev = evidence(index, query, hits)
    if ev["unknown_ascii"]:
        return True, "unknown_terms:" + ",".join(ev["unknown_ascii"]), ev
    if ev["coverage"] < min_coverage:
        return True, "low_coverage", ev
    return False, "", ev