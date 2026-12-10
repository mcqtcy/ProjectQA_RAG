# -*- coding: utf-8 -*-
"""本地问答网页：python web_ui.py，然后浏览器打开 http://127.0.0.1:8765

只用 Python 标准库（http.server），不引入 Flask/FastAPI。检索直接复用 rag_core，
生成复用 ask.call_llm——所以命令行和网页跑的是同一套逻辑，没有第二份实现。

网页同时展示三路打分的 top-3，方便演示"为什么选融合"：同一个问题，
TF-IDF / BM25 / 融合各召回什么，一眼能对比。
"""
import html
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

sys.stdout.reconfigure(encoding="utf-8")

from rag_core import load_index, search
from ask import INDEX, TOP_K, call_llm, build_context

PORT = 8765
HERE = os.path.dirname(os.path.abspath(__file__))

PAGE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>项目文档问答 · 本地演示</title>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:"Microsoft YaHei","PingFang SC",Arial,sans-serif;background:#f5f6f8;color:#1f2329;line-height:1.65}
.wrap{max-width:920px;margin:0 auto;padding:28px 20px 60px}
h1{font-size:20px;font-weight:600;margin-bottom:4px}
.sub{color:#8a9099;font-size:13px;margin-bottom:22px}
.bar{display:flex;gap:8px}
input[type=text]{flex:1;padding:11px 14px;border:1px solid #d8dce3;border-radius:8px;font-size:14px;outline:none}
input[type=text]:focus{border-color:#3b6fed}
button{padding:11px 20px;background:#3b6fed;color:#fff;border:0;border-radius:8px;font-size:14px;cursor:pointer}
button:disabled{background:#a9bce8;cursor:wait}
.samples{margin-top:10px;color:#8a9099;font-size:12px}
.samples a{color:#3b6fed;text-decoration:none;margin-right:14px;cursor:pointer}
.card{background:#fff;border:1px solid #e6e9ef;border-radius:10px;padding:18px 20px;margin-top:18px}
.card h2{font-size:14px;font-weight:600;margin-bottom:12px;color:#2b3038}
.answer{white-space:pre-wrap;font-size:14px;line-height:1.8}
.tag{display:inline-block;background:#eef3ff;color:#3b6fed;border-radius:4px;padding:1px 7px;font-size:12px;margin-right:6px}
.hit{border-left:3px solid #3b6fed;padding:6px 0 6px 12px;margin:10px 0;font-size:13px}
.hit .src{color:#3b6fed;font-weight:600}
.hit .score{color:#8a9099;font-size:12px;margin-left:6px}
.hit .txt{color:#555b66;margin-top:4px;white-space:pre-wrap;max-height:130px;overflow:auto;font-size:12px}
table{width:100%;border-collapse:collapse;font-size:12px}
th,td{text-align:left;padding:7px 10px;border-bottom:1px solid #eef0f4;vertical-align:top}
th{color:#8a9099;font-weight:500;background:#fafbfc}
.cmp-col{border-right:1px solid #eef0f4}
.note{color:#8a9099;font-size:12px;margin-top:10px}
</style>
</head>
<body>
<div class="wrap">
  <h1>项目文档问答</h1>
  <div class="sub">13 份文档 · 128 条切片 · 中文二元组 + TF-IDF / BM25 融合 · 答案始终可回溯到原文</div>
  <div class="bar">
    <input type="text" id="q" placeholder="试试：为什么把阈值从0.80调到0.92" autocomplete="off">
    <button id="go">提问</button>
  </div>
  <div class="samples">试试：
    <a onclick="ask('为什么把阈值从0.80调到0.92')">阈值为什么改</a>
    <a onclick="ask('6条质检规则分别是查什么的')">质检规则</a>
    <a onclick="ask('rotten类AP为什么是0')">rotten AP=0</a>
    <a onclick="ask('选课推荐的算法是什么')">推荐算法</a>
  </div>
  <div id="out"></div>
</div>
<script>
function esc(s){var d=document.createElement('div');d.textContent=s;return d.innerHTML;}
function ask(q){
  if(!q.trim())return;
  document.getElementById('q').value=q;
  var btn=document.getElementById('go');btn.disabled=true;btn.textContent='检索中…';
  document.getElementById('out').innerHTML='<div class="card note">正在检索 128 条切片…</div>';
  var xhr=new XMLHttpRequest();
  xhr.open('POST','/ask',true);
  xhr.setRequestHeader('Content-Type','application/x-www-form-urlencoded');
  xhr.onreadystatechange=function(){
    if(xhr.readyState!==4)return;
    btn.disabled=false;btn.textContent='提问';
    if(xhr.status!==200){document.getElementById('out').innerHTML='<div class="card note">请求失败：'+xhr.status+'</div>';return;}
    var d=JSON.parse(xhr.responseText);
    var h='';
    h+='<div class="card"><h2>回答</h2><div class="answer">'+esc(d.answer)+'</div></div>';
    h+='<div class="card"><h2><span class="tag">融合</span>实际用于生成的 top-3 依据</h2>';
    d.hybrid.forEach(function(x,i){
      h+='<div class="hit"><span class="src">'+(i+1)+'. '+esc(x.source)+' &gt; '+esc(x.crumb)+'</span>'+
         '<span class="score">score '+x.score.toFixed(3)+'</span>'+
         '<div class="txt">'+esc(x.text)+'</div></div>';
    });
    h+='</div>';
    h+='<div class="card"><h2>三路打分对比（各取 top-3 文件名）</h2><table><tr><th>排名</th>'+
       '<th class="cmp-col">TF-IDF 余弦</th><th class="cmp-col">BM25</th><th>融合（采用）</th></tr>';
    for(var i=0;i<3;i++){
      h+='<tr><td>'+(i+1)+'</td><td class="cmp-col">'+esc((d.compare.tfidf[i]||{}).source||'—')+'</td>'+
         '<td class="cmp-col">'+esc((d.compare.bm25[i]||{}).source||'—')+'</td><td>'+
         esc((d.compare.hybrid[i]||{}).source||'—')+'</td></tr>';
    }
    h+='</table><div class="note">同一个问题三路召回不同；融合取两路归一化后等权相加，编号类查询靠 TF-IDF，长切片靠 BM25 压住。</div></div>';
    document.getElementById('out').innerHTML=h;
  };
  xhr.send('q='+encodeURIComponent(q));
}
document.getElementById('go').onclick=function(){ask(document.getElementById('q').value)};
document.getElementById('q').onkeydown=function(e){if(e.key==='Enter')ask(this.value)};
</script>
</body>
</html>"""


def brief(hits):
    return [{"source": c["source"], "crumb": c["crumb"],
             "text": c["text"], "score": s} for s, c in hits]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        sys.stderr.write("[web] %s\n" % (fmt % args))

    def do_GET(self):
        if urlparse(self.path).path in ("/", "/index.html"):
            body = PAGE.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
        else:
            body = b"not found"
            self.send_response(404)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if urlparse(self.path).path != "/ask":
            self.send_response(404)
            self.end_headers()
            return
        length = int(self.headers.get("Content-Length", 0))
        params = parse_qs(self.rfile.read(length).decode("utf-8"))
        q = params.get("q", [""])[0].strip()
        if not q:
            self._json({"error": "问题为空"})
            return
        idx = load_index(INDEX)
        hybrid = search(idx, q, TOP_K, "hybrid")
        result = {
            "question": q,
            "hybrid": brief(hybrid),
            "compare": {
                "tfidf": brief(search(idx, q, TOP_K, "tfidf")),
                "bm25": brief(search(idx, q, TOP_K, "bm25")),
                "hybrid": brief(hybrid),
            },
        }
        if not hybrid:
            result["answer"] = "没有检索到相关内容。换个说法，或者确认文档里确实有写。"
        else:
            ctx = build_context(hybrid)
            out = call_llm(q, ctx)
            if out:
                result["answer"] = out + "\n\n依据：" + "\n".join(
                    "%d. %s > %s" % (i, c["source"], c["crumb"])
                    for i, (_, c) in enumerate(hybrid, 1))
            else:
                result["answer"] = "【未接模型，以下为原文片段】\n\n" + "\n\n".join(
                    "【%s > %s】\n%s" % (c["source"], c["crumb"], c["text"][:400])
                    for _, c in hybrid)
        self._json(result)

    def _json(self, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    if not os.path.exists(INDEX):
        print("找不到索引，请先运行：python build_index.py")
        sys.exit(1)
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print("问答页已启动：http://127.0.0.1:%d" % PORT)
    print("按 Ctrl+C 停止")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
