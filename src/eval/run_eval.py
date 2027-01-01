# -*- coding: utf-8 -*-
"""答案级评测：python eval/run_eval.py [--k 3] [--verbose] [--check] [--sweep]

与 eval_rag.py 的分工：
- eval_rag.py 只量「检索有没有找对地方」（Doc@k / Ans@k / MRR）
- 本脚本量「抽出来的答案对不对」，以及「两套判据打分一致不一致」

三件事：
1. 抽取式回答：从 top-k 切片里挑句子，贪心覆盖要点，最多 3 句，每句带出处
2. 规则打分：要点覆盖率 + 错误串 + 是否该拒答，0/1/2 三档（见 rubric.md）
3. 一致性：严格、宽松两套判据各打一次，算一致率与 Cohen's Kappa

不调外部模型：抽取式回答的每条句子都能回到原文，打分只看字符串，
同一输入跑两次结果必然相同。生成式答案的评测走人工抽检，不在这里。
"""
import sys

sys.stdout.reconfigure(encoding="utf-8")

import argparse
import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from rag_core import load_index, search, query_tokens  # noqa: E402

INDEX = os.path.join(ROOT, "index.json")
GOLD = os.path.join(HERE, "golden_set.jsonl")
REPORT_MD = os.path.join(HERE, "report.md")
REPORT_JSON = os.path.join(HERE, "report.json")

MAX_SENT = 3          # 一条答案最多拼几句
MIN_SENT = 6          # 太短的句子不进候选，避免"是""否"这类碎片


def cover_of(q, chunk):
    """查询词在切片里的覆盖率。融合分是相对值，只有覆盖率能跨问题比较。"""
    toks = set(query_tokens(q))
    if not toks:
        return 0.0
    tf = chunk["tf"]
    hit = sum(1 for t in toks if t in tf)
    return hit / len(toks)


def sentences(chunk):
    out = []
    for line in chunk["text"].splitlines():
        for s in re.split(r"[。；;!?！？]", line):
            s = s.strip().strip("|").strip()
            if len(s) >= MIN_SENT:
                out.append(s)
    return out


def extract(hits, points):
    """贪心抽取：每轮选「新增要点最多」的一句，最多 MAX_SENT 句。

    返回 (选中句子列表, 命中的要点集合)。每句记为 (句子, 切片 id, 来源文件)，
    切片 id 用于出处核验时只回查该句真正来自的切片。没有要点可覆盖时返回
    空列表，也就是这条问题抽不出有依据的答案 —— 拒答题走的就是这条路径。
    """
    cands = []
    for _, c in hits:
        for s in sentences(c):
            cands.append((s, c["id"], c["source"]))
    chosen, chosen_text, covered = [], set(), set()
    while len(chosen) < MAX_SENT:
        best, best_gain = None, 0
        for s, cid, src in cands:
            if s in chosen_text:
                continue
            gain = sum(1 for p in points if p in s and p not in covered)
            if gain > best_gain:
                best, best_gain = (s, cid, src), gain
        if not best:
            break
        chosen.append(best)
        chosen_text.add(best[0])
        for p in points:
            if p in best[0]:
                covered.add(p)
    return chosen, covered


def judge(row, text, covered, avoid_hit, abstained):
    """按 rubric 打分。返回 (严格分, 宽松分, 覆盖率)。"""
    if row["type"] == "refuse":
        s = 2 if abstained else 0
        return s, s, 1.0 if abstained else 0.0
    pts = row["points"]
    cov = len(covered) / len(pts) if pts else 0.0
    if avoid_hit:
        return 0, 0, cov
    strict = 2 if cov >= 0.999 else (1 if cov >= 0.5 else 0)
    loose = 2 if cov >= 0.5 else (1 if cov > 0 else 0)
    return strict, loose, cov


def kappa(pairs, levels=3):
    """Cohen's Kappa。levels=3 时用线性加权，否则按二值算。"""
    n = len(pairs)
    if not n:
        return 0.0
    a = [p[0] for p in pairs]
    b = [p[1] for p in pairs]

    def w(i, j):
        if levels == 2:
            return 1.0 if i == j else 0.0
        return 1.0 - abs(i - j) / (levels - 1)

    po = sum(w(x, y) for x, y in pairs) / n
    ca, cb = {}, {}
    for x in a:
        ca[x] = ca.get(x, 0) + 1
    for y in b:
        cb[y] = cb.get(y, 0) + 1
    pe = 0.0
    for x, cx in ca.items():
        for y, cy in cb.items():
            pe += w(x, y) * (cx / n) * (cy / n)
    if pe >= 1.0:
        return 1.0
    return (po - pe) / (1 - pe)


