# -*- coding: utf-8 -*-
"""Query 同义扩展（离线、零依赖、保留原问句）。

做法：按通用同义短语表，在问句后追加等价说法，不改原词、不删原词。
词典只收跨文档复用的口头说法/书面说法，不针对某一道评测题写整句映射；
默认检索链路不启用，评测/网页里用 expanded 模式显式对比。
"""
import re

SYNONYM_GROUPS = [
    ("每张图", "每图"),
    ("每图", "每张图"),
    ("几张", "数量 个数"),
    ("多少个", "数量 个数"),
    ("写入", "记录 由谁写"),
    ("验收", "复核 重标"),
    ("怎么存", "存储 密文 salt"),
    ("由哪个类", "类名 切面 过滤器"),
    ("修了", "修复 bug 清单"),
    ("怎么判定", "判定条件 规则"),
    ("优先级", "判定顺序 规则"),
    ("耗时", "毫秒 ms 时间"),
    ("端口", "监听"),
    ("依赖", "第三方依赖"),
    ("射速", "开火间隔"),
    ("击杀返还", "实际打进 耗血 返还"),
    ("回血", "回复生命"),
    ("中心点", "中心 坐标"),
    ("平均", "均值"),
    ("最小值", "最小"),
    ("最大值", "最大"),
    ("怎么修", "修复 改法"),
    ("为什么", "原因 理由"),
    ("有什么用", "作用 用途"),
]


def expand_query(q):
    """返回扩展后的查询串：原问句 + 命中的同义/补全词。"""
    extra = []
    for src, dst in SYNONYM_GROUPS:
        if src in q and dst not in q:
            extra.append(dst)
    if not extra:
        return q
    return (q + " " + " ".join(extra)).strip()


def main():
    import sys
    q = " ".join(sys.argv[1:]).strip()
    if not q:
        print("用法：python query_expand.py \"你的问题\"")
        return
    print("原问句：", q)
    print("扩展后：", expand_query(q))


if __name__ == "__main__":
    main()