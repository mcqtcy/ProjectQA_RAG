# -*- coding: utf-8 -*-
"""Word 文档结构解析：只用标准库，把 docx 拆成结构化 JSON。

docx 本质是 zip 包，正文在 word/document.xml，样式在 word/styles.xml。
本模块直接读这两个 XML，不依赖 python-docx，也不需要安装任何库。

用法：
    python doc_parser.py 论文.docx              # 打印结构摘要
    python doc_parser.py 论文.docx -o out.json  # 写出结构化 JSON
    python doc_parser.py --selftest             # 用内置最小样本自测

输出结构：
    meta    来源文件、段落数、表格数、标题数
    styles  用到的样式（id、名称、大纲级别）
    blocks  按正文顺序的块：heading / paragraph / table
"""
import argparse
import json
import os
import re
import sys
import tempfile
import zipfile
import xml.etree.ElementTree as ET

sys.stdout.reconfigure(encoding="utf-8")

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def w(name):
    return W + name


def para_text(p):
    """取一个段落的可见文本，含制表符与软换行，忽略删除线文本。"""
    parts = []
    for node in p.iter():
        if node.tag == w("t"):
            parts.append(node.text or "")
        elif node.tag == w("tab"):
            parts.append("\t")
        elif node.tag == w("br"):
            parts.append("\n")
    return "".join(parts)


def load_styles(zf):
    """读 styles.xml，返回 styleId -> {name, outline_level}。"""
    mapping = {}
    if "word/styles.xml" not in zf.namelist():
        return mapping
    try:
        root = ET.fromstring(zf.read("word/styles.xml"))
    except ET.ParseError:
        return mapping
    for style in root.findall(w("style")):
        sid = style.get(w("styleId"))
        if not sid:
            continue
        name_node = style.find(w("name"))
        name = name_node.get(w("val")) if name_node is not None else sid
        outline = None
        ppr = style.find(w("pPr"))
        if ppr is not None:
            lvl = ppr.find(w("outlineLvl"))
            if lvl is not None:
                try:
                    outline = int(lvl.get(w("val")))
                except (TypeError, ValueError):
                    outline = None
        mapping[sid] = {"name": name, "outline_level": outline}
    return mapping


def heading_level(style_id, outline, style_map):
    """判定一个段落是不是标题，是则返回 1 起的层级，否则 None。"""
    if outline is not None and 0 <= outline <= 8:
        return outline + 1
    sid = (style_id or "").lower()
    name = (style_map.get(style_id or "", {}).get("name") or "").lower()
    found = re.search(r"(heading|标题)\s*([1-9])", sid + " " + name)
    return int(found.group(2)) if found else None


def table_rows(tbl):
    """把一个表格读成二维文本数组。"""
    rows = []
    for tr in tbl.findall(w("tr")):
        cells = []
        for tc in tr.findall(w("tc")):
            cells.append(" ".join(para_text(p) for p in tc.findall(w("p"))).strip())
        rows.append(cells)
    return rows


def parse_docx(path):
    """解析一个 docx，返回结构化 dict。"""
    if not os.path.exists(path):
        raise FileNotFoundError(path)
    with zipfile.ZipFile(path) as zf:
        if "word/document.xml" not in zf.namelist():
            raise ValueError("不是有效的 docx（缺 word/document.xml）：%s" % path)
        style_map = load_styles(zf)
        root = ET.fromstring(zf.read("word/document.xml"))
    body = root.find(w("body"))
    if body is None:
        raise ValueError("文档没有正文 body：%s" % path)

    blocks = []
    used_styles = {}
    for child in body:
        if child.tag == w("p"):
            ppr = child.find(w("pPr"))
            style_id = None
            outline = None
            if ppr is not None:
                st = ppr.find(w("pStyle"))
                if st is not None:
                    style_id = st.get(w("val"))
                ol = ppr.find(w("outlineLvl"))
                if ol is not None:
                    try:
                        outline = int(ol.get(w("val")))
                    except (TypeError, ValueError):
                        pass
            text = para_text(child).strip()
            level = heading_level(style_id, outline, style_map)
            if level is not None:
                block = {"type": "heading", "level": level, "text": text,
                         "style": style_id}
            elif text:
                block = {"type": "paragraph", "text": text, "style": style_id}
            else:
                block = {"type": "empty", "text": "", "style": style_id}
            if style_id and style_id in style_map:
                used_styles[style_id] = style_map[style_id]
            blocks.append(block)
        elif child.tag == w("tbl"):
            rows = table_rows(child)
            blocks.append({"type": "table", "rows": rows})

    headings = [b for b in blocks if b["type"] == "heading"]
    result = {
        "meta": {
            "source": os.path.basename(path),
            "paragraph_blocks": sum(1 for b in blocks if b["type"] == "paragraph"),
            "heading_blocks": len(headings),
            "table_blocks": sum(1 for b in blocks if b["type"] == "table"),
            "empty_blocks": sum(1 for b in blocks if b["type"] == "empty"),
        },
        "styles": [dict(id=k, **v) for k, v in sorted(used_styles.items())],
        "blocks": blocks,
    }
    return result


