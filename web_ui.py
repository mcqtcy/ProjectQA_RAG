# -*- coding: utf-8 -*-
"""本地问答与运行看板：python web_ui.py，然后打开 http://127.0.0.1:8765

只用 Python 标准库（http.server），不引入 Flask/FastAPI。检索直接复用 rag_core，
向量两路复用 vector_search，生成复用 ask.call_llm——网页与命令行跑的是同一套逻辑。

两个页面：
    /         问答页：切换 TF-IDF / BM25 / 融合 / 向量 / 融合+向量，展示三路对比与实际依据
    /runs     运行看板：查询与 Agent 轨迹的埋点统计、最近运行明细

每次问答写一条埋点到 agent/data/run_log.jsonl（不进 git），供看板读取。
"""
import html
import json
import os
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

sys.stdout.reconfigure(encoding="utf-8")

from rag_core import load_index, search
from ask import INDEX, TOP_K, call_llm, build_context
from agent.run_log import record as record_run, read as read_runs, summary as summarize_runs

PORT = 8765
HERE = os.path.dirname(os.path.abspath(__file__))

MODES = (
    ("hybrid", "融合（TF-IDF+BM25）"),
    ("tfidf", "TF-IDF 余弦"),
    ("bm25", "BM25"),
    ("vec", "向量（余弦）"),
    ("fused", "融合+向量"),
)

