# -*- coding: utf-8 -*-
"""知识库管理最小平台：python kb_admin.py，然后打开 http://127.0.0.1:8766

和 web_ui.py 的分工：web_ui 是"问答"，只管提问和看依据；这里管"库"——
文档上传、分类标签、角色权限、检索调试、使用统计。检索与切片复用 rag_core，
没有第二份实现。

标准库实现（http.server + json），未引入 Flask / Django。
元数据落 kb_meta.json：文档标签、查询日志；重建索引调用 rag_core.build_index。
"""
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

sys.stdout.reconfigure(encoding="utf-8")

from rag_core import MIN_CHUNK, build_index, load_index, query_tokens, save_index, search

PORT = 8766
HERE = os.path.dirname(os.path.abspath(__file__))
CORPUS = os.path.join(HERE, "corpus")
INDEX = os.path.join(HERE, "index.json")
META = os.path.join(HERE, "kb_meta.json")

ROLE = {"admin": "admin", "viewer": "viewer"}

PAGE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>知识库管理</title>
<style>
:root{
  --primary:#3b6fed;--primary-dark:#2f5bd4;--primary-soft:#eef3ff;
  --bg:#f5f6f8;--surface:#fff;--text:#1f2329;--text-2:#555b66;--muted:#8a9099;
  --line:#e6e9ef;--line-soft:#eef0f4;--radius:10px;--shadow:0 1px 3px rgba(20,30,60,.04),0 8px 24px rgba(20,30,60,.04);
}
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:"Microsoft YaHei","PingFang SC",Arial,sans-serif;background:var(--bg);color:var(--text);line-height:1.6;font-size:14px;-webkit-font-smoothing:antialiased}
.wrap{max-width:1000px;margin:0 auto;padding:24px 20px 60px}
h1{font-size:19px;font-weight:600;letter-spacing:-.2px}
.sub{color:var(--muted);font-size:12px;margin:4px 0 18px}
.nav{display:flex;gap:6px;border-bottom:1px solid var(--line);margin-bottom:18px}
.nav a{padding:8px 14px;font-size:13px;color:var(--text-2);cursor:pointer;border-bottom:2px solid transparent;transition:color .15s,border-color .15s}
.nav a:hover{color:var(--primary)}
.nav a.on{color:var(--primary);border-bottom-color:var(--primary);font-weight:600}
.card{background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);padding:16px 18px;margin-bottom:14px;box-shadow:var(--shadow)}
.card h2{font-size:13px;font-weight:600;margin-bottom:10px;color:#2b3038}
table{width:100%;border-collapse:collapse;font-size:12.5px}
th,td{text-align:left;padding:8px 9px;border-bottom:1px solid var(--line-soft);vertical-align:top}
th{color:var(--muted);font-weight:500;background:#fafbfc}
tr:last-child td{border-bottom:0}
input,textarea,select{padding:8px 10px;border:1px solid #d8dce3;border-radius:7px;font-size:13px;font-family:inherit;outline:none;background:var(--surface);transition:border-color .15s,box-shadow .15s}
input:focus,textarea:focus{border-color:var(--primary);box-shadow:0 0 0 3px rgba(59,111,237,.12)}
button{padding:8px 16px;background:var(--primary);color:#fff;border:0;border-radius:7px;font-size:13px;cursor:pointer;transition:background .15s}
button:hover:not(:disabled){background:var(--primary-dark)}
button.ghost{background:var(--primary-soft);color:var(--primary)}
button.ghost:hover{background:#e2ebff}
button:disabled{background:#a9bce8;cursor:wait}
.row{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
.tag{display:inline-block;background:var(--primary-soft);color:var(--primary);border-radius:4px;padding:1px 6px;font-size:11.5px;margin:1px 4px 1px 0}
.muted{color:var(--muted);font-size:12px}
.hit{border-left:3px solid var(--primary);padding:5px 0 5px 11px;margin:9px 0}
.hit .src{color:var(--primary);font-weight:600;font-size:12.5px}
.hit .score{color:var(--muted);font-size:11.5px;margin-left:6px}
.hit .txt{color:var(--text-2);font-size:12px;margin-top:3px;max-height:96px;overflow:auto;white-space:pre-wrap}
.hit mark{background:#fff3c4;padding:0 2px;border-radius:2px}
.kpi{display:flex;gap:14px;flex-wrap:wrap}
.kpi div{flex:1;min-width:120px;background:#fafbfc;border:1px solid var(--line-soft);border-radius:8px;padding:10px 12px}
.kpi b{display:block;font-size:19px;color:var(--text)}
.kpi span{color:var(--muted);font-size:11.5px}
.warn{color:#c2410c;background:#fff7ed;border:1px solid #fed7aa;border-radius:6px;padding:7px 10px;font-size:12px;margin-top:8px}
.spin{display:inline-block;width:12px;height:12px;border:2px solid var(--primary-soft);border-top-color:var(--primary);border-radius:50%;animation:sp .7s linear infinite;vertical-align:-2px;margin-right:6px}
@keyframes sp{to{transform:rotate(360deg)}}
@media(max-width:640px){
  .wrap{padding:20px 14px 48px}
  .nav{overflow-x:auto;gap:2px}.nav a{padding:8px 10px;white-space:nowrap}
  .row>input,.row>textarea,.row>select{flex:1 1 100%;min-width:0!important;width:100%}
  .kpi div{min-width:calc(50% - 7px)}
  table{font-size:11px}th,td{padding:6px 7px}
}
</style>
</head>
<body>
<div class="wrap">
  <h1>知识库管理</h1>
  <div class="sub" id="sub">加载中…</div>
  <div class="nav">
    <a class="on" data-t="docs">文档库</a>
    <a data-t="search">检索调试</a>
    <a data-t="stats">使用统计</a>
    <a data-t="upload">上传文档</a>
  </div>

  <div class="row" style="margin-bottom:14px">
    <span class="muted">当前角色</span>
    <select id="role"><option value="admin">管理员</option><option value="viewer">只读</option></select>
    <span class="muted" id="roleTip"></span>
  </div>

  <div id="tab-docs"></div>
  <div id="tab-search" style="display:none"></div>
  <div id="tab-stats" style="display:none"></div>
  <div id="tab-upload" style="display:none"></div>
</div>
<script>
var role='admin';
function esc(s){var d=document.createElement('div');d.textContent=s==null?'':s;return d.innerHTML}
function hl(text,q){
  var t=esc(text);
  var words=(q.match(/[\u4e00-\u9fa5A-Za-z0-9]{2,}/g)||[]).filter(function(w,i,a){return a.indexOf(w)===i}).slice(0,8);
  words.forEach(function(w){var e=esc(w);t=t.split(e).join('<mark>'+e+'</mark>')});
  return t;
}
function api(path,body,cb){
  var x=new XMLHttpRequest();x.open(body?'POST':'GET',path,true);
  x.setRequestHeader('X-Role',role);
  if(body)x.setRequestHeader('Content-Type','application/json');
  x.onreadystatechange=function(){if(x.readyState!==4)return;
    if(x.status!==200){alert('请求失败 '+x.status+'：'+x.responseText.slice(0,120));return}
    cb(JSON.parse(x.responseText))};
  x.send(body?JSON.stringify(body):null);
}
function nav(t){
  ['docs','search','stats','upload'].forEach(function(k){
    document.getElementById('tab-'+k).style.display=(k===t?'':'none');
  });
  document.querySelectorAll('.nav a').forEach(function(a){a.className=(a.dataset.t===t?'on':'')});
  if(t==='docs')loadDocs();if(t==='stats')loadStats();
  if(t==='search')renderSearch();if(t==='upload')renderUpload();
}
document.querySelectorAll('.nav a').forEach(function(a){a.onclick=function(){nav(a.dataset.t)}});
document.getElementById('role').onchange=function(){
  role=this.value;
  document.getElementById('roleTip').textContent=(role==='viewer'?'只读：不能上传、改标签':'');
  nav(document.querySelector('.nav a.on').dataset.t);
};

function loadDocs(){
  api('/api/docs',null,function(d){
    document.getElementById('sub').textContent=d.chunks+' 条切片 · '+d.docs.length+' 份文档 · 词表 '+d.vocab+' 维 · 索引 '+d.index_kb+' KB';
    var h='<div class="card"><h2>文档列表</h2><table><tr><th>文档</th><th>切片</th><th>字数</th><th>标签</th><th>操作</th></tr>';
    d.docs.forEach(function(x){
      var tags=x.tags.map(function(t){return '<span class="tag">'+esc(t)+'</span>'}).join('')||'<span class="muted">未标注</span>';
      h+='<tr><td>'+esc(x.name)+'</td><td>'+x.chunks+'</td><td>'+x.chars+'</td><td>'+tags+'</td>'+
         '<td><button class="ghost" onclick="editTag(\\''+esc(x.name)+'\\')">改标签</button></td></tr>';
    });
    h+='</table></div>';
    document.getElementById('tab-docs').innerHTML=h;
  });
}
function editTag(name){
  if(role!=='admin'){alert('只读角色不能改标签');return}
  var t=prompt('输入标签，用逗号分隔（留空则清除）','');
  if(t===null)return;
  api('/api/tag',{name:name,tags:t.split(/[,，]/).map(function(s){return s.trim()}).filter(Boolean)},function(){loadDocs()});
}

function renderSearch(){
  document.getElementById('tab-search').innerHTML=
    '<div class="card"><h2>检索调试（每次查询都会记入使用统计）</h2>'+
    '<div class="row"><input id="q" style="flex:1;min-width:260px" placeholder="输入问题，例如：为什么把阈值从0.80调到0.92">'+
    '<button onclick="doSearch()">检索</button></div><div id="sout"></div></div>';
}
function doSearch(){
  var q=document.getElementById('q').value.trim();if(!q)return;
  document.getElementById('sout').innerHTML='<div class="muted" style="margin-top:10px"><span class="spin"></span>检索中…</div>';
  api('/api/search',{q:q},function(d){
    var h='<div class="muted" style="margin-top:10px">top-'+d.k+' · 耗时 '+d.ms+' ms · 查询词覆盖率 '+(d.cover*100).toFixed(0)+'%</div>';
    if(!d.hits.length){h+='<div class="warn">没有命中任何切片，这次查询会记入“零结果”统计。</div>'}
    d.hits.forEach(function(x,i){
      h+='<div class="hit"><span class="src">'+(i+1)+'. '+esc(x.source)+' &gt; '+esc(x.crumb)+'</span>'+
         '<span class="score">score '+x.score.toFixed(3)+'</span><div class="txt">'+hl(x.text,q)+'</div></div>';
    });
    document.getElementById('sout').innerHTML=h;
  });
}

function loadStats(){
  api('/api/stats',null,function(d){
    var h='<div class="card"><h2>使用概况</h2><div class="kpi">'+
      '<div><b>'+d.total+'</b><span>累计查询</span></div>'+
      '<div><b>'+d.avg_ms+'</b><span>平均耗时 ms</span></div>'+
      '<div><b>'+d.zero+'</b><span>零结果</span></div>'+
      '<div><b>'+d.low+'</b><span>低置信（覆盖率&lt;'+(d.threshold*100)+'%）</span></div></div>'+
      '<div class="warn">零结果与低置信的查询是优先要补文档或调检索的地方。</div></div>';
    h+='<div class="card"><h2>按文档命中分布</h2><table><tr><th>文档</th><th>命中次数</th></tr>';
    if(!d.by_doc.length)h+='<tr><td colspan="2" class="muted">暂无数据</td></tr>';
    d.by_doc.forEach(function(x){h+='<tr><td>'+esc(x.name)+'</td><td>'+x.n+'</td></tr>'});
    h+='</table></div>';
    h+='<div class="card"><h2>最近查询</h2><table><tr><th>问题</th><th>首条命中</th><th>词覆盖</th><th>耗时</th></tr>';
    if(!d.recent.length)h+='<tr><td colspan="4" class="muted">暂无数据</td></tr>';
    d.recent.forEach(function(x){
      h+='<tr><td>'+esc(x.q)+'</td><td>'+(x.top1?'':'<span class="warn">零结果</span>')+esc(x.top1)+'</td><td>'+((x.cover||0)*100).toFixed(0)+'%</td><td>'+x.ms+' ms</td></tr>';
    });
    h+='</table></div>';
    document.getElementById('tab-stats').innerHTML=h;
  });
}

function renderUpload(){
  document.getElementById('tab-upload').innerHTML=
    '<div class="card"><h2>上传文档（写入 corpus/ 后自动重建索引）</h2>'+
    '<div class="row" style="margin-bottom:8px"><input id="fname" style="flex:1;min-width:200px" placeholder="文件名，例如 banana_新模块.md"></div>'+
    '<div class="row" style="margin-bottom:8px"><textarea id="ftext" rows="10" style="flex:1;width:100%" placeholder="粘贴 Markdown 内容，或点下面选择文件"></textarea></div>'+
    '<div class="row"><input type="file" id="file" accept=".md,.txt">'+
    '<input id="ftags" placeholder="标签，逗号分隔" style="flex:1;min-width:160px">'+
    '<button onclick="doUpload()">上传并重建索引</button></div>'+
    '<div class="warn">上传会重新切片并覆盖 index.json；向量通道（vectors.json）需要重新 build 才同步。</div></div>';
  document.getElementById('file').onchange=function(){
    var f=this.files[0];if(!f)return;
    document.getElementById('fname').value=f.name;
    var r=new FileReader();r.onload=function(){document.getElementById('ftext').value=r.result};r.readAsText(f);
  };
}
function doUpload(){
  if(role!=='admin'){alert('只读角色不能上传');return}
  var name=document.getElementById('fname').value.trim();
  var text=document.getElementById('ftext').value;
  var tags=document.getElementById('ftags').value;
  if(!name||!text.trim()){alert('文件名和内容都要填');return}
  api('/api/upload',{name:name,text:text,tags:tags.split(/[,，]/).map(function(s){return s.trim()}).filter(Boolean)},function(d){
    alert('已上传：'+d.name+'\n本次新增切片 '+d.added+' 条，切片总数 '+d.chunks+'（重建耗时 '+d.ms+' ms）'+(d.warn?'\n\n注意：'+d.warn:''));
    nav('docs');
  });
}
nav('docs');
</script>
</body>
</html>"""


META_LOCK = threading.Lock()
QUERY_KEEP = 2000          # 查询日志最多保留条数，防止文件无限增长
MAX_Q = 500                # 检索问题长度上限
MAX_BODY = 2 * 1024 * 1024 # 上传请求体上限 2MB（Markdown 文档足够）
MAX_FILE = 500 * 1024      # 单篇文档体积上限 500KB


def load_meta():
    if not os.path.exists(META):
        return {"docs": {}, "queries": []}
    try:
        with open(META, encoding="utf-8") as f:
            m = json.load(f)
    except (json.JSONDecodeError, OSError):
        # 文件损坏时不让整个请求 500：退回空元数据，下一个请求会重建
        return {"docs": {}, "queries": []}
    m.setdefault("docs", {})
    m.setdefault("queries", [])
    return m


def save_meta(m):
    """加锁 + 先写临时文件再替换。

    压测暴露过一个问题：多个线程同时 open(META,'w') 会截断彼此的内容，
    读的一侧就拿到半个 JSON，解析抛异常后连接被直接关闭（客户端只见
    RemoteDisconnected）。原子替换保证读的人要么看到旧文件、要么看到新文件。
    """
    if len(m["queries"]) > QUERY_KEEP:
        m["queries"] = m["queries"][-QUERY_KEEP:]
    with META_LOCK:
        tmp = META + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(m, f, ensure_ascii=False, indent=1)
        os.replace(tmp, META)


def add_query(record):
    """读-改-写必须整段加锁，否则并发下后写的会把先写的覆盖掉。"""
    with META_LOCK:
        meta = load_meta()
        meta["queries"].append(record)
        if len(meta["queries"]) > QUERY_KEEP:
            meta["queries"] = meta["queries"][-QUERY_KEEP:]
        tmp = META + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=1)
        os.replace(tmp, META)


def rebuild():
    t0 = time.perf_counter()
    idx = build_index(CORPUS)
    save_index(idx, INDEX)
    return idx, int((time.perf_counter() - t0) * 1000)


def doc_list(idx):
    meta = load_meta()
    per_file, chars = {}, {}
    for c in idx["chunks"]:
        s = c["source"]
        per_file[s] = per_file.get(s, 0) + 1
        chars[s] = chars.get(s, 0) + len(c["text"])
    rows = [{"name": n, "chunks": per_file[n], "chars": chars[n],
             "tags": meta["docs"].get(n, {}).get("tags", [])}
            for n in sorted(per_file)]
    return rows


def cover_of(q, chunk):
    """查询词在命中切片里的覆盖率。

    融合分是按各路最大值归一化的，top1 恒在 1.0 附近，拿它判断“这次检索靠不靠谱”
    没有意义；覆盖率是绝对值，晴天表和跑题的查询能分开。
    """
    toks = set(query_tokens(q))
    if not toks:
        return 0.0
    hit = sum(1 for t in toks if t in chunk["tf"])
    return round(hit / len(toks), 3)


def stats(threshold=0.5, recent=20):
    meta = load_meta()
    qs = meta["queries"]
    total = len(qs)
    zero = sum(1 for x in qs if not x["top1"])
    low = sum(1 for x in qs if x["top1"] and x.get("cover", 0) < threshold)
    avg = int(sum(x["ms"] for x in qs) / total) if total else 0
    per = {}
    for x in qs:
        if x["top1"]:
            per[x["top1"]] = per.get(x["top1"], 0) + 1
    by_doc = [{"name": k, "n": v} for k, v in sorted(per.items(), key=lambda kv: -kv[1])]
    return {"total": total, "avg_ms": avg, "zero": zero, "low": low,
            "threshold": threshold, "by_doc": by_doc,
            "recent": list(reversed(qs[-recent:]))}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        sys.stderr.write("[kb] %s\n" % (fmt % args))

    def _send(self, body, ctype="application/json; charset=utf-8", code=200):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(json.dumps(obj, ensure_ascii=False).encode("utf-8"), code=code)

    def _role(self):
        return (self.headers.get("X-Role") or "admin").strip()

    def do_GET(self):
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            self._send(PAGE.encode("utf-8"), "text/html; charset=utf-8")
            return
        idx = load_index(INDEX)
        if path == "/api/docs":
            self._json({"docs": doc_list(idx), "chunks": idx["meta"]["chunks"],
                        "vocab": idx["meta"]["vocab"],
                        "index_kb": int(os.path.getsize(INDEX) / 1024)})
        elif path == "/api/stats":
            self._json(stats())
        else:
            self._json({"error": "not found"}, 404)

    def do_POST(self):
        path = urlparse(self.path).path
        length = int(self.headers.get("Content-Length", 0))
        if length > MAX_BODY:
            self._json({"error": "请求体过大"}, 413)
            return
        raw = self.rfile.read(length).decode("utf-8", "ignore") if length else ""
        ctype = self.headers.get("Content-Type", "")
        if "application/json" in ctype:
            data = json.loads(raw or "{}")
        else:
            data = {k: v[0] for k, v in parse_qs(raw).items()}

        if path == "/api/docs":
            self._json({})
            return

        role = self._role()
        admin_only = path in ("/api/upload", "/api/tag")
        if admin_only and role != ROLE["admin"]:
            self._json({"error": "只读角色无权限"}, 403)
            return

        if path == "/api/upload":
            name = (data.get("name") or "").strip().replace("\\", "_").replace("/", "_")
            text = data.get("text") or ""
            if not name or not text.strip():
                self._json({"error": "文件名与内容不能为空"}, 400)
                return
            if len(name) > 120 or len(text) > MAX_FILE:
                self._json({"error": "文件名或内容过长"}, 413)
                return
            if not name.lower().endswith((".md", ".txt")):
                name += ".md"
            with open(os.path.join(CORPUS, name), "w", encoding="utf-8") as f:
                f.write(text)
            meta = load_meta()
            meta["docs"][name] = {"tags": data.get("tags") or [], "added": int(time.time())}
            save_meta(meta)
            idx, ms = rebuild()
            added = sum(1 for c in idx["chunks"] if c["source"] == name)
            resp = {"name": name, "chunks": idx["meta"]["chunks"],
                    "added": added, "ms": ms}
            if added == 0:
                resp["warn"] = ("该文件未生成切片：入库按二级标题分组、空行分段，"
                                "每段需不短于 %d 字才成切片，此文件每段都太短" % MIN_CHUNK)
            self._json(resp)

        elif path == "/api/tag":
            name = (data.get("name") or "").strip()
            meta = load_meta()
            meta["docs"].setdefault(name, {})["tags"] = data.get("tags") or []
            save_meta(meta)
            self._json({"ok": True, "name": name, "tags": meta["docs"][name]["tags"]})

        elif path == "/api/search":
            q = (data.get("q") or "").strip()
            if not q:
                self._json({"error": "问题为空"}, 400)
                return
            if len(q) > MAX_Q:
                self._json({"error": "问题过长"}, 413)
                return
            idx = load_index(INDEX)
            t0 = time.perf_counter()
            hits = search(idx, q, 3, mode="hybrid")
            ms = int((time.perf_counter() - t0) * 1000) or 1
            top1 = hits[0][1]["source"] if hits else ""
            cover = cover_of(q, hits[0][1]) if hits else 0.0
            add_query({"q": q, "ts": int(time.time()), "ms": ms,
                       "top1": top1, "cover": cover,
                       "score": round(hits[0][0], 4) if hits else None})
            self._json({"q": q, "k": 3, "ms": ms, "cover": cover,
                        "hits": [{"source": c["source"], "crumb": c["crumb"],
                                  "text": c["text"][:400], "score": s} for s, c in hits]})
        else:
            self._json({"error": "not found"}, 404)


class Server(ThreadingHTTPServer):
    """socketserver 的默认等待队列只有 5，并发建连一高就会被内核直接重置。

    压测 8 并发时出现 34% 的 RemoteDisconnected，把队列放到 128 后错误率归零。
    """
    daemon_threads = True
    request_queue_size = 128


if __name__ == "__main__":
    if not os.path.exists(INDEX):
        print("找不到索引，请先运行：python build_index.py")
        sys.exit(1)
    srv = Server(("127.0.0.1", PORT), Handler)
    print("知识库管理页已启动：http://127.0.0.1:%d" % PORT)
    print("按 Ctrl+C 停止")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
