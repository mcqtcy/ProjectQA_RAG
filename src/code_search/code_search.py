# -*- coding: utf-8 -*-
"""代码智能检索：把 Java 源码切成「方法级」切片，建倒排索引 + 跨文件调用边，支持按自然语言/符号名检索。

零第三方依赖（纯标准库）。不接大模型，定位是检索层：给“这个逻辑在哪个类哪个方法”一个带文件行号的答案。

用法：
    python code_search.py build --root <Java 源码根目录> [--out index.json]
    python code_search.py query "选课冲突 校验" [--top 5]
    python code_search.py callers "EnrollApplyService.review"
    python code_search.py callees "EnrollApplyController.review"

设计：
- 切片：每个方法（含接口方法声明）一条，字段有 文件/包/类/方法名/签名/起止行/前置注释/源码/所属类字段表。
- 调用边：方法体内的 `recv.method(` 先按类字段类型解析接收者（如 enrollApplyMapper -> EnrollApplyMapper），
  再按「类.方法」符号表连边；解析不了的记 external（如 String.format、日志调用）。
- 打分：中文按 bigram、英文标识符按 camelCase/下划线拆分后做 BM25（k1=1.2, b=0.75），
  类名/方法名/注释再各加权一次，所以问“审批 状态机”能命中 EnrollApplyStateMachine。
- 已知边界：只做词面检索 + 静态近似解析（同名方法、重载、继承/接口实现不展开），不做类型推演；
  对“业务语义同义改写”的召回不如向量模型——这是刻意的取舍，索引与打分每步都可解释。
"""
import argparse
import json
import math
import os
import re
import sys

sys.stdout.reconfigure(encoding="utf-8")

JAVA_KEYWORDS = {
    "if", "for", "while", "switch", "catch", "return", "new", "synchronized", "try", "else",
    "throw", "throws", "super", "this", "assert", "do", "break", "continue", "case", "instanceof",
    "class", "interface", "enum", "package", "import", "extends", "implements", "public", "private",
    "protected", "static", "final", "abstract", "void", "null", "true", "false", "default",
}
CJK_RE = re.compile(r"[\u4e00-\u9fff]+")
IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")

CLASS_RE = re.compile(
    r"^\s*(?:(?:public|protected|private|abstract|final|static)\s+)*"
    r"(class|interface|enum)\s+(\w+)"
)
MODIFIERS = r"(?:(?:public|protected|private|static|final|synchronized|abstract|native|default)\s+)*"
METHOD_RE = re.compile(
    r"^\s*" + MODIFIERS + r"(?:<[^>]+>\s+)?([\w\[\]<>,.?\s]+?)\s+(\w+)\s*\(([^;{}]*)\)\s*"
    r"(?:throws\s+[\w.,\s]+)?\{"
)
CTOR_RE = re.compile(
    r"^\s*" + MODIFIERS + r"(\w+)\s*\(([^;{}]*)\)\s*(?:throws\s+[\w.,\s]+)?\{"
)
IFACE_METHOD_RE = re.compile(
    r"^\s*" + MODIFIERS + r"(?:<[^>]+>\s+)?([\w\[\]<>,.?\s]+?)\s+(\w+)\s*\(([^;{}]*)\)\s*"
    r"(?:throws\s+[\w.,\s]+)?;"
)
FIELD_RE = re.compile(
    r"^\s*(?:(?:private|protected|public|static|final|transient|volatile)\s+)+"
    r"([\w.]+(?:<[^;=]+>)?(?:\[\])?)\s+(\w+)\s*(?:=[^;]*)?;"
)
CALL_RE = re.compile(r"(?:(\w+)\s*\.\s*)?(\w+)\s*\(")
COMMENT_RE = re.compile(r"^\s*(//+/?|/\*+|\*+/?|\*/)\s?")


def split_identifier(name):
    """EnrollApplyService -> enroll / apply / service；menu_authorization -> menu / authorization。"""
    parts = []
    for seg in re.split(r"[_\W]+", name):
        if not seg:
            continue
        for p in re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+", seg):
            parts.append(p.lower())
    return parts or [name.lower()]


def tokenize(text):
    """英文标识符拆 camelCase，中文按 bigram；返回去重后的 token 列表（用于查询）。"""
    out = []
    for ident in IDENT_RE.findall(text or ""):
        out.extend(split_identifier(ident))
    for seg in CJK_RE.findall(text or ""):
        if len(seg) == 1:
            out.append(seg)
        else:
            out.extend(seg[i : i + 2] for i in range(len(seg) - 1))
    seen, uniq = set(), []
    for t in out:
        if t and t not in seen and t not in JAVA_KEYWORDS:
            seen.add(t)
            uniq.append(t)
    return uniq


def _strip_generics(t):
    return re.sub(r"<.*>", "", t or "").strip()


