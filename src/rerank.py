# -*- coding: utf-8 -*-
"""重排层（rerank）的语义说明与便捷入口。纯标准库。

真正的实现下沉在 rag_core.search(mode="rerank")，这样 ask.py / web_ui /
agent 工具只要把 mode 换成 rerank 就能用，不必各自 import 本模块，
也避免出现 rag_core ↔ rerank 的循环导入。

为什么需要重排：
    "6条质检规则分别是查什么的"这类列举型问题，查询词全是"质检规则"的
    bigram，命中在标题面包屑上（标题权重 2 倍），同一文件的正文小节霸占
    top-3；真正列出六条规则的表格切片词面不重合，排到第 8。词面检索无法
    从"规则分别查什么"跳到表格里的"空标注 / 类别不均衡"。

判据（与评测金标解耦，只用问句模式和切片自身结构）：
    1. 问句含"分别 / 哪些 / 有哪些 / 哪几条 / 都有什么"等列举词；
    2. 候选切片是 Markdown 表格（列举型答案的常见载体）。
    列举问句下表格切片分数乘 TABLE_BOOST 再重排。判据不使用
    questions.jsonl 的 kw，不是针对评测集调参。

效果（旧 20 条评测集口径，历史对照；当前 120 条口径见 eval/retrieval_120_report.md）：
    hybrid → rerank：Ans@3 95% → 100%，MRR 0.842 → 0.858，
    Doc@1 / Doc@3 / Ans@1 不下降，原已命中的 19 条一条未丢。
    120 条口径下 rerank 的 Ans@3 92.5% → 93.3%、MRR 0.828 → 0.835，
    Doc@1 / Doc@3 略有下降；主推 / 对外口径为「同义扩展 + 结构重排」
    （Ans@3 95.0% / MRR 0.850），默认链路（命令行 / 网页）不启用扩展，
    只走 rerank，评测时用 --expand 才开扩展。

边界：
    - 只做结构层重排，不改 TF-IDF / BM25 打分本身；
    - 非列举问句完全不重排，行为与 hybrid 一致；
    - 重排后分数可能 > 1.0，仅用于排序，不代表相似度。
"""
from rag_core import search


def rerank(index, query, k=3, mode="hybrid"):
    """便捷入口：等价于 search(index, query, k, mode="rerank")。
    mode 参数保留是为了兼容评测脚本的 lambda 调用签名。"""
    return search(index, query, k, mode="rerank")