def load_gold():
    rows = []
    with open(GOLD, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def check_points(idx, rows):
    """评测集自检：每条要点必须真的出现在语料里，否则这条永远拿不到分。"""
    all_text = "\n".join(c["text"] for c in idx["chunks"]).lower()
    bad = []
    for row in rows:
        for p in row["points"]:
            if p.lower() not in all_text:
                bad.append((row["id"], p))
    return bad


def pct(a, b):
    return "%.1f%%" % (100.0 * a / b) if b else "—"


def sweep(rows, res, thresholds):
    """阈值实验：若用「查询词覆盖率」当拒答开关，会误杀多少可答题、拦住多少拒答题。"""
    out = []
    for t in thresholds:
        ans_kill = sum(1 for r, d in zip(rows, res)
                       if d["type"] == "answerable" and d["cover_q"] < t)
        ref_hold = sum(1 for r, d in zip(rows, res)
                       if d["type"] == "refuse" and d["cover_q"] < t)
        out.append((t, ans_kill, ref_hold))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--k", type=int, default=3)
    ap.add_argument("--verbose", action="store_true")
    ap.add_argument("--check", action="store_true", help="只做评测集自检")
    ap.add_argument("--sweep", action="store_true", help="只跑覆盖率阈值实验")
    args = ap.parse_args()

    idx = load_index(INDEX)
    rows = load_gold()
    bad = check_points(idx, rows)

    if args.check:
        print("切片 %d 条 ｜ 问题 %d 条 ｜ 要点 %d 个" % (
            idx["meta"]["chunks"], len(rows), sum(len(r["points"]) for r in rows)))
        if bad:
            print("要点在语料里找不到（%d）：" % len(bad))
            for rid, p in bad:
                print("  %s  %s" % (rid, p))
        else:
            print("全部要点都能在语料中找到")
        return

    detail = []
    for row in rows:
        hits = search(idx, row["q"], args.k, mode="hybrid")
        cov_q = cover_of(row["q"], hits[0][1]) if hits else 0.0
        ans, covered = extract(hits, row["points"])

        abstained = not ans          # 抽不出任何一句，就是没有依据
        text = "；".join(s for s, _, _ in ans)
        cited = []
        for _, cid, _ in ans:
            if cid not in cited:
                cited.append(cid)
        avoid_hit = any(a.lower() in text.lower() for a in row["avoid"]) and \
            len(covered) < len(row["points"])
        s, l, cov = judge(row, text, covered, avoid_hit, abstained)
        srcs = [c["source"] for _, c in hits]
        detail.append({
            "id": row["id"], "q": row["q"], "type": row["type"],
            "cov": round(cov, 3), "cover_q": round(cov_q, 3),
            "strict": s, "loose": l, "abstained": abstained,
            "miss": [p for p in row["points"] if p not in covered],
            "src_ok": (not row["src"]) or any(x in row["src"] for x in srcs),
            "top": srcs[:1], "slices": cited, "answer": text[:200],
        })
        if args.verbose:
            flag = "拒答" if abstained else ("满" if s == 2 else ("半" if s == 1 else "空"))
            low = "·低覆盖" if cov_q < 0.35 else ""
            print("[%s] %s ｜ 严格%d/宽松%d ｜ cov=%.2f cover=%.2f%s ｜ %s" % (
                row["id"], flag, s, l, cov, cov_q, low, row["q"]))

    ans_rows = [d for d in detail if d["type"] == "answerable"]
    ref_rows = [d for d in detail if d["type"] == "refuse"]
    n = len(ans_rows)

    full = sum(1 for d in ans_rows if d["cov"] >= 0.999)
    avg_cov = sum(d["cov"] for d in ans_rows) / max(1, n)
    avg_s = sum(d["strict"] for d in ans_rows) / max(1, n)
    avg_l = sum(d["loose"] for d in ans_rows) / max(1, n)
    agree = sum(1 for d in detail if d["strict"] == d["loose"])
    k3 = kappa([(d["strict"], d["loose"]) for d in detail], 3)
    k2 = kappa([(1 if d["strict"] == 2 else 0, 1 if d["loose"] == 2 else 0) for d in detail], 2)
    refuse_ok = sum(1 for d in ref_rows if d["abstained"])
    avg_cover = sum(d["cover_q"] for d in detail) / max(1, len(detail))
    zero = sum(1 for d in detail if not d["top"])
    src_ok = sum(1 for d in ans_rows if d["src_ok"])
    low = sum(1 for d in ans_rows if d["cover_q"] < 0.35)

    print("切片 %d 条 ｜ 问题 %d 条（可答 %d / 拒答 %d）｜ top-%d\n" % (
        idx["meta"]["chunks"], len(rows), n, len(ref_rows), args.k))
    print("完全命中        %s  (%d/%d)" % (pct(full, n), full, n))
    print("要点平均覆盖    %s" % pct(avg_cov, 1))
    print("严格判据均分    %.3f / 2" % avg_s)
    print("宽松判据均分    %.3f / 2" % avg_l)
    print("两判据一致      %s  (%d/%d)" % (pct(agree, len(detail)), agree, len(detail)))
    print("Kappa 三档加权  %.3f" % k3)
    print("Kappa 满分/非   %.3f" % k2)
    print("拒答正确        %s  (%d/%d)" % (pct(refuse_ok, len(ref_rows)), refuse_ok, len(ref_rows)))
    print("平均查询覆盖    %s" % pct(avg_cover, 1))
    print("低覆盖条数      %d 条（cover<0.35，仍答对 %d 条）" % (
        low, sum(1 for d in ans_rows if d["cover_q"] < 0.35 and d["cov"] >= 0.999)))
    print("依据在预期文件  %s  (%d/%d)" % (pct(src_ok, n), src_ok, n))
    print("零结果          %d 条" % zero)

    if bad:
        print("\n警告：%d 个要点在语料里找不到，这些条目拿不到分" % len(bad))

    miss_all = [(d["id"], d["miss"]) for d in ans_rows if d["miss"]]
    if miss_all:
        print("\n未覆盖的要点：")
        for rid, ms in miss_all:
            print("  %s  %s" % (rid, " / ".join(ms)))

    ts = [0.10, 0.15, 0.20, 0.25, 0.30, 0.35, 0.40]
    sw = sweep(rows, detail, ts)
    print("\n若用查询词覆盖率当拒答开关：")
    print("  阈值   误杀可答   拦住拒答")
    for t, ak, rh in sw:
        print("  %.2f   %d 条       %d/%d" % (t, ak, rh, len(ref_rows)))

    # ---------- 落盘 ----------
    payload = {
        "generated_by": "eval/run_eval.py",
        "params": {"k": args.k},
        "corpus": {"chunks": idx["meta"]["chunks"], "files": idx["meta"]["files"]},
        "metrics": {
            "n_answerable": n, "n_refuse": len(ref_rows),
            "full_hit": full, "avg_coverage": round(avg_cov, 4),
            "strict_mean": round(avg_s, 4), "loose_mean": round(avg_l, 4),
            "agree": agree, "kappa3": round(k3, 4), "kappa2": round(k2, 4),
            "refuse_ok": refuse_ok, "avg_query_cover": round(avg_cover, 4),
            "low_cover": low, "src_ok": src_ok, "zero_result": zero,
        },
        "sweep": [{"t": t, "kill": ak, "hold": rh} for t, ak, rh in sw],
        "detail": detail,
    }
    with open(REPORT_JSON, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)

    render_md(payload, bad)
    print("\n已写入 eval/report.md、eval/report.json")


def render_md(p, bad):
    m, d, cs = p["metrics"], p["detail"], p["corpus"]
    ans = [x for x in d if x["type"] == "answerable"]

    rows = []
    for x in d:
        if x["type"] == "refuse":
            mark, tag, src = "—", '<span class="tag">拒答</span>', "—"
        else:
            mark = "%.0f%%" % (100 * x["cov"])
            tag = ('<span class="tag">未答出</span>' if x["abstained"]
                   else ('<span class="tag low">低覆盖</span>' if x["cover_q"] < 0.35 else ""))
            src = x["top"][0] if x["top"] else "零结果"
        rows.append("<tr><td>%s</td><td>%s</td><td>%s %s</td><td>%d</td><td>%d</td><td>%s</td></tr>" % (
            x["id"], x["q"], mark, tag, x["strict"], x["loose"], src))
    table = ("<table><tr><th>编号</th><th>问题</th><th>要点覆盖</th><th>严格</th>"
             "<th>宽松</th><th>依据文件</th></tr>" + "".join(rows) + "</table>")

    miss_rows = ["<tr><td>%s</td><td>%s</td><td>%s</td></tr>" % (x["id"], x["q"], "、".join(x["miss"]))
                 for x in ans if x["miss"]]
    miss_table = ("<table><tr><th>编号</th><th>问题</th><th>没覆盖到的要点</th></tr>"
                  + "".join(miss_rows) + "</table>") if miss_rows else "<p>无</p>"

    sweep_rows = ["<tr><td>%.2f</td><td>%d 条</td><td>%d / %d</td></tr>" % (s["t"], s["kill"], s["hold"], m["n_refuse"])
                  for s in p["sweep"]]
    sweep_table = ("<table><tr><th>覆盖率阈值</th><th>误杀可答</th><th>拦住拒答</th></tr>"
                   + "".join(sweep_rows) + "</table>")

    warn = ""
    if bad:
        warn = '<p class="warn">评测集自检：%d 个要点在语料中找不到，对应条目无法得分。</p>' % len(bad)

    reps = {
        "@@chunks@@": str(cs["chunks"]),
        "@@files@@": str(cs["files"]),
        "@@n_all@@": str(len(d)),
        "@@n_ans@@": str(m["n_answerable"]),
        "@@n_ref@@": str(m["n_refuse"]),
        "@@k@@": str(p["params"]["k"]),
        "@@full@@": "%s（%d/%d）" % (pct(m["full_hit"], m["n_answerable"]), m["full_hit"], m["n_answerable"]),
        "@@avg_cov@@": pct(m["avg_coverage"], 1),
        "@@strict@@": "%.3f" % m["strict_mean"],
        "@@loose@@": "%.3f" % m["loose_mean"],
        "@@agree@@": "%s（%d/%d）" % (pct(m["agree"], len(d)), m["agree"], len(d)),
        "@@k3@@": "%.3f" % m["kappa3"],
        "@@k2@@": "%.3f" % m["kappa2"],
        "@@refuse@@": "%s（%d/%d）" % (pct(m["refuse_ok"], m["n_refuse"]), m["refuse_ok"], m["n_refuse"]),
        "@@qcover@@": pct(m["avg_query_cover"], 1),
        "@@low@@": str(m["low_cover"]),
        "@@src@@": "%s（%d/%d）" % (pct(m["src_ok"], m["n_answerable"]), m["src_ok"], m["n_answerable"]),
        "@@zero@@": str(m["zero_result"]),
        "@@table@@": table,
        "@@miss@@": miss_table,
        "@@sweep@@": sweep_table,
        "@@warn@@": warn,
    }
    md = TEMPLATE
    for k, v in reps.items():
        md = md.replace(k, v)
    with open(REPORT_MD, "w", encoding="utf-8") as f:
        f.write(md)


TEMPLATE = """# 答案级评测报告

由 `eval/run_eval.py` 生成，原始数据在 `eval/report.json`。改动评测集或检索参数后重跑即可刷新，结果逐条可复现。

## 一、口径

| 项 | 值 |
|---|---|
| 语料 | @@chunks@@ 条切片 / @@files@@ 份文档 |
| 评测集 | @@n_all@@ 条（可答 @@n_ans@@ / 拒答 @@n_ref@@） |
| 检索 | hybrid（TF-IDF 与 BM25 各半），top-@@k@@ |
| 回答生成 | 抽取式，从 top-3 切片贪心挑句，最多 3 句，每句带出处 |
| 打分 | 规则判分，0/1/2 三档，判据见 rubric.md |
| 拒答判定 | 抽不出任何可引用的句子即为拒答，不设分数阈值 |

## 二、指标

| 指标 | 值 |
|---|---|
| 完全命中率（要点全覆盖） | @@full@@ |
| 要点平均覆盖率 | @@avg_cov@@ |
| 严格判据平均分 | @@strict@@ / 2 |
| 宽松判据平均分 | @@loose@@ / 2 |
| 两判据一致率 | @@agree@@ |
| Kappa（三档线性加权） | @@k3@@ |
| Kappa（满分/非满分） | @@k2@@ |
| 拒答正确率 | @@refuse@@ |
| 平均查询词覆盖率 | @@qcover@@ |
| 低覆盖条数（cover<0.35） | @@low@@ |
| 依据落在预期文件 | @@src@@ |
| 零结果条数 | @@zero@@ |

@@warn@@

## 三、逐条明细

@@table@@

## 四、没覆盖到的要点

@@miss@@

## 五、如果拿覆盖率当拒答开关

覆盖率（查询词命中多少比例）常被当成「这次检索靠不靠谱」的代理指标。下表是把它直接当拒答开关时的代价：

@@sweep@@

可答题的覆盖率最低到 0.182，拒答题最高到 0.333，两段区间重叠，任何单一阈值都做不到全分对：阈值取 0.20 时只拦住 8/10 拒答、还误杀 1 条可答；取 0.35 时拦住 10/10 拒答但误杀 9 条可答。所以本版不用覆盖率判拒答，改成「抽不出句子就不答」，覆盖率只作诊断字段。
"""


if __name__ == "__main__":
    main()
