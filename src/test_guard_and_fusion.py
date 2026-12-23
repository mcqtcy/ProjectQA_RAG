# -*- coding: utf-8 -*-
"""新增能力的离线测试：同义扩展、拒答护栏、RRF、切片级引用。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from guard import should_refuse, evidence
from query_expand import expand_query
from rag_core import load_index, search
import vector_search

IDX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "index.json")


def test_expand_keeps_original_and_adds_terms():
    q = "每张图平均有多少个标注框"
    out = expand_query(q)
    assert out.startswith(q)
    assert "每图" in out and "均值" in out
    assert expand_query("完全无关的问题xyz") == "完全无关的问题xyz"


def test_guard_refuses_empty_hits():
    idx = load_index(IDX)
    refused, why, ev = should_refuse(idx, "今天天气怎么样", [])
    assert refused and why == "no_hits"


def test_guard_refuses_unknown_ascii_and_low_coverage():
    idx = load_index(IDX)
    hits = search(idx, "Python的GIL是什么", 3, "rerank")
    refused, why, ev = should_refuse(idx, "Python的GIL是什么", hits)
    assert refused and "gil" in why

    hits2 = search(idx, "今天天气怎么样", 3, "rerank")
    refused2, why2, ev2 = should_refuse(idx, "今天天气怎么样", hits2)
    assert refused2


def test_guard_does_not_refuse_in_domain():
    idx = load_index(IDX)
    for q in ("框面积的 P95 是多少", "CourseHub的登录和菜单权限是怎么做的", "玩家的射速是多少秒一发"):
        hits = search(idx, q, 3, "rerank")
        refused, why, ev = should_refuse(idx, q, hits)
        assert not refused, (q, why, ev)


def test_build_context_and_source_lines_have_slice_id():
    import ask
    idx = load_index(IDX)
    hits = search(idx, "框面积的 P95 是多少", 3, "rerank")
    ctx = ask.build_context(hits)
    assert "[S1 切片#%d]" % hits[0][1]["id"] in ctx
    lines = ask.source_lines(hits)
    assert lines[0].startswith("1. [S1] 切片#")
    assert hits[0][1]["source"] in lines[0]


def test_answer_refuses_and_answers_with_slice_citations(monkeypatch):
    import ask
    monkeypatch.setenv("RAG_DISABLE_LLM", "1")
    refused = ask.answer("今天天气怎么样", mode="rerank")
    assert "没有找到足够依据" in refused
    assert "依据：" not in refused

    ok = ask.answer("框面积的 P95 是多少", mode="rerank")
    assert "依据：" in ok
    assert "[S1] 切片#" in ok


def test_rrf_uses_rank_not_raw_score(monkeypatch):
    # 构造两个切片：small 两路都排第 1，large 只有 BM25 排第 1
    c1 = {"id": 0, "source": "a.md", "crumb": "A", "text": "阈值 校准 命中",
          "tf": {"c:阈值": 1, "c:校准": 1}, "len": 2}
    c2 = {"id": 1, "source": "b.md", "crumb": "B", "text": "其他内容",
          "tf": {"c:其他": 1}, "len": 1}
    idx = {"meta": {"chunks": 2, "avg_len": 1.5},
           "idf": {"c:阈值": 1.0, "c:校准": 1.0, "c:其他": 1.0},
           "chunks": [c1, c2]}
    store = {"model": "mock", "dim": 2, "count": 2,
             "chunks": {"0": vector_search._unpack(vector_search._pack([1.0, 0.0])),
                        "1": vector_search._unpack(vector_search._pack([0.0, 1.0]))}}
    monkeypatch.setattr(vector_search, "_query_vector", lambda text, s: [1.0, 0.0])
    res = vector_search.search_rrf(idx, "阈值 校准", 2, store)
    assert len(res) == 1                 # c2 余弦为 0，不进候选
    assert res[0][1]["id"] == 0
    assert abs(res[0][0] - (3.0 / 61.0)) < 1e-9   # 三路都排第 1