def _collect_fields(lines, class_start, class_end):
    """收集类体第一层的字段：变量名 -> 简单类型名。"""
    fields = {}
    depth = 0
    # 从类体第一行开始数花括号：depth==0 即类体第一层（字段区），进方法体后 depth>0 跳过
    for i in range(class_start + 1, min(class_end, len(lines))):
        line = lines[i]
        if depth == 0:
            m = FIELD_RE.match(line)
            if m:
                typ = _strip_generics(m.group(1)).split(".")[-1]
                fields[m.group(2)] = typ
        depth += line.count("{") - line.count("}")
        if depth < 0:
            depth = 0
    return fields


def _leading_comment(lines, idx):
    """取方法/类声明紧邻上方的注释块（连续注释行，跳过注解行）。"""
    j = idx - 1
    while j >= 0 and lines[j].strip().startswith("@"):
        j -= 1
    buf = []
    while j >= 0:
        s = lines[j].strip()
        if s.startswith("//") or s.startswith("/*") or s.startswith("*") or s.endswith("*/"):
            buf.append(s)
            j -= 1
        else:
            break
    text = " ".join(reversed(buf))
    text = re.sub(r"/\*+|\*+/|\*/|//+|\*+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def parse_java_file(path, rel_path):
    """把一个 Java 文件解析成方法级切片列表。"""
    with open(path, encoding="utf-8", errors="replace") as f:
        lines = f.read().splitlines()
    package = ""
    for line in lines[:10]:
        m = re.match(r"^\s*package\s+([\w.]+)\s*;", line)
        if m:
            package = m.group(1)
            break

    chunks = []
    classes = []  # [name, start_line, end_line, fields]
    stack = []     # (name, start_idx) 当前打开的类/接口
    depth = 0
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        # 类声明：只在「当前作用域的顶层」识别（depth == len(stack)）
        if depth == len(stack):
            cm = CLASS_RE.match(line)
            if cm and not line.strip().startswith("."):
                kind, cname = cm.group(1), cm.group(2)
                # 找到类体结束行
                d, j = 0, i
                while j < n:
                    d += lines[j].count("{") - lines[j].count("}")
                    if d == 0 and "{" in "".join(lines[i : j + 1]):
                        break
                    j += 1
                fields = _collect_fields(lines, i, j + 1) if kind == "class" else {}
                classes.append({"name": cname, "kind": kind, "start": i, "end": j, "fields": fields,
                                "doc": _leading_comment(lines, i)})
                if kind == "interface":
                    for k in range(i + 1, j):
                        im = IFACE_METHOD_RE.match(lines[k])
                        if im and im.group(2) not in JAVA_KEYWORDS:
                            chunks.append({
                                "file": rel_path, "package": package, "cls": cname, "method": im.group(2),
                                "signature": lines[k].strip().rstrip(";"), "start": k + 1, "end": k + 1,
                                "doc": _leading_comment(lines, k), "code": "", "interface": True,
                                "fields": fields,
                            })
                    i = j + 1
                    continue
                stack.append((cname, i))
                depth += line.count("{") - line.count("}")
                i += 1
                continue

        cur_cls = stack[-1][0] if stack else None
        # 方法：只在类体第一层识别（接口已整体跳过；方法体靠 jump 越过，不会误判内部语句）
        if cur_cls and depth == len(stack):
            mm = METHOD_RE.match(line)
            ctor = None if mm else CTOR_RE.match(line)
            if mm or (ctor and ctor.group(1) == cur_cls):
                name = mm.group(2) if mm else ctor.group(1)
                if name not in JAVA_KEYWORDS:
                    d, j = 0, i
                    while j < n:
                        d += lines[j].count("{") - lines[j].count("}")
                        if j > i and d <= 0:
                            break
                        j += 1
                    body = "\n".join(lines[i + 1 : j])
                    chunks.append({
                        "file": rel_path, "package": package, "cls": cur_cls, "method": name,
                        "signature": line.strip(), "start": i + 1, "end": j + 1,
                        "doc": _leading_comment(lines, i), "code": body, "interface": False,
                        "fields": next((c["fields"] for c in classes if c["name"] == cur_cls), {}),
                    })
                    i = j + 1
                    continue

        depth += line.count("{") - line.count("}")
        while stack and depth < len(stack):
            stack.pop()
        i += 1

    for c in classes:
        for ch in chunks:
            if ch["cls"] == c["name"]:
                ch.setdefault("classDoc", c["doc"])
    return chunks, classes


def _extract_calls(chunk):
    """方法体内的调用：返回 [(receiver_or_None, method_name), ...]，按出现顺序去重。"""
    calls, seen = [], set()
    code = re.sub(r"//[^\n]*|/\*.*?\*/", " ", chunk["code"], flags=re.S)
    for m in CALL_RE.finditer(code):
        recv, name = m.group(1), m.group(2)
        if name in JAVA_KEYWORDS:
            continue
        key = (recv, name)
        if key in seen:
            continue
        seen.add(key)
        calls.append(key)
    return calls


def _resolve_callee(chunk, receiver, name, symbol_map):
    """把一次调用解析到方法 id（近似静态解析）：先按字段类型解析接收者，再退回按方法名唯一匹配。"""
    if receiver:
        ftype = chunk["fields"].get(receiver)
        if ftype:
            key = ftype + "." + name
            if key in symbol_map:
                return symbol_map[key], "field"
        if receiver[:1].isupper():  # 静态调用 ClassName.method()
            key = receiver + "." + name
            if key in symbol_map:
                return symbol_map[key], "static"
        return None, "unresolved"
    key = chunk["cls"] + "." + name
    if key in symbol_map:
        return symbol_map[key], "self"
    cands = [v for k, v in symbol_map.items() if k.endswith("." + name)]
    if len(cands) == 1:
        return cands[0], "by_name"
    return None, "unresolved"


def build_index(root):
    """扫描 root 下所有 .java，返回 index 字典。"""
    if not os.path.isdir(root):
        raise FileNotFoundError("源码目录不存在：%s" % root)
    chunks, file_count, class_count = [], 0, 0
    for base, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in (".git", "target", "build", "node_modules"))
        for fn in sorted(files):
            if not fn.endswith(".java"):
                continue
            full = os.path.join(base, fn)
            rel = os.path.relpath(full, root).replace("\\", "/")
            file_count += 1
            cs, cls = parse_java_file(full, rel)
            chunks.extend(cs)
            class_count += len([c for c in cls if c["kind"] in ("class", "interface", "enum")])

    for k, ch in enumerate(chunks):
        ch["id"] = "%s:%d-%d" % (ch["file"], ch["start"], ch["end"])
        ch["symbol"] = ch["cls"] + "." + ch["method"]
        ch["key"] = k

    # 符号表：类.方法 -> id（重载/同名保留第一个，后面的以 #2 进 alt）
    symbol_map, alt = {}, {}
    for ch in chunks:
        sym = ch["symbol"]
        if sym not in symbol_map:
            symbol_map[sym] = ch["id"]
        else:
            alt.setdefault(sym, [symbol_map[sym]]).append(ch["id"])

    calls, callers, external = {}, {}, {}
    for ch in chunks:
        if ch.get("interface"):
            continue
        for recv, name in _extract_calls(ch):
            target, how = _resolve_callee(ch, recv, name, symbol_map)
            if target:
                calls.setdefault(ch["id"], [])
                if target not in calls[ch["id"]]:
                    calls[ch["id"]].append(target)
                callers.setdefault(target, [])
                if ch["id"] not in callers[target]:
                    callers[target].append(ch["id"])
            else:
                external.setdefault(ch["id"], [])
                if name not in external[ch["id"]]:
                    external[ch["id"]].append(name)

    cross_file = sum(1 for a, bs in calls.items() for b in bs if not b.startswith(a.split(":")[0] + ":"))
    return {
        "root": root, "files": file_count, "classes": class_count, "chunks": chunks,
        "symbols": symbol_map, "overloads": alt, "calls": calls, "callers": callers,
        "external": external, "cross_file_edges": cross_file,
    }


