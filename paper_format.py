# -*- coding: utf-8 -*-
"""论文格式规则检测：在 doc_parser 的结构化结果上跑一组可解释的格式规则。

只做结构层面的规则，不改文档、不评分内容质量。每条规则给出命中数与问题位置，
结果写成 JSON 报告，便于回查。

用法：
    python paper_format.py 论文.docx              # 打印检测结果
    python paper_format.py 论文.docx -o report.json
    python paper_format.py --selftest             # 内置样本验证规则命中
"""
import argparse
import json
import os
import re
import sys
import tempfile

sys.stdout.reconfigure(encoding="utf-8")

from doc_parser import parse_docx, build_docx  # noqa: E402

HEAD_NUM = re.compile(r"^\s*(\d+(?:\.\d+)*)[\s、.．]")
REF_ITEM = re.compile(r"^\s*\[(\d+)\]")
CAPTION = re.compile(r"^\s*(图|表)\s*(\d+)\s*(?:[.．:：]|\s|$)")
INLINE_FIG = re.compile(r"(?:如图|见图|图)\s*(\d+)")
INLINE_TAB = re.compile(r"(?:如表|见表|表)\s*(\d+)")


def issue(index, block, note):
    text = block.get("text") or ("<表格 %d 行>" % len(block["rows"])
                                 if block.get("rows") else "")
    return {"block_index": index, "text": text[:120], "note": note}


def check_heading_levels(blocks):
    """标题层级不得从上一级直接跳到相差 2 级及以上的下一级。"""
    issues = []
    headings = [(i, b) for i, b in enumerate(blocks) if b["type"] == "heading"]
    for (i0, b0), (i1, b1) in zip(headings, headings[1:]):
        if b1["level"] - b0["level"] >= 2:
            issues.append(issue(i1, b1, "层级由 %d 跳到 %d" % (b0["level"], b1["level"])))
    return {"id": "F1", "name": "标题层级连续", "issues": issues}


def check_heading_numbering(blocks):
    """标题编号的点数应与标题层级一致：1 / 1.1 / 1.1.1。"""
    issues = []
    hits = 0
    for i, b in enumerate(blocks):
        if b["type"] != "heading":
            continue
        m = HEAD_NUM.match(b.get("text") or "")
        if not m:
            continue
        hits += 1
        expected = b["level"]
        actual = m.group(1).count(".") + 1
        if actual != expected:
            issues.append(issue(i, b, "编号 %s 对应 %d 段，标题为 %d 级"
                                % (m.group(1), actual, expected)))
    return {"id": "F2", "name": "标题编号与层级一致", "hits": hits, "issues": issues}


def check_heading_sequence(blocks):
    """同一父章节下的同级编号应递增；跨父章节重新计数，不做比较。"""
    issues = []
    groups = {}
    for i, b in enumerate(blocks):
        if b["type"] != "heading":
            continue
        m = HEAD_NUM.match(b.get("text") or "")
        if not m:
            continue
        nums = [int(x) for x in m.group(1).split(".")]
        parent = tuple(nums[:-1])          # 1.1 与 2.1 属不同父章节，各自计数
        groups.setdefault(parent, []).append((i, b, nums))
    for parent, items in groups.items():
        prev = None
        for i, b, nums in items:
            cur = nums[-1]
            if prev is not None and cur != prev + 1:
                issues.append(issue(i, b, "同级编号由 %d 跳到 %d" % (prev, cur)))
            prev = cur
    return {"id": "F3", "name": "同级标题编号递增", "hits": sum(len(v) for v in groups.values()),
            "issues": issues}


def check_references(blocks):
    """参考文献条目编号应从 1 起连续，不得跳号或重复。"""
    issues = []
    nums = []
    for i, b in enumerate(blocks):
        if b["type"] != "paragraph":
            continue
        m = REF_ITEM.match(b.get("text") or "")
        if m:
            nums.append((i, b, int(m.group(1))))
    for idx, (i, b, n) in enumerate(nums):
        expected = idx + 1
        if n != expected:
            issues.append(issue(i, b, "条目编号 %d，按位置应为 %d" % (n, expected)))
    return {"id": "F4", "name": "参考文献编号连续", "hits": len(nums), "issues": issues}


def check_captions(blocks):
    """图题、表题编号各自从 1 起连续，不得跳号或重复。"""
    issues = []
    found = {"图": [], "表": []}
    for i, b in enumerate(blocks):
        if b["type"] != "paragraph":
            continue
        m = CAPTION.match(b.get("text") or "")
        if m:
            found[m.group(1)].append((i, b, int(m.group(2))))
    for kind, items in found.items():
        for idx, (i, b, n) in enumerate(items):
            expected = idx + 1
            if n != expected:
                issues.append(issue(i, b, "%s题编号 %d，按位置应为 %d" % (kind, n, expected)))
    return {"id": "F5", "name": "图表题注编号连续",
            "hits": sum(len(v) for v in found.values()), "issues": issues}


