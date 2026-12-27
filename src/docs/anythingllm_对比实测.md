# AnythingLLM Desktop 对比实测（2026-12-17）

用开源 LLM 应用框架 AnythingLLM Desktop 对香蕉项目文档搭一个本地知识库，跑 7 道题，记录回答、出处与错处，并与自研 RAG（检索 + 重排 + 评测）对照。本文 AnythingLLM 的 7 题与语料是 2026-12-17 的实测快照（当时香蕉为 104 张、接口自动化 15 条），香蕉与接口的现行口径见本仓库与 BananaVision_Lab 最新 README。原始回答与判定在 [eval/anythingllm_实测原始输出.json](../eval/anythingllm_实测原始输出.json)。

## 环境与配置

| 项 | 值 |
|---|---|
| 应用 | AnythingLLM Desktop v1.21.0（Windows x64，装在 D 盘） |
| 工作区 | 「香蕉检测项目问答」，chatMode = chat（新建默认为 agent，需先切到 chat） |
| 对话模型 | Generic OpenAI → 智谱 `glm-4-flash`（base `https://open.bigmodel.cn/api/paas/v4`） |
| 嵌入模型 | Generic OpenAI → `embedding-2`（1024 维，同一 base） |
| 向量库 | LanceDB（内置默认，storage/lancedb） |
| 检索参数 | topN = 4，similarityThreshold = 0.25，vectorSearchMode = default，contextWindow = 128000 |
| 语料 | BananaVision_Lab 6 份文档：README.md、项目说明.md、接口契约.md、质检规则.md、测试用例.md、缺陷记录.md |

配置与上传走本地 API：`POST /api/system/update-env` 写模型与嵌入、`POST /api/workspace/new` 建工作区、`POST /api/workspace/:slug/upload-and-embed` 上传嵌入、`POST /api/workspace/:slug/update {"chatMode":"chat"}` 切模式、`POST /api/workspace/:slug/stream-chat` 提问（SSE）。

## 7 道题的结果

| # | 问题 | AnythingLLM 的回答 | 判定 | 命中出处（titles） |
|---|---|---|---|---|
| Q1 | 支持哪几类成熟度？class_id 分别是什么？ | 未熟(unripe,0)、绿熟(green,1)、黄熟(yellow,2)、腐烂(rotten,3) | **错误**：类名答成 green/yellow，真实为 ripe/overripe | README.md、测试用例.md、项目说明.md |
| Q2 | 质检大框面积阈值从多少调到多少，误报率怎么变化？ | 0.80 → 0.92，误报率 23.1% → 7.7% | **正确** | 质检规则.md、README.md |
| Q3 | POST /predict 返回哪些字段？检测框是什么坐标系？ | filename、image_size、backend、num_detections、detections（class_id/class_name/confidence/bbox_xyxy）、inference_ms；坐标原点在整图左上角 | **基本正确**（首次请求 19.3s 无文本返回，重试一次才答出） | 接口契约.md、README.md、测试用例.md |
| Q4 | 数据集多少张、分几类、每类多少张？ | 104 张，未熟/绿熟/黄熟/腐烂各 26 张 | **部分正确**：数量对，类名再次答成 green/yellow | README.md、测试用例.md、项目说明.md |
| Q5 | 接口自动化多少条用例？覆盖哪些状态码？ | 15 条；200/400/404/405/413/503 | **部分正确**：数量和已覆盖状态码对，但多答「还可能覆盖 500/502/504」（自动化里没有这三条断言） | 测试用例.md、README.md、接口契约.md |
| Q6 | /predict 对不支持的 Content-Type 返回什么状态码和错误体？ | 415；错误体写成 `{"error":"Unsupported Media Type"}` | **部分正确**：415 对，错误体不准确（真实为 `{"error":"不支持的Content-Type，仅支持图片上传"}`） | 缺陷记录.md、README.md、接口契约.md、测试用例.md |
| Q7 | 这个项目买训练显卡花了多少钱？ | 文档没有提及，无法确定，需查财务记录或采购文件 | **正确拒答** | README.md、接口契约.md |

