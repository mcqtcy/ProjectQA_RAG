# -*- coding: utf-8 -*-
"""Markdown 文档质检：python doc_lint.py [目录] [--links] [--selftest]

用于批量检查知识库入库前的文档质量。检查项：

  结构类（默认开启）
    R1 标题跳级        一级标题下直接出现三级标题，目录树会断
    R2 代码围栏未闭合  奇数个 ``` ，其后内容全部被当成代码
    R3 表格列数不一致  同一张表内某行列数与表头不同，渲染会错位
    R4 表格缺分隔行    表头下一行不是 |---| ，整张表不渲染
    R5 空标题          只有 # 号没有标题文字的标题，锚点为空
    R6 标题重名        同一文件同一层级出现同名标题，链接指向有歧义
    R7 序号跳号        同一层级的「一、二、四」中间缺项，或 1、2、4

  链接类（--links 开启）
    R8 相对链接断开    指向的本地文件不存在
       说明：扁平化拷贝语料后相对路径会失效，需在原始仓库根目录运行，
       否则报的断链是拷贝造成的，不是文档本身的问题。

输出：逐条问题 + 行号，末行汇总。有问题时退出码 1，可直接接 CI。

仅用标准库，未引入 markdown 解析器：本脚本要检查的正是原始文本的结构，
经过解析器后这些信息会丢失。
"""
import os
import re
import sys
import tempfile

sys.stdout.reconfigure(encoding="utf-8")

CN_NUM = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7,
          "八": 8, "九": 9, "十": 10, "十一": 11, "十二": 12}

HEAD_RE = re.compile(r"^(#{1,6})\s*(.*)$")
FENCE_RE = re.compile(r"^\s*(```|~~~)")
ROW_RE = re.compile(r"^\s*\|.*\|\s*$")
SEP_RE = re.compile(r"^\s*\|[\s:|-]+\|\s*$")
ESCAPED_PIPE = re.compile(r"\\\|")


def count_cells(row):
    """表格行按未转义的 | 统计列数；\\| 是单元格内的竖线，不算分隔。"""
    return len(ESCAPED_PIPE.sub("", row).split("|")) - 2
LINK_RE = re.compile(r"\[[^\]]*\]\(([^)]+)\)")
CN_HEAD_RE = re.compile(r"^([一二三四五六七八九十]{1,3})、")
AR_HEAD_RE = re.compile(r"^(\d+)\.\s")


def strip_fence(lines):
    """标记每行是否在代码围栏内，围栏内的行不参与结构检查。"""
    inside = [False] * len(lines)
    open_fence = None
    for i, ln in enumerate(lines):
        m = FENCE_RE.match(ln)
        if m:
            inside[i] = True
            if open_fence is None:
                open_fence = m.group(1)
            elif open_fence == m.group(1):
                open_fence = None
            continue
        inside[i] = open_fence is not None
    return inside, open_fence


def lint_text(text, path="", check_links=False):
    lines = text.split("\n")
    inside, unclosed = strip_fence(lines)
    issues = []  # (规则, 行号, 说明)

    # R2 代码围栏
    if unclosed:
        issues.append(("R2", 0, "代码围栏 %s 未闭合，其后内容会被当成代码" % unclosed))

    # 标题相关：R1 跳级 / R5 空标题 / R6 重名 / R7 序号
    prev_level = 0
    seen = {}
    for i, ln in enumerate(lines):
        if inside[i]:
            continue
        m = HEAD_RE.match(ln)
        if not m:
            continue
        level, title = len(m.group(1)), m.group(2).strip()
        lineno = i + 1
        if not title:
            issues.append(("R5", lineno, "空标题（只有 %d 个 #）" % level))
            continue
        if prev_level and level - prev_level > 1:
            issues.append(("R1", lineno, "标题跳级 %d→%d：%s" % (prev_level, level, title)))
        prev_level = level
        key = (level, title)
        if key in seen:
            issues.append(("R6", lineno, "标题重名（首次在第 %d 行）：%s" % (seen[key], title)))
        else:
            seen[key] = lineno

    # R7 序号跳号：按层级分组检查连续编号
    groups = {}
    cur_level = 0
    for i, ln in enumerate(lines):
        if inside[i]:
            continue
        m = HEAD_RE.match(ln)
        if not m:
            continue
        level, title = len(m.group(1)), m.group(2).strip()
        cn = CN_HEAD_RE.match(title)
        ar = AR_HEAD_RE.match(title)
        if cn and cn.group(1) in CN_NUM:
            num, kind = CN_NUM[cn.group(1)], "cn"
        elif ar:
            num, kind = int(ar.group(1)), "ar"
        else:
            groups.pop(level, None)
            continue
        st = groups.get(level)
        if st and st["kind"] == kind:
            if num != st["last"] + 1 and num > st["last"]:
                issues.append(("R7", i + 1,
                               "序号跳号：%s → %s" % (st["last"], num)))
        groups[level] = {"kind": kind, "last": num}

    # R3 列数不一致 / R4 缺分隔行
    tbl_start = None
    tbl_cols = 0
    tbl_has_sep = False
    for i, ln in enumerate(lines + [""]):
        in_code = inside[i] if i < len(lines) else False
        is_row = (not in_code) and ROW_RE.match(ln)
        if not is_row:
            if tbl_start is not None and not tbl_has_sep:
                issues.append(("R4", tbl_start,
                               "表格 %d 列，表头下一行不是分隔行 |---|，整表不渲染" % tbl_cols))
            tbl_start = None
            continue
        cols = count_cells(ln)
        if tbl_start is None:
            tbl_start, tbl_cols, tbl_has_sep = i + 1, cols, False
            continue
        if i == tbl_start:  # 表头后的第一行
            if SEP_RE.match(ln):
                tbl_has_sep = True
                continue
            issues.append(("R4", tbl_start, "表格 %d 列，缺分隔行 |---|" % tbl_cols))
            tbl_has_sep = True  # 只报一次
        if cols != tbl_cols:
            issues.append(("R3", i + 1, "表格列数 %d，表头是 %d 列" % (cols, tbl_cols)))
    if tbl_start is not None and not tbl_has_sep:
        issues.append(("R4", tbl_start, "表格 %d 列，缺分隔行 |---|" % tbl_cols))

    # R8 相对链接（可选）
    if check_links and path:
        base = os.path.dirname(os.path.abspath(path))
        for i, ln in enumerate(lines):
            if inside[i]:
                continue
            for target in LINK_RE.findall(ln):
                t = target.split("#")[0].strip()
                if not t or re.match(r"^[a-z]+://", t) or t.startswith("mailto:"):
                    continue
                if not os.path.exists(os.path.join(base, t)):
                    issues.append(("R8", i + 1, "相对链接断开：%s" % t))

    issues.sort(key=lambda x: (x[1], x[0]))
    return issues


