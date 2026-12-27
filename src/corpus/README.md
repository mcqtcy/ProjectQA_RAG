# 语料目录

本目录是检索问答的原始语料，共 13 份，均为本人其他项目的文档导出件。2026-12-27 已按各项目最新仓库文档同步：香蕉为 923 张、阈值 0.95、416×416 ONNX 模型（版本 716ba4dd2655）的现行口径；CourseHub 为 14 张表、BCrypt 密码、78 条 JUnit / 38 条接口 / 9 条 UI 的现行口径；血弹为 0.9.3 口径。

| 文件 | 来源项目 | 内容 |
|---|---|---|
| `banana_项目说明.md` | BananaVision_Lab | 系统构成、数据、训练与 ONNX 结果 |
| `banana_api.md` | BananaVision_Lab | 推理服务接口、参数、错误码与返回结构 |
| `banana_质检报告.md` | BananaVision_Lab | 923 张质检结果、阈值校准与规则盲区 |
| `banana_audit-rules.md` | BananaVision_Lab | 6 条质检规则的判定逻辑与阈值历史 |
| `banana_标注规范.md` | BananaVision_Lab | 标注类别、框选要求、版本管理 |
| `banana_缺陷记录.md` | BananaVision_Lab | 缺陷单与修复记录（D-001～D-006） |
| `banana_测试用例.md` | BananaVision_Lab | 20 条手工用例与 17 条接口自动化用例 |
| `banana_数据分析报告.md` | BananaVision_Lab | 923 张数据分布、阈值与构图统计 |
| `banana_查询结果.md` | BananaVision_Lab | 各类别、各子集、面积与阈值查询结果 |
| `bloodbullet_README.md` | BloodBullet_Game | 玩法、数值、运行方式 |
| `bloodbullet_改动记录.md` | BloodBullet_Game | 按版本记录的改动 |
| `coursehub_auth-flow.md` | CourseHub | 登录鉴权与权限过滤流程 |
| `coursehub_database.md` | CourseHub | 14 张表结构与索引说明 |

## 关于文档内的链接

项目文档在导出时保留了原仓库的相对路径（如 `database.md`、`../sql/course_sys.sql`），这些路径指向原项目，在本仓库不解析。语料的作用是提供检索文本，不作为导航入口。

## 使用方式

`rag_core.py` 按空行与标题切分本目录内的 Markdown，生成倒排索引；`doc_lint.py` 以本目录为默认检查目标。语料更新后需重建索引与向量库。
