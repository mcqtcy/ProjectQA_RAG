# 智能体轨迹评测报告

由 `eval/agent_eval.py` 生成，原始数据在 `eval/agent_report.json`。模型 `glm-4-flash`，单任务上限 6 轮。

> 口径说明：本报告实测于 2026-12-26 的旧 104 张 SQLite 快照（阈值 0.92），未随 2026-12-27 的 923 张 / 0.95 语料重跑；文中 `23.1%`、`24 张 / 8 张` 等只作历史示例，最新阈值口径是 0.95、超大框 0 张。

## 一、判分口径

| 维度 | 判法 |
|---|---|
| 任务完成 | 关键事实全部出现在最终答案，且没有出现不该有的内容（如编造显卡型号） |
| 工具选择 | 该用的工具都出现在轨迹里；多调工具不扣分，少调用即失败 |
| 重复调用 | 同一工具同一参数被调用两次以上，记一条 |
| 轮数 | 是否触到 6 轮上限仍未收敛 |
| 无依据声称 | 护栏在轨迹中拦截的次数；终答仍带隐患的单独计数 |

## 二、指标

| 指标 | 值 |
|---|---|
| 任务完成率 | 87.5%（7/8） |
| 工具选择正确率 | 100.0%（8/8） |
| 平均轮数 | 1.5 |
| 平均工具调用 | 1.4 次 |
| 零工具任务 | 0 条 |
| 出现重复调用 | 0 条 |
| 护栏触发 | 2 次 |
| 终答仍有隐患 | 0 条 |
| 触到轮数上限 | 0 条 |

## 三、逐条明细

<table><tr><th>编号</th><th>任务</th><th>调用工具</th><th>完成</th><th>轮数</th><th>调用</th><th>重复</th><th>护栏</th><th>没答到/不该有</th></tr><tr><td>A1</td><td>质检阈值为什么从0.80改到0.92</td><td>search_docs</td><td>是</td><td>1</td><td>1</td><td>0</td><td>1</td><td>—</td></tr><tr><td>A2</td><td>香蕉数据集一共多少张图、多少个标注框</td><td>query_banana_db、query_banana_db</td><td>是</td><td>2</td><td>2</td><td>0</td><td>0</td><td>—</td></tr><tr><td>A3</td><td>质检报告里为什么把面积阈值定到0.92，另外面积超过0.92的框有几张</td><td>query_banana_db、query_banana_db、search_docs</td><td>否</td><td>4</td><td>3</td><td>0</td><td>1</td><td>23.1</td></tr><tr><td>A4</td><td>四类里哪一类框的面积均值最小</td><td>query_banana_db</td><td>是</td><td>1</td><td>1</td><td>0</td><td>0</td><td>—</td></tr><tr><td>A5</td><td>6条质检规则分别是什么</td><td>search_docs</td><td>是</td><td>1</td><td>1</td><td>0</td><td>0</td><td>—</td></tr><tr><td>A6</td><td>D-002的现象和修复方法</td><td>search_docs</td><td>是</td><td>1</td><td>1</td><td>0</td><td>0</td><td>—</td></tr><tr><td>A7</td><td>四个类别的样本数量是否均衡</td><td>query_banana_db</td><td>是</td><td>1</td><td>1</td><td>0</td><td>0</td><td>—</td></tr><tr><td>A8</td><td>训练模型用的显卡是什么型号</td><td>search_docs</td><td>是</td><td>1</td><td>1</td><td>0</td><td>0</td><td>—</td></tr></table>
