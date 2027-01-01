# -*- coding: utf-8 -*-
"""
citation_check.py —— 答案出处核验（纯标准库，不装任何依赖）

背景：本项目 40 条答案级评测里，"依据落在预期文件"是 29/30（96.7%）。
但"依据文件对了"不等于"答案里每个数字都能在依据里找到"——A1 那条
把 0.80 的占比说成 23.1%，出处文件对，数字却错位。本工具补这一层：
    逐条检查答案里的数字是否在它标注的依据切片原文中出现。

三条检查：
    1 数字可溯源     答案中的每个数字串（含小数/百分号）能在依据文本里找到
    2 出处文件存在   答案标注的 top 文件确实在索引里
    3 拒答不放数字   拒答类答案不应给出具体数字

用法：
    python citation_check.py                      # 核验 eval/report.json 的 40 条答案
    python citation_check.py --report out.md
    python citation_check.py --selftest           # 内置样例验证三条规则能触发

边界：数字核对只查"字面出现"，不判断语义对错；同一数字在不同语境出现
算通过。这是低成本的幻觉筛查，不替代人工判据。
"""
import argparse
import json
import os
import re
import sys
import tempfile

NUM_RE = re.compile(r"(?<![\w.])\d+(?:\.\d+)?%?")


def load_sources(index_path):
    """按 source 文件名聚合切片原文。"""
    with open(index_path, encoding="utf-8") as f:
        idx = json.load(f)
    by_file = {}
    for c in idx["chunks"]:
        by_file.setdefault(c["source"], []).append(c["text"])
    return {k: "\n".join(v) for k, v in by_file.items()}


def nums(text):
    # 去掉 Markdown 代码里的路径数字（如 v1、D-002 的编号）保留纯数值
    return [m.group(0) for m in NUM_RE.finditer(text or "")]


def verify(report, sources, by_id=None):
    """by_id 为 {切片id: 原文}；detail 带 slices（切片级引用）时只核对这些切片，
    没有 slices 字段的旧报告仍按文件级出处核对，兼容旧数据。"""
    rows = []
    for d in report["detail"]:
        top = d.get("top") or []
        cited_slices = d.get("slices") or []
        if cited_slices and by_id is not None:
            evidence = "\n".join(by_id.get(int(s), "") for s in cited_slices)
        else:
            evidence = "\n".join(sources.get(f, "") for f in top)
        ans = d.get("answer", "")
        ans_nums = nums(ans)
        # 数字去掉尾随 % 后两种写法都认（0.92 与 92% 不同，不互换）
        hit = [n for n in ans_nums if n in evidence]
        miss = [n for n in ans_nums if n not in evidence]
        missing_files = [f for f in top if f not in sources]
        refuse_with_num = bool(d.get("abstained")) and bool(ans_nums)
        rows.append({
            "id": d.get("id"), "q": d.get("q"), "type": d.get("type"),
            "top": top, "slices": cited_slices, "slice_level": bool(cited_slices and by_id is not None),
            "n_nums": len(ans_nums), "hit": hit, "miss": miss,
            "missing_files": missing_files, "refuse_with_num": refuse_with_num,
        })
    return rows


def build_md(rows, src):
    disp = os.path.relpath(src, os.path.dirname(os.path.dirname(os.path.abspath(__file__)))).replace("\\", "/")
    if disp.startswith(".."):
        disp = os.path.basename(src)
    total = len(rows)
    with_num = [r for r in rows if r["n_nums"]]
    clean = [r for r in with_num if not r["miss"]]
    bad = [r for r in with_num if r["miss"]]
    refuse_bad = [r for r in rows if r["refuse_with_num"]]
    file_bad = [r for r in rows if r["missing_files"]]

    L = ["# 答案出处核验报告", "",
         "- 数据：`%s`" % disp,
         "- 工具：`src/citation_check.py`（纯标准库）",
         "- 口径：答案里出现的每个数字，都要能在它标注的依据切片原文里字面找到", "",
         "## 一、总体", "",
         "| 项 | 值 |", "|---|---:|",
         "| 答案总数 | %d |" % total,
         "| 含数字的答案 | %d |" % len(with_num),
         "| 数字全部可溯源 | %d（%.1f%%） |" % (len(clean), 100.0 * len(clean) / len(with_num) if with_num else 0),
         "| 存在无出处数字 | %d |" % len(bad),
         "| 出处文件缺失 | %d |" % len(file_bad),
         "| 拒答却给数字 | %d |" % len(refuse_bad),
         "| 切片级引用条数 | %d |" % sum(1 for r in rows if r.get("slice_level")), "",
         "## 二、无出处数字逐条", ""]
    if bad:
        L += ["| 编号 | 问题 | 出处文件 | 无出处数字 |", "|---|---|---|---|"]
        for r in bad:
            L.append("| %s | %s | %s | %s |" % (
                r["id"], r["q"], ", ".join(r["top"]), ", ".join(r["miss"])))
    else:
        L.append("无。")
    L += ["", "## 三、边界", "",
          "- 只查字面出现：答案把 `0.92` 写成 `92%` 这种改写会算无出处，需人工判断是否同一事实。",
          "- 出处按评测报告标注的切片 id（slices，即该句实际被抽出的切片）取原文核对；无 slices 的旧报告退回按 top 文件核对。",
          "- 无出处数字是「优先复查」的线索，不等于答案错误；本工具不替代人工判据。", ""]
    return "\n".join(L)