# ------------------------------ 检索 ------------------------------

def _chunk_tokens(ch):
    return tokenize(ch["cls"] + " " + ch["method"] + " " + ch["doc"] + " " + ch["code"] + " " + ch["signature"])


class CodeSearcher:
    def __init__(self, index):
        self.index = index
        self.chunks = index["chunks"]
        self.by_id = {c["id"]: c for c in self.chunks}
        self.docs = {}
        df = {}
        for c in self.chunks:
            toks = _chunk_tokens(c)
            tf = {}
            for t in toks:
                tf[t] = tf.get(t, 0) + 1
            # 名称加权：类名/方法名/注释里的 token 额外 +2/+1
            for t in set(tokenize(c["cls"] + " " + c["method"])):
                tf[t] = tf.get(t, 0) + 2
            for t in set(tokenize(c["doc"])):
                tf[t] = tf.get(t, 0) + 1
            self.docs[c["id"]] = (tf, len(toks))
            for t in tf:
                df[t] = df.get(t, 0) + 1
        self.df = df
        self.N = max(1, len(self.chunks))

    def _idf(self, t):
        d = self.df.get(t, 0)
        return math.log(1.0 + (self.N - d + 0.5) / (d + 0.5))

    def search(self, query, top_k=5):
        qtokens = tokenize(query)
        if not qtokens:
            return []
        scored = []
        k1, b = 1.2, 0.75
        avg_len = sum(l for _, l in self.docs.values()) / self.N
        exact = [t for t in IDENT_RE.findall(query) if len(t) >= 4]
        for c in self.chunks:
            tf, dl = self.docs[c["id"]]
            score = 0.0
            hit = 0
            for t in qtokens:
                f = tf.get(t, 0)
                if not f:
                    continue
                hit += 1
                idf = self._idf(t)
                score += idf * (f * (k1 + 1)) / (f + k1 * (1 - b + b * dl / max(1.0, avg_len)))
            if not hit:
                continue
            # 精确符号/类名命中加成（如查 EnrollApplyStateMachine、review）
            sym, cls_l = c["symbol"].lower(), c["cls"].lower()
            for t in exact:
                tl = t.lower()
                if tl == c["method"].lower():
                    score *= 1.6
                elif tl == cls_l:
                    score *= 1.5
                elif tl in sym:
                    score *= 1.15
            scored.append((round(score, 4), hit, c))
        scored.sort(key=lambda x: (-x[0], x[2]["file"], x[2]["start"]))
        return [{"score": s, "matched": h, "id": c["id"], "symbol": c["symbol"], "file": c["file"],
                 "start": c["start"], "end": c["end"], "signature": c["signature"], "doc": c["doc"]}
                for s, h, c in scored[:top_k]]

    def callers(self, symbol):
        ids = self._resolve_symbol(symbol)
        out = []
        for i in ids:
            for cid in self.index["callers"].get(i, []):
                c = self.by_id[cid]
                out.append({"id": cid, "symbol": c["symbol"], "file": c["file"], "start": c["start"]})
        return out

    def callees(self, symbol):
        ids = self._resolve_symbol(symbol)
        out = []
        for i in ids:
            for cid in self.index["calls"].get(i, []):
                c = self.by_id[cid]
                out.append({"id": cid, "symbol": c["symbol"], "file": c["file"], "start": c["start"]})
        return out

    def _resolve_symbol(self, symbol):
        if symbol in self.index["symbols"]:
            return [self.index["symbols"][symbol]]
        if "." not in symbol:
            return [v for k, v in self.index["symbols"].items() if k.endswith("." + symbol)]
        return []


