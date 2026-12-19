# code_search · Java 源码方法级检索与跨文件调用查询

一个零依赖（纯标准库）的代码检索小模块：把 Java 仓库切成**方法级切片**，建 **bigram / camelCase 分词 + BM25** 索引，并提供方法体内的**调用关系**（谁调我 / 我调谁，跨文件）。

解决的问题：问「审批状态机并发在哪处理」「HMAC 签名怎么算」时，直接给出 `类.方法` + `文件:起止行`，而不是让人全局搜索再逐个翻。

## 用法

```bash
cd src/code_search
# 1) 建索引（示例用本机 CourseHub 的 Java 源码）
python code_search.py build --root <CourseHub>/src/main/java --out index.json
# 2) 自然语言 / 符号名检索
python code_search.py query "选课 冲突 校验" --top 3
python code_search.py query "HMAC 签名 回调" --top 3
# 3) 跨文件调用关系
python code_search.py callers "EnrollApplyStateMachine.canTransit"
python code_search.py callees "EnrollApplyService.review"
```

离线单测（临时 Java 文件，不依赖外部仓库）：

```bash
python -m unittest test_code_search.py -v   # 9 条
```

## 它做了什么

1. **解析**（几排正则 + 花括号计数，不引 Java 解析库）：包名、类/接口声明、类第一层字段表（`变量名 -> 类型`）、方法签名与起止行、紧邻上方的注释、接口方法声明（无方法体也进索引）。
2. **切方法**：每个方法一条切片，`fields` 带上所属类的字段类型表。DTO/实体里编译器生成的 getter 也在列，所以切片数会比手写方法数多。
3. **解析调用边**：方法体内 `recv.method(...)`：
   - `recv` 是本类字段 → 查字段类型，按 `类型.method` 连到目标切片（如 `enrollApplyMapper.insert` → `EnrollApplyMapper.insert`，跨了 Service 包和 Mapper 包）；
   - `recv` 是同类的 `xxx` → 连到 `本类.method`；
   - `ClassName.method()` 静态调用 → 按符号表连；
   - 其余（`String.format`、日志、JDK 调用）记到 `external`，不硬连。
4. **检索打分**：中文按 bigram、英文标识符拆 camelCase/下划线；BM25（k1=1.2, b=0.75）；类名/方法名里的 token 再加权 2 次、注释加权 1 次；查询里出现完整标识符时再对方法名（×1.6）/类名（×1.5）精确命中加成。
5. **混合分片**：类注释也参与打分（`类`的 doc 存在每个切片 `classDoc`），所以会命中「选课控制器」这类类级描述。

## 实测（CourseHub 源码，2026-12-18）

`build --root .../CourseHub/src/main/java`：**72 个 Java 文件、79 个类/接口、564 个方法切片、290 条跨文件调用边、564 个符号**。

| 查询 | Top-1 | 命中说明 |
|---|---|---|
| `选课 冲突 校验` | `ScoreService.enroll`（ScoreService.java:17-17） | 注释里有「学生自助选课/退课…校验」，同类还有 `EnrollPolicy.defaults`、`AccountDataMigration.backfillCourseTimes` |
| `审批 状态机 并发` | `EnrollApplyStateMachine.canTransit`（:27-36） | 注释「合法状态流转表」；#2 `EnrollApplyService.review`（注释含 CAS 并发仅一次生效） |
| `HMAC 签名 回调` | `IntegrationSigner.hmacSha256Hex`（:26-35） | #2 `IntegrationSigner.canonical`，#3 `OutboxPolicy.extractReceiptId` |
| `outbox 重试 退避` | `OutboxPolicy.backoffMillis`（:65-72） | 注释「指数退避…封顶 max」；#2 `shouldDead`、#3 `OutboxDispatcher.scheduleRetry` |
| `MenuAuthorizationFilter 菜单 权限` | `MenuAuthorizationFilter.isWrite` | 精确类名加成生效，前两条都是该类方法 |

调用关系实测：

- `callers("EnrollApplyStateMachine.canTransit")` → 1 条：`EnrollApplyStateMachine.requireTransit`（同文件）
- `callees("EnrollApplyService.review")` → 6 条，跨 3 个文件：`EnrollApplyMapper.findById`、`EnrollApplyStateMachine.canReview`、`EnrollApplyStateMachine.actionOf`、`ScoreService.enroll`、`EnrollApplyService.trim`、`EnrollApplyService.enqueueOutbox`

（`index.json` 已 gitignore；构建产物可随时重建，不入库。）

## 边界（如实）

- **解析是启发式的**：不走完整编译器前端，没有类型系统/泛型推演/继承实现链；字段类型解析覆盖「本类字段 → 类型」，静态调用覆盖 `ClassName.method()`，其余进 `external`。同名方法（重载、不同类同名）连边会多连——`symbols` 只保留第一个，重载记在 `overloads`。
- **只认顶层方法**：匿名内部类、lambda 里的调用算进外层方法体；接口 default 方法体不单独切。
- **词面检索，不是向量语意**：问「提交单子前要检查什么」这种同义改写不如「时间冲突 校验」准；没接 embedding——检索层保持 0 依赖、离线可跑，加向量是下一步而不是现在。
- **索引是整仓一次的**：没有增量更新、没有 watch；改了源码重跑 `build`。语料是 72 个文件的个人项目规模，没有做过百万行仓库的压测。
