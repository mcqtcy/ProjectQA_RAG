# -*- coding: utf-8 -*-
"""命令行问答：python ask.py "为什么把阈值从0.80调到0.92"

两种模式：
1) 配了模型（环境变量 RAG_API_KEY）→ 检索 top-k 拼接上下文，调大模型生成回答；
2) 没配模型 → 抽取式：直接给最相关原文 + 出处，不做改写。任何情况下都标出处，
   因为"答案能不能回溯到原文"是这条链路的核心价值。
"""
import sys

sys.stdout.reconfigure(encoding="utf-8")

import json
import os
import time
import urllib.error
import urllib.request

from rag_core import load_index, search
from guard import should_refuse

try:
    import gateway as _gateway
except Exception:  # 网关模块缺失时退回原有单模型路径
    _gateway = None

HERE = os.path.dirname(os.path.abspath(__file__))
INDEX = os.path.join(HERE, "index.json")

TOP_K = 3
MAX_CTX_CHARS = 2400

SYSTEM = (
    "你是项目文档问答助手。只能依据给出的资料回答，不能凭常识补充。"
    "资料里没有的就说“文档里没有写”，不要猜。"
    "回答要具体到数字和结论，并在句末用资料块前的切片编号（如 [S1]）标注依据，"
    "每个结论都要能对应到具体切片，不能只写文件名。"
)


def build_context(hits):
    """带切片编号的上下文：每个块前标 [S1 切片#id]，模型引用编号即可回溯到具体切片。"""
    parts = []
    used = 0
    for i, (score, c) in enumerate(hits, 1):
        block = "[S%d 切片#%d] %s > %s\n%s" % (i, c["id"], c["source"], c["crumb"], c["text"])
        if used + len(block) > MAX_CTX_CHARS:
            break
        parts.append(block)
        used += len(block)
    return "\n\n".join(parts)


def source_lines(hits, show_scores=True):
    """切片级出处清单：编号、切片 id、文件、小节、分数。"""
    lines = []
    for i, (score, c) in enumerate(hits, 1):
        head = "%d. [S%d] 切片#%d · %s > %s" % (i, i, c["id"], c["source"], c["crumb"])
        if show_scores:
            head += "   (相似度 %.3f)" % score
        lines.append(head)
    return lines


def refusal_text(reason, ev):
    return ("文档里没有找到足够依据回答这个问题，换个说法试试，或者确认这个问题在文档里确实有写。\n"
            "（拒答原因：%s；证据覆盖度 %.2f）" % (reason, ev.get("coverage", 0.0)))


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
    if os.environ.get("RAG_DISABLE_LLM"):
        cfg["api_key"] = ""          # 离线演示/测试开关：强制走抽取式
    return cfg


def _use_gateway():
    """配置了多 provider（或显式 RAG_USE_GATEWAY=1）时走网关；否则保持原单模型逻辑。"""
    return _gateway is not None and _gateway.gateway_enabled()


def call_llm(question, context):
    if _use_gateway():
        return _gateway.complete(question, context, system=SYSTEM)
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


def call_llm_stream(question, context):
    """流式调用 OpenAI 兼容 /chat/completions（stream=true），逐段 yield 文本增量。

    - 未配置 key：立即结束（调用方退回抽取式）；
    - 首段内容输出前遇到 429：等待后重试，最多 3 次；其它错误（含中途断流）结束；
    - 解析 SSE 的 `data: {...}` 行，只取 choices[0].delta.content，遇 [DONE] 结束。
    只用标准库 urllib，与 call_llm 共用 load_cfg 的配置来源。
    """
    if _use_gateway():
        yield from _gateway.stream(question, context, system=SYSTEM)
        return
    cfg = load_cfg()
    key = cfg["api_key"]
    if not key:
        return
    base = cfg["base_url"].rstrip("/")
    payload = {
        "model": cfg["model"],
        "temperature": 0.1,
        "stream": True,
        "messages": [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": "资料：\n%s\n\n问题：%s" % (context, question)},
        ],
    }
    body = json.dumps(payload).encode("utf-8")
    for attempt in range(3):
        emitted = False
        try:
            req = urllib.request.Request(
                base + "/chat/completions",
                data=body,
                headers={"Content-Type": "application/json", "Authorization": "Bearer " + key},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=60) as r:
                for raw in r:
                    line = raw.decode("utf-8", "ignore").strip()
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        return
                    try:
                        obj = json.loads(data)
                    except ValueError:
                        continue
                    choices = obj.get("choices") or []
                    if not choices:
                        continue
                    piece = (choices[0].get("delta") or {}).get("content")
                    if piece:
                        emitted = True
                        yield piece
                return
        except urllib.error.HTTPError as e:
            code = e.code
            try:
                e.close()
            except Exception:
                pass
            if code == 429 and attempt < 2 and not emitted:
                time.sleep(3 * (attempt + 1))
                continue
            return
        except Exception:
            return


def answer(question, k=TOP_K, show_scores=True, mode="hybrid"):
    idx = load_index(INDEX)
    hits = search(idx, question, k, mode=mode)
    refused, reason, ev = should_refuse(idx, question, hits)
    if refused:
        return refusal_text(reason, ev)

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
        head = "%d. [S%d] 切片#%d · %s > %s" % (i, i, c["id"], c["source"], c["crumb"])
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
    print(answer(q, mode="rerank"))


if __name__ == "__main__":
    main()
