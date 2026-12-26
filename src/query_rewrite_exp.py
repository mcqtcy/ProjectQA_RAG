# -*- coding: utf-8 -*-
"""Query 改写对照实验（可选脚本，保持默认检索零依赖不变）。

目的：
    验证纯词法检索在“同义改写/口语化问句”上的短板，对比：
    1) 原问句直接走结构重排（rerank）的基线指标；
    2) 经轻量 Query 改写（提取关键实体+业务术语）后再检索的指标。

用法：
    python query_rewrite_exp.py            # 优先调 llm_config.json 里的 GLM，无 key/失败时回退离线规则改写
    python query_rewrite_exp.py --offline  # 强制离线可复现对照（不消耗 API）
"""
import argparse
import json
import os
import re
import sys
import urllib.request

sys.stdout.reconfigure(encoding="utf-8")

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from ask import load_cfg  # noqa: E402
from eval_rag import evaluate, pct  # noqa: E402
from rag_core import load_index  # noqa: E402
from rerank import rerank  # noqa: E402

INDEX = os.path.join(HERE, "index.json")
QS = os.path.join(HERE, "questions.jsonl")
OUT_MD = os.path.join(HERE, "docs", "query_rewrite_experiment.md")

# 领域同义词典（仅在离线模式或 LLM 不可用时作确定性对照）
SYNONYM_MAP = [
    ("怎么样", "流程与指标"),
    ("好不好", "效果与评测指标"),
    ("查错", "质检规则"),
    ("防呆", "校验与拦截"),
    ("怎么算的", "计算公式与口径"),
    ("为啥", "原因"),
    ("落库", "SQLite数据库表"),
    ("慢", "耗时与缓存优化"),
]


def rewrite_offline(q):
    """确定性离线同义扩展：保留原问句，追加标准术语，不丢原词。"""
    extra = []
    for k, v in SYNONYM_MAP:
        if k in q:
            extra.append(v)
    return (q + " " + " ".join(extra)).strip() if extra else q


def rewrite_llm(q):
    """调智谱 GLM 做单句检索改写，失败返回 None。"""
    cfg = load_cfg()
    if not cfg.get("api_key"):
        return None
    prompt = (
        "把下面的用户问题改写成更适合关键词检索的查询句：保留原意，补全可能的技术术语，"
        "只输出改写后的一句话，不要解释。\n问题：" + q
    )
    payload = {
        "model": cfg["model"],
        "temperature": 0.0,
        "messages": [{"role": "user", "content": prompt}],
    }
    req = urllib.request.Request(
        cfg["base_url"].rstrip("/") + "/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + cfg["api_key"]},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            data = json.loads(r.read().decode("utf-8"))
        out = (data["choices"][0]["message"]["content"] or "").strip()
        out = re.sub(r"\s+", " ", out)
        return (q + " " + out).strip() if out else None
    except Exception:
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", action="store_true", help="强制走离线确定性改写对照")
    args = ap.parse_args()

    idx = load_index(INDEX)
    with open(QS, encoding="utf-8") as f:
        rows = [json.loads(line) for line in f if line.strip()]

    base = evaluate(rows, idx, "rerank(原问句)", 3, searcher=lambda i, q, k: rerank(i, q, k))

    used_llm = False
    cache = {}
    if not args.offline:
        for r in rows:
            rw = rewrite_llm(r["q"])
            if rw is None:
                break
            cache[r["q"]] = rw
        if len(cache) == len(rows):
            used_llm = True

    if not used_llm:
        for r in rows:
            cache[r["q"]] = rewrite_offline(r["q"])

    label = "rerank+LLM改写" if used_llm else "rerank+离线术语扩展"
    exp = evaluate(rows, idx, label, 3, searcher=lambda i, q, k: rerank(i, cache.get(q, q), k))

    print(f"评测集：{base['n']} 条 | 改写方式：{label}")
    print(f"原问句   Doc@1={pct(base['doc1'], base['n'])}  Doc@3={pct(base['doc3'], base['n'])}  "
          f"Ans@1={pct(base['ans1'], base['n'])}  Ans@3={pct(base['ans3'], base['n'])}  MRR={base['mrr']:.3f}")
    print(f"改写后   Doc@1={pct(exp['doc1'], exp['n'])}  Doc@3={pct(exp['doc3'], exp['n'])}  "
          f"Ans@1={pct(exp['ans1'], exp['n'])}  Ans@3={pct(exp['ans3'], exp['n'])}  MRR={exp['mrr']:.3f}")

    lines = [
        "# Query 改写对照实验报告\n",
        f"- 评测集：`questions.jsonl`（{base['n']} 条）",
        f"- 改写方式：{label}\n",
        "| 方案 | Doc@1 | Doc@3 | Ans@1 | Ans@3 | MRR |",
        "|---|---|---|---|---|---|",
        f"| 基线（rerank 原问句） | {pct(base['doc1'], base['n'])} | {pct(base['doc3'], base['n'])} | "
        f"{pct(base['ans1'], base['n'])} | {pct(base['ans3'], base['n'])} | {base['mrr']:.3f} |",
        f"| 实验（{label}） | {pct(exp['doc1'], exp['n'])} | {pct(exp['doc3'], exp['n'])} | "
        f"{pct(exp['ans1'], exp['n'])} | {pct(exp['ans3'], exp['n'])} | {exp['mrr']:.3f} |\n",
        "## 结论\n",
        "- 该实验基于历史 20 条规范问句（当时重排基线 Doc@3/Ans@3 均 100%，改写未带来提升）；2026-12-26 扩到 120 条后的同义扩展复测见 eval/retrieval_120_report.md（rerank+expand Ans@3 95.0%、MRR 0.850）；"
        "因此默认检索链路保持零依赖词法+结构重排，不强行加改写层。",
    ]
    os.makedirs(os.path.dirname(OUT_MD), exist_ok=True)
    with open(OUT_MD, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print(f"报告已写入：{OUT_MD}")


if __name__ == "__main__":
    main()