def _cmd_build(args):
    idx = build_index(args.root)
    out = args.out or os.path.join(os.path.dirname(os.path.abspath(__file__)), "index.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(idx, f, ensure_ascii=False)
    print("索引已写入 %s" % out)
    print("文件 %d | 类/接口 %d | 方法切片 %d | 跨文件调用边 %d | 符号 %d"
          % (idx["files"], idx["classes"], len(idx["chunks"]), idx["cross_file_edges"], len(idx["symbols"])))


def _load(args):
    path = args.index or os.path.join(os.path.dirname(os.path.abspath(__file__)), "index.json")
    if not os.path.exists(path):
        raise SystemExit("索引不存在：%s，请先运行 build（或用 --index 指定）" % path)
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _cmd_query(args):
    s = CodeSearcher(_load(args))
    hits = s.search(args.text, args.top)
    print("查询：%s（分词：%s）" % (args.text, " / ".join(tokenize(args.text))))
    if not hits:
        print("没有命中。")
        return
    for n, h in enumerate(hits, 1):
        print("#%d  score=%.3f  %s  %s:%d-%d" % (n, h["score"], h["symbol"], h["file"], h["start"], h["end"]))
        print("     %s" % h["signature"][:150])
        if h["doc"]:
            print("     注释：%s" % h["doc"][:90])


def _cmd_rel(args, key):
    s = CodeSearcher(_load(args))
    rows = s.callers(args.symbol) if key == "callers" else s.callees(args.symbol)
    label = "调用者" if key == "callers" else "被调用方"
    print("%s(%s) 的%s（%d 条）：" % (key, args.symbol, label, len(rows)))
    for r in rows:
        print("  %s  %s:%d" % (r["symbol"], r["file"], r["start"]))


def main():
    p = argparse.ArgumentParser(description="Java 源码方法级检索 + 跨文件调用查询（纯标准库）")
    sub = p.add_subparsers(dest="cmd", required=True)

    b = sub.add_parser("build", help="扫描源码目录建索引")
    b.add_argument("--root", required=True)
    b.add_argument("--out", default=None)
    b.set_defaults(fn=_cmd_build)

    q = sub.add_parser("query", help="自然语言 / 符号名检索")
    q.add_argument("text")
    q.add_argument("--top", type=int, default=5)
    q.add_argument("--index", default=None)
    q.set_defaults(fn=_cmd_query)

    for key in ("callers", "callees"):
        r = sub.add_parser(key, help="查跨文件调用关系")
        r.add_argument("symbol")
        r.add_argument("--index", default=None)
        r.set_defaults(fn=(lambda k: (lambda a: _cmd_rel(a, k)))(key))

    args = p.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
