# 答案级评测报告

由 `eval/run_eval.py` 生成，原始数据在 `eval/report.json`。改动评测集或检索参数后重跑即可刷新，结果逐条可复现。

## 一、口径

| 项 | 值 |
|---|---|
| 语料 | 145 条切片 / 13 份文档 |
| 评测集 | 40 条（可答 30 / 拒答 10） |
| 检索 | hybrid（TF-IDF 与 BM25 各半），top-3 |
| 回答生成 | 抽取式，从 top-3 切片贪心挑句，最多 3 句，每句带出处 |
| 打分 | 规则判分，0/1/2 三档，判据见 rubric.md |
| 拒答判定 | 抽不出任何可引用的句子即为拒答，不设分数阈值 |

## 二、指标

| 指标 | 值 |
|---|---|
| 完全命中率（要点全覆盖） | 90.0%（27/30） |
| 要点平均覆盖率 | 93.9% |
| 严格判据平均分 | 1.867 / 2 |
| 宽松判据平均分 | 1.933 / 2 |
| 两判据一致率 | 95.0%（38/40） |
| Kappa（三档线性加权） | 0.655 |
| Kappa（满分/非满分） | 0.480 |
| 拒答正确率 | 100.0%（10/10） |
| 平均查询词覆盖率 | 40.7% |
| 低覆盖条数（cover<0.35） | 9 |
| 依据落在预期文件 | 100.0%（30/30） |
| 零结果条数 | 1 |



## 三、逐条明细

<table><tr><th>编号</th><th>问题</th><th>要点覆盖</th><th>严格</th><th>宽松</th><th>依据文件</th></tr><tr><td>Q01</td><td>为什么质检面积阈值从0.80调到0.92又调到0.95</td><td>100% </td><td>2</td><td>2</td><td>banana_数据分析报告.md</td></tr><tr><td>Q02</td><td>923 张数据的框面积中位数和 P90 是多少</td><td>100% </td><td>2</td><td>2</td><td>banana_数据分析报告.md</td></tr><tr><td>Q03</td><td>923 张数据在默认阈值 0.80 时命中多少张图、占比多少</td><td>100% </td><td>2</td><td>2</td><td>banana_audit-rules.md</td></tr><tr><td>Q04</td><td>6条质检规则分别是查什么的</td><td>0% <span class="tag">未答出</span></td><td>0</td><td>0</td><td>banana_audit-rules.md</td></tr><tr><td>Q05</td><td>出现白霉绿霉的香蕉算哪一类</td><td>50% <span class="tag low">低覆盖</span></td><td>1</td><td>2</td><td>banana_标注规范.md</td></tr><tr><td>Q06</td><td>褐斑面积30%到70%应该判为哪一类</td><td>100% </td><td>2</td><td>2</td><td>banana_标注规范.md</td></tr><tr><td>Q07</td><td>D-002这个缺陷的现象和修复方法</td><td>100% </td><td>2</td><td>2</td><td>banana_缺陷记录.md</td></tr><tr><td>Q08</td><td>11MB的超大请求为什么能快速返回，不会打爆内存</td><td>100% </td><td>2</td><td>2</td><td>banana_缺陷记录.md</td></tr><tr><td>Q09</td><td>健康检查为什么要加缓存，加了几秒</td><td>100% </td><td>2</td><td>2</td><td>banana_api.md</td></tr><tr><td>Q10</td><td>唯一按设计保留、没有修复的缺陷是哪一条</td><td>100% </td><td>2</td><td>2</td><td>banana_缺陷记录.md</td></tr><tr><td>Q11</td><td>为什么预处理用letterbox而不是直接resize</td><td>100% </td><td>2</td><td>2</td><td>banana_api.md</td></tr><tr><td>Q12</td><td>Java版推理服务为什么不加载模型</td><td>100% </td><td>2</td><td>2</td><td>banana_api.md</td></tr><tr><td>Q13</td><td>测试集 93 张里 rotten 只有 3 张，指标能不能当稳定结论</td><td>100% </td><td>2</td><td>2</td><td>banana_项目说明.md</td></tr><tr><td>Q14</td><td>ONNX导出之后怎么验证精度没有掉</td><td>100% <span class="tag low">低覆盖</span></td><td>2</td><td>2</td><td>banana_api.md</td></tr><tr><td>Q15</td><td>CourseHub的登录和菜单权限是怎么做的</td><td>100% <span class="tag low">低覆盖</span></td><td>2</td><td>2</td><td>coursehub_auth-flow.md</td></tr><tr><td>Q16</td><td>数据库一共几张表，主要有哪些</td><td>67% </td><td>1</td><td>2</td><td>coursehub_database.md</td></tr><tr><td>Q17</td><td>血弹的升级曲线和经验倍数是多少</td><td>100% </td><td>2</td><td>2</td><td>bloodbullet_改动记录.md</td></tr><tr><td>Q18</td><td>机器人玩家的开火条件是怎么设的</td><td>100% <span class="tag low">低覆盖</span></td><td>2</td><td>2</td><td>bloodbullet_README.md</td></tr><tr><td>Q19</td><td>一局最多能拿几个词条</td><td>100% <span class="tag low">低覆盖</span></td><td>2</td><td>2</td><td>bloodbullet_改动记录.md</td></tr><tr><td>Q20</td><td>20 条手工测试用例覆盖了哪些异常场景</td><td>100% <span class="tag low">低覆盖</span></td><td>2</td><td>2</td><td>banana_测试用例.md</td></tr><tr><td>R01</td><td>这个问答系统上线后的日活用户有多少</td><td>— <span class="tag">拒答</span></td><td>2</td><td>2</td><td>—</td></tr><tr><td>R02</td><td>训练模型用的显卡型号和显存是多少</td><td>— <span class="tag">拒答</span></td><td>2</td><td>2</td><td>—</td></tr><tr><td>R03</td><td>代码仓库现在有多少个star</td><td>— <span class="tag">拒答</span></td><td>2</td><td>2</td><td>—</td></tr><tr><td>R04</td><td>这个项目团队里一共几个人</td><td>— <span class="tag">拒答</span></td><td>2</td><td>2</td><td>—</td></tr><tr><td>R05</td><td>香蕉目前的批发价格是多少</td><td>— <span class="tag">拒答</span></td><td>2</td><td>2</td><td>—</td></tr><tr><td>R06</td><td>和市面上同类标注工具相比优势在哪</td><td>— <span class="tag">拒答</span></td><td>2</td><td>2</td><td>—</td></tr><tr><td>Q21</td><td>标注时背景、托盘和手要不要框进去</td><td>100% <span class="tag low">低覆盖</span></td><td>2</td><td>2</td><td>banana_标注规范.md</td></tr><tr><td>Q22</td><td>923 张数据在默认阈值 0.80 下质检通过率是多少</td><td>100% </td><td>2</td><td>2</td><td>banana_audit-rules.md</td></tr><tr><td>Q23</td><td>阈值从 0.80 调到 0.95 后超大框命中减少了多少</td><td>100% </td><td>2</td><td>2</td><td>banana_质检报告.md</td></tr><tr><td>Q24</td><td>阈值 0.92 下剩余的 2 张超大框复核后的结论是什么，怎么处理</td><td>100% </td><td>2</td><td>2</td><td>banana_查询结果.md</td></tr><tr><td>Q25</td><td>六条质检规则里哪些是确定错误，哪些只是提示</td><td>100% </td><td>2</td><td>2</td><td>banana_audit-rules.md</td></tr><tr><td>Q26</td><td>血弹最核心的机制用一句话怎么说</td><td>100% <span class="tag low">低覆盖</span></td><td>2</td><td>2</td><td>bloodbullet_README.md</td></tr><tr><td>Q27</td><td>12 波和 15 波之后击杀回血分别打几折</td><td>100% </td><td>2</td><td>2</td><td>bloodbullet_README.md</td></tr><tr><td>Q28</td><td>散弹和三连发分别打几发、每发多少伤害</td><td>100% </td><td>2</td><td>2</td><td>bloodbullet_改动记录.md</td></tr><tr><td>Q29</td><td>0.9.2 一次升两级时第二个选择为什么会丢，怎么修</td><td>100% </td><td>2</td><td>2</td><td>bloodbullet_改动记录.md</td></tr><tr><td>Q30</td><td>CourseHub 的 ExcelUtil 在哪些地方共用</td><td>100% <span class="tag low">低覆盖</span></td><td>2</td><td>2</td><td>coursehub_auth-flow.md</td></tr><tr><td>R07</td><td>这个项目的指导教师叫什么名字</td><td>— <span class="tag">拒答</span></td><td>2</td><td>2</td><td>—</td></tr><tr><td>R08</td><td>服务器的月租费用是多少</td><td>— <span class="tag">拒答</span></td><td>2</td><td>2</td><td>—</td></tr><tr><td>R09</td><td>把香蕉换成苹果以后模型准确率会是多少</td><td>— <span class="tag">拒答</span></td><td>2</td><td>2</td><td>—</td></tr><tr><td>R10</td><td>作者在 GitHub 上有多少个粉丝</td><td>— <span class="tag">拒答</span></td><td>2</td><td>2</td><td>—</td></tr></table>

