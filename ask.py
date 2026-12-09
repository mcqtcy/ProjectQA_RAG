# -*- coding: utf-8 -*-
"""命令行问答：python ask.py "为什么把阈值从0.80调到0.92"

两种模式：
1) 配了模型（环境变量 RAG_API_KEY）→ 检索 top-k 拼接上下文，调大模型生成回答；
2) 没配模型 → 抽取式：直接给最相关原文 + 出处，不做改写。任何情况下都标出处，
   因为"答案能不能回溯到原文"是这套东西唯一的价值。
"""
import sys

sys.stdout.reconfigure(encoding="utf-8")

import json
import os
import time
import urllib.error
import urllib.request

from rag_core import load_index, search

HERE = os.path.dirname(os.path.abspath(__file__))
INDEX = os.path.join(HERE, "index.json")

TOP_K = 3
MAX_CTX_CHARS = 2400

SYSTEM = (
    "你是项目文档问答助手。只能依据给出的资料回答，不能凭常识补充。"
    "资料里没有的就说“文档里没有写”，不要猜。"
    "回答要具体到数字和结论，并在句末用【文件名 > 小节】标注依据。"
)


def build_context(hits):
    parts = []
    used = 0
    for score, c in hits:
        block = "【%s > %s】\n%s" % (c["source"], c["crumb"], c["text"])
        if used + len(block) > MAX_CTX_CHARS:
            break
        parts.append(block)
        used += len(block)
    return "\n\n".join(parts)


def load_cfg():
    """配置优先级：环境变量 > llm_config.json > 默认值。

    加文件配置是因为 Windows 下设环境变量容易设错（设完要重开终端），
    直接改一个 json 更省事。key 不要提交到 git，已在 .gitignore 里。
    """
    cfg = {"api_key": "", "base_url": "https://api.deepseek.com/v1", "model": "deepseek-chat"}
    path = os.path.join(HERE, "llm_config.json")
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                cfg.update({k: v for k, v in json.load(f).items() if v})
        except Exception:
            pass
    cfg["api_key"] = os.environ.get("RAG_API_KEY") or os.environ.get("OPENAI_API_KEY") or cfg["api_key"]
    cfg["base_url"] = os.environ.get("RAG_BASE_URL") or cfg["base_url"]
    cfg["model"] = os.environ.get("RAG_MODEL") or cfg["model"]
    return cfg


def call_llm(question, context):
    cfg = load_cfg()
    key = cfg["api_key"]
    if not key:
        return None
    base = cfg["base_url"].rstrip("/")
    model = cfg["model"]
    payload = {
        "model": model,
        "temperature": 0.1,
        "messages": [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": "资料：\n%s\n\n问题：%s" % (context, question)},
        ],
    }
    for attempt in range(3):
        req = urllib.request.Request(
            base + "/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + key},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                data = json.loads(r.read().decode("utf-8"))
            return data["choices"][0]["message"]["content"].strip()
        except urllib.error.HTTPError as e:
            body = ""
            try:
                body = e.read().decode("utf-8", "ignore")[:600]
            except Exception:
                pass
            print("[模型调用失败] HTTP %s %s" % (e.code, e.reason))
            if body:
                print("  服务端返回：%s" % body)
            if e.code == 429 and attempt < 2:
                wait = 3 * (attempt + 1)
                print("  疑似限流，%d 秒后重试…" % wait)
                time.sleep(wait)
                continue
            if e.code == 401:
                print("  提示：key 没读到或已失效，也可能是账号没通过实名。")
            return None
        except Exception as e:  # 网络问题也退化成抽取式，不让 demo 直接挂
            print("[模型调用失败，退回抽取式] %s\n" % e)
            return None


def answer(question, k=TOP_K, show_scores=True):
    idx = load_index(INDEX)
    hits = search(idx, question, k)
    if not hits:
        return "没有检索到相关内容。换个说法，或者确认这个问题在文档里确实有写。"

    ctx = build_context(hits)
    out = call_llm(question, ctx)

    lines = []
    if out:
        lines.append(out)
        lines.append("")
    else:
        lines.append("【检索结果·未接模型，以下为原文片段】")
        lines.append("")

    lines.append("依据：")
    for i, (score, c) in enumerate(hits, 1):
        head = "%d. %s > %s" % (i, c["source"], c["crumb"])
        if show_scores:
            head += "   (相似度 %.3f)" % score
        lines.append(head)
        if not out:
            body = c["text"]
            lines.append("   " + body.replace("\n", "\n   ")[:600])
            lines.append("")
    return "\n".join(lines).rstrip()


def main():
    q = " ".join(sys.argv[1:]).strip()
    if not q:
        print('用法：python ask.py "你的问题"')
        return
    print("问：%s\n" % q)
    print(answer(q))


if __name__ == "__main__":
    main()
