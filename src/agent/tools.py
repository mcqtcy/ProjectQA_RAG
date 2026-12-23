# -*- coding: utf-8 -*-
"""Agent 可用的两个真实工具：检索项目文档 + 查询香蕉数据集 SQLite。

刻意只暴露两个只读工具：能演示"模型自己选工具、看结果再决定下一步"，
又不给模型删改数据的能力。所有查询都参数化或走白名单 SQL，避免注入。
"""
import os
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)            # ProjectQA_RAG/
sys.path.insert(0, ROOT)

from rag_core import load_index, search  # noqa: E402

INDEX = os.path.join(ROOT, "index.json")
DB = os.path.join(HERE, "data", "banana.db")

# 白名单 SQL：问题意图 -> (SQL, 说明)。键是给模型看的意图名。
SQL_LIBRARY = {
    "class_balance": (
        "每类框数与占比",
        "SELECT CASE cls WHEN 0 THEN 'unripe' WHEN 1 THEN 'ripe' WHEN 2 THEN 'overripe' "
        "ELSE 'rotten' END AS name, COUNT(*) AS n, "
        "ROUND(COUNT(*)*100.0/(SELECT COUNT(*) FROM boxes),1) AS pct "
        "FROM boxes GROUP BY cls ORDER BY cls",
    ),
    "split_counts": (
        "各子集图片数与框数",
        "SELECT i.split, COUNT(DISTINCT i.id) AS images, COUNT(b.id) AS boxes, "
        "ROUND(COUNT(b.id)*1.0/COUNT(DISTINCT i.id),2) AS boxes_per_image "
        "FROM images i LEFT JOIN boxes b ON b.image_id=i.id GROUP BY i.split",
    ),
    "area_quantiles": (
        "框面积分位分布",
        "WITH s AS (SELECT area FROM boxes ORDER BY area), n AS (SELECT COUNT(*) c FROM s) "
        "SELECT (SELECT ROUND(area,3) FROM s LIMIT 1) p0, "
        "(SELECT ROUND(area,3) FROM s LIMIT 1 OFFSET (SELECT c/2 FROM n)) p50, "
        "(SELECT ROUND(area,3) FROM s LIMIT 1 OFFSET (SELECT c*9/10 FROM n)) p90, "
        "(SELECT ROUND(area,3) FROM s LIMIT 1 OFFSET (SELECT c*95/100 FROM n)) p95, "
        "(SELECT ROUND(area,3) FROM s ORDER BY area DESC LIMIT 1) p100",
    ),
    "threshold_sensitivity": (
        "不同阈值下超大框命中数",
        "SELECT thr, SUM(CASE WHEN area>thr THEN 1 ELSE 0 END) hits, "
        "ROUND(SUM(CASE WHEN area>thr THEN 1 ELSE 0 END)*100.0/COUNT(*),1) pct "
        "FROM (SELECT area, 0.80 thr FROM boxes UNION ALL SELECT area,0.85 FROM boxes "
        "UNION ALL SELECT area,0.90 FROM boxes UNION ALL SELECT area,0.92 FROM boxes) "
        "GROUP BY thr ORDER BY thr",
    ),
    "class_area_mean": (
        "各类框面积均值/极值",
        "SELECT CASE cls WHEN 0 THEN 'unripe' WHEN 1 THEN 'ripe' WHEN 2 THEN 'overripe' "
        "ELSE 'rotten' END AS name, COUNT(*) n, ROUND(AVG(area),3) avg_area, "
        "ROUND(MIN(area),3) min_area, ROUND(MAX(area),3) max_area "
        "FROM boxes GROUP BY cls ORDER BY cls",
    ),
    "count_above_threshold": (
        "面积超过0.92的框数量（直接给计数）",
        "SELECT COUNT(*) AS over_092, (SELECT COUNT(*) FROM boxes) AS total "
        "FROM boxes WHERE area > 0.92",
    ),
    "center_bias": (
        "框中心点是否偏向画面某区域",
        "SELECT ROUND(AVG(cx),3) avg_cx, ROUND(AVG(cy),3) avg_cy, "
        "SUM(CASE WHEN cx BETWEEN 0.4 AND 0.6 THEN 1 ELSE 0 END) center_x, "
        "SUM(CASE WHEN cy BETWEEN 0.4 AND 0.6 THEN 1 ELSE 0 END) center_y, "
        "COUNT(*) total FROM boxes",
    ),
    "problem_images": (
        "面积超过0.92的质检问题图清单",
        "SELECT i.split, i.name, CASE b.cls WHEN 0 THEN 'unripe' WHEN 1 THEN 'ripe' "
        "WHEN 2 THEN 'overripe' ELSE 'rotten' END name, ROUND(b.area,3) area "
        "FROM boxes b JOIN images i ON b.image_id=i.id WHERE b.area>0.92 "
        "ORDER BY b.area DESC LIMIT 15",
    ),
}


