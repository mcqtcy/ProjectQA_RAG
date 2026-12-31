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
from ask import INDEX, TOP_K, build_context, call_llm, call_llm_stream, refusal_text
from guard import should_refuse
from agent.run_log import record as record_run, read as read_runs, summary as summarize_runs
from metrics import METRICS
try:
    import gateway as _gateway
except Exception:
    _gateway = None
try:
    import trace_report as _trace_report
except Exception:
    _trace_report = None

PORT = 8765
MAX_Q = 500                        # 问题长度上限，防止超长输入拖慢检索
MAX_BODY = 16 * 1024               # 请求体上限 16KB
HERE = os.path.dirname(os.path.abspath(__file__))

MODES = (
    ("hybrid", "融合（TF-IDF+BM25）"),
    ("rerank", "融合+结构重排"),
    ("tfidf", "TF-IDF 余弦"),
    ("bm25", "BM25"),
    ("vec", "向量（余弦）"),
    ("fused", "融合+向量"),
    ("rrf", "三路 RRF"),
    ("expanded", "同义扩展+重排"),
)

PAGE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>项目文档问答 · 本地演示</title>
<style>
:root{
  --primary:#3b6fed;--primary-dark:#2f5bd4;--primary-soft:#eef3ff;
  --bg:#f5f6f8;--surface:#fff;--text:#1f2329;--text-2:#555b66;--muted:#8a9099;
  --line:#e6e9ef;--line-soft:#eef0f4;--radius:10px;--shadow:0 1px 3px rgba(20,30,60,.04),0 8px 24px rgba(20,30,60,.04);
}
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:"Microsoft YaHei","PingFang SC",Arial,sans-serif;background:var(--bg);color:var(--text);line-height:1.65;-webkit-font-smoothing:antialiased}
.wrap{max-width:980px;margin:0 auto;padding:28px 20px 60px}
h1{font-size:20px;font-weight:600;margin-bottom:4px;letter-spacing:-.2px}
.sub{color:var(--muted);font-size:13px;margin-bottom:18px}
.nav{display:flex;gap:22px;margin-bottom:22px;border-bottom:1px solid var(--line);padding-bottom:0}
.nav a{color:var(--muted);text-decoration:none;font-size:14px;cursor:pointer;padding-bottom:10px;border-bottom:2px solid transparent;transition:color .15s,border-color .15s}
.nav a:hover{color:var(--text-2)}
.nav a.on{color:var(--primary);font-weight:600;border-bottom-color:var(--primary)}
.bar{display:flex;gap:8px}
input[type=text],select{flex:1;padding:11px 14px;border:1px solid #d8dce3;border-radius:8px;font-size:14px;outline:none;background:var(--surface);transition:border-color .15s,box-shadow .15s;font-family:inherit}
input[type=text]:focus,select:focus{border-color:var(--primary);box-shadow:0 0 0 3px rgba(59,111,237,.12)}
select{flex:0 0 auto;min-width:170px;cursor:pointer}
button{padding:11px 20px;background:var(--primary);color:#fff;border:0;border-radius:8px;font-size:14px;cursor:pointer;transition:background .15s;white-space:nowrap}
button:hover:not(:disabled){background:var(--primary-dark)}
button:disabled{background:#a9bce8;cursor:wait}
.samples{margin-top:12px;color:var(--muted);font-size:12px;display:flex;flex-wrap:wrap;gap:8px;align-items:center}
.samples a{color:var(--primary);background:var(--primary-soft);border:1px solid #dbe6ff;text-decoration:none;cursor:pointer;display:inline-block;padding:4px 11px;border-radius:999px;transition:background .15s,border-color .15s}
.samples a:hover{background:#e1ebff;border-color:var(--primary)}
.card{background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);padding:18px 20px;margin-top:18px;box-shadow:var(--shadow)}
.card h2{font-size:14px;font-weight:600;margin-bottom:12px;color:#2b3038;display:flex;align-items:center;gap:6px;flex-wrap:wrap}
.card h2 .spacer{flex:1}
.answer{white-space:pre-wrap;font-size:14px;line-height:1.85}
.answer mark{background:#fff3c4;color:inherit;padding:0 2px;border-radius:2px}
.tag{display:inline-block;background:var(--primary-soft);color:var(--primary);border-radius:5px;padding:2px 8px;font-size:12px;font-weight:500}
.tag.ok{background:#e8f7ee;color:#1a7f37}.tag.warn{background:#fff7ed;color:#c2410c}
.copy-btn{background:var(--primary-soft);color:var(--primary);border:0;border-radius:6px;padding:4px 10px;font-size:12px;cursor:pointer}
.copy-btn:hover{background:#e2ebff}
.copy-btn.done{background:#e8f7ee;color:#1a7f37}
.hit{border-left:3px solid var(--primary);padding:6px 0 6px 12px;margin:10px 0;font-size:13px}
.hit .src{color:var(--primary);font-weight:600}
.hit .score{color:var(--muted);font-size:12px;margin-left:6px}
.hit .txt{color:var(--text-2);margin-top:4px;white-space:pre-wrap;max-height:130px;overflow:auto;font-size:12px}
table{width:100%;border-collapse:collapse;font-size:12px}
th,td{text-align:left;padding:8px 10px;border-bottom:1px solid var(--line-soft);vertical-align:top}
th{color:var(--muted);font-weight:500;background:#fafbfc}
tr:last-child td{border-bottom:0}
.cmp-col{border-right:1px solid var(--line-soft)}
.note{color:var(--muted);font-size:12px;margin-top:10px}
.kpis{display:flex;flex-wrap:wrap;gap:12px;margin-top:16px}
.kpi{background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);padding:14px 18px;min-width:130px;box-shadow:var(--shadow)}
.kpi b{display:block;font-size:22px;color:var(--primary);font-weight:600}
.kpi span{font-size:12px;color:var(--muted)}
.bar-row{display:flex;align-items:center;gap:10px;font-size:12px;margin:6px 0}
.bar-row i{font-style:normal;color:var(--text-2);min-width:90px}
.track{background:var(--line-soft);border-radius:4px;height:10px;flex:1;max-width:220px;overflow:hidden}
.track div{height:100%;background:linear-gradient(90deg,var(--primary),#6a95f5);border-radius:4px;transition:width .4s}
code{font-size:12px;color:var(--text-2);word-break:break-all}
.skeleton{height:14px;border-radius:5px;background:linear-gradient(90deg,#eef0f4 25%,#f7f8fa 50%,#eef0f4 75%);background-size:200% 100%;animation:shimmer 1.3s infinite;margin:9px 0}
.skeleton.s1{width:92%}.skeleton.s2{width:76%}.skeleton.s3{width:84%}
@keyframes shimmer{0%{background-position:200% 0}100%{background-position:-200% 0}}
.empty{text-align:center;padding:36px 20px;color:var(--muted)}
.empty .ico{font-size:30px;opacity:.5;margin-bottom:8px}
@media(max-width:640px){
  .wrap{padding:20px 14px 48px}
  .bar{flex-wrap:wrap}.bar input[type=text]{flex:1 1 100%}.bar select{flex:1 1 100%;min-width:0}
  .nav{gap:16px}.samples a{display:block;margin:4px 0}
  .card{padding:15px 14px}.kpi{min-width:calc(50% - 6px);flex:1}
  .track{max-width:none}.bar-row i{min-width:70px}
  table{font-size:11px}th,td{padding:6px 7px}
}
</style>
</head>
<body>
<div class="wrap">
  <div class="nav"><a class="on" id="nav-ask" onclick="show('ask')">检索问答</a><a id="nav-agent" onclick="show('agent')">Agent 多步轨迹</a><a id="nav-runs" onclick="show('runs')">运行看板</a></div>
  <div id="page-ask">
  <h1>项目文档问答</h1>
  <div class="sub">13 份文档 · 145 条切片 · 可切换八种检索策略 · 答案始终可回溯到原文</div>
  <div class="bar">
    <input type="text" id="q" placeholder="试试：为什么把阈值从0.80调到0.95" autocomplete="off">
    <select id="mode">
      <option value="hybrid">融合（TF-IDF+BM25）</option>
      <option value="rerank">融合+结构重排</option>
      <option value="tfidf">TF-IDF 余弦</option>
      <option value="bm25">BM25</option>
      <option value="vec">向量（余弦）</option>
      <option value="fused">融合+向量</option>
<option value="rrf">三路 RRF</option>
<option value="expanded">同义扩展+重排</option>
    </select>
    <button id="go">提问</button>
    <button id="go-stream" style="background:#eef3ff;color:#3b6fed;border:1px solid #dbe6ff" onclick="askStream(document.getElementById('q').value)">流式</button>
  </div>
  <div class="samples">试试：
    <a onclick="ask('为什么把阈值从0.80调到0.95')">阈值为什么改</a>
    <a onclick="ask('6条质检规则分别是查什么的')">质检规则</a>
    <a onclick="ask('rotten类的AP是多少')">rotten 类 AP</a>
    <a onclick="ask('选课推荐的算法是什么')">推荐算法</a>
  </div>
  <div id="out"></div>
  </div>
  <div id="page-agent" style="display:none">
  <h1>Mini Agent · 跨源多步任务规划案例</h1>
  <div class="sub">标准 Function Calling 多轮工具调用 · fact_guard 确定性防幻觉护栏 · 12 条异常兜底与护栏单测全通过（v2 结果级核验）</div>
  <div class="card">
    <h2>典型复合问题 <span class="tag">跨源：数据库 + 文档</span></h2>
    <div class="answer">香蕉数据集里按 0.95 阈值有多少张超大框？为什么要把默认 0.80 阈值调到 0.95 而不是 0.92？</div>
  </div>
  <div class="card">
    <h2>多轮工具调用轨迹 <span class="tag ok">fact_guard 校验通过</span></h2>
    <div class="hit"><span class="src">第 1 轮 · query_banana_db</span><span class="score">SELECT COUNT(DISTINCT image_name) FROM boxes WHERE (w * h) &gt; 0.95</span><div class="txt">返回：0 张（先拿数据库真实数字，杜绝模型凭空编造）</div></div>
    <div class="hit"><span class="src">第 2 轮 · search_docs</span><span class="score">query: "阈值校准 0.95 0.92 0.90 0.80"</span><div class="txt">命中 banana_数据分析报告.md / banana_质检报告.md：默认 0.80 报 22 张（2.4%）；0.90 与 0.92 均为 2 张（0.2%，均为贴边特写），0.95 为 0 张、923/923 通过，采用 0.95。</div></div>
    <div class="hit"><span class="src">第 3 轮 · 汇总交付</span><span class="score">护栏核验：query_banana_db + search_docs 均在轨迹中</span><div class="txt">输出最终答案并标注工具来源；若跳过工具直接声称数据库数字，fact_guard 在当轮拦截并打回补查（见 src/agent/test_agent_guard.py 12 条单测）。</div></div>
  </div>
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
// 把问题里的关键词在（已转义的）文本中标黄；只取长度>=2的词，避免满屏高亮
function hl(text,q){
  var t=text;
  var words=(q.match(/[\u4e00-\u9fa5A-Za-z0-9]{2,}/g)||[]).filter(function(w,i,a){return a.indexOf(w)===i}).slice(0,8);
  words.forEach(function(w){var e=esc(w);t=t.split(e).join('<mark>'+e+'</mark>')});
  return t;
}
function copyAnswer(btn){
  var txt=document.getElementById('answer-text').innerText;
  if(navigator.clipboard&&navigator.clipboard.writeText){navigator.clipboard.writeText(txt)}
  else{var ta=document.createElement('textarea');ta.value=txt;document.body.appendChild(ta);ta.select();document.execCommand('copy');document.body.removeChild(ta)}
  btn.textContent='已复制';btn.className='copy-btn done';
  setTimeout(function(){btn.textContent='复制答案';btn.className='copy-btn'},1600);
}
function exportMd(){
  var ans=document.getElementById('answer-text').innerText;
  var q=document.getElementById('q').value;
  var mode=document.getElementById('mode').value;
  var md='# RAG 问答记录\\n\\n- **问题**：'+q+'\\n- **策略**：'+mode+'\\n- **时间**：'+new Date().toLocaleString()+'\\n\\n## 回答\\n\\n'+ans+'\\n';
  var blob=new Blob([md],{type:'text/markdown;charset=utf-8'});
  var a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download='rag_answer.md';a.click();URL.revokeObjectURL(a.href);
}
function show(k){
  document.getElementById('page-ask').style.display=k==='ask'?'':'none';
  document.getElementById('page-agent').style.display=k==='agent'?'':'none';
  document.getElementById('page-runs').style.display=k==='runs'?'':'none';
  document.getElementById('nav-ask').className=k==='ask'?'on':'';
  document.getElementById('nav-agent').className=k==='agent'?'on':'';
  document.getElementById('nav-runs').className=k==='runs'?'on':'';
  if(k==='runs')loadRuns();
}
function ask(q){
  if(!q.trim())return;
  document.getElementById('q').value=q;
  var mode=document.getElementById('mode').value;
  var btn=document.getElementById('go');btn.disabled=true;btn.textContent='检索中…';
  document.getElementById('out').innerHTML='<div class="card"><h2>正在检索 145 条切片…</h2><div class="skeleton s1"></div><div class="skeleton s2"></div><div class="skeleton s3"></div></div>';
  var xhr=new XMLHttpRequest();
  xhr.open('POST','/ask',true);
  xhr.setRequestHeader('Content-Type','application/x-www-form-urlencoded');
  xhr.onreadystatechange=function(){
    if(xhr.readyState!==4)return;
    btn.disabled=false;btn.textContent='提问';
    if(xhr.status!==200){document.getElementById('out').innerHTML='<div class="card note">请求失败：'+xhr.status+'</div>';return;}
    var d=JSON.parse(xhr.responseText);
    if(d.error){document.getElementById('out').innerHTML='<div class="card note">'+esc(d.error)+'</div>';return;}
    var isEmpty=(d.status==='empty');
    var h='';
    h+='<div class="card"><h2>回答 <span class="tag">'+esc(d.mode_label)+'</span>'+
       '<span class="tag '+(isEmpty?'warn':'ok')+'">'+(isEmpty?'未命中':d.elapsed_ms+'ms')+'</span>'+
       '<span class="spacer"></span><button class="copy-btn" onclick="exportMd()">导出 MD</button><button class="copy-btn" id="copybtn" onclick="copyAnswer(this)">复制答案</button></h2>'+
       '<div class="answer" id="answer-text">'+hl(esc(d.answer),q)+'</div></div>';
    if(!d.selected.length){
      h+='<div class="card"><div class="empty"><div class="ico">⌕</div><div>知识库里没有相关切片</div>'+
         '<div class="note">换一个说法，或从上方示例里挑一个问题试试。</div></div></div>';
    }else{
    h+='<div class="card"><h2>实际用于生成的 top-3 依据</h2>';
    d.selected.forEach(function(x,i){
      h+='<div class="hit"><span class="src">'+(i+1)+'. '+esc(x.source)+' &gt; '+esc(x.crumb)+'</span>'+
         '<span class="score">score '+Number(x.score).toFixed(3)+'</span>'+
         '<div class="txt">'+hl(esc(x.text),q)+'</div></div>';
    });
    }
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
function askStream(q){
  if(!q.trim())return;
  document.getElementById('q').value=q;
  var mode=document.getElementById('mode').value;
  var btn=document.getElementById('go');var sbtn=document.getElementById('go-stream');
  btn.disabled=true;sbtn.disabled=true;sbtn.textContent='生成中…';
  var out=document.getElementById('out');
  out.innerHTML='<div class="card"><h2 id="st-title">流式回答 <span class="tag">连接中…</span></h2><div class="answer" id="st-answer"></div><div class="note" id="st-note"></div></div><div class="card" id="st-src" style="display:none"><h2>实际用于生成的 top-3 依据</h2><div id="st-src-body"></div></div>';
  var answerEl=document.getElementById('st-answer'),noteEl=document.getElementById('st-note'),titleEl=document.getElementById('st-title');
  var acc='',buf='',t0=performance.now(),firstMs=null,NL=String.fromCharCode(10);
  function resetBtn(){btn.disabled=false;sbtn.disabled=false;sbtn.textContent='流式';}
  function handleBlock(blk){
    if(!blk.trim())return;
    var ev='',data='';
    blk.split(NL).forEach(function(line){
      if(line.indexOf('event:')===0)ev=line.slice(6).trim();
      else if(line.indexOf('data:')===0)data+=line.slice(5).trim();
    });
    if(!data)return;
    var obj=JSON.parse(data);
    if(ev==='meta'){
      titleEl.innerHTML='流式回答 <span class="tag">'+esc(obj.mode)+'</span>';
      if(obj.sources&&obj.sources.length){
        var sb=document.getElementById('st-src');sb.style.display='';
        var h='';
        obj.sources.forEach(function(x){
          h+='<div class="hit"><span class="src">'+x.n+'. '+esc(x.source)+' &gt; '+esc(x.crumb)+'</span><span class="score">score '+Number(x.score).toFixed(3)+'</span></div>';
        });
        document.getElementById('st-src-body').innerHTML=h;
      }
    }else if(ev==='delta'){
      got=true;
      if(firstMs===null)firstMs=Math.round(performance.now()-t0);
      acc+=obj.text;answerEl.textContent=acc;
    }else if(ev==='done'){
      resetBtn();
      if(obj.status==='refused'){
        titleEl.innerHTML='已拒答 <span class="tag">'+esc(obj.reason||'覆盖度不足')+'</span>';
        noteEl.textContent='拒答 · 未返回依据 · 覆盖度 '+(obj.coverage==null?'—':obj.coverage)+
          ' · 共 '+obj.chars+' 字 · 总耗时 '+obj.elapsed_ms+'ms';
      }else{
        noteEl.textContent='来源：'+(obj.generator==='llm'?'大模型流式生成':(obj.generator==='extractive'?'抽取式原文片段（未接模型或模型不可用）':'未命中'))+
          ' · 共 '+obj.chars+' 字 · 首段 '+(firstMs===null?'—':firstMs+'ms')+' · 总耗时 '+obj.elapsed_ms+'ms';
      }
    }
  }
  fetch('/ask/stream',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},body:'q='+encodeURIComponent(q)+'&mode='+encodeURIComponent(mode)})
  .then(function(res){
    if(!res.ok)throw new Error('HTTP '+res.status);
    var ct=res.headers.get('Content-Type')||'';
    if(ct.indexOf('text/event-stream')<0){return res.json().then(function(d){throw new Error(d.error||'非流式响应')});}
    var reader=res.body.getReader(),dec=new TextDecoder('utf-8');
    function pump(){
      return reader.read().then(function(r){
        if(r.done){if(buf.trim())handleBlock(buf);return;}
        buf+=dec.decode(r.value,{stream:true});
        var parts=buf.split(NL+NL);
        buf=parts.pop();
        parts.forEach(handleBlock);
        return pump();
      });
    }
    return pump();
  })
  .catch(function(e){resetBtn();answerEl.textContent='流式请求失败：'+e.message;});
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
    return [{"slice_id": c["id"], "source": c["source"], "crumb": c["crumb"],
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
    if mode == "rrf":
        try:
            from vector_search import search_rrf, load_vectors
            return search_rrf(idx, q, TOP_K, load_vectors()), "三路 RRF", warning
        except Exception as e:
            warning = "向量通道不可用（%s），已回退融合检索。" % str(e)[:100]
            mode = "hybrid"
    if mode == "expanded":
        try:
            from query_expand import expand_query
            return search(idx, expand_query(q), TOP_K, "rerank"), "同义扩展+重排", warning
        except Exception as e:
            warning = "同义扩展不可用（%s），已回退重排检索。" % str(e)[:100]
            mode = "rerank"
    if mode == "vec":
        try:
            from vector_search import search_vec, load_vectors
            return search_vec(idx, q, TOP_K, load_vectors()), "向量（余弦）", warning
        except Exception as e:
            warning = "向量通道不可用（%s），已回退融合检索。" % str(e)[:100]
            mode = "hybrid"
    label = dict(MODES).get(mode, "融合（TF-IDF+BM25）")
    return search(idx, q, TOP_K, mode), label, warning


def render_traces_page(summary):
    """极小 Trace 看板：服务端拼 HTML，避免引入前端依赖。"""
    rows = []
    for name, p in summary.get("by_provider", {}).items():
        rows.append(
            "<tr><td>%s</td><td>%d</td><td>%.2f%%</td><td>%.2f</td><td>%.2f</td>"
            "<td>%d</td><td>%.6f</td><td>%s</td></tr>" % (
                html.escape(name), p["requests"], p["success_rate_pct"], p["avg_latency_ms"],
                p["p95_latency_ms"], p["prompt_tokens_est"] + p["completion_tokens_est"],
                p["cost_estimate"], html.escape(p.get("last_error", "") or "-")))
    if not rows:
        rows.append('<tr><td colspan="8">暂无 Trace 记录（调用网关后自动写入 gateway_trace.jsonl）</td></tr>')
    errors = []
    for e in summary.get("recent_errors", []):
        errors.append("<li>%s | %s | HTTP %s | %s</li>" % (
            html.escape(str(e.get("ts") or "")), html.escape(str(e.get("provider") or "")),
            html.escape(str(e.get("http_status") or "")), html.escape(str(e.get("error") or ""))))
    err_html = "<ul>%s</ul>" % "".join(errors) if errors else "<p>暂无错误</p>"
    lat = summary.get("latency_ms", {})
    return """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>Trace 看板 · ProjectQA_RAG</title>
<style>body{font-family:'Microsoft YaHei',Arial,sans-serif;max-width:1000px;margin:24px auto;padding:0 16px;color:#222}
h1{font-size:20px;color:#1f3864}.cards{display:flex;flex-wrap:wrap;gap:12px;margin:14px 0}
.card{border:1px solid #dfe3ea;border-radius:8px;padding:10px 14px;min-width:140px;background:#f8fafc}
.card b{display:block;font-size:18px;color:#1f3864}table{width:100%%;border-collapse:collapse;font-size:13px}
th,td{border:1px solid #dfe3ea;padding:6px 8px;text-align:left}th{background:#f1f4f9}
a{color:#2e75b6}</style></head><body>
<h1>网关 Trace 看板</h1><p>Trace 路径：%s · <a href="/traces.json">JSON</a> · <a href="/metrics">Prometheus</a> · <a href="/">返回问答</a></p>
<div class="cards">
<div class="card"><b>%d</b>总调用</div><div class="card"><b>%.2f%%</b>成功率</div>
<div class="card"><b>%d</b>重试</div><div class="card"><b>%d</b>降级</div>
<div class="card"><b>%d</b>限流拒绝</div><div class="card"><b>%d</b>Token 估算</div>
<div class="card"><b>%.6f</b>成本估算</div><div class="card"><b>%.2f ms</b>P95 延迟</div>
</div>
<h2>按 Provider</h2>
<table><tr><th>provider</th><th>调用</th><th>成功率</th><th>平均延迟ms</th><th>P95ms</th><th>token估算</th><th>成本估算</th><th>最近错误</th></tr>
%s</table>
<h2>最近错误</h2>%s
<p style="color:#888;font-size:12px">Token/成本为按字符估算的近似值；延迟为毫秒。</p>
</body></html>""" % (
        html.escape(str(summary.get("path", ""))), summary.get("total", 0),
        summary.get("success_rate_pct", 0.0), summary.get("retries", 0),
        summary.get("fallbacks", 0), summary.get("rate_limited", 0),
        summary.get("total_tokens_est_total", 0), summary.get("cost_estimate_total", 0.0),
        lat.get("p95", 0.0), "".join(rows), err_html)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        sys.stderr.write("[web] %s\n" % (fmt % args))

    # ---- 指标埋点：外层统一计时与计数，不改动原有处理逻辑 ----
    def send_response(self, code, message=None):
        self._last_status = int(code)
        super().send_response(code, message)

    def do_GET(self):
        path = urlparse(self.path).path
        started = time.time()
        self._last_status = 200
        try:
            self._do_GET()
        finally:
            METRICS.record(path, getattr(self, "_last_status", 200),
                          (time.time() - started) * 1000)

    def do_POST(self):
        path = urlparse(self.path).path
        started = time.time()
        self._last_status = 200
        try:
            self._do_POST()
        finally:
            METRICS.record(path, getattr(self, "_last_status", 200),
                          (time.time() - started) * 1000)

    def _do_GET(self):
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
        elif path == "/health":
            # 探活：索引在不在 + 进程活了多久，给 ops/health_check.sh 用
            snap = METRICS.snapshot()
            body = json.dumps({
                "status": "ok" if os.path.exists(INDEX) else "degraded",
                "index": os.path.exists(INDEX),
                "uptime_s": snap["uptime_s"],
                "total_requests": snap["total_requests"],
            }, ensure_ascii=False).encode("utf-8")
            ctype = "application/json; charset=utf-8"
        elif path == "/metrics":
            # Prometheus 文本格式：不引入 prometheus_client，标准库直接拼
            text = METRICS.prometheus()
            if _gateway is not None:
                text += _gateway.metrics_prometheus()
            body = text.encode("utf-8")
            ctype = "text/plain; version=0.0.4; charset=utf-8"
        elif path == "/metrics.json":
            snap = METRICS.snapshot()
            if _gateway is not None:
                snap["llm_gateway"] = _gateway.metrics_snapshot()
                try:
                    snap["llm_gateway"]["circuits"] = _gateway.get_gateway().circuit_snapshot()
                except Exception:
                    pass
            body = json.dumps(snap, ensure_ascii=False).encode("utf-8")
            ctype = "application/json; charset=utf-8"
        elif path == "/traces.json":
            if _trace_report is None:
                body = json.dumps({"error": "trace_report 不可用"}, ensure_ascii=False).encode("utf-8")
            else:
                body = json.dumps(_trace_report.summarize_trace(), ensure_ascii=False).encode("utf-8")
            ctype = "application/json; charset=utf-8"
        elif path == "/traces":
            if _trace_report is None:
                body = "trace_report 不可用".encode("utf-8")
                ctype = "text/plain; charset=utf-8"
            else:
                summary = _trace_report.summarize_trace()
                body = render_traces_page(summary).encode("utf-8")
                ctype = "text/html; charset=utf-8"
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

    def _do_POST(self):
        if urlparse(self.path).path == "/ask/stream":
            self._do_stream()
            return
        if urlparse(self.path).path != "/ask":
            self.send_response(404)
            self.end_headers()
            return
        length = int(self.headers.get("Content-Length", 0))
        if length <= 0 or length > MAX_BODY:
            self._json({"error": "请求体为空或过大"})
            return
        params = parse_qs(self.rfile.read(length).decode("utf-8", "ignore"))
        q = params.get("q", [""])[0].strip()
        mode = params.get("mode", ["hybrid"])[0]
        if mode not in dict(MODES):
            mode = "hybrid"          # 策略白名单，非法值回退默认，不让检索层抛异常
        if not q:
            self._json({"error": "问题为空"})
            return
        if len(q) > MAX_Q:
            self._json({"error": "问题过长，请控制在 %d 字以内" % MAX_Q})
            return
        started = time.time()
        try:
            idx = load_index(INDEX)
        except (OSError, ValueError, KeyError) as e:
            self._json({"error": "索引不可用（%s），请先运行 python build_index.py" % str(e)[:80]})
            return
        hits, label, warning = retrieve(idx, q, mode)

        def finish(result, status, answer_head):
            elapsed = int((time.time() - started) * 1000)
            result["elapsed_ms"] = elapsed
            result["status"] = status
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
        refused, why, ev = should_refuse(idx, q, hits)
        if refused:
            result["refused"] = {"reason": why, "coverage": round(ev.get("coverage", 0.0), 4)}
            result["selected"] = []
            result["compare"] = {"tfidf": [], "bm25": [], "hybrid": []}
            result["evidence"] = []
            result["answer"] = refusal_text(why, ev)
            finish(result, "refused", result["answer"])
            return
        ctx = build_context(hits)
        out = call_llm(q, ctx)
        if out:
            result["answer"] = out + "\n\n依据：" + "\n".join(
                "%d. [S%d] 切片#%d · %s > %s" % (i, i, c["id"], c["source"], c["crumb"])
                for i, (_, c) in enumerate(hits, 1))
        else:
            result["answer"] = "【未接模型，以下为原文片段】\n\n" + "\n\n".join(
                "【S%d 切片#%d · %s > %s】\n%s" % (i, c["id"], c["source"], c["crumb"], c["text"][:400])
                for i, (_, c) in enumerate(hits, 1))
        finish(result, "ok", result["answer"])

    def _sse(self, event, obj):
        """写一条 SSE 事件（event + 单行 JSON data + 空行），立即 flush 保证前端逐段收到。"""
        frame = "event: %s\ndata: %s\n\n" % (event, json.dumps(obj, ensure_ascii=False))
        self.wfile.write(frame.encode("utf-8"))
        self.wfile.flush()

    def _do_stream(self):
        """POST /ask/stream：检索 top-3 后流式生成（SSE）。

        事件序列：meta（问题/策略/依据）→ 多个 delta（文本增量）→ done（耗时/字数/来源）。
        有模型 key 且调用成功：generator=llm，逐段转发模型增量，末尾补「依据」清单；
        没 key 或上游失败：generator=extractive，把原文片段分块发完，仍带出处；
        命中为空：generator=none，发一条拒答并保持 SSE 格式完整。
        """
        length = int(self.headers.get("Content-Length", 0))
        if length <= 0 or length > MAX_BODY:
            self._json({"error": "请求体为空或过大"})
            return
        params = parse_qs(self.rfile.read(length).decode("utf-8", "ignore"))
        q = params.get("q", [""])[0].strip()
        mode = params.get("mode", ["hybrid"])[0]
        if mode not in dict(MODES):
            mode = "hybrid"
        if not q:
            self._json({"error": "问题为空"})
            return
        if len(q) > MAX_Q:
            self._json({"error": "问题过长，请控制在 %d 字以内" % MAX_Q})
            return
        started = time.time()
        try:
            idx = load_index(INDEX)
        except (OSError, ValueError, KeyError) as e:
            self._json({"error": "索引不可用（%s），请先运行 python build_index.py" % str(e)[:80]})
            return
        hits, label, warning = retrieve(idx, q, mode)
        refused, why, ev = should_refuse(idx, q, hits)
        refusal_reason = why if refused else None
        refusal_coverage = round(ev.get("coverage", 0.0), 4) if refused else None
        sources = [] if refused else [
            {"n": i, "slice_id": c["id"], "source": c["source"], "crumb": c["crumb"],
             "score": round(score, 4), "text": c["text"][:400]}
            for i, (score, c) in enumerate(hits, 1)]

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        self.close_connection = True

        def finish(text, status, generator):
            elapsed = int((time.time() - started) * 1000)
            try:
                record_run({"kind": "query", "source": "web", "question": q, "mode": label,
                            "elapsed_ms": elapsed, "hits": len(hits), "status": status,
                            "answer_head": text})
            except Exception:
                pass  # 埋点写入失败（只读目录/磁盘满）不应打断回答
            self._sse("done", {"elapsed_ms": elapsed, "chars": len(text),
                               "generator": generator, "status": status,
                               "reason": refusal_reason, "coverage": refusal_coverage})

        try:
            self._sse("meta", {"question": q, "mode": label, "sources": sources,
                               "stream": True, "warning": warning,
                               "status": "refused" if refused else "ok",
                               "reason": refusal_reason, "coverage": refusal_coverage})
            if refused:
                text = refusal_text(why, ev)
                self._sse("delta", {"text": text})
                finish(text, "refused", "none")
                return

            ctx = build_context(hits)
            citations = "\n\n依据：\n" + "\n".join(
                "%d. [S%d] 切片#%d · %s > %s" % (i, i, c["id"], c["source"], c["crumb"])
                for i, (_, c) in enumerate(hits, 1))
            parts = []
            for piece in call_llm_stream(q, ctx):
                parts.append(piece)
                self._sse("delta", {"text": piece})
            if parts:
                generator, status = "llm", "ok"
            else:
                generator, status = "extractive", "ok"
                fallback = "【未接模型或模型暂不可用，以下为原文片段】" + "\n\n" + "\n\n".join(
                    "【S%d 切片#%d · %s > %s】\n%s" % (i, c["id"], c["source"], c["crumb"], c["text"][:400])
                    for i, (_, c) in enumerate(hits, 1))
                for i in range(0, len(fallback), 48):
                    chunk = fallback[i:i + 48]
                    parts.append(chunk)
                    self._sse("delta", {"text": chunk})
            self._sse("delta", {"text": citations})
            parts.append(citations)
            finish("".join(parts), status, generator)
        except (BrokenPipeError, ConnectionResetError):
            return                  # 客户端中途断开（关页面/取消请求），不算服务异常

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
    host = os.environ.get("RAG_HOST", "127.0.0.1")
    srv = ThreadingHTTPServer((host, PORT), Handler)
    print("问答页已启动：http://%s:%d" % (host, PORT))
    print("运行看板：http://127.0.0.1:%d/runs" % PORT)
    print("按 Ctrl+C 停止")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
