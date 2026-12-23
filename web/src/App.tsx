import { useEffect, useRef, useState } from 'react';

import { AskError, MODES, askOnce, streamAsk } from './api';
import type { AskDone, AskMeta, AskResult } from './types';

interface HistoryItem {
  id: number;
  question: string;
  mode: string;
  elapsedMs: number | null;
  ok: boolean;
}

const HISTORY_KEY = 'qarag.console.history';
const EXAMPLES = ['为什么把阈值从 0.80 调到 0.92？', '六条质检规则分别是什么？', 'CourseHub 登录鉴权流程是什么？'];

function loadHistory(): HistoryItem[] {
  try {
    const raw = localStorage.getItem(HISTORY_KEY);
    return raw ? (JSON.parse(raw) as HistoryItem[]) : [];
  } catch {
    return [];
  }
}

function modeLabel(value: string): string {
  return MODES.find((item) => item.value === value)?.label ?? value;
}

export default function App() {
  const [question, setQuestion] = useState('');
  const [mode, setMode] = useState('hybrid');
  const [busy, setBusy] = useState<'idle' | 'stream' | 'ask'>('idle');
  const [answer, setAnswer] = useState('');
  const [meta, setMeta] = useState<AskMeta | null>(null);
  const [doneInfo, setDoneInfo] = useState<AskDone | null>(null);
  const [compare, setCompare] = useState<AskResult | null>(null);
  const [error, setError] = useState('');
  const [copied, setCopied] = useState(false);
  const [history, setHistory] = useState<HistoryItem[]>(loadHistory);
  const abortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    try {
      localStorage.setItem(HISTORY_KEY, JSON.stringify(history.slice(0, 10)));
    } catch {
      /* 隐私模式禁用存储时忽略 */
    }
  }, [history]);

  function remember(q: string, m: string, elapsedMs: number | null, ok: boolean) {
    setHistory((prev) => [{ id: Date.now(), question: q, mode: m, elapsedMs, ok }, ...prev].slice(0, 10));
  }

  function resetOutput() {
    setAnswer('');
    setMeta(null);
    setDoneInfo(null);
    setCompare(null);
    setError('');
    setCopied(false);
  }

  async function copyAnswer() {
    if (!answer) return;
    try {
      if (!navigator.clipboard?.writeText) throw new Error('clipboard unavailable');
      await navigator.clipboard.writeText(answer);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      setError('复制失败，请手动选择回答文本');
    }
  }

  async function runStream() {
    const q = question.trim();
    if (!q || busy !== 'idle') return;
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    resetOutput();
    setBusy('stream');
    const started = performance.now();
    try {
      await streamAsk(
        q,
        mode,
        {
          onMeta: (m) => setMeta(m),
          onDelta: (text) => setAnswer((prev) => prev + text),
          onDone: (done) => {
            setDoneInfo(done);
            remember(q, mode, done.elapsed_ms, true);
          },
        },
        controller.signal,
      );
    } catch (err) {
      if ((err as Error).name === 'AbortError') {
        setError('已停止生成');
        remember(q, mode, Math.round(performance.now() - started), false);
      } else {
        setError(err instanceof AskError ? err.message : `请求失败：${String(err)}`);
        remember(q, mode, Math.round(performance.now() - started), false);
      }
    } finally {
      setBusy('idle');
    }
  }

  async function runOnce() {
    const q = question.trim();
    if (!q || busy !== 'idle') return;
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    resetOutput();
    setBusy('ask');
    const started = performance.now();
    try {
      const result = await askOnce(q, mode, controller.signal);
      setCompare(result);
      setAnswer(result.answer);
      setMeta({
        question: result.question,
        mode: result.mode_label,
        sources: result.selected.map((src, i) => ({ ...src, n: i + 1 })),
        stream: false,
        warning: result.warning,
      });
      remember(q, mode, Math.round(performance.now() - started), true);
    } catch (err) {
      setError(err instanceof AskError ? err.message : `请求失败：${String(err)}`);
      remember(q, mode, Math.round(performance.now() - started), false);
    } finally {
      setBusy('idle');
    }
  }

  function stop() {
    abortRef.current?.abort();
  }

  const streaming = busy === 'stream';
  const showResult = Boolean(meta || answer || error);

  return (
    <div className="page">
      <header className="topbar">
        <div>
          <h1>ProjectQA_RAG 问答控制台</h1>
          <p className="subtitle">React + TypeScript · 调用 web_ui.py 的 /ask/stream（SSE）与 /ask</p>
        </div>
        <a className="link" href="/runs" target="_blank" rel="noreferrer">
          运行看板 ↗
        </a>
      </header>

      <div className="layout">
        <section className="card">
          <label className="field" htmlFor="mode">
            检索策略
          </label>
          <select id="mode" value={mode} onChange={(e) => setMode(e.target.value)} disabled={busy !== 'idle'}>
            {MODES.map((item) => (
              <option key={item.value} value={item.value}>
                {item.label}
              </option>
            ))}
          </select>

          <label className="field" htmlFor="question">
            问题
          </label>
          <textarea
            id="question"
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            placeholder="例如：为什么把阈值从 0.80 调到 0.92？"
            rows={3}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) void runStream();
            }}
          />
          <div className="examples" aria-label="示例问题">
            {EXAMPLES.map((item) => (
              <button
                key={item}
                type="button"
                className="example"
                disabled={busy !== 'idle'}
                onClick={() => setQuestion(item)}
              >
                {item}
              </button>
            ))}
          </div>

          <div className="actions">
            <button type="button" className="primary" onClick={() => void runStream()} disabled={busy !== 'idle' || !question.trim()}>
              {streaming ? '生成中…' : '流式提问（SSE）'}
            </button>
            <button type="button" onClick={() => void runOnce()} disabled={busy !== 'idle' || !question.trim()}>
              {busy === 'ask' ? '请求中…' : '一次性提问（含三路对比）'}
            </button>
            <button type="button" className="ghost" onClick={stop} disabled={busy === 'idle'}>
              停止
            </button>
          </div>
          <p className="hint">Ctrl / Cmd + Enter 触发流式提问；两种方式都会写入 /runs 运行看板。</p>
        </section>

        <aside className="card">
          <div className="sectionHead">
            <h2>最近提问</h2>
            {history.length > 0 && (
              <button type="button" className="linkBtn" onClick={() => setHistory([])}>
                清空
              </button>
            )}
          </div>
          {history.length === 0 ? (
            <p className="muted">暂无记录</p>
          ) : (
            <ul className="history">
              {history.map((item) => (
                <li key={item.id}>
                  <button
                    type="button"
                    className="historyItem"
                    onClick={() => {
                      setQuestion(item.question);
                      setMode(item.mode);
                    }}
                  >
                    <span className="historyQ">{item.question}</span>
                    <span className="historyMeta">
                      {modeLabel(item.mode)} · {item.elapsedMs === null ? '已停止' : `${item.elapsedMs} ms`}
                      {item.ok ? '' : ' · 失败'}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </aside>
      </div>

      {showResult && (
        <section className="card result">
          <div className="badges">
            {meta && <span className="badge">{meta.mode}</span>}
            {doneInfo && <span className="badge">generator: {doneInfo.generator}</span>}
            {doneInfo && <span className="badge">{doneInfo.elapsed_ms} ms</span>}
            {doneInfo && <span className="badge">{doneInfo.chars} 字</span>}
            {streaming && <span className="badge live">流式接收中…</span>}
          </div>

          {error && <div className="error">{error}</div>}
          {meta?.warning && <div className="warning">{meta.warning}</div>}

          {answer && (
            <div className="answerBlock">
              <div className="answerHead">
                <span className="answerLabel">回答</span>
                <button type="button" className="mini" onClick={() => void copyAnswer()} disabled={streaming}>
                  {copied ? '已复制' : '复制答案'}
                </button>
              </div>
              <pre className="answer" aria-live="polite">
                {answer}
                {streaming && <span className="cursor">▍</span>}
              </pre>
            </div>
          )}

          {meta && meta.sources.length > 0 && (
            <div className="sources">
              <h2>依据（top-{meta.sources.length}）</h2>
              <ol>
                {meta.sources.map((src) => (
                  <li key={src.n}>
                    <strong>{src.source}</strong> › {src.crumb}
                    <span className="score">score {src.score.toFixed(4)}</span>
                    {src.text && (
                      <p className="snippet">
                        {src.text.slice(0, 220)}
                        {src.text.length > 220 ? '…' : ''}
                      </p>
                    )}
                  </li>
                ))}
              </ol>
            </div>
          )}

          {compare && (
            <div className="compare">
              <h2>三路检索 top-3 对比</h2>
              <table>
                <thead>
                  <tr>
                    <th>#</th>
                    <th>TF-IDF</th>
                    <th>BM25</th>
                    <th>融合</th>
                  </tr>
                </thead>
                <tbody>
                  {[0, 1, 2].map((i) => (
                    <tr key={i}>
                      <td>{i + 1}</td>
                      <td>{compare.compare.tfidf[i]?.source ?? '—'}</td>
                      <td>{compare.compare.bm25[i]?.source ?? '—'}</td>
                      <td>{compare.compare.hybrid[i]?.source ?? '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}
    </div>
  );
}