def _doc_xml(blocks):
    """按最小 OOXML 生成 document.xml，供自测样本使用。"""
    lines = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
             '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">',
             '<w:body>']
    for b in blocks:
        if b["type"] == "table":
            lines.append("<w:tbl>")
            for row in b.get("rows", []):
                lines.append("<w:tr>")
                for cell in row:
                    lines.append("<w:tc><w:p><w:r><w:t>%s</w:t></w:r></w:p></w:tc>" % cell)
                lines.append("</w:tr>")
            lines.append("</w:tbl>")
            continue
        style = b.get("style")
        ppr = '<w:pPr><w:pStyle w:val="%s"/></w:pPr>' % style if style else ""
        text = b.get("text", "")
        lines.append("<w:p>%s<w:r><w:t>%s</w:t></w:r></w:p>" % (ppr, text))
    lines.append("</w:body></w:document>")
    return "".join(lines)


def _styles_xml():
    lines = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
             '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">']
    for n in range(1, 5):
        lines.append('<w:style w:type="paragraph" w:styleId="Heading%d">'
                     '<w:name w:val="heading %d"/>'
                     '<w:pPr><w:outlineLvl w:val="%d"/></w:pPr></w:style>'
                     % (n, n, n - 1))
    lines.append("</w:styles>")
    return "".join(lines)


def build_docx(path, blocks):
    """用标准库写一个最小 docx 样本，用于演示与自测。"""
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
        '</Types>'
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
        '</Relationships>'
    )
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("word/document.xml", _doc_xml(blocks))
        zf.writestr("word/styles.xml", _styles_xml())


def selftest():
    blocks = [
        {"type": "heading", "level": 1, "style": "Heading1", "text": "1 引言"},
        {"type": "paragraph", "text": "这是一段正文。"},
        {"type": "heading", "level": 2, "style": "Heading2", "text": "1.1 研究背景"},
        {"type": "table", "rows": [["项目", "数值"], ["样本数", "26"]]},
        {"type": "heading", "level": 1, "style": "Heading1", "text": "2 参考文献"},
        {"type": "paragraph", "text": "[1] 示例文献。"},
    ]
    with tempfile.TemporaryDirectory() as d:
        sample = os.path.join(d, "sample.docx")
        build_docx(sample, blocks)
        data = parse_docx(sample)
    meta = data["meta"]
    print("自测样本：%d 标题 / %d 段落 / %d 表格" %
          (meta["heading_blocks"], meta["paragraph_blocks"], meta["table_blocks"]))
    for b in data["blocks"]:
        if b["type"] == "heading":
            print("  标题 %d 级：%s" % (b["level"], b["text"]))
        elif b["type"] == "table":
            print("  表格：%d 行" % len(b["rows"]))
    assert meta["heading_blocks"] == 3, "标题数不对"
    assert meta["table_blocks"] == 1, "表格数不对"
    assert data["blocks"][2]["level"] == 2, "标题层级不对"
    print("自测通过")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("docx", nargs="?", help="要解析的 docx 路径")
    ap.add_argument("-o", "--out", help="结构化 JSON 输出路径")
    ap.add_argument("--selftest", action="store_true", help="用内置最小样本自测")
    args = ap.parse_args()
    if args.selftest:
        selftest()
        return
    if not args.docx:
        ap.error("请给 docx 路径，或用 --selftest")
    data = parse_docx(args.docx)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        print("已写出：%s" % args.out)
    meta = data["meta"]
    print("%s：%d 标题 / %d 段落 / %d 表格 / %d 空段" %
          (meta["source"], meta["heading_blocks"], meta["paragraph_blocks"],
           meta["table_blocks"], meta["empty_blocks"]))
    for b in data["blocks"]:
        if b["type"] == "heading":
            print("  H%d %s" % (b["level"], b["text"]))


if __name__ == "__main__":
    main()