## 四、没覆盖到的要点

<table><tr><th>编号</th><th>问题</th><th>没覆盖到的要点</th></tr><tr><td>Q04</td><td>6条质检规则分别是查什么的</td><td>空标注、坐标越界、类别不均衡</td></tr><tr><td>Q05</td><td>出现白霉绿霉的香蕉算哪一类</td><td>不看面积</td></tr><tr><td>Q16</td><td>数据库一共几张表，主要有哪些</td><td>t_sc</td></tr></table>

## 五、如果拿覆盖率当拒答开关

覆盖率（查询词命中多少比例）常被当成「这次检索靠不靠谱」的代理指标。下表是把它直接当拒答开关时的代价：

<table><tr><th>覆盖率阈值</th><th>误杀可答</th><th>拦住拒答</th></tr><tr><td>0.10</td><td>0 条</td><td>2 / 10</td></tr><tr><td>0.15</td><td>0 条</td><td>7 / 10</td></tr><tr><td>0.20</td><td>1 条</td><td>8 / 10</td></tr><tr><td>0.25</td><td>2 条</td><td>9 / 10</td></tr><tr><td>0.30</td><td>3 条</td><td>9 / 10</td></tr><tr><td>0.35</td><td>9 条</td><td>10 / 10</td></tr><tr><td>0.40</td><td>10 条</td><td>10 / 10</td></tr></table>

可答题的覆盖率最低到 0.182，拒答题最高到 0.333，两段区间重叠，任何单一阈值都做不到全分对：阈值取 0.20 时只拦住 8/10 拒答、还误杀 1 条可答；取 0.35 时拦住 10/10 拒答但误杀 9 条可答。所以本版不用覆盖率判拒答，改成「抽不出句子就不答」，覆盖率只作诊断字段。
