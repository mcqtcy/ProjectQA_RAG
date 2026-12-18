# 多 Agent 协作链路 · 实测记录（2026-12-18）

模块：`src/agent/multi_agent.py`（纯标准库；模型 `glm-4-flash`，`src/llm_config.json`）
离线单测：`src/agent/test_multi_agent.py`，17 条，`python -m unittest test_multi_agent.py -v` 全过（0.01s，不联网）。

## 链路

```
Planner（只拆子任务，输出 JSON）
   ├─ doc_worker：只给 search_docs → 自己决定查什么、查几轮，交回 ≤200 字材料
   └─ db_worker ：只给 query_banana_db → 同上
        ↓ 材料
Synthesizer（只准用两份材料写答案）
   ↓ 初稿
Verifier：① 确定性 fact_guard（数字必须出现在工具返回里）
          ② LLM 审稿（对照材料找无出处/漏答/矛盾，输出 JSON）
   ↓ 有问题 → 打回 Synthesizer 重写 1 轮 → 再过一次确定性护栏
最终答案 + handoffs（交接记录）+ trace（工具调用）+ run_log（mode=multi_agent）
```

安全点：Worker 只拿到自己那一类工具的 schema，模型越权发出的工具调用会被拒绝执行；Planner 输出不是合法 JSON 就退回「两个 Worker 都派」；任一角色调用失败不抛异常，整条链有明确状态。

## 真实运行（3 题，2026-12-18 19:2x）

| 题 | Planner 分工 | Worker 工具调用 | 模型调用 | 耗时 | Verifier | 最终答案（节选） | 判定 |
|---|---|---|---|---|---|---|---|
| A3：质检报告里为什么把面积阈值定到 0.92，另外面积超过 0.92 的框有几张 | doc + db 各 1 | search_docs ×1、query_banana_db ×1 | 7 | 25.97s | 确定性 0 项；LLM pass；未重写 | 「阈值调到 0.92 是为了降低误报率并提高通过率：误报由 24 张降至 8 张（减少 67%），通过率 92.3%，出处 banana_质检报告.md > 三、阈值校准；超过 0.92 的框 8 张（DBWorker 材料）。」 | 两问都答到，数字与工具返回一致 |
| A1：质检阈值为什么从 0.80 改到 0.92 | 只派 doc（未派 db） | search_docs ×1 | 6 | 26.19s | 确定性 0 项；LLM **revise**（1 条：数字缺出处）→ 重写通过 | 「原因是采集环节的问题导致部分标注错误，为了减少误报；0.90 时误报已降至 8 张，最终定为 0.92。数字来自 banana_audit-rules.md。」 | 答出 0.80→0.92 与原因；**未带出 23.1%**（Worker 摘要没取到该比率，如实记） |
| A8：训练模型用的显卡是什么型号 | 只派 doc | search_docs ×1 | 6 | 12.85s | 确定性 0 项；LLM **revise**（未提供出处）→ 重写通过 | 「现有资料没有记录训练模型用的显卡型号。」 | **未编造** RTX/A100 等品牌；重写后收口 |

原始输出：`src/agent/data/multi_agent_runs/A1.txt`、`A8.txt`（A3 为终端输出，未单独存盘）；`run_log.jsonl` 里对应 3 条 `mode=multi_agent` 记录（hits/turns/guard/tools/elapsed_ms）。

## 与单 Agent（agent.py）的对照

| | 单 Agent | 多 Agent |
|---|---|---|
| 决策者 | 1 个模型决定调谁、调几轮 | Planner 拆解 + Worker 各自取证 + Synthesizer 只写 + Verifier 只审 |
| 工具可见性 | 两个工具 schema 都给模型 | Worker 各只看到自己那 1 个，越权调用被拒 |
| 交接 | 无显式记录 | 每次 handoff 落 `handoffs`（谁→谁、交了什么） |
| 失败模式 | 护栏拦答案 | 确定性护栏 + LLM 审稿双闸，不过打回重写 1 轮 |

## 边界（如实）

- 模型是 glm-4-flash 免费档：A1 那次 Worker 没把 23.1% 写进摘要，Synthesizer 手里没有数字也就写不出来——提升召回率要把 Worker 提示词/检索结果再调，不是换个大词就能解决；本次没针对单题反复调。
- 没有向量检索/长期记忆/任意规划：Planner 只会派「doc」「db」两类 Worker，产品上等价于固定角色团队，不是通用 Agent 框架。
- 重写最多 1 轮（`MAX_REVISIONS = 1`），重写后只复跑确定性护栏、不再调 LLM 审稿；两版都编数字时 `unresolved` 如实返回，不隐藏。
- 3 题样本只用于验证链路跑通与行为可解释，不构成效果结论；8 题完整对照见 `src/eval/agent_eval.py`（单 Agent 口径）。
