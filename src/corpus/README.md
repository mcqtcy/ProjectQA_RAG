# 语料目录

本目录是检索问答的原始语料，共 13 份，均为本人其他项目的文档导出件，未经改写。语料为 2026-12 中旬的文档快照（香蕉 104 张阶段、阈值 0.92）；香蕉项目后来扩到 923 张、阈值 0.95，未回写本语料，以保持 120 条检索评测与历史对照可复现。

| 文件 | 来源项目 | 内容 |
|---|---|---|
| `banana_项目说明.md` | BananaVision_Lab | 系统构成、目录、运行方式 |
| `banana_api.md` | BananaVision_Lab | 推理服务接口、参数、返回结构 |
| `banana_质检报告.md` | BananaVision_Lab | 6 条质检规则的阈值与实测结果 |
| `banana_audit-rules.md` | BananaVision_Lab | 质检规则的判定逻辑与边界 |
| `banana_标注规范.md` | BananaVision_Lab | 标注类别、框选要求、复核流程 |
| `banana_缺陷记录.md` | BananaVision_Lab | 缺陷单与修复记录 |
| `banana_测试用例.md` | BananaVision_Lab | 接口与规则用例 |
| `banana_数据分析报告.md` | BananaVision_Lab | 数据分布与统计口径 |
| `banana_查询结果.md` | BananaVision_Lab | SQL 查询结果留存 |
| `bloodbullet_README.md` | BloodBullet_Game | 玩法、数值、运行方式 |
| `bloodbullet_改动记录.md` | BloodBullet_Game | 按版本记录的改动 |
| `coursehub_auth-flow.md` | CourseHub | 登录鉴权与权限过滤流程 |
| `coursehub_database.md` | CourseHub | 表结构与字段含义 |

## 关于文档内的链接

前两个项目的文档在导出时保留了原仓库的相对路径（如 `database.md`、`../sql/course_sys.sql`），这些路径指向原项目，在本仓库不解析。语料的作用是提供检索文本，不作为导航入口。

## 使用方式

`rag_core.py` 按空行与标题切分本目录内的 Markdown，生成倒排索引；`doc_lint.py` 以本目录为默认检查目标。语料更新后需重建索引。
