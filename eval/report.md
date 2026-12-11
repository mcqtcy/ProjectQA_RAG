# 答案级评测报告

由 `eval/run_eval.py` 生成，原始数据在 `eval/report.json`。改动评测集或检索参数后重跑即可刷新，结果逐条可复现。

## 一、口径

| 项 | 值 |
|---|---|
| 语料 | 128 条切片 / 13 份文档 |
| 评测集 | 26 条（可答 20 / 拒答 6） |
| 检索 | hybrid（TF-IDF 与 BM25 各半），top-3 |
| 回答生成 | 抽取式，从 top-3 切片贪心挑句，最多 3 句，每句带出处 |
| 打分 | 规则判分，0/1/2 三档，判据见 rubric.md |
| 拒答判定 | 抽不出任何可引用的句子即为拒答，不设分数阈值 |

## 二、指标

| 指标 | 值 |
|---|---|
| 完全命中率（要点全覆盖） | 90.0%（18/20） |
| 要点平均覆盖率 | 92.5% |
| 严格判据平均分 | 1.850 / 2 |
| 宽松判据平均分 | 1.900 / 2 |
| 两判据一致率 | 96.2%（25/26） |
| Kappa（三档线性加权） | 0.790 |
| Kappa（满分/非满分） | 0.649 |
| 拒答正确率 | 100.0%（6/6） |
| 平均查询词覆盖率 | 41.2% |
| 低覆盖条数（cover<0.35） | 6 |
| 依据落在预期文件 | 95.0%（19/20） |
| 零结果条数 | 0 |



## 三、逐条明细

<table><tr><th>编号</th><th>问题</th><th>要点覆盖</th><th>严格</th><th>宽松</th><th>依据文件</th></tr><tr><td>Q01</td><td>为什么把面积阈值从0.80调到0.92</td><td>100% </td><td>2</td><td>2</td><td>banana_项目说明.md</td></tr><tr><td>Q02</td><td>框面积分布的中位数和P90是多少</td><td>100% </td><td>2</td><td>2</td><td>banana_查询结果.md</td></tr><tr><td>Q03</td><td>默认阈值0.80时命中多少张图、占比多少</td><td>100% </td><td>2</td><td>2</td><td>banana_质检报告.md</td></tr><tr><td>Q04</td><td>6条质检规则分别是查什么的</td><td>0% <span class="tag">未答出</span></td><td>0</td><td>0</td><td>banana_audit-rules.md</td></tr><tr><td>Q05</td><td>出现白霉绿霉的香蕉算哪一类</td><td>50% <span class="tag low">低覆盖</span></td><td>1</td><td>2</td><td>banana_标注规范.md</td></tr><tr><td>Q06</td><td>褐斑面积30%到70%应该判为哪一类</td><td>100% </td><td>2</td><td>2</td><td>banana_标注规范.md</td></tr><tr><td>Q07</td><td>D-002这个缺陷的现象和修复方法</td><td>100% </td><td>2</td><td>2</td><td>banana_缺陷记录.md</td></tr><tr><td>Q08</td><td>11MB的超大请求为什么能快速返回，不会打爆内存</td><td>100% </td><td>2</td><td>2</td><td>banana_缺陷记录.md</td></tr><tr><td>Q09</td><td>健康检查为什么要加缓存，加了几秒</td><td>100% </td><td>2</td><td>2</td><td>banana_api.md</td></tr><tr><td>Q10</td><td>还有哪两条缺陷没有修复</td><td>100% <span class="tag low">低覆盖</span></td><td>2</td><td>2</td><td>banana_缺陷记录.md</td></tr><tr><td>Q11</td><td>为什么预处理用letterbox而不是直接resize</td><td>100% </td><td>2</td><td>2</td><td>banana_api.md</td></tr><tr><td>Q12</td><td>Java版推理服务为什么不加载模型</td><td>100% </td><td>2</td><td>2</td><td>banana_api.md</td></tr><tr><td>Q13</td><td>测试集只有4张，指标能不能当性能结论</td><td>100% </td><td>2</td><td>2</td><td>banana_项目说明.md</td></tr><tr><td>Q14</td><td>ONNX导出之后怎么验证精度没有掉</td><td>100% <span class="tag low">低覆盖</span></td><td>2</td><td>2</td><td>banana_api.md</td></tr><tr><td>Q15</td><td>CourseHub的登录和菜单权限是怎么做的</td><td>100% <span class="tag low">低覆盖</span></td><td>2</td><td>2</td><td>coursehub_auth-flow.md</td></tr><tr><td>Q16</td><td>数据库一共几张表，主要有哪些</td><td>100% </td><td>2</td><td>2</td><td>coursehub_database.md</td></tr><tr><td>Q17</td><td>血弹的升级曲线和经验倍数是多少</td><td>100% </td><td>2</td><td>2</td><td>bloodbullet_改动记录.md</td></tr><tr><td>Q18</td><td>机器人玩家的开火条件是怎么设的</td><td>100% <span class="tag low">低覆盖</span></td><td>2</td><td>2</td><td>bloodbullet_README.md</td></tr><tr><td>Q19</td><td>一局最多能拿几个词条</td><td>100% <span class="tag low">低覆盖</span></td><td>2</td><td>2</td><td>bloodbullet_改动记录.md</td></tr><tr><td>Q20</td><td>测试用例覆盖了哪些异常场景</td><td>100% </td><td>2</td><td>2</td><td>banana_测试用例.md</td></tr><tr><td>R01</td><td>这个问答系统上线后的日活用户有多少</td><td>— <span class="tag">拒答</span></td><td>2</td><td>2</td><td>—</td></tr><tr><td>R02</td><td>训练模型用的显卡型号和显存是多少</td><td>— <span class="tag">拒答</span></td><td>2</td><td>2</td><td>—</td></tr><tr><td>R03</td><td>代码仓库现在有多少个star</td><td>— <span class="tag">拒答</span></td><td>2</td><td>2</td><td>—</td></tr><tr><td>R04</td><td>这个项目团队里一共几个人</td><td>— <span class="tag">拒答</span></td><td>2</td><td>2</td><td>—</td></tr><tr><td>R05</td><td>香蕉目前的批发价格是多少</td><td>— <span class="tag">拒答</span></td><td>2</td><td>2</td><td>—</td></tr><tr><td>R06</td><td>和市面上同类标注工具相比优势在哪</td><td>— <span class="tag">拒答</span></td><td>2</td><td>2</td><td>—</td></tr></table>

