# -*- coding: utf-8 -*-
"""一键重跑：把可离线复现的评测与质检串成一条流水线。

默认只跑不花钱的步骤，且不改任何已生成的报告：
    python rerun_all.py

可选开关：
    python rerun_all.py --agent    # 加跑 Agent 轨迹评测（调 glm-4-flash，会重写 eval/agent_report.*）
    python rerun_all.py --vec      # 检索评测并入向量两路（需 vectors.json 与 api_key）
    python rerun_all.py --agent --vec

只用标准库。每一步独立子进程执行，单步失败不中断后续步骤，最后统一汇总退出码。
各步的真实产物由各自脚本负责，本脚本只打印结果、不改写报告。
"""
import argparse
import os
import subprocess
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")

HERE = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable

STEPS = [
    ("索引", [PY, "build_index.py"], False),
    ("评测集自检", [PY, "eval/run_eval.py", "--check"], False),
    ("答案级评测", [PY, "eval/run_eval.py"], False),
    ("答案出处核验", [PY, "citation_check.py"], False),
    ("检索评测（含重排）", [PY, "eval_rag.py", "--compare", "--rerank"], False),
    ("文档质检", [PY, "doc_lint.py", "-r", "corpus"], False),
]


def run(name, cmd, capture=True):
    started = time.time()
    print("\n" + "=" * 60)
    print("▶ %s" % name)
    print("  " + " ".join(os.path.basename(x) if i == 1 else x for i, x in enumerate(cmd)))
    print("=" * 60)
    try:
        p = subprocess.run(cmd, cwd=HERE, text=True, encoding="utf-8",
                           stdout=subprocess.PIPE if capture else None,
                           stderr=subprocess.STDOUT if capture else None,
                           timeout=600)
        out = p.stdout or ""
        tail = [line for line in out.splitlines() if line.strip()]
        for line in tail[-14:]:
            print("  " + line)
        if p.returncode != 0 and not tail:
            print("  [退出码 %d，无输出]" % p.returncode)
        return {"name": name, "ok": p.returncode == 0,
                "sec": round(time.time() - started, 2), "code": p.returncode}
    except subprocess.TimeoutExpired:
        print("  [超时 600 秒，已跳过]")
        return {"name": name, "ok": False, "sec": 600, "code": -1}
    except Exception as e:
        print("  [执行失败] %s" % e)
        return {"name": name, "ok": False, "sec": 0, "code": -1}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--agent", action="store_true", help="加跑 Agent 轨迹评测（调模型，会重写报告）")
    ap.add_argument("--vec", action="store_true", help="检索评测并入向量两路")
    args = ap.parse_args()

    steps = list(STEPS)
    if args.vec:
        steps = [
            ("检索评测（含重排与向量）", [PY, "eval_rag.py", "--compare", "--rerank", "--vec"], False)
            if name == "检索评测（含重排）" else step
            for name, cmd, capture in steps
        ]
    if args.agent:
        steps.append(("Agent 轨迹评测", [PY, "eval/agent_eval.py"], True))

    print("一键重跑：%d 步%s" % (len(steps), "（含 Agent 评测，会调用模型）" if args.agent else "（全部离线，无模型调用）"))
    results = [run(name, cmd, capture) for name, cmd, capture in steps]

    print("\n" + "=" * 60)
    print("汇总")
    print("=" * 60)
    for r in results:
        print("  %-20s %s  %.2fs" % (r["name"], "通过" if r["ok"] else "失败", r["sec"]))
    ok = sum(1 for r in results if r["ok"])
    print("\n%d/%d 步通过" % (ok, len(results)))
    if ok != len(results):
        print("失败步骤见上方输出；其余步骤产物已由各自脚本写入。")
        sys.exit(1)


if __name__ == "__main__":
    main()