def check_caption_refs(blocks):
    """正文引用的图表编号应在题注中出现。"""
    issues = []
    captions = {"图": set(), "表": set()}
    for b in blocks:
        if b["type"] != "paragraph":
            continue
        m = CAPTION.match(b.get("text") or "")
        if m:
            captions[m.group(1)].add(int(m.group(2)))
    for i, b in enumerate(blocks):
        if b["type"] != "paragraph":
            continue
        text = b.get("text") or ""
        for kind, pattern in (("图", INLINE_FIG), ("表", INLINE_TAB)):
            for m in pattern.finditer(text):
                n = int(m.group(1))
                if n not in captions[kind]:
                    issues.append(issue(i, b, "引用%s%d，未找到对应题注" % (kind, n)))
    return {"id": "F6", "name": "图表引用有对应题注", "issues": issues}


def check_key_sections(blocks):
    """检查摘要、关键词、参考文献三个部分是否存在。"""
    texts = [b.get("text") or "" for b in blocks]
    issues = []
    for key in ("摘要", "关键词", "参考文献"):
        if not any(key in t for t in texts):
            issues.append({"block_index": -1, "text": "", "note": "未找到「%s」" % key})
    return {"id": "F7", "name": "摘要/关键词/参考文献齐备", "issues": issues}


RULES = [check_heading_levels, check_heading_numbering, check_heading_sequence,
         check_references, check_captions, check_caption_refs, check_key_sections]


def check(data):
    blocks = data["blocks"]
    results = [fn(blocks) for fn in RULES]
    for r in results:
        r["passed"] = not r["issues"]
    return {"meta": data["meta"], "rules": results,
            "passed": sum(1 for r in results if r["passed"]),
            "total": len(results)}


def print_report(report):
    print("检测 %d 条规则，通过 %d 条" % (report["total"], report["passed"]))
    for r in report["rules"]:
        hits = ("（检查 %d 处）" % r["hits"]) if "hits" in r else ""
        print("  %s %s %s%s" % (r["id"], "通过" if r["passed"] else "未通过",
                               r["name"], hits))
        for x in r["issues"]:
            print("      第 %d 块 %s：%s" % (x["block_index"], x["note"], x["text"]))


def selftest():
    good = [
        {"type": "paragraph", "text": "摘要 本文讨论文档结构解析。"},
        {"type": "paragraph", "text": "关键词 结构化解析；格式检测"},
        {"type": "heading", "level": 1, "style": "Heading1", "text": "1 引言"},
        {"type": "heading", "level": 2, "style": "Heading2", "text": "1.1 背景"},
        {"type": "paragraph", "text": "如图1所示，结构清晰。"},
        {"type": "paragraph", "text": "图1 文档结构示意"},
        {"type": "heading", "level": 1, "style": "Heading1", "text": "2 方法"},
        {"type": "heading", "level": 2, "style": "Heading2", "text": "2.1 步骤"},
        {"type": "heading", "level": 1, "style": "Heading1", "text": "3 参考文献"},
        {"type": "paragraph", "text": "[1] 文献一。"},
        {"type": "paragraph", "text": "[2] 文献二。"},
    ]
    bad = [
        {"type": "paragraph", "text": "摘要 缺关键词的样本。"},
        {"type": "heading", "level": 1, "style": "Heading1", "text": "1 引言"},
        {"type": "heading", "level": 3, "style": "Heading3", "text": "1.1.1 跳级"},
        {"type": "heading", "level": 2, "style": "Heading2", "text": "3 编号跳跃"},
        {"type": "paragraph", "text": "见图2，未定义题注。"},
        {"type": "paragraph", "text": "图1 题注编号不连续"},
        {"type": "paragraph", "text": "[2] 文献跳号。"},
    ]
    with tempfile.TemporaryDirectory() as d:
        gp = os.path.join(d, "good.docx")
        bp = os.path.join(d, "bad.docx")
        build_docx(gp, good)
        build_docx(bp, bad)
        greport = check(parse_docx(gp))
        breport = check(parse_docx(bp))
    print("=== 规范样本 ===")
    print_report(greport)
    print("\n=== 问题样本 ===")
    print_report(breport)
    gfail = [r["id"] for r in greport["rules"] if not r["passed"]]
    bfail = [r["id"] for r in breport["rules"] if not r["passed"]]
    print("\n规范样本未通过：%s" % (gfail or "无"))
    print("问题样本命中规则：%s" % ",".join(bfail))
    assert not gfail, "规范样本不应有规则未通过"
    assert "F1" in bfail and "F4" in bfail and "F6" in bfail, "问题样本规则未命中"
    print("自测通过")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("docx", nargs="?", help="要检测的 docx 路径")
    ap.add_argument("-o", "--out", help="JSON 报告输出路径")
    ap.add_argument("--selftest", action="store_true", help="内置样本验证规则命中")
    args = ap.parse_args()
    if args.selftest:
        selftest()
        return
    if not args.docx:
        ap.error("请给 docx 路径，或用 --selftest")
    report = check(parse_docx(args.docx))
    print_report(report)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
        print("报告已写出：%s" % args.out)
    if report["passed"] != report["total"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