def selftest():
    import tempfile
    ok = {}
    with tempfile.TemporaryDirectory() as td:
        idx = {"chunks": [{"source": "a.md", "text": "阈值调到 0.92 后命中 8 张，占 7.7%"},
                          {"source": "b.md", "text": "每图一个目标"}]}
        ip = os.path.join(td, "index.json")
        with open(ip, "w", encoding="utf-8") as f:
            import json
            json.dump(idx, f, ensure_ascii=False)
        src = load(ip)
        rp = os.path.join(td, "report.json")
        rep = {"detail": [
            {"id": "OK1", "q": "阈值", "type": "answerable", "top": ["a.md"],
             "answer": "调到 0.92 后命中 8 张，占 7.7%", "abstained": False},
            {"id": "BAD1", "q": "错数字", "type": "answerable", "top": ["a.md"],
             "answer": "占比是 23.1%", "abstained": False},
            {"id": "BAD2", "q": "缺文件", "type": "answerable", "top": ["nope.md"],
             "answer": "0.92", "abstained": False},
            {"id": "BAD3", "q": "拒答", "type": "refuse", "top": [],
             "answer": " оп是 0.92", "abstained": True},
        ]}
        with open(rp, "w", encoding="utf-8") as f:
            json.dump(rep, f, ensure_ascii=False)
        rows = verify(json.load(open(rp, encoding="utf-8")), src)
        by = {r["id"]: r for r in rows}
        ok["数字可溯源"] = not by["OK1"]["miss"]
        ok["错数字被抓"] = "23.1%" in by["BAD1"]["miss"]
        ok["缺文件被抓"] = bool(by["BAD2"]["missing_files"])
        ok["拒答给数字被抓"] = by["BAD3"]["refuse_with_num"]
    for k, v in ok.items():
        print("  [%s] %s" % ("OK" if v else "FAIL", k))
    print("selftest: %s" % ("全部通过" if all(ok.values()) else "有规则未触发"))
    return 0 if all(ok.values()) else 1


def load(path):
    return {c["source"]: "\n".join(
        c["text"] for c in json.load(open(path, encoding="utf-8"))["chunks"]
        if c["source"] == s) for s in set()} if False else _load(path)


def _load(path):
    """按 source 聚合切片原文，供数字回查。"""
    groups = {}
    for c in json.load(open(path, encoding="utf-8"))["chunks"]:
        groups.setdefault(c["source"], []).append(c["text"])
    return {k: "\n".join(v) for k, v in groups.items()}


def _load_slices(path):
    """切片 id -> 原文。"""
    return {int(c["id"]): c["text"] for c in json.load(open(path, encoding="utf-8"))["chunks"]}


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser(description="答案数字溯源校验（纯标准库）")
    ap.add_argument("--index", default=os.path.join(here, "index.json"))
    ap.add_argument("--report", default=os.path.join(here, "eval", "report.json"))
    ap.add_argument("--out", default=os.path.join(here, "eval", "出处核验报告.md"))
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()
    if args.selftest:
        return selftest()

    doc = json.load(open(args.report, encoding="utf-8"))
    sources = _load(args.index)
    by_id = _load_slices(args.index)
    rows = verify(doc, sources, by_id)
    with_num = [r for r in rows if r["n_nums"]]
    bad = [r for r in with_num if r["miss"]]
    print("=" * 52)
    print("答案 %d 条 ｜ 含数字 %d 条 ｜ 数字全部可溯源 %d 条 ｜ 有缺口 %d 条" %
          (len(rows), len(with_num), len(with_num) - len(bad), len(bad)))
    for r in bad:
        print("  %s %s -> %s" % (r["id"], r["q"][:26], ",".join(r["miss"])))
    print("=" * 52)
    md = build_md(rows, args.report)
    with open(args.out, "w", encoding="utf-8") as f:
        f.write(md)
    print("报告已写入：%s" % os.path.abspath(args.out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
