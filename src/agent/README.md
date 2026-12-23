# Mini Agent · 工具调用演示

一个真正让模型"自己决定调什么工具、调几轮"的 Agent，不是固定流水线。
只用 Python 标准库，复用本项目的检索核心和智谱 GLM，无新增依赖、无下载。

## 跑起来

```bash
cd ProjectQA_RAG
python agent/agent.py "用数据库查一下各类香蕉框的面积均值，哪一类最小"
python agent/agent.py --verbose "质检报告开头写的脚本定位思路是什么？另外用数据库查一下实际超过0.92的框有几张"
```

`--verbose` 会打印每一轮的模型决策、工具名和参数、工具返回、护栏拦截记录。

## 两个工具（都是只读）

| 工具 | 干什么 | 底层 |
|---|---|---|
| `search_docs` | 检索 13 份项目文档，返回 top-k 片段和出处 | 复用 `rag_core.search`（TF-IDF/BM25/融合三路打分） |
| `query_banana_db` | 查香蕉数据集的 7 类统计数字 | `data/banana.db`（**旧库**：104 张图/104 个框，是 104 张自采库的历史快照，不代表当前 923 张数据集现状），白名单 SQL，防注入 |

模型拿到的是 OpenAI 兼容的 function-calling schema，看到的只有工具名、描述和参数，
不知道内部实现。它自己决定调用哪个、传什么参数、要不要再来一轮。

## 和原项目 RAG 的区别

| | 原 RAG（ask.py） | 本 Agent |
|---|---|---|
| 流程 | 检索 → 拼上下文 → 生成，固定三步 | 模型自主决策，可能 0 工具、1 工具或多轮多工具 |
| 数据源 | 只有文档 | 文档 + SQLite 数据库 |
| 失败处理 | 检索不到就抽原文 | 模型可换工具重试；护栏拦截幻觉强制补查 |
| 可观测性 | 给出出处 | 完整工具轨迹：哪轮、调了什么、参数、返回 |

## 设计要点：确定性护栏

实测发现 glm-4-flash 会"没查数据库却说数据库显示 0 张"——典型的模型幻觉，
光靠提示词收紧两轮仍有发生。所以加了一层**不依赖模型自觉的硬校验**：

`fact_guard()` 检查最终答案——声称了数据库数字但轨迹里没有 `query_banana_db`、
引用了文档但没调 `search_docs`，就把答案打回，让用户消息要求先补查。
上面那条 verbose 例子里，第 2 轮被拦截、第 3 轮模型补查到真实的 8 张，
第 4 轮才交付。

这比"写一句 prompt 让它别幻觉"可靠，因为校验的是**可验证的工具轨迹**，
不是模型的主观陈述。这是 Agent 相对裸模型调用的核心价值。

## 运行埋点与看板

每次运行（命令行、网页、评测）追加一条 JSONL 到 `agent/data/run_log.jsonl`，该文件不进 git。
字段：

| 字段 | 含义 |
|---|---|
| `kind` | `query`（问答检索）或 `agent`（工具调用） |
| `source` | `web` / `cli` / `eval` |
| `question` | 原始问题，截断 200 字 |
| `mode` | 问答为检索策略名；Agent 运行为 `agent` |
| `elapsed_ms` | 含模型调用在内的全程耗时 |
| `hits` / `turns` / `guard` | 命中切片数或工具调用次数 / 轮数 / 护栏拦截次数 |
| `tools` | 本次调用的工具名列表，去重 |
| `status` | `ok` / `empty` / `error` |
| `answer_head` | 答案前 80 字，去掉换行 |

`agent/run_log.py` 负责写入与聚合，只用标准库，写入加锁。网页看板在
`http://127.0.0.1:8765/runs`（随 `web_ui.py` 一起启动），显示策略分布、平均耗时、
空结果率、护栏与工具调用总数，以及最近 50 条明细。评测脚本传 `source="eval"`，
与真实问答在统计上分开。

## 边界

- 工具调用型 mini Agent，不是自研 Agent 框架，也没有规划器/长期记忆。
- 循环上限 6 轮，护栏最多打回 2 次，防止死循环和额度浪费。
- 只接了只读工具，没有写操作、没有联网工具。
- 模型 weak（glm-4-flash 免费档）时更需要护栏；换强模型护栏依然保留作为保险。

## 多 Agent 协作（multi_agent.py，2026-12-18 补充）

在单 Agent 之上加的另一条链：`Planner` 拆子任务 → `doc_worker` / `db_worker` 各拿一类工具分头取证 → `Synthesizer` 只用材料写答案 → `Verifier`（确定性 `fact_guard` + LLM 审稿）不过就打回重写 1 轮。

- Worker 只拿得到自己那一类工具的 schema，模型越权发出的调用被拒绝执行；Planner JSON 不合法退回「两个都派」。
- 每次交接记 `handoffs`，工具调用记 `trace`，整条链按 `mode=multi_agent` 落 `run_log.jsonl`。
- 离线单测：`python -m unittest test_multi_agent.py -v`（17 条，注入假 LLM，不联网）。
- 真机实测 3 题与边界见 [MULTI_AGENT_实测.md](MULTI_AGENT_实测.md)。