PAGE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>项目文档问答 · 本地演示</title>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:"Microsoft YaHei","PingFang SC",Arial,sans-serif;background:#f5f6f8;color:#1f2329;line-height:1.65}
.wrap{max-width:980px;margin:0 auto;padding:28px 20px 60px}
h1{font-size:20px;font-weight:600;margin-bottom:4px}
.sub{color:#8a9099;font-size:13px;margin-bottom:18px}
.nav{display:flex;gap:18px;margin-bottom:22px;border-bottom:1px solid #e6e9ef;padding-bottom:10px}
.nav a{color:#8a9099;text-decoration:none;font-size:14px;cursor:pointer}
.nav a.on{color:#3b6fed;font-weight:600}
.bar{display:flex;gap:8px}
input[type=text],select{flex:1;padding:11px 14px;border:1px solid #d8dce3;border-radius:8px;font-size:14px;outline:none;background:#fff}
input[type=text]:focus,select:focus{border-color:#3b6fed}
select{flex:0 0 auto;min-width:170px}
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
.kpis{display:flex;flex-wrap:wrap;gap:12px;margin-top:16px}
.kpi{background:#fff;border:1px solid #e6e9ef;border-radius:10px;padding:14px 18px;min-width:130px}
.kpi b{display:block;font-size:22px;color:#3b6fed;font-weight:600}
.kpi span{font-size:12px;color:#8a9099}
.bar-row{display:flex;align-items:center;gap:10px;font-size:12px;margin:5px 0}
.bar-row i{font-style:normal;color:#555b66;min-width:90px}
.track{background:#eef0f4;border-radius:4px;height:10px;width:180px;overflow:hidden}
.track div{height:100%;background:#3b6fed}
code{font-size:12px;color:#555b66;word-break:break-all}
</style>
</head>
<body>
<div class="wrap">
  <div class="nav"><a class="on" id="nav-ask" onclick="show('ask')">检索问答</a><a id="nav-runs" onclick="show('runs')">运行看板</a></div>
  <div id="page-ask">
  <h1>项目文档问答</h1>
  <div class="sub">13 份文档 · 128 条切片 · 可切换五种检索策略 · 答案始终可回溯到原文</div>
  <div class="bar">
    <input type="text" id="q" placeholder="试试：为什么把阈值从0.80调到0.92" autocomplete="off">
    <select id="mode">
      <option value="hybrid">融合（TF-IDF+BM25）</option>
      <option value="tfidf">TF-IDF 余弦</option>
      <option value="bm25">BM25</option>
      <option value="vec">向量（余弦）</option>
      <option value="fused">融合+向量</option>
    </select>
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
  <div id="page-runs" style="display:none">
  <h1>运行看板</h1>
  <div class="sub">读取 agent/data/run_log.jsonl · 每次问答与 Agent 运行自动留痕 · 刷新页面取最新</div>
  <div class="kpis" id="kpis"></div>
  <div class="card"><h2>检索策略分布</h2><div id="modes"></div></div>
  <div class="card"><h2>最近运行明细</h2><table id="runs-table"><tr><th>时间</th><th>类型</th><th>策略/轨迹</th><th>耗时</th><th>状态</th></tr></table></div>
  </div>
</div>
<script>
function esc(s){var d=document.createElement('div');d.textContent=(s===undefined||s===null)?'':s;return d.innerHTML;}
function show(k){
  document.getElementById('page-ask').style.display=k==='ask'?'':'none';
  document.getElementById('page-runs').style.display=k==='runs'?'':'none';
  document.getElementById('nav-ask').className=k==='ask'?'on':'';
  document.getElementById('nav-runs').className=k==='runs'?'on':'';
  if(k==='runs')loadRuns();
}
function ask(q){
  if(!q.trim())return;
  document.getElementById('q').value=q;
  var mode=document.getElementById('mode').value;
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
    if(d.error){document.getElementById('out').innerHTML='<div class="card note">'+esc(d.error)+'</div>';return;}
    var h='';
    h+='<div class="card"><h2>回答 <span class="tag">'+esc(d.mode_label)+'</span><span class="tag">'+d.elapsed_ms+'ms</span></h2><div class="answer">'+esc(d.answer)+'</div></div>';
    h+='<div class="card"><h2>实际用于生成的 top-3 依据</h2>';
    d.selected.forEach(function(x,i){
      h+='<div class="hit"><span class="src">'+(i+1)+'. '+esc(x.source)+' &gt; '+esc(x.crumb)+'</span>'+
         '<span class="score">score '+Number(x.score).toFixed(3)+'</span>'+
         '<div class="txt">'+esc(x.text)+'</div></div>';
    });
    h+='</div>';
    h+='<div class="card"><h2>三路打分对比（各取 top-3 文件名）</h2><table><tr><th>排名</th>'+
       '<th class="cmp-col">TF-IDF 余弦</th><th class="cmp-col">BM25</th><th>融合（TF-IDF+BM25）</th></tr>';
    for(var i=0;i<3;i++){
      h+='<tr><td>'+(i+1)+'</td><td class="cmp-col">'+esc((d.compare.tfidf[i]||{}).source||'—')+'</td>'+
         '<td class="cmp-col">'+esc((d.compare.bm25[i]||{}).source||'—')+'</td><td>'+
         esc((d.compare.hybrid[i]||{}).source||'—')+'</td></tr>';
    }
    h+='</table><div class="note">同一个问题三路召回不同；融合取两路归一化后等权相加，编号类查询靠 TF-IDF，长切片靠 BM25 压住。</div></div>';
    if(d.warning)h+='<div class="card note">'+esc(d.warning)+'</div>';
    document.getElementById('out').innerHTML=h;
  };
  xhr.send('q='+encodeURIComponent(q)+'&mode='+encodeURIComponent(mode));
}
function loadRuns(){
  var xhr=new XMLHttpRequest();
  xhr.open('GET','/runs.json',true);
  xhr.onreadystatechange=function(){
    if(xhr.readyState!==4||xhr.status!==200)return;
    var d=JSON.parse(xhr.responseText),s=d.summary||{};
    var ks=[['总运行',s.total],['问答',s.query],['Agent',s.agent],['平均耗时',s.avg_elapsed_ms+'ms'],
            ['空结果',s.empty_rate+'%'],['护栏拦截',s.guard_total],['工具调用',s.agent_tool_calls]];
    var h='';
    ks.forEach(function(x){h+='<div class="kpi"><b>'+esc(x[1])+'</b><span>'+x[0]+'</span></div>';});
    document.getElementById('kpis').innerHTML=h;
    var mx=1;for(var k in (s.modes||{}))mx=Math.max(mx,s.modes[k]);
    h='';
    for(var m in (s.modes||{})){
      h+='<div class="bar-row"><i>'+esc(m)+'</i><div class="track"><div style="width:'+(s.modes[m]*100/mx)+'%"></div></div><span>'+s.modes[m]+'</span></div>';
    }
    document.getElementById('modes').innerHTML=h||'<div class="note">暂无记录</div>';
    h='<tr><th>时间</th><th>类型</th><th>策略/轨迹</th><th>耗时</th><th>状态</th></tr>';
    (d.rows||[]).forEach(function(r){
      var detail=r.kind==='agent'
        ? '工具 '+r.hits+' 次 · '+r.turns+' 轮 · 护栏 '+r.guard+' 次'+(r.tools&&r.tools.length?' · '+esc(r.tools.join('、')):'')
        : esc(r.mode)+' · 命中 '+r.hits+' 条';
      h+='<tr><td>'+esc(r.ts)+'</td><td>'+(r.kind==='agent'?'Agent':'问答')+'</td><td><code>'+esc(r.question)+'</code><br>'+detail+'</td><td>'+r.elapsed_ms+'ms</td><td>'+esc(r.status)+'</td></tr>';
    });
    document.getElementById('runs-table').innerHTML=h;
  };
  xhr.send();
}
document.getElementById('go').onclick=function(){ask(document.getElementById('q').value)};
document.getElementById('q').onkeydown=function(e){if(e.key==='Enter')ask(this.value)};
show('ask');
</script>
</body>
</html>"""

RUNS_PAGE = PAGE.replace('<div class="nav"><a class="on" id="nav-ask"', '<div class="nav"><a id="nav-ask"') \
                .replace('<a id="nav-runs" onclick="show(\'runs\')">', '<a class="on" id="nav-runs" onclick="show(\'runs\')">') \
                .replace("show('ask');\n</script>", "show('runs');\n</script>")


def brief(hits):
    return [{"source": c["source"], "crumb": c["crumb"],
             "text": c["text"], "score": s} for s, c in hits]


def retrieve(idx, q, mode):
    """按策略召回。向量两路失败时回退融合并给出提示，不让页面 500。"""
    warning = ""
    if mode == "fused":
        try:
            from vector_search import search_fused, load_vectors
            return search_fused(idx, q, TOP_K, load_vectors()), "融合+向量", warning
        except Exception as e:
            warning = "向量通道不可用（%s），已回退融合检索。" % str(e)[:100]
            mode = "hybrid"
    if mode == "vec":
        try:
            from vector_search import search_vec, load_vectors
            return search_vec(idx, q, TOP_K, load_vectors()), "向量（余弦）", warning
        except Exception as e:
            warning = "向量通道不可用（%s），已回退融合检索。" % str(e)[:100]
            mode = "hybrid"
    label = dict(MODES).get(mode, "融合（TF-IDF+BM25）")
    return search(idx, q, TOP_K, mode), label, warning


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        sys.stderr.write("[web] %s\n" % (fmt % args))

    def do_GET(self):
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            body, ctype = PAGE.encode("utf-8"), "text/html; charset=utf-8"
        elif path == "/runs":
            body, ctype = RUNS_PAGE.encode("utf-8"), "text/html; charset=utf-8"
        elif path == "/runs.json":
            rows = read_runs(limit=50)
            body = json.dumps({"summary": summarize_runs(rows), "rows": rows},
                              ensure_ascii=False).encode("utf-8")
            ctype = "application/json; charset=utf-8"
        else:
            body, ctype = b"not found", "text/plain; charset=utf-8"
            self.send_response(404)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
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
        mode = params.get("mode", ["hybrid"])[0]
        if not q:
            self._json({"error": "问题为空"})
            return
        started = time.time()
        idx = load_index(INDEX)
        hits, label, warning = retrieve(idx, q, mode)

        def finish(result, status, answer_head):
            elapsed = int((time.time() - started) * 1000)
            result["elapsed_ms"] = elapsed
            record_run({
                "kind": "query", "source": "web", "question": q, "mode": label,
                "elapsed_ms": elapsed,
                "hits": len(hits), "status": status, "answer_head": answer_head,
            })
            self._json(result)

        result = {
            "question": q, "mode": label, "mode_label": label,
            "warning": warning,
            "selected": brief(hits),
            "compare": {
                "tfidf": brief(search(idx, q, TOP_K, "tfidf")),
                "bm25": brief(search(idx, q, TOP_K, "bm25")),
                "hybrid": brief(search(idx, q, TOP_K, "hybrid")),
            },
        }
        if not hits:
            result["answer"] = "没有检索到相关内容。换个说法，或者确认文档里确实有写。"
            finish(result, "empty", result["answer"])
            return
        ctx = build_context(hits)
        out = call_llm(q, ctx)
        if out:
            result["answer"] = out + "\n\n依据：" + "\n".join(
                "%d. %s > %s" % (i, c["source"], c["crumb"])
                for i, (_, c) in enumerate(hits, 1))
        else:
            result["answer"] = "【未接模型，以下为原文片段】\n\n" + "\n\n".join(
                "【%s > %s】\n%s" % (c["source"], c["crumb"], c["text"][:400])
                for _, c in hits)
        finish(result, "ok", result["answer"])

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
    print("运行看板：http://127.0.0.1:%d/runs" % PORT)
    print("按 Ctrl+C 停止")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
