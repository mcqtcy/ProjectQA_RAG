# ProjectQA_RAG 控制台（React + TypeScript + Vite）

`src/web_ui.py` 的零依赖网页已经够演示；`web/` 是另一份 **React 19 + TypeScript 7 + Vite 8** 实现，用来把同一套 `/ask/stream`（SSE）与 `/ask`（三路对比）接口接到组件化前端上：类型化的事件回调、可中止的流式请求、检索策略切换、示例问题、回答复制、最近提问与清空（localStorage）、依据 top-3（含原文摘录）与 TF-IDF / BM25 / 融合三路对比表。

## 运行

```bash
# 终端 1：起本地后端（默认 127.0.0.1:8765，提供 /ask、/ask/stream、/runs）
cd ../src && python web_ui.py
# 终端 2：起前端（5173，/ask 代理到 8765）
cd web && npm install && npm run dev      # 打开 http://localhost:5173
# 产物构建：类型检查 + 打包到 dist/
npm run build
```

## 结构

| 文件 | 说明 |
|---|---|
| `src/api.ts` | `streamAsk()`（fetch + ReadableStream 解析 `meta → delta → done` 事件帧，`AbortController` 可中止）、`askOnce()`、`parseSseBlock()`、六种检索策略常量 |
| `src/types.ts` | `AskMeta` / `AskDone` / `AskResult` / `SourceRef` 接口 |
| `src/App.tsx` | 策略选择、示例问题、流式提问 / 一次性提问 / 停止、流式回答与光标、复制回答、依据列表（文件/小节/原文摘录/score）、三路对比表、最近 10 条历史与清空 |
| `vite.config.ts` | 开发代理 `/ask* → http://127.0.0.1:8765` |

## 2026-12-19 实测

- `npm run build`：`tsc --noEmit` 通过，Vite 打包 `dist/index.html` + `assets/index-*.js`（225.63 kB / gzip 70.98 kB）成功；
- 联调（`web_ui.py` 8765 + Vite 5173 代理）：浏览器打开 `http://localhost:5173`，选「融合（TF-IDF+BM25）」提问「为什么把阈值从0.80调到0.92」→ 流式按钮收到 `meta`（3 条依据）+ 多段 `delta` + `done`（generator: extractive，157 ms，1000 字）；「一次性提问」返回 319 ms 并加载三路对比表；`curl` 经 5173 代理直打 `/ask/stream` 也返回 `event: meta / delta / done` 帧。

## 2026-12-23 更新

- 增加示例问题快捷按钮、回答复制按钮、最近提问清空；
- 流式 `meta.sources` 补 400 字原文摘录，控制台依据列表展示前 220 字（修复一次性提问依据缺少序号的问题）；
- `npm run build`：`tsc --noEmit` 通过，Vite 打包 `dist/index.html` + `assets/index-DSyBD2kF.css`（3.75 kB / gzip 1.31 kB）+ `assets/index-CW7_691J.js`（226.78 kB / gzip 71.40 kB）；`src/test_stream.py` 7 条单测通过。

## 边界

- 未接 LLM 密钥时后端自动降级为原文片段（`generator: extractive`），界面照常展示；
- `/runs` 运行看板仍是 `web_ui.py` 的服务端渲染页（右上角链接跳转），本控制台不重复实现；
- 本目录只做前端，不改 `src/` 任何检索/生成逻辑；`node_modules/` 与 `dist/` 不入库。