SELFTEST_BAD = """# 坏样例

### 一、跳级的标题

正文。

## 二、表格问题

| 列一 | 列二 |
| a | b |

| 列一 | 列二 |
| --- | --- |
| 1 | 2 | 3 |

```
未闭合的代码块
"""

SELFTEST_BAD2 = """# 坏样例二

## 一、第一节

内容。

## 三、跳号的小节

内容。

## 一、第一节

内容。

##
"""


def selftest():
    expect = {
        "R1": "标题跳级", "R2": "围栏未闭合", "R3": "列数", "R4": "分隔行",
        "R6": "重名", "R7": "跳号",
    }
    found = {}
    for name, bad in (("样例一", SELFTEST_BAD), ("样例二", SELFTEST_BAD2)):
        for rule, line, msg in lint_text(bad):
            found.setdefault(rule, []).append("%s L%d %s" % (name, line, msg))
    print("自测：对内置坏样例执行全部规则")
    ok = True
    for rule, desc in sorted(expect.items()):
        hits = found.get(rule, [])
        mark = "命中" if hits else "未命中"
        print("  %s %-4s %-10s %d 处" % (mark, rule, desc, len(hits)))
        if not hits:
            ok = False
    # 反向验证：语料里的正常文档不应被误报
    print("\n反向验证：正常文档不报错")
    clean = ("# 标题\n\n## 一、小节\n\n正常段落。\n\n"
             "| a | b |\n| --- | --- |\n| 1 | 2 |\n"
             "| `\\|---\\|` | 转义竖线不算列 |\n\n"
             "```py\nx = 1\n```\n")
    clean_issues = lint_text(clean)
    if clean_issues:
        ok = False
        print("  误报 %d 处：%s" % (len(clean_issues), clean_issues))
    else:
        print("  无误报（含单元格内转义竖线 \\| 的情形）")
    print("\n自测结果：" + ("全部规则可用" if ok else "存在未命中的规则"))
    return 0 if ok else 1


def main(argv):
    if "--selftest" in argv:
        return selftest()

    check_links = "--links" in argv
    recursive = "-r" in argv or "--recursive" in argv
    args = [a for a in argv[1:] if not a.startswith("--") and a != "-r"]
    root = args[0] if args else "corpus"
    if not os.path.isdir(root):
        print("目录不存在：%s" % root)
        return 2

    skip = {".git", "__pycache__", "node_modules", ".idea", "target", "venv", ".venv"}
    pairs = []
    if recursive:
        for base, dirs, names in os.walk(root):
            dirs[:] = sorted(d for d in dirs if d not in skip)
            for n in sorted(names):
                if n.lower().endswith((".md", ".markdown")):
                    pairs.append((os.path.relpath(os.path.join(base, n), root),
                                  os.path.join(base, n)))
    else:
        for n in sorted(os.listdir(root)):
            if n.lower().endswith((".md", ".markdown")):
                pairs.append((n, os.path.join(root, n)))
    if not pairs:
        print("目录下没有 .md 文件：%s" % root)
        return 2

    total = 0
    by_rule = {}
    print("检查目录：%s（%d 份文档%s）" % (os.path.abspath(root), len(pairs),
                                     "，含子目录" if recursive else ""))
    if check_links:
        print("已开启相对链接检查：需在文档真实所在目录运行，扁平化副本会因路径失效而误报")
    print()
    for label, path in pairs:
        with open(path, encoding="utf-8") as f:
            text = f.read()
        issues = lint_text(text, path, check_links)
        if not issues:
            print("  %-36s 通过" % label)
            continue
        print("  %-36s %d 处问题" % (label, len(issues)))
        for rule, line, msg in issues:
            by_rule[rule] = by_rule.get(rule, 0) + 1
            total += 1
            where = "L%-4d" % line if line else "文件级"
            print("      %s %s %s" % (rule, where, msg))

    print("\n汇总：%d 份文档，%d 处问题" % (len(pairs), total))
    if by_rule:
        desc = {"R1": "标题跳级", "R2": "围栏未闭合", "R3": "表格列数", "R4": "缺分隔行",
                "R5": "空标题", "R6": "标题重名", "R7": "序号跳号", "R8": "断链"}
        print("按规则：" + "，".join("%s %s %d" % (k, desc.get(k, ""), v)
                                     for k, v in sorted(by_rule.items())))
    return 1 if total else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
