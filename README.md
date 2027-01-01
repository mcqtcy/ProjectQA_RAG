# ProjectQA_RAG

[![CI](https://github.com/mcqtcy/ProjectQA_RAG/actions/workflows/ci.yml/badge.svg)](https://github.com/mcqtcy/ProjectQA_RAG/actions/workflows/ci.yml)
![License](https://img.shields.io/badge/License-MIT-green.svg)
![Python](https://img.shields.io/badge/Python-3.10%2B%20stdlib%20only-3776AB?logo=python&logoColor=white)

> 把三个项目的 13 份 Markdown 文档（145 条切片）做成可检索的知识库：纯 Python 标准库实现中文 bigram 分词、TF-IDF / BM25 双路召回、结构重排与同义扩展，回答始终标注出处；不接模型也能离线跑。

<p align="center">
  <img src="src/docs/screenshots/web_ui.png" width="760" alt="ProjectQA_RAG 本地问答页：问题、回答与切片级出处">
</p>

| 核心数字 | 结果 |
|---|---|
| 语料 | 13 份项目文档、145 条切片（2026-12-27 同步最新仓库事实） |
| 检索（120 条） | 离线主推 `rerank+expand`（同义扩展 + 结构重排）Ans@3 **95.0%**、MRR 0.844；`rrf` Doc@1 93.3% 最高、Ans@3 92.5% |
| 答案（40 条） | 完全命中 **90.0%**、要点覆盖 93.9%、拒答 10/10、加权 Kappa 0.655 |
| 出处核验 | 含数字答案 22 条，按句所引切片核对全部可溯源 22 条（100.0%），出处文件缺失 0 条 |
| 工程化 | SSE 流式 `/ask/stream`、多模型网关（重试/降级/熔断/限流）、Trace 与 `/metrics`、dbgate 数据网关、代码检索、多 Agent |
| 测试与 CI | `rerun_all.py` 六步离线回归约 2 秒；各模块 unittest 全过，GitHub Actions push + 每周定时 |

**30 秒上手**（只需 Python 3.10+，零第三方依赖）：

```bash
cd src
python rerun_all.py                                   # 六步离线回归，约 2 秒
python ask.py "为什么把阈值从0.80调到0.95"            # 命令行提问（带出处）
python web_ui.py                                      # 网页演示 http://127.0.0.1:8765
```

> 接入大模型是可选项：复制 `src/llm_config.example.json` 为 `src/llm_config.json` 并填 key 即可；不接时返回原文片段并标注切片级出处。

<details>
<summary><b>English TL;DR</b></summary>

> **English TL;DR** — A zero-dependency document QA system over 13 Markdown files (145 chunks): pure-stdlib Chinese bigram indexing, TF-IDF/BM25 dual recall with structural reranking, 120-question retrieval evaluation and 40-answer evaluation (90.0% full-hit, 93.9% key-point coverage, weighted Kappa 0.655), citation checks, an SSE streaming answer endpoint (`POST /ask/stream`) with extractive fallback, guardrail tests and a six-step offline regression (~2s per run). Runs in GitHub Actions CI on push and weekly.

</details>

把三个项目的 13 份 Markdown 文档（145 条切片）做成可检索的知识库。问「为什么把阈值从 0.80 调到 0.95」，返回原文段落并标注出处（文件 > 小节），而不是让模型凭印象回答。

> 语料已于 2026-12-27 同步到三个项目的最新仓库文档：香蕉项目 923 张（train 737 / valid 93 / test 93，阈值 0.95，ONNX `716ba4dd2655`），CourseHub 14 张表（BCrypt 强度 10 + 老账号 MD5 懒升级，JUnit 78 / 接口 38 / UI 9 = 125 条），血弹 0.9.3（pytest 25 条、12 条缺陷单）。问答结果涉及三个项目时以各自现行仓库为准；历史 128 条切片口径的评测结果仅作为旧快照对照保留。

**检索层全部手写，零第三方依赖，纯 Python 标准库。**

## 2026-12-27 更新：语料同步最新项目事实并重跑全部评测

旧语料快照里的香蕉 104 张、CourseHub 9 张表（MD5）、旧测试数已全部替换为当前仓库口径，13 份文档重建为 **145 条切片**；`questions.jsonl` 改写 33 条涉及旧数字的题干/关键词，`golden_set.jsonl` 改写 10 条可答题；`vectors.json` 按 145 条重建（145 条 / 23865 token）。详细实测见 [src/eval/retrieval_120_report.md](src/eval/retrieval_120_report.md)、[src/eval/report.md](src/eval/report.md)、[src/eval/badcase_analysis.md](src/eval/badcase_analysis.md) 与 [src/eval/出处核验报告.md](src/eval/出处核验报告.md)：

- **检索（120 条，145 切片）**：`rerank+expand`（离线默认备选）Doc@1 90.8%、Doc@3 97.5%、Ans@1 75.8%、Ans@3 95.0%、MRR 0.844；`vec-fused` Doc@1 93.3%、Doc@3 99.2%、Ans@1 76.7%、Ans@3 92.5%、MRR 0.838；`rrf` Doc@1 93.3%、Doc@3 99.2%、Ans@1 77.5%、Ans@3 92.5%、MRR 0.843；纯向量 `vec` Ans@3 80.0%。
- **答案（40 条，30 可答 + 10 拒答）**：完全命中 90.0%（27/30）、要点平均覆盖 93.9%、严格判据 1.867 / 宽松判据 1.933、两套判据一致率 95.0%（38/40）、加权 Kappa 0.655、二值 Kappa 0.480、拒答 10/10、依据落在预期文件 30/30。
- **失分与坏例**：答案级失分 Q04（未答出）、Q05（漏“不看面积”）、Q16（漏 `t_sc`），仍是“没取到/没取全”而非编造；检索级 `rerank+expand` 仍有 6/120 未进 Ans@3，根因集中在表格/标题切片边界。
- **出处核验**：40 条中含数字 22 条，按每句实际引用的切片核对，数字全部可溯源 22 条（100.0%），出处文件缺失 0 条。原先按 top-1 文件粗核报出的 5 条缺口（Q01、Q03、Q09、Q14、Q22）已定位为报告未记录每句来源切片，`run_eval.py` 补 `slices` 字段后清零。
- **测试知识库 `qa_kb`**：同步 CourseHub 78/38/9 与香蕉 20 条手工/17 条接口/pytest 49 条，重建 27 切片，10 题 Recall@3 1.0000、Top1 1.0000、KeywordHit 1.0000。

## 2026-12-26 更新：120 条检索 + 40 条答案评测

以下为 2026-12-26 历史记录（当时语料为 128 条切片、旧事实快照）；最新结果以上节为准。这一轮把评测集扩到 **120 条检索 + 40 条答案**，并补了一份 badcase 分析，详细实测见 [src/eval/retrieval_120_report.md](src/eval/retrieval_120_report.md)、[src/eval/report.md](src/eval/report.md) 与 [src/eval/badcase_analysis.md](src/eval/badcase_analysis.md)：

- **检索 92 → 120 条**：新增 28 条覆盖原先没问到的考点（标注规范边界、Java 服务日志/错误、质检通过率、血弹形态与归因细节、CourseHub Excel 与权限字段）；同时修正 1 条过窄标签（“每张图平均有多少个标注框”补上 `质检报告.md` / `项目说明.md` 两份同样写了“每图 1 个目标”的来源），并在报告里披露。
- **答案 26 → 40 条**：新增 10 条可答 + 4 条拒答，`eval/run_eval.py --check` 通过；完全命中 93.3%（28/30）、要点平均覆盖 95.0%、两套判据一致率 97.5%、加权 Kappa 0.794、拒答 10/10。
- **检索结果**：`vec-fused` Doc@3 100.0%、Ans@3 95.8%、MRR 0.869；离线 `rerank+expand` Ans@3 95.0%、MRR 0.850；纯向量 Ans@3 80.8%。新增 28 条偏事实型单句题，难度不如原 92 条里的列举/跨表题，指标上涨不能当成模型变强，报告里已写明。
- **坏例与修补**：答案级仍只有 Q04（六条规则表没取到）和 Q05（漏“不看面积”）两处；检索级 5/120 未进 Ans@3，集中在小节标题丢失、表格被切散和缺陷编号不在切片头，下一轮改切片策略，不调单题权重。

<details>
<summary>2026-12-23 更新（历史）：92 条评测 + RRF + 同义扩展 + 切片级引用与拒答</summary>

这一轮在原有词法检索/向量通道/结构重排之上补了四件事，详细实测见 [src/eval/retrieval_92_report.md](src/eval/retrieval_92_report.md)：

- **评测集 40 → 92 条**：新增 52 条覆盖三个项目文档细节（标注规范边界、缺陷状态码、Shiro 过滤链、角色/生命数值等），不针对单条问题调权重。
- **同义扩展**：`query_expand.py` 用通用同义词表在原问句后追加等价说法，`--expand` / 网页 `expanded` 模式对比；rerank+expand Ans@3 **92.4%**、MRR **0.817**，比 hybrid（89.1% / 0.793）高。
- **三路 RRF**：`vector_search.search_rrf` 把 BM25、TF-IDF、向量三路按名次融合（`1/(60+rank)`），不受原始分数量纲影响；RRF Doc@1 **92.4%**、MRR **0.833**、Ans@3 90.2%；按 max 归一化的 vec-fused Ans@3 **93.5%** 仍最高，因此两者都保留为可选策略。
- **切片级引用 + 低分拒答**：上下文和答案依据都带 `[S1] 切片#id · 文件 > 小节`；`guard.py` 用未知英文词与 IDF 加权覆盖度（阈值 0.18）拒答，92 条域内问题 0 误拒，10 条域外问题拒掉 7 条（GIL/Kubernetes/Redis/天气/做菜/米哈游学历/运动类），未拒的 3 条是字面规则的已知边界。`citation_check.py` 支持按 `detail.slices` 只核对所引切片。

复现：`python eval_rag.py --compare --vec --rrf --rerank --expand --k 3` 和 `pytest test_guard_and_fusion.py test_stream.py test_gateway.py test_incremental_index.py test_trace_report.py test_loadtest_gateway.py`（43 passed）。
</details>

## 一键启动

双击 `启动.bat`，默认打开问答页；脚本检查 Python 与索引，索引缺失时自动补齐，不下载依赖。
源码、语料与评测都在 `src/` 目录，下面的命令行示例默认在 `src/` 下执行；双击启动脚本会自动进入该目录。

| 入口 | 操作 | 地址 |
|---|---|---|
| 问答页 | 双击 `启动.bat` | http://127.0.0.1:8765 |
| 运行看板 | 与问答页同一服务 | http://127.0.0.1:8765/runs |
| 知识库管理页 | `启动.bat 2` | http://127.0.0.1:8766 |
| 离线评测 | `启动.bat 3` | 终端输出，六步 |
| 命令行提问 | `启动.bat ask 阈值为什么调到0.95` | 终端输出 |
| 答案出处核验 | `启动.bat cite` | 终端输出 + `eval/出处核验报告.md` |

---

## 设计取舍：为什么不用 LangChain

三条理由：

1. **语料规模小**。145 条切片，倒排索引就是一个字典；引入框架等于为这点数据加一层调度，出问题时定位成本高于收益。
2. **相似度要能逐行解释**。TF 取 `1+log(tf)` 乘 idf、L2 归一化后点积，每个系数都能指到具体代码行；换成框架，这一层只剩一个 `similarity_search` 调用，参数调不动，也说不出为什么是这个结果。
3. **中文分词没有现成可用**。不引入 jieba，用字符二元组处理：`阈值校准` 切成 `阈值/值校/校准`，配合 idf 加权满足检索需要。这一步直接决定召回质量，框架会遮蔽实现细节。

代价同样明确：词法检索的语义泛化弱于向量模型，具体表现见「已知缺陷」。

## 管线

```
13 份 md
  → 按 Markdown 标题切段，标题拼成面包屑（"缺陷记录 > D-002 …"）
  → 段内把「表格」和「正文」拆成独立块
  → 聚合到 380 字，超长块硬切留 80 字重叠；表格整块不切
  → 中文字符 bigram + 英文/数字词
  → 建倒排词频与 idf（标题 token 权重 ×2）
  → 两路召回：TF-IDF 余弦 / BM25(k1=1.2, b=0.75)
  → 各自按 max 归一化后等权相加融合 → top-3
  → 拼上下文（≤2400 字）→ 有 API key 就调模型，没有就返回原文片段
```

`ask.py` 的输出**始终带出处**，不论是否接入模型。链路的用途是让答案回溯到原文：模型如何组织语言不影响查证，能定位到原文才算有效。

## 评测

`questions.jsonl` 当前 **120 条**问题（2026-12-27 已按最新语料重写 33 条题干/关键词）（2026-12-19 从 20 条扩到 40 条，2026-12-23 扩到 92 条，2026-12-26 扩到 120 条；旧集存档 `eval/questions_20_v1.jsonl`），每条标两样东西：该命中的文件（可多个）、答案里必须出现的字符串。最新全量结果见 [src/eval/retrieval_120_report.md](src/eval/retrieval_120_report.md)，下面先给 120 条口径的结果，旧 20 条口径的表格留在历史段落里：

| 打分 | Doc@1 | Doc@3 | Ans@1 | Ans@3 | MRR |
|---|---:|---:|---:|---:|---:|
| tfidf | 89.2% | 97.5% | 70.8% | 90.8% | 0.803 |
| bm25 | 90.0% | 98.3% | 74.2% | 94.2% | 0.832 |
| hybrid | 88.3% | 98.3% | 71.7% | 92.5% | 0.814 |
| rerank | 87.5% | 96.7% | 72.5% | 93.3% | 0.821 |
| rerank+expand | 90.8% | 97.5% | 75.8% | **95.0%** | 0.844 |
| vec（纯向量） | 77.5% | 96.7% | 59.2% | 80.0% | 0.682 |
| vec-fused | 93.3% | 99.2% | 76.7% | 92.5% | 0.838 |
| **rrf** | **93.3%** | **99.2%** | **77.5%** | 92.5% | **0.843** |

> 120 条口径、145 条最新语料下，离线默认备选仍是“同义扩展 + 结构重排”（Ans@3 95.0% / MRR 0.844）；`rrf`/`vec-fused` 的 Doc@1、Doc@3 最高（93.3%/99.2%），但 `rrf` 的 Ans@3 为 92.5%，`vec-fused` 需 embedding API。详见 [src/eval/retrieval_120_report.md](src/eval/retrieval_120_report.md) 与 [src/eval/badcase_analysis.md](src/eval/badcase_analysis.md)。历史 20 条结果：hybrid 的 Ans@3 95.0% / MRR 0.842，重排 100% / 0.858。

复现：`python eval_rag.py --compare --rerank --expand --rrf --k 3`

### 答案出处核验

40 条答案级评测里，「依据落在预期文件」是 30/30（100%）。但出处文件对，不等于答案里每个数字都有出处。抽取式回答的每句话来自 top-3 中某一条切片，早期报告只记了 top-1 文件与整段答案，核验时拿整份 top-1 文件回查，于是 Q01 的 `94.2%`、Q03/Q22 的 `17`（`TC-17`）、Q09 的 `390/2.9`、Q14 的 `0.9994/0.9963` 被报成无出处。逐条定位后：这 5 条的数字都在实际被抽中的切片里（分别来自 `banana_质检报告.md`、`banana_测试用例.md`、`banana_项目说明.md` 的切片），是报告没有记录「每句来自哪条切片」导致的归属错位，不是数字错。

`eval/run_eval.py` 现在按句记录其切片 id（`slices` 字段，共 29 条可答题带切片引用）；`citation_check.py` 只回查这些被引用切片的原文，同时检查出处文件是否存在、拒答类答案是否夹带数字。旧报告无 `slices` 时自动退回按 top 文件核对。

| 项 | 值 |
|---|---|
| 答案总数 | 40 |
| 含数字的答案 | 22 |
| 数字全部可溯源 | 22（100.0%，按句所引切片核对） |
| 存在无出处数字 | 0 |

```bash
python citation_check.py                  # 核验并写 eval/出处核验报告.md
python citation_check.py --selftest       # 四类问题用内置样例验证触发
```

只查字面出现，不判断语义；同一数字在不同语境出现算通过。核验已并入 `rerun_all.py`，一键重跑从五步变六步。

检索评完再往上量两层，都在 `eval/` 下：

| 评什么 | 脚本 | 主要结果 |
|---|---|---|
| 答案对不对 | `eval/run_eval.py` | 40 条（30 可答 / 10 拒答），完全命中 90.0%，要点平均覆盖 93.9%，两套判据一致率 95.0%、加权 Kappa 0.655、拒答 10/10 |
| 工具调用合不合规 | `eval/agent_eval.py` | **历史示例**：以下数字跑在 2026-12-26 旧 104 张 SQLite 快照上，未随 923 张 / 0.95 语料重跑（最新阈值口径是 0.95、超大框 0 张）。8 条任务：2026-12-22 改前跑三次完成率均 5/8；修补检索截断/切片合并并加约数拦截后复评 **7/8（87.5%，单次观测）**，工具选择 8/8，平均 1.5 轮；A3 仍只写“24 张降至 8 张”没写 23.1% |

两份报告的结论、踩过的坑与评测集修正记录在 [eval/README.md](src/eval/README.md)，方法梳理在 [docs/评测方法.md](src/docs/评测方法.md)；五层测试用例（检索 120 条 / 答案 40 条 / Agent 8 条（改前 3 次 + 改后复评 1 次）/ 护栏 12 条 / SSE 9 条）的设计方法、判定与实测结果在 [docs/智能体测试用例设计.md](src/docs/智能体测试用例设计.md)。另外用 AnythingLLM Desktop v1.21.0（generic-openai → 智谱 glm-4-flash + embedding-2，LanceDB）对香蕉项目 6 份文档做了 7 题实测：完全正确 2 题、重试后基本正确 1 题、错误 1 题、部分正确 3 题，对照与原始输出见 [docs/anythingllm_对比实测.md](src/docs/anythingllm_对比实测.md) 与 [eval/anythingllm_实测原始输出.json](src/eval/anythingllm_实测原始输出.json)。

## 向量检索通道（实测未采用）

`vector_search.py` 用 `embedding-3` 给 145 条切片生成 2048 维向量（2026-12-27 重建消耗 23865 token），余弦相似度取 top-k；融合那路是 BM25 与向量各自按 max 归一化后等权相加。`rag_core` 未改动，仍为零依赖、纯离线，这一层单独负责调接口与 KNN，返回结构与 `search()` 一致，评测共用同一套指标。

```bash
python vector_search.py --build                    # 建库，落 vectors.json（已 gitignore）
python vector_search.py --query "阈值为什么调到0.95"  # 单条对比向量与融合两路
python eval_rag.py --compare --vec                 # 并入向量与融合两路
```

| 打分 | Doc@1 | Doc@3 | Ans@1 | Ans@3 | MRR |
|---|---|---|---|---|---|
| hybrid（词法，默认） | 90.0% | 100% | 75.0% | 95.0% | 0.842 |
| 仅向量 | 70.0% | 100% | 50.0% | 90.0% | 0.692 |
| BM25 + 向量（等权） | 95.0% | 100% | 70.0% | 90.0% | 0.792 |

> 上表为**旧 20 条**口径（历史对照，保留原样，不代表当前水平）。

仅向量这一版明显弱于词法。语料是术语密集的短切片（`0.80`、`letterbox`、`D-002`），词面重合本身就是强信号，2048 维向量把这些精确词压掉了。

**120 条口径下**（145 条切片，见 [src/eval/retrieval_120_report.md](src/eval/retrieval_120_report.md)）：纯向量 vec Doc@1 **77.5%**、Ans@3 **80.0%**、MRR **0.682**（旧 20 条口径记的是 90.0% / 0.692，两套数字来自不同评测集，不能直接对比）；vec-fused（BM25 + 向量等权）Doc@1 **93.3%**、Ans@3 **92.5%**、MRR **0.838**；RRF（BM25 + TF-IDF + 向量三路）Doc@1 **93.3%**、Ans@3 **92.5%**、MRR **0.843**。语义通道适合做补充而不是替代——默认仍用词法（同义扩展 + 结构重排 Ans@3 95.0% / MRR 0.844），向量通道保留为可选。

评测集旧版只有 20 条，1 条就是 5 个百分点，上面两处差异各来自单条问题，不做显著性结论，也不为单条去调融合权重。评测集自 20 条扩到 40 条、92 条、120 条后，同样不针对新题调权重（当前 120 条下同义扩展 + 结构重排 Ans@3 95.0% / MRR 0.844，见 `eval/retrieval_120_report.md`；40 条和 92 条结果分别留在 `eval/retrieval_expand_report.md`、`eval/retrieval_92_report.md` 作历史对照）。未接入向量数据库（Milvus / Pinecone）与近似索引（HNSW / IVF）：145 条切片用暴力 KNN 单次查询仍在毫秒级，加索引层没有收益。

### 结构重排（可选）

在词法召回之后加一层结构重排，解决"问列举、答案在表格"的问题：`6条质检规则分别是查什么的` 这类问句的词面命中在标题面包屑上，正文小节霸占 top-3，逐条列出规则的表格切片排第 8。重排判据只用问句是否含列举词、切片是否是表格，不使用评测答案关键词，非列举问句不重排。

```bash
python eval_rag.py --compare --rerank   # 四种打分对比，含 hybrid→rerank 对照
```

| 打分 | Doc@1 | Doc@3 | Ans@1 | Ans@3 | MRR |
|---|---|---|---|---|---|
| hybrid（词法） | 90.0% | 100% | 75.0% | 95.0% | 0.842 |
| **rerank（结构重排）** | 90.0% | 100% | 75.0% | **100.0%** | **0.858** |

> 上表为**旧 20 条**口径（历史对照，保留原样）。

相对 hybrid 多命中 1 条列举型问题（旧 20 条口径下 Doc@1/Doc@3/Ans@1 均不下降，原命中 19 条一条未丢）。**120 条口径、145 条切片**下 rerank 的 Ans@3 92.5% → 93.3%、MRR 0.814 → 0.821，代价是 Doc@1 88.3% → 87.5%、Doc@3 98.3% → 96.7% 略降；默认链路改为「同义扩展 + 结构重排」，Ans@3 **95.0%** / MRR **0.844**。判据、参数取值与边界见 `src/docs/重排说明.md`。网页问答页策略下拉已加"融合+结构重排"。


## 已知缺陷

**「6 条质检规则分别是查什么的」落在第 8 位，top-3 取不到。**

原因不是切片坏了，是词面对不上：答案在 `audit-rules.md` 里那张六行表格，靠列名 `类别不均衡 / 超小框 / 超大框` 匹配；而问句用的是「是查什么的」这种口语，bigram 全部落在散文段上。纯词法检索的边界就在这里——语义向量模型能解决，代价是引入模型或外部 API，这一版没有做。

这条保留为已知边界，不做针对性修补：为一条 query 调权重，会让其他题目的排序变得不可解释。

## 迭代过程：两次假设被数据推翻

记录过程而不是只记结果，因为结论全部来自失败案例的复盘：

1. **第一版**：TF-IDF 余弦，Hit@1 45%、Hit@3 65%。
2. **假设一「长切片让分数虚高」** → 换 BM25 做长度归一化。**指标没有提升**，两套打分 Ans@3 打平，假设不成立。
3. **假设二「切片太粗，关键词没共现」** → 切片从 380 压到 260。**结果更差**。翻失败案例才看到真正原因：`audit-rules.md` 里表格后面紧跟正文、中间没有空行，两者粘成一段被按字数硬切，表格尾部（正好是第 6 条规则那行）被切掉了。
4. **真正改对的是切分单位，不是打分公式**：先按空行分段，再在段内把「连续 `|` 开头的行」单独拆成一块，表格永不切开。改完 Ans 回升。
5. **两路融合**：TF-IDF 对「某词只出现在少数切片」敏感（编号类查询强），BM25 压得住长切片。两路量纲不同（余弦 0~1，BM25 能到十几），必须先按 max 归一化再相加，否则等于只用 BM25。

另有一处问题出在评测标准本身：20 条里有 4 条把预期文件写窄了——例如「健康检查为什么要加缓存」，预期只标了 `缺陷记录.md`，但 `api.md` 里本来就写着「缓存 3 秒」，检索命中它反而被判失败。修正这 4 条后 Ans@3 从 75% 升到 95%（**旧 20 条**口径；当前 120 条口径见 [src/eval/retrieval_120_report.md](src/eval/retrieval_120_report.md)，Ans@3 95.0% / MRR 0.844）。

**这 20 个百分点不来自模型改动，来自评测口径的修正。**

## 怎么跑

```bash
python build_index.py            # 全量建索引（145 条切片，约 1 秒）
python build_index.py --incremental   # 增量建索引：按文件 sha256 只重切变更/新增文件，未改的复用旧切片
python ask.py "为什么把阈值从0.80调到0.95"
python eval_rag.py --compare     # 三种打分对比
python eval_rag.py --verbose     # 逐条看命中情况
```

## 接入大模型（可选）

不接也能跑：`ask.py` 返回原文片段并标出处；填了 key 多一层「把片段整理成回答」。

```text
1) 把 llm_config.example.json 复制成 llm_config.json
2) 填 api_key；base_url / model 默认指向智谱免费档
3) 换别家只改 base_url 与 model，任何 OpenAI 兼容接口都能用
```

也支持环境变量 `RAG_API_KEY` / `RAG_BASE_URL` / `RAG_MODEL`，优先级高于配置文件。

**免费档的已知问题**：`glm-4.7-flash` 高峰期返回 `code 1305 该模型当前访问量过大`，`glm-4-flash` 与 `glm-4-flash-250414` 均可正常调用（前者更稳）。`glm-4.7-flash` 带推理，`max_tokens` 给小了会返回**空字符串**而不是报错，容易误判成接口故障。`ask.py` 对 429 做了退避重试，并打印服务端返回的原始报错。

## 一键重跑

```bash
python rerun_all.py           # 六步离线评测：建索引 → 评测集自检 → 40 条答案评测 → 答案出处核验 → 120 条检索评测 → 文档质检
python rerun_all.py --vec     # 检索评测并入向量两路
python rerun_all.py --agent   # 加跑 Agent 轨迹评测（调模型，会重写 eval/agent_report.*）
```

每步独立子进程，单步失败不中断后续，末尾统一汇总。默认步骤不调模型、不改写报告，只由各脚本刷新自己的产物；`--agent` 因调用 glm-4-flash 单独列为开关。实测六步全过约 2 秒内完成，跑完 `eval/report.md` 与入库版本逐字一致。

建索引时排除 `corpus/README.md`（目录说明，不是语料），材料固定为 13 份文档、145 条切片（2026-12-27 新语料口径）；否则重跑会把说明文件切进去，指标漂移。

**增量索引（2026-12-19）**：`build_index.py --incremental` 读取现有 `index.json`，按文件内容 sha256 比对——未改动的文件直接复用旧切片（`reused_files`），只重切变更/新增的文件（`rebuilt_files`），已删除的文件移除（`removed_files`），df/idf 仍按全量切片重算；旧索引没有 `doc_hashes` 时自动退化为全量重建。实测对当前语料执行一次：重建 0 个、复用 13 个。单测 6 条（无变更全复用 / 改一个只重切一个 / 新增 / 删除 / 与全量重建结果逐项一致 / 旧索引退化），`python -m unittest test_incremental_index -v`。限制：切片参数（MAX_CHUNK / OVERLAP / TITLE_BOOST）变了必须全量重建；索引仍是整文件写入，不是磁盘级追加。

## 网页演示

本地起一个问答页，不用装任何依赖：

```bash
python web_ui.py          # 然后打开 http://127.0.0.1:8765
```

页面一次给出三样东西：生成的回答（或原文片段）、实际用于生成的 top-3 依据、以及
同一问题在 TF-IDF / BM25 / 融合三路上的 top-3 文件名对比。第三块是刻意做的——
"为什么最后用融合"用文字说不清，把三路结果并排放出来，差异一眼可见。

顶部可切换八种检索策略：融合（TF-IDF+BM25）、融合+结构重排、TF-IDF、BM25、向量（余弦）、融合+向量、三路 RRF、同义扩展+重排。
各路共用同一套 top-k 返回结构，切换后回答里的"依据"跟着策略变；依据行带切片编号 `[S1] 切片#70 · 文件 > 小节`，`meta.sources` 也带 `slice_id`。向量两路调
`vector_search.py` 的 embedding 接口；未配置 key 或本地缺 `vectors.json` 时自动回退融合，
并在回答下方写明原因，不中断请求。

`web_ui.py` 只用标准库 `http.server`，检索直接调 `rag_core.search`、生成直接调
`ask.call_llm`，和命令行共用同一套逻辑，没有第二份实现。

### 流式问答接口 `/ask/stream`（SSE）

输入框右侧的「流式」按钮，或直接 `POST /ask/stream`（`q` + `mode`）：服务端检索 top-3 后按 `meta → delta → done` 推送 `text/event-stream`，模型每生成一段就转发一段，末尾统一补「依据」。有 key 时 `generator=llm`；无 key 或上游失败自动降级为分块发送的原文片段（`extractive`），检索为空发拒答（`none`），三种情况事件格式一致。

```bash
curl -N -X POST http://127.0.0.1:8765/ask/stream \
  -H "Content-Type: application/x-www-form-urlencoded" \
  --data-urlencode "q=为什么把阈值从0.80调到0.95" --data-urlencode "mode=hybrid"
cd src && python -m unittest test_stream.py -v     # 9 条离线单测（假上游 SSE，不联网）
```

本机 2026-12-17 实测（`glm-4-flash`，问题「为什么把阈值从0.80调到0.92？请给出依据。」）：首段 delta **1.29 秒**到达，完整 574 字用时 19.18 秒，267 个 delta，`generator=llm`，`meta.sources` 带 3 份文件与小节。协议、事件字段、测试清单与边界见 [docs/流式接口.md](src/docs/流式接口.md)。

## React + TypeScript 控制台（`web/`，2026-12-19 补充）

`web/` 是 `src/web_ui.py` 之外的组件化前端实现：React 19 + TypeScript 7 + Vite 8，调用同一套 `/ask/stream`（SSE：`meta → delta → done`，`fetch` + `ReadableStream` 手动解析事件帧，`AbortController` 可中止）与 `/ask`（一次性回答 + TF-IDF / BM25 / 融合三路 top-3 对比表），带六种检索策略切换、依据原文摘录与分数展示、示例问题、回答复制、最近 10 条历史与清空（localStorage）。类型定义在 `src/types.ts`，请求层在 `src/api.ts`，界面在 `src/App.tsx`。

```bash
cd src && python web_ui.py        # 终端 1：后端 127.0.0.1:8765
cd web && npm install && npm run dev   # 终端 2：5173，/ask 代理到 8765
npm run build                     # tsc --noEmit && vite build
```

2026-12-19 实测：`npm run build` 通过（`dist/assets/index-*.js` 225.63 kB / gzip 70.98 kB）；浏览器联调「为什么把阈值从0.80调到0.92」流式 157 ms 收到 meta（3 条依据）+ delta + done（generator: extractive，1000 字），一次性提问 319 ms 并出三路对比表。2026-12-23 补示例问题快捷按钮、回答复制、最近提问清空，并给流式依据补原文摘录，重新构建 `index-*.js` 226.78 kB / gzip 71.40 kB，流式测试 7 条通过。边界：不重复实现 `/runs` 看板；未接密钥时仍是原文片段降级。详见 [web/README.md](web/README.md)。

## 运行看板

```bash
python web_ui.py          # 打开 http://127.0.0.1:8765/runs
```

问答页每次提问、Agent 每次运行都会追加一条埋点到 `agent/data/run_log.jsonl`
（字段见 [agent/README.md](src/agent/README.md)，该日志不进 git）。`/runs` 读取该文件，
展示总运行数、问答/Agent 次数、各检索策略分布、平均耗时、空结果率、护栏拦截与工具调用总数，
以及最近 50 条运行明细。埋点模块 `agent/run_log.py` 只用标准库，写入加锁，
读时按时间倒序并跳过损坏行。

## Mini Agent（工具调用）

在检索问答之上做了一个 Agent：模型拿到两个只读工具（检索文档 / 查 SQLite），自己决定调哪个、传什么参数、要不要再来一轮，不再是固定三步流水线。完整说明见 [agent/README.md](src/agent/README.md)。

```bash
python agent/agent.py --verbose "质检报告开头写的脚本定位思路是什么？另外用数据库查一下实际超过0.92的框有几张"
```

`--verbose` 打印每一轮的工具调用轨迹。实测中发现 `glm-4-flash` 会在没查库时编出数字，光靠提示词压不住，于是加了一层确定性护栏：答案声称了数据库数字、工具轨迹里却没有对应调用，就打回补查。上面那条命令能看到第 2 轮拦截、第 3 轮补查拿到真实值 8——**用可验证的工具轨迹做硬校验，而不是靠 prompt 求它别幻觉**。

### 多 Agent 协作（multi_agent.py，2026-12-18 补充）

单 Agent 是「一个模型拿着两个工具自己决定」，多 Agent 把职责拆给五个角色，每个角色一次独立模型调用：

```
Planner（只拆子任务，输出 JSON）
  ├─ doc_worker：只拿到 search_docs → 取证后交 ≤200 字材料
  └─ db_worker ：只拿到 query_banana_db → 同上
       ↓ 材料
Synthesizer（只准用材料写答案） → Verifier（确定性 fact_guard + LLM 审稿）
       ↑ 有问题打回重写 1 轮 ______________________________|
```

- **工具隔离**：Worker 只拿自己那一类工具的 schema，越权调用被拒；Planner JSON 不合法退回「两个都派」。
- **交接可查**：每次 handoff（谁→谁、交了什么）落 `handoffs`，工具调用落 `trace`，整条链按 `mode=multi_agent` 落 `run_log.jsonl`。
- **双闸审核**：确定性护栏查「答案里的数字必须在工具返回里出现过」；LLM 审稿只给 pass/revise + 问题清单；不过就重写 1 轮，仍不过则 `unresolved` 如实返回。
- 实测（`glm-4-flash`，3 题）：A3 混合题 7 次模型调用 / 25.97s，两问都答到且数字对；A1 只派 doc（5→6 次调用），Verifier 打回 1 次重写通过；A8 拒答题未编造显卡品牌，也触发 1 次重写收口。17 条离线单测（注入假 LLM，不联网）。详见 [src/agent/MULTI_AGENT_实测.md](src/agent/MULTI_AGENT_实测.md)。

```bash
python agent/multi_agent.py --verbose "质检报告里为什么把面积阈值定到0.92，另外面积超过0.92的框有几张"
```

## 代码智能检索（code_search，2026-12-18 补充）

零依赖的 Java 源码方法级检索：正则 + 花括号计数切出每个方法（含接口方法声明），带类注释、起止行和所属类字段表；中文 bigram + 英文 camelCase 拆分后做 BM25（类名/方法名加权），并把方法体内的 `recv.method(...)` 按字段类型解析成**跨文件调用边**。详见 [src/code_search/README.md](src/code_search/README.md)。

```bash
cd src/code_search
python code_search.py build --root <CourseHub>/src/main/java --out index.json
python code_search.py query "审批 状态机 并发" --top 3
python code_search.py callees "EnrollApplyService.review"
```

实测（CourseHub 源码，2026-12-31 重建索引）：**79 个 Java 文件、87 个类/接口、614 个方法切片、309 条跨文件调用边**；`query "HMAC 签名 回调"` 头名 `IntegrationSigner.hmacSha256Hex`，`callees("EnrollApplyService.review")` 给出跨 4 个文件的 6 个被调方法。9 条离线单测（临时 Java 文件）。

## 知识库管理页

`web_ui.py` 管"问"，`kb_admin.py` 管"库"：文档上传、分类标签、角色权限、检索调试、使用统计。

```bash
python kb_admin.py        # 然后打开 http://127.0.0.1:8766
```

| 页签 | 内容 |
|---|---|
| 文档库 | 每份文档的切片数、字数、标签；可改标签 |
| 检索调试 | top-3 命中 + 每条的文件、小节、score、正文；返回本次查询的覆盖率 |
| 使用统计 | 累计查询数、平均耗时、零结果、低覆盖数、按文档的命中分布、最近查询 |
| 上传文档 | 写入 `corpus/` 后重建索引，返回本次新增切片数与重建耗时 |

权限按 `X-Role` 请求头区分：`admin` 可上传与改标签，`viewer` 调这两个接口返回 403。检索与切片直接调 `rag_core`，没有第二份实现。

两个口径上的决定：

- **置信度用覆盖率，不用 score。** 融合分是按各路最大值归一化的，top-1 恒在 1.0 附近，拿它判断"这次检索靠不靠谱"没有意义。覆盖率是查询 token 在首条命中切片里的占比，绝对值。
- **切片不足会被丢弃。** 入库按二级标题分组、空行分段，每段需不短于 30 字（`rag_core.MIN_CHUNK`）。上传返回的 `added` 为 0 时页面会提示原因，避免"提示上传成功、其实检索不到"。

实测：13 份文档 145 条切片、索引约 537 KB；上传一份两小节的文档得到 2 条切片，检索 top-1 命中、覆盖率 0.7；正文过短的文件返回 `added=0` 并提示；`viewer` 上传返回 403。标签与查询日志落 `kb_meta.json`，已 gitignore。

并发下修过一个问题：查询日志由每个请求线程直接 `open(..., 'w')` 重写，多个线程同时写会把文件截断，另一线程读到半个 JSON，解析异常从请求处理里抛出后连接被直接关闭，客户端只看到 `RemoteDisconnected`。压测在 8 并发时错误率 30%。改为整段加锁、写临时文件再原子替换、日志保留上限 2000 条，并把解析失败降级为空元数据，复测三档并发错误率均为 0。完整数据见 `BloodBullet_Game/测试文档/自动化/性能与上传测试报告.md`。

## Word 文档解析与格式规则

针对论文类文档的结构化处理，两个模块都只用标准库：

```bash
python doc_parser.py 论文.docx -o structure.json   # docx 拆成结构化 JSON
python paper_format.py 论文.docx -o report.json    # 在结构上跑七条格式规则
python paper_format.py --selftest                  # 内置样本验证规则命中
```

docx 是 zip 包，直接读 `word/document.xml` 与 `word/styles.xml`：提取段落、按 `outlineLvl` 或样式名判标题层级、按 `w:tr`/`w:tc` 取表格，输出带块位置的结构化 JSON。`paper_format.py` 在这份结构上查七条规则：标题层级连续、编号与层级一致、同级编号递增、参考文献连续、图表题注连续、引用有对应题注、摘要关键词参考文献齐备，每条给出命中位置。自测构造两份最小 docx，规范样本七条全过，问题样本命中六条。完整说明见 [docs/文档解析与格式规则.md](src/docs/文档解析与格式规则.md)。

## 文档质检

`doc_lint.py` 批量检查入库前的 Markdown，避免断链、跳级标题、坏表格被上传成"看起来正常"的文档。

```bash
python doc_lint.py                     # 检查 corpus/
python doc_lint.py <目录> -r           # 递归检查子目录
python doc_lint.py <目录> --links      # 追加相对链接检查
python doc_lint.py --selftest          # 用内置坏样例验证每条规则能触发
```

| 规则 | 检查什么 |
|---|---|
| R1 | 标题跳级（一级标题下直接出现三级） |
| R2 | 代码围栏未闭合（奇数个 ```） |
| R3 | 同一张表内某行列数与表头不同 |
| R4 | 表头下一行不是 `\|---\|`，整表不渲染 |
| R5 | 空标题 |
| R6 | 同一文件同一层级标题重名 |
| R7 | 序号跳号（一、二、四，或 1、2、4） |
| R8 | 相对链接指向的本地文件不存在（`--links`） |

直接扫原始文本、不经过 Markdown 解析器：要查的正是原始结构，解析后这些信息就没了。有问题时退出码为 1，可接 CI。

实测：`--selftest` 六条规则全部命中内置坏样例，正常文档零误报；三个项目 27 份文档、语料 13 份文档均 0 处问题；`--links` 在语料上 0 处断链（2026-12-31 修复 `database.md` 与 `../sql/course_sys.sql` 两处相对路径后复跑通过）。

## 目录

根目录保留 `启动.bat`、本文、`dbgate/` 与 `web/`（React + TypeScript 控制台）；源码、语料、评测、文档统一放在 `src/`。以下内容均位于 `src/` 内（`dbgate/` 单独在根目录）：

```
build_index.py    建索引
rag_core.py       切片、分词、打分、召回
ask.py            问答入口（含 OpenAI 兼容调用与流式 call_llm_stream）
gateway.py        多模型调用网关：主备降级、429/5xx 重试、熔断、令牌桶限流、超时预算、JSONL Trace、Token/成本估算与指标
trace_report.py   网关 Trace JSONL 聚合报表（CLI，亦供 /traces.json 与 /traces 使用）
web_ui.py         本地问答网页（标准库 http.server，含 /ask/stream SSE、/metrics、/traces 接口）
test_stream.py    流式接口单测：7 条，假上游 SSE 端到端（不联网）
test_gateway.py   多模型网关单测：15 条，假上游与临时 Trace（不联网）
test_trace_report.py Trace 聚合报表单测：2 条
loadtest_gateway.py 网关并发压测：4 个场景（基线 / 25% 5xx 重试+降级 / 全故障熔断跳过 / 令牌桶限流），本地假上游，输出客户端 P50/P95/P99、QPS 与网关指标
qa_kb/            测试知识库/缺陷检索 Demo：真实测试资产语料 + 10 题评测集（6 条单测）
kb_admin.py       知识库管理页：上传、标签、权限、检索调试、使用统计
doc_lint.py       Markdown 质检：8 条规则，可接 CI
doc_parser.py     Word 文档解析：标准库读 docx 的 XML，输出结构化 JSON
paper_format.py   论文格式规则：在解析结构上跑七条可回查的格式规则
agent/            工具调用型 Mini Agent（文档检索 + SQLite 两个只读工具）
agent/multi_agent.py 多 Agent 协作：Planner + doc/db Worker + Synthesizer + Verifier（17 条单测）
agent/run_log.py  运行埋点：写入 JSONL、聚合策略分布与 Agent 指标
code_search/      代码智能检索：Java 方法级切片 + 跨文件调用边 + BM25 检索（9 条单测）
vector_search.py  向量检索通道（embedding-3 + 余弦 KNN），评测未采用、网页可切换
eval_rag.py       120 条检索评测与多种打分对比（旧 20 条存档 eval/questions_20_v1.jsonl）
citation_check.py 答案出处核验：数字回查依据切片，可接 rerun_all
questions.jsonl   评测集
eval/             答案级评测（40 条 golden set + rubric、badcase 分析）与智能体轨迹评测（8 条任务）
corpus/           13 份原始文档
rerun_all.py      一键重跑六步离线评测（--agent 加跑模型评测）
docs/案例卡.md      一页版案例：问题、做法、指标、被推翻的假设、局限
docs/评测方法.md    从单轮问答到工具调用的评测方法梳理
docs/prompt模板与用法.md  三套在系统里使用的 prompt、设计点与验收判据
docs/文档解析与格式规则.md  docx 结构解析与七条格式规则的口径、自测与边界
docs/anythingllm_对比实测.md  AnythingLLM Desktop v1.21.0 对香蕉 6 份文档的 7 题实测，与自研 RAG 对照（2026-12-17）
```

---

姜鸿鑫 · 黑龙江八一农垦大学 计算机科学与技术（2028 届）
GitHub: https://github.com/mcqtcy · asdmdlbjn21@163.com


## 运维与监控（2026-12-16 补充）

纯标准库实现的探活与指标，不引入任何采集组件：

| 端点 | 用途 |
|---|---|
| `/health` | 探活：索引是否就绪 + 进程存活秒数 |
| `/metrics` | Prometheus 文本格式：请求数、错误数、P50/P90/P95/P99 延迟、按路径与状态码分布 |
| `/metrics.json` | 同上，JSON 版，给脚本读；含 `llm_gateway` 指标与熔断器状态 |
| `/traces.json` | 网关 Trace 聚合 JSON（调用数/成功率/重试/降级/限流/延迟/P95/按 provider/最近错误） |
| `/traces` | 网关 Trace 看板 HTML（服务端渲染，无前端依赖） |

`ops/` 目录：`start.sh`（后台启动并等 `/health` 通过）、`stop.sh`（TERM→KILL 释放端口）、`health_check.sh`（探活 + 错误率/P95，超阈值退出码 2）、`log_rotate.sh`（日志按 5MB 切分保留 5 份）、`rag-qa.service`（systemd 单元示例，`ProtectSystem=strict` 最小权限 + `Restart=on-failure` 5 秒自愈）。

```bash
bash ops/start.sh          # 后台启动
bash ops/health_check.sh   # 探活 + 指标
bash ops/log_rotate.sh     # 日志轮转
bash ops/stop.sh           # 停止
```

### CI = 上线前的回归门禁

`.github/workflows/ci.yml` 每次 push 跑：

1. `python rerun_all.py` —— 六步离线复跑（建索引→评测集自检→答案评测→出处核验→检索评测→文档质检）
2. `python -m unittest test_agent_guard.py` —— Agent 护栏与异常兜底单测（12 条，含六条规则完整召回回归），另加 `test_multi_agent.py` 多 Agent 协作链单测（17 条，注入假 LLM）
3. `python -m unittest test_stream.py` —— 流式问答接口单测（本地假上游 SSE，7 条）
4. `python -m unittest test_gateway.py test_trace_report.py` —— 网关单测 15 条 + Trace 报表 2 条（本地假上游 + 临时 Trace）
5. `qa_kb/test_qa_kb.py` —— 测试知识库检索单测（6 条）+ 10 题评测 Recall@3/Top1/关键词命中
6. `dbgate` 全部单测（31 条，SQLite，不联网）
7. `code_search/test_code_search.py` —— 代码检索单测（9 条，临时 Java 文件，不联网）

即"本地跑通了，CI 才可能绿"；CI 红了说明有人改了检索、评测或文档口径。

> 注意：不要从仓库根目录直接 `pytest`。`src/gateway.py` 与 `dbgate/gateway.py` 同名、`src/agent/agent.py` 与 `agent` 包同名，根目录收集会串模块；请按上面分目录用 `python -m unittest` 跑。

### 边界

- 指标只统计本进程，重启清零、不落库；没有分布式链路追踪，服务是单机单进程。
- 日志轮转是脚本实现的简易版，不是 logrotate 的完整语义；没有做告警推送。

## 数据网关 dbgate（2026-12-17 补充）

给 Agent 补的一层数据访问入口，代码在根目录 `dbgate/`，纯标准库（`sqlite3` + `http.server`），详细说明见 `dbgate/README.md`。

- **认证与权限**：令牌只存 SHA-256；`admin / app / agent` 三角色按表 + 操作判权限（`agent` 对业务表只读）；`update` / `delete` 必须带 `where`；表名、字段、`order_by` 过允许列表，非法输入返回 400。
- **多租户隔离**：数据表强制拼 `tenant_id = 令牌租户`；`where` 里传别的租户 403，改/删别的租户的行影响 0 行。
- **连接池**：固定 4 条连接，借出记 `in_use`、归还前回滚；8 线程各写 40 条共 320 条全部成功，结束后 `in_use=0`；池满等待超时报 503。
- **任务状态与记忆**：状态机 `pending → running → done / failed`，跳步 409；`finish_task` 在同一事务里置 done + 写结果 + 写记忆，记忆不合法整套回滚；记忆按 `(租户, agent, key)` 唯一，重写 `version+1`，支持 TTL。
- **数据库分支**：在线备份复制出分支库，写入互不影响，`X-Branch` 请求头切分支；分支名过正则，`main` 保留，删除时清理 `-wal/-shm`。
- **管理台**：新增 `dbgate/web.html` 单页与 `/v1/admin/*` 接口，可在页面上签发/吊销令牌、通用查询、读写任务与记忆、管理分支、看慢操作与审计；所有数据接口只认 admin 令牌。
- **任务队列**：`claim_task` 原子领取（worker/租约/attempts），4 worker 并发抢 12 条无重复；`save_checkpoint` 写中间进度，失败回队保留，下次领取带回；`fail_task` 到 3 次上限转 failed；`expire_leases` 回收过期租约；管理台新增「任务队列与断点续跑」页。
- **迁移与备份恢复**：SQL 迁移按文件顺序执行并记录 SHA-256，已应用跳过、文件被改报错、失败整份回滚；`backup.py` 在线备份 + 清单（sha256 / 大小 / 完整性 / 各表行数），恢复前先验哈希与 `integrity_check`。
- **诊断**：审计日志记录成功与拒绝（含耗时），`slow_report` 按 op/表 汇总；`diagnose.py --bench` 实测 2 万行 200 次查询，建 `(tenant_id, title)` 索引前 `SCAN`，之后 `SEARCH USING COVERING INDEX`，中位 1.4055ms → 0.1572ms，P95 1.8087ms → 0.2335ms。
- **测试**：`dbgate/test_dbgate.py` 31 条 unittest（迁移 3、认证权限 5、任务记忆 3、连接池 2、备份恢复 1、分支 1、审计诊断 2、HTTP 3、管理台 4、任务队列 7），离线 11.2 秒全过，已接入 CI。

边界：实际跑的是 SQLite，没有 PostgreSQL / Supabase 环境；权限与隔离是自己写的服务层过滤，不是 PostgreSQL 的 RLS 策略；只做单机，不含分布式与多副本。

## 多模型调用网关与容器化（2026-12-17 补充）

`src/gateway.py` 给问答和流式接口补了一层轻量多模型网关，仍为纯标准库。`ask.call_llm` / `call_llm_stream` 在配置了 `providers` 或 `RAG_USE_GATEWAY=1` 时自动走网关；未配置时保持原单模型路径。

- **多 provider 主备降级**：按 `providers` 顺序调用，单个 provider 429 / 5xx / 超时时按 `max_retries` 退避重试，仍失败自动切下一个，返回实际命中的 provider 与模型。
- **熔断、限流、超时预算**：每个 provider 独立熔断器（连续失败达到 `RAG_GATEWAY_CB_THRESHOLD` 默认 5 次打开，冷却 `RAG_GATEWAY_CB_COOLDOWN` 默认 30s 后半开探测）；网关级令牌桶限流（`RAG_GATEWAY_RATE` 默认 20/s、`RAG_GATEWAY_BURST` 默认 40）；单次调用总超时预算 `RAG_GATEWAY_BUDGET` 默认 60s，每次尝试超时取单次超时与剩余预算的较小值；`get_gateway()` 按配置缓存实例使熔断/限流状态跨请求生效。
- **配置来源**：`RAG_PROVIDERS_JSON`（JSON 数组，便于容器/CI 注入） > `llm_config.json` 的 `providers` 数组 > 旧单模型字段 `api_key/base_url/model`；`RAG_API_KEY/RAG_BASE_URL/RAG_MODEL` 仍覆盖第一个 provider。
- **Trace**：每次调用生成 `trace_id`，向 `src/agent/data/gateway_trace.jsonl` 追加一条 JSONL，记录 `provider/model/kind(complete|stream)/ok/http_status/attempt/fallback_from/latency_ms/prompt_tokens_est/completion_tokens_est/total_tokens_est/cost_estimate/question_chars/answer_chars/error`（默认不进 git，可用 `RAG_GATEWAY_TRACE` 改路径）。
- **Token 与成本估算**：不依赖 tiktoken，按中英文字符启发式估算 prompt/completion/total tokens，并按 provider 的可选单价字段估算成本；数值为估算值，用于趋势与对比而非账单。
- **指标**：新增 `GatewayMetrics`，记录请求/成功/失败/重试/降级/熔断跳过/限流拒绝次数、token 合计、延迟 P50/P95/P99、按 provider 分布，并同时暴露到现有 `/metrics`（Prometheus 文本）与 `/metrics.json` 的 `llm_gateway` 字段（含 `circuits` 状态）。
- **Trace 报表与看板**：`trace_report.py` 读取 JSONL Trace，按 provider 聚合调用数、成功率、平均/P95 延迟、token、成本与最近错误；CLI `python trace_report.py --json`，网页 `/traces.json` 与 `/traces` 直接复用。
- **单测**：`test_gateway.py` 15 条 unittest，用本地假上游与临时 Trace 覆盖 token 估算、旧配置兼容/禁用、429 重试、5xx/超时降级、全失败、流式重试/降级、指标快照、熔断状态机/跳过 provider、令牌桶限流、超时预算、实例缓存与 `ask` 接入，不联网；`test_trace_report.py` 2 条；`test_loadtest_gateway.py` 6 条（压测脚本的百分位、降级、熔断、限流与报告渲染）；均不联网，已接入 CI。
- **容器化**：根目录新增 `Dockerfile` 与 `.dockerignore`，基于 `python:3.11-slim`，无需 pip 安装；默认 `RAG_HOST=0.0.0.0`，暴露 8765，带 `/health` HEALTHCHECK，以非 root 用户运行，构建期校验索引可加载。

```bash
# 本地跑网关相关单测
cd src && python -m unittest test_gateway.py -v

# 容器构建与启动（本机未安装 Docker，以下为交付用法；需将索引一并打进镜像）
docker build -t projectqa-rag .
docker run --rm -p 8765:8765 \
  -e RAG_PROVIDERS_JSON='[{"name":"glm","base_url":"https://open.bigmodel.cn/api/paas/v4","model":"glm-4-flash","api_key":"..."}]' \
  projectqa-rag
# 或从宿主机挂载 llm_config.json：-v "$(pwd)/src/llm_config.json:/app/src/llm_config.json:ro"
```

**并发压测（2026-12-19）**：`loadtest_gateway.py` 对网关做 4 个本地假上游场景，报告见 [ops/loadtest/report_2026-12-19.md](ops/loadtest/report_2026-12-19.md)（JSON 同名）：基线（16 并发 × 160 请求、上游 20ms）成功率 100%、QPS 443.1、客户端 P50 27.6 / P95 32.8 ms；主模型每 4 次失败 1 次时重试 42 次、降级 8 次，仍 100% 成功、P95 83.0 ms；主模型全故障时熔断打开后跳过主模型 146 次、降级 160 次，成功率 100%；单 provider 10 请求/秒 + 突发 5 的令牌桶下 80 请求成功 5、拒绝 75。数字仅验证网关层并发行为，不代表真实模型吞吐。

边界：网关是单进程内存指标与本地 JSONL Trace，没有接入 OpenTelemetry/Prometheus 服务端、没有分布式链路追踪与分布式限流；Token/成本是按字符估算的近似值。

## 测试知识库 / 缺陷检索 Demo（2026-12-18 补充）

`src/qa_kb/` 面向“AI 优化测试知识库、用例库、缺陷库”这类使用场景，用项目真实测试资产建了一个小型可检索知识库（纯标准库，复用 `rag_core` 的切片与 TF-IDF+BM25 混合检索/重排）：

- **语料（5 份真实文档）**：CourseHub 真实缺陷记录 D-2026-1217-01（选课冲突校验失效根因/修复/回归）、三层测试资产（JUnit 76 / 接口 34 / UI 9）、选课事务与并发设计、BananaVision 质检与 AI 辅助用例生成、网关韧性与可观测性。
- **查询**：`python qa_kb.py --ask "选课时间冲突校验为什么失效？"` 返回 top3 切片、来源文件、小节标题与得分，并拼接抽取式回答。
- **评测**：`questions.jsonl` 10 道问答题，检查 Recall@3、Top1 来源命中率、关键词命中率；实测 **10/10：Recall@3=1.00、Top1=1.00、KeywordHit=1.00**。
- **单测**：`test_qa_kb.py` 6 条（索引构建、真实语料命中、未知问题空命中、评测集全过），已接入 CI。

```bash
cd src/qa_kb
python qa_kb.py --build --eval
python qa_kb.py --ask "并发选课怎么保证只有一个人成功？"
python -m unittest test_qa_kb.py -v
```

边界：这是复用现有检索引擎的小知识库 Demo，不是生产级知识库平台；没有做文档增量更新、权限隔离与在线标注后台，评测集仅 10 题，数字只说明该小语料上的检索可用性。