def tool_search_docs(query: str, top_k: int = 5) -> str:
    """检索 13 份项目文档，返回 top-k 片段并带出处（默认 5 条，最多 8 条）。"""
    if not os.path.exists(INDEX):
        return "[检索失败] 索引不存在，请先在项目根目录运行 build_index.py"
    idx = load_index(INDEX)
    hits = search(idx, query, top_k)
    if not hits:
        return "[检索结果] 没有命中相关内容，换个说法再试。"
    # 同一个 crumb 下可能有被切开的续片（如规则表 + 表后的说明），命中任意一片时合并回同一小节
    groups = {}
    for c in idx.get("chunks", []):
        groups.setdefault((c.get("source"), c.get("crumb")), []).append(c.get("text", ""))
    lines = ["[检索结果]"]
    for i, (score, chunk) in enumerate(hits, 1):
        lines.append("%d. %s > %s (相似度 %.3f)" % (i, chunk["source"], chunk["crumb"], score))
        # 列表/表格类内容经常超过 300 字，截太短会把规则表截没；放宽到 900 字
        parts = groups.get((chunk.get("source"), chunk.get("crumb")), [chunk.get("text", "")])
        full_text = " ".join(parts).replace("\n", " ")
        lines.append("   " + full_text[:900])
    return "\n".join(lines)


def tool_query_banana_db(intent: str = "", question: str = "") -> str:
    """按意图名或自然语言问题查香蕉数据集，返回表格化结果。"""
    key = (intent or "").strip()
    if key not in SQL_LIBRARY:
        # 模型给的是自然语言时，用关键词兜底匹配意图
        q = (question or "") + key
        rules = [
            ("threshold_sensitivity", ["阈值", "0.80", "0.92", "敏感度", "超大框"]),
            ("problem_images", ["问题图", "清单", "哪几张", "列出"]),
            ("count_above_threshold", ["几张", "几框", "多少个", "数量", "超过0.92", "大于0.92"]),
            ("class_area_mean", ["均值", "平均", "面积", "rotten", "各类"]),
            ("class_balance", ["占比", "类别", "均衡", "每类", "框数"]),
            ("split_counts", ["子集", "图片数", "train", "valid", "test"]),
            ("area_quantiles", ["分位", "p50", "p90", "分布"]),
            ("center_bias", ["中心", "偏向", "构图", "cx", "cy"]),
        ]
        key = ""
        for candidate, words in rules:
            if any(w in q for w in words):
                key = candidate
                break
    if key not in SQL_LIBRARY:
        return ("[查询失败] 未识别的问题类型。可查询：%s" %
                "、".join(v[0] for v in SQL_LIBRARY.values()))
    title, sql = SQL_LIBRARY[key]
    try:
        conn = sqlite3.connect(DB)
        cur = conn.execute(sql)
        cols = [d[0] for d in cur.description]
        rows = cur.fetchall()
        conn.close()
    except Exception as e:
        return "[查询失败] %s" % e
    out = ["[查询结果] %s" % title, " | ".join(cols)]
    for r in rows:
        out.append(" | ".join(str(x) for x in r))
    out.append("共 %d 行" % len(rows))
    return "\n".join(out)


# OpenAI function-calling schema，直接传给 GLM
TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "search_docs",
            "description": "检索项目文档（13份，含香蕉质检/标注规范/缺陷记录、血弹改动记录、CourseHub数据库等）。回答文档里写了什么、为什么这么做时调用。问规则清单、步骤、有哪些时 top_k 传 5~8。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "检索问题，用自然语言描述要找的内容"},
                    "top_k": {"type": "integer", "description": "返回条数，默认5，最多8", "default": 5},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "query_banana_db",
            "description": "查询香蕉数据集 SQLite（旧库 data/banana.db：104 张图、104 个框，是 104 张自采库的历史快照，不代表当前 923 张数据集现状）。回答各类框数占比、面积分位、阈值敏感度、各类面积均值、超过0.92的框数量、问题图清单等数字时调用。问具体有几张/几个时优先用 count_above_threshold。参数 intent 用意图名，或把原问题放进 question。",
            "parameters": {
                "type": "object",
                "properties": {
                    "intent": {
                        "type": "string",
                        "enum": list(SQL_LIBRARY.keys()),
                        "description": "查询意图：class_balance/split_counts/area_quantiles/threshold_sensitivity/class_area_mean/count_above_threshold/center_bias/problem_images",
                    },
                    "question": {"type": "string", "description": "如果意图不明确，填用户的原始问题，工具会按关键词匹配"},
                },
                "required": [],
            },
        },
    },
]

TOOL_DISPATCH = {
    "search_docs": lambda a: tool_search_docs(a.get("query", ""), min(int(a.get("top_k", 5) or 5), 8)),
    "query_banana_db": lambda a: tool_query_banana_db(a.get("intent", ""), a.get("question", "")),
}


def run_tool(name, arguments):
    if name not in TOOL_DISPATCH:
        return "[工具错误] 不存在的工具：%s" % name
    try:
        return TOOL_DISPATCH[name](arguments or {})
    except Exception as e:
        return "[工具执行失败] %s: %s" % (name, e)
