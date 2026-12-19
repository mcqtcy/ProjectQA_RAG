import type { AskDone, AskMeta, AskResult } from './types';

export const MODES: ReadonlyArray<{ value: string; label: string }> = [
  { value: 'hybrid', label: '融合（TF-IDF+BM25）' },
  { value: 'rerank', label: '融合+结构重排' },
  { value: 'tfidf', label: 'TF-IDF 余弦' },
  { value: 'bm25', label: 'BM25' },
  { value: 'vec', label: '向量（余弦）' },
  { value: 'fused', label: '融合+向量' },
];

export interface StreamHandlers {
  onMeta: (meta: AskMeta) => void;
  onDelta: (text: string) => void;
  onDone: (done: AskDone) => void;
}

export interface RawSseEvent {
  event: string;
  data: string;
}

/** 解析一个 SSE 文本块（事件帧不含结尾空行）；注释行与无 data 行忽略。 */
export function parseSseBlock(block: string): RawSseEvent | null {
  let event = 'message';
  const dataLines: string[] = [];
  for (const line of block.split(/\r?\n/)) {
    if (!line || line.startsWith(':')) continue;
    const sep = line.indexOf(':');
    const field = sep === -1 ? line : line.slice(0, sep);
    let value = sep === -1 ? '' : line.slice(sep + 1);
    if (value.startsWith(' ')) value = value.slice(1);
    if (field === 'event') event = value;
    else if (field === 'data') dataLines.push(value);
  }
  if (!dataLines.length) return null;
  return { event, data: dataLines.join('\n') };
}

export class AskError extends Error {}

/** POST /ask/stream，把 meta → delta → done 逐事件回调；后端返回 JSON 错误时抛出 AskError。 */
export async function streamAsk(
  question: string,
  mode: string,
  handlers: StreamHandlers,
  signal?: AbortSignal,
): Promise<void> {
  const body = new URLSearchParams({ q: question, mode });
  const resp = await fetch('/ask/stream', {
    method: 'POST',
    headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
    body,
    signal,
  });
  const contentType = resp.headers.get('content-type') ?? '';
  if (!resp.ok || !contentType.includes('text/event-stream') || !resp.body) {
    let message = `请求失败（HTTP ${resp.status}）`;
    try {
      const payload = (await resp.json()) as { error?: string };
      if (payload.error) message = payload.error;
    } catch {
      /* 非 JSON 错误体，保留 HTTP 状态提示 */
    }
    throw new AskError(message);
  }
  const reader = resp.body.getReader();
  const decoder = new TextDecoder('utf-8');
  let buffer = '';
  const dispatch = (block: string) => {
    const raw = parseSseBlock(block);
    if (!raw) return;
    let payload: unknown;
    try {
      payload = JSON.parse(raw.data);
    } catch {
      return;
    }
    if (raw.event === 'meta') handlers.onMeta(payload as AskMeta);
    else if (raw.event === 'delta') handlers.onDelta((payload as { text?: string }).text ?? '');
    else if (raw.event === 'done') handlers.onDone(payload as AskDone);
  };
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let boundary = buffer.search(/\r?\n\r?\n/);
    while (boundary >= 0) {
      const block = buffer.slice(0, boundary);
      const match = /\r?\n\r?\n/.exec(buffer.slice(boundary));
      buffer = buffer.slice(boundary + (match ? match[0].length : 2));
      dispatch(block);
      boundary = buffer.search(/\r?\n\r?\n/);
    }
  }
  if (buffer.trim()) dispatch(buffer);
}

/** POST /ask：一次返回回答 + 三路检索 top-3 对比。 */
export async function askOnce(question: string, mode: string, signal?: AbortSignal): Promise<AskResult> {
  const resp = await fetch('/ask', {
    method: 'POST',
    headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
    body: new URLSearchParams({ q: question, mode }),
    signal,
  });
  const payload = (await resp.json()) as AskResult;
  if (!resp.ok || payload.error) throw new AskError(payload.error ?? `请求失败（HTTP ${resp.status}）`);
  return payload;
}