合计：完全正确 2 题（Q2、Q7），基本正确 1 题（Q3，需重试一次），错误 1 题（Q1），部分正确 3 题（Q4、Q5、Q6）。

## 出错的具体表现

- **类别名按词面改写**（Q1、Q4）：文档里写的是 `unripe / ripe / overripe / rotten`，回答输出 `未熟 / 绿熟(green) / 黄熟(yellow) / 腐烂`，class_id 与数量反而都对——不是检索不到，而是生成时用常见词替换了原文术语。
- **顺手多答**（Q5）：答案末尾自行说「还可能覆盖 500/502/504」；502/504 是 Java 代理版设计的状态码，Python 接口自动化里并没有断言。
- **错误体套话**（Q6）：状态码 415 是从文档里答出的，但错误消息没有取原文，套了 HTTP 标准短语。
- **偶发空回答**（Q3 第一次）：流式返回 19.3s 无 textResponse、sources 为空，同题重试即正常。

## 与自研 RAG 的对照

两组评测题目与语料不同，数字不直接比；能对照的是同一类问题在两边各自的表现方式。

| | AnythingLLM Desktop（本次） | 自研 RAG（ProjectQA_RAG） |
|---|---|---|
| 语料 | 香蕉项目 6 份文档 | 3 个项目 13 份文档，145 条切片 |
| 检索 | LanceDB 向量检索，topN=4，相似度阈 0.25 | 中文 bigram 分词 + 倒排索引 + TF-IDF/BM25 融合 + 结构重排 |
| 评测集 | 本次 7 题（6 可答 + 1 拒答） | 120 条检索 + 40 条答案（30 可答 + 10 拒答）逐条要点标注 |
| 结果 | 2 题完全正确、1 题需重试、1 题错误、3 题部分正确（见上表） | 答案完全命中 90.0%（27/30）、要点覆盖 93.9%，引用出处落在预期文件 30/30，拒答 10/10；加权 Kappa 0.655；检索 120 条主推 Ans@3 95.0% / MRR 0.844（vec-fused 对照 Ans@3 92.5% / MRR 0.838） |
| 出处呈现 | 回答末尾附文件标题（titles），无小节定位 | 答案带文件 + 小节出处，逐题可核对 |
| 问题定位 | 只能看到整体回答，错在检索还是生成要另查 | 评测逐题给出要点命中、依据文件、拒答判定，可定位到切片 |
| 上手成本 | 装好 + 填 3 个字段 + 上传文档，约 3 分钟能问 | 分词、索引、打分、重排、评测脚本与评测集均为自写代码 |

可复现的证据：`eval/report.md`（40 条答案主评测）、`eval/retrieval_120_report.md`（120 条检索评测）、`eval/agent_report.md`（Agent 8 任务×3 次）、`docs/智能体测试用例设计.md`（五层测试与实测）。

## 复现步骤

1. 启动 AnythingLLM Desktop（首次启动会初始化 storage，默认在 `%APPDATA%\anythingllm-desktop\storage`）。
2. 设置 → 模型 Provider 选 Generic OpenAI，填 base URL、模型名、API key；Embedding 选 Generic OpenAI，填 `embedding-2` 与同一 base。
3. 新建工作区，上传 6 份文档并等待嵌入（每篇返回 `success: true`）。
4. 把工作区模式从 agent 切到 chat（`POST /api/workspace/:slug/update {"chatMode":"chat"}`），再逐题提问。

## 边界

- 本次只测了 glm-4-flash 一个模型、topN=4 一组参数；换更大模型或调 topN/阈值，结果会变。
- 7 题是一轮实测，不是稳定统计；自研 RAG 的 40 条答案同样是单轮标注判分。
- AnythingLLM 首次启动时自动下载了内置引擎（lemond、llama.cpp）到 storage，本次未使用其本地模型，对话与嵌入都走智谱 API。