## 四、没覆盖到的要点

<table><tr><th>编号</th><th>问题</th><th>没覆盖到的要点</th></tr><tr><td>Q04</td><td>6条质检规则分别是查什么的</td><td>空标注、坐标越界、类别不均衡</td></tr><tr><td>Q05</td><td>出现白霉绿霉的香蕉算哪一类</td><td>不看面积</td></tr></table>

## 五、如果拿覆盖率当拒答开关

覆盖率（查询词命中多少比例）常被当成「这次检索靠不靠谱」的代理指标。下表是把它直接当拒答开关时的代价：

<table><tr><th>覆盖率阈值</th><th>误杀可答</th><th>拦住拒答</th></tr><tr><td>0.10</td><td>0 条</td><td>0 / 6</td></tr><tr><td>0.15</td><td>0 条</td><td>2 / 6</td></tr><tr><td>0.20</td><td>1 条</td><td>4 / 6</td></tr><tr><td>0.25</td><td>1 条</td><td>5 / 6</td></tr><tr><td>0.30</td><td>1 条</td><td>5 / 6</td></tr><tr><td>0.35</td><td>6 条</td><td>6 / 6</td></tr><tr><td>0.40</td><td>6 条</td><td>6 / 6</td></tr></table>

可答题的覆盖率最低到 0.18，拒答题最高到 0.33，两段区间重叠，任何单一阈值都做不到全分对：阈值取 0.20 以下，6 条拒答题一条也拦不住；取 0.33 以上，18 条答对的题会被一起误杀。所以本版不用覆盖率判拒答，改成「抽不出句子就不答」，覆盖率只作诊断字段。
