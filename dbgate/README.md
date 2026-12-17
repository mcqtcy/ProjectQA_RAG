# dbgate · AI 原生数据网关（SQLite 版）

给 RAG 项目里的 Agent 补的一层数据访问入口：所有读写都走统一网关，先认证再判权限，
数据表按租户隔离；另外把任务状态、记忆、数据库分支、迁移、备份恢复、慢操作诊断做成可跑的代码。

纯 Python 标准库（`sqlite3`、`http.server`、`hashlib`、`threading`），无第三方依赖。

> 说明：本机没有 PostgreSQL / Supabase 环境，这里实际跑的是 SQLite；表结构、角色权限的思路
> 是对照「多应用 + 行级隔离 + 服务端函数」的资料自己写的，没有在 PostgreSQL 上验证过。

## 文件

| 文件 | 作用 |
|---|---|
| `gateway.py` | 核心：连接池、租户/令牌、角色权限矩阵、按租户过滤的查询、任务状态机、记忆、分支、审计 |
| `migrations/001_init.sql` | 6 张表：tenants / tokens / app_items / agent_tasks / agent_memory / audit_log |
| `migrations/002_indexes.sql` | 租户前缀索引（所有查询都带 tenant_id） |
| `migrations/003_task_queue.sql` | 任务队列字段：worker、leased_until、attempts/max_attempts、checkpoint、last_error 与队列索引 |
| `migrate.py` | 顺序执行 SQL 迁移，记录 SHA-256 校验和；已应用的跳过，文件被改过报错；失败整份回滚 |
| `backup.py` | 在线备份（`sqlite3.Connection.backup`）+ SHA-256 清单 + 完整性校验 + 行数核对；恢复前先验哈希 |
| `diagnose.py` | 慢操作汇总（按 op/表 的 count/avg/max）、`EXPLAIN QUERY PLAN`、索引前后基准 |
| `server.py` | HTTP 服务：Bearer 令牌，`X-Branch` 请求头切分支，统一 JSON 错误码；管理 API |
| `web.html` | 零依赖单页管理台：令牌、租户、通用查询、任务/记忆、分支、慢操作与审计 |
| `test_dbgate.py` | 31 条 unittest，离线、不联网 |

## 权限矩阵

| 角色 | app_items | agent_tasks | agent_memory | tokens / audit_log |
|---|---|---|---|---|
| `admin` | 读写删 | 读写删 | 读写删 | 只读 |
| `app` | 读写删 | 查/建/改 | 查/写/删 | 无 |
| `agent` | **只读** | 查/建/改 | 查/写/删 | 无 |

- 令牌只存 SHA-256，明文只在签发时返回一次；吊销即从 `tokens` 删除。
- 所有数据表强制拼 `tenant_id = 令牌租户`；`where` 里传别的租户直接 403，改/删别的租户的行影响 0 行。
- `update` / `delete` 必须带 `where`，防止改全表；表名、字段名、`order_by` 都先过允许列表。
- 表名 / 字段名不合法 → 400；角色不允许 → 403；令牌无效 → 401。

## 任务状态与记忆

- 状态机：`pending → running → done / failed`，`running → done / failed`；跳步返回 409。
- `finish_task` 在一个事务里做两件事：任务置 `done` 写结果 + 批量写记忆；任何一条记忆不合法
  （key 非法 / 值不能 JSON 序列化 / 超过 64KB）整个事务回滚，任务保持 `running`。
- 记忆按 `(tenant_id, agent, key)` 唯一，重复写入 `version + 1`；`ttl` 单位秒，过期后读到 404 并顺手清掉。

## 任务队列与断点续跑

- `claim_task` 在 `BEGIN IMMEDIATE` 下按创建顺序原子领取：同一任务不会被两个 worker 领到，领取时 `attempts+1` 并写 `worker` 与 `leased_until`（1—3600 秒）；已到 `max_attempts`（默认 3）的不再领取。
- `save_checkpoint` 只让持有任务且租约未过期的 worker 写进度；下次领取时 checkpoint 原样带回，接着做不用从头跑。
- `fail_task` 未到上限回 `pending` 并保留 checkpoint，到上限转 `failed`；`expire_leases` 把租约过期的 running 任务回收（未到上限回 pending，到上限 failed），两种情况都会清 worker 与租约，避免脑裂续跑。
- `renew_lease` 非本人或已过期一律 409；`list_tasks` 按租户过滤，管理台「任务队列与断点续跑」一页可直接领取、写进度、续租、失败回队与回收。
- 实测：4 个 worker 并发抢 12 条任务，12 条各被领一次无重复；checkpoint 跨失败回队后再领仍带回 `{"step":2,...}`；3 次失败后转 failed 且不再领取；租约回收后 attempts=2。

## 数据库分支

- `create_branch(name)` 用 SQLite 在线备份把主库整份复制到 `*_branches/<name>.db`，写入互不影响；
  分支名只允许小写字母数字 `_-`，`main` 保留；重名 409；删除分支会连同 `-wal/-shm` 一起清理。

## HTTP 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/health` | 探活 + 连接池 in_use/idle |
| GET / POST | `/v1/items` | 查 / 增应用数据（`agent` 只能查） |
| POST | `/v1/tasks` | 建任务（agent / app / admin） |
| GET | `/v1/tasks?status=&agent=&limit=` | 按租户列任务队列 |
| POST | `/v1/tasks/claim` | 原子领取（worker、lease、agent、limit），返回带 checkpoint 的任务 |
| POST | `/v1/tasks/expire` | 回收租约过期的 running 任务 |
| POST | `/v1/tasks/<id>/status` | 改状态，非法流转 409 |
| POST | `/v1/tasks/<id>/finish` | 置 done + 写结果 + 写记忆（同一事务） |
| POST | `/v1/tasks/<id>/checkpoint` | 写中间进度（限本人持有且租约有效） |
| POST | `/v1/tasks/<id>/renew` | 续租（限本人持有且未过期） |
| POST | `/v1/tasks/<id>/fail` | 失败回队（未到上限回 pending，到上限 failed） |
| GET / PUT / DELETE | `/v1/memory/<key>?agent=<名>` | 读 / 写（可带 ttl）/ 删记忆 |
| GET / POST / DELETE | `/v1/branches`（admin） | 列出 / 创建 / 删除分支 |

管理接口（都要 admin 令牌，非 admin 返回 403）：

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/admin` | 管理台静态页（页面本身不鉴权，数据接口鉴权） |
| GET | `/v1/admin/overview` | 连接池状态、各表行数、分支列表 |
| GET | `/v1/admin/tenants` | 租户列表 + 每租户令牌数 |
| POST | `/v1/admin/tokens` | 签发令牌 `{tenant_id, role}`，明文只返回一次 |
| POST | `/v1/admin/tokens/revoke` | 吊销令牌 `{token}` |
| POST | `/v1/admin/query` | 通用查询 `{table, op, where, values, limit}` |
| GET | `/v1/admin/slow?threshold=` | 慢操作报告 |
| GET | `/v1/admin/audit?limit=` | 最近审计日志 |

任何 `/v1/*` 请求带 `X-Branch: <name>` 就路由到该分支库；请求体上限 64KB（413）。

`web.html` 是零依赖单页管理台：输入管理员令牌后可在页面上完成租户/令牌管理、通用查询、任务状态与记忆读写、分支创建/切换/删除、慢操作与审计查看，六个分区都用同一套接口，刷新后令牌不保留。页面在浏览器直接打开 `http://127.0.0.1:8770/admin`。

## 运行

```bash
cd dbgate
python server.py --db dbgate_data/gateway.db --init-demo   # 建 acme / globex 与演示令牌（只打印一次）
python -m unittest discover -s . -p "test_*.py" -v          # 31 条单测
python diagnose.py --bench                                 # 索引前后对照
python backup.py backup dbgate_data/gateway.db dbgate_data/backups
python backup.py restore dbgate_data/gateway.db dbgate_data/backups/<快照>.db
```

## 实测（2026-12-17，本机 Python 3.14 / SQLite 3.50.4）

- 单测：31 条全过，11.2 秒（原有 24 条 + 队列 7 条：原子领取 FIFO、4 线程并发不重复、checkpoint 跨失败续跑、失败到上限转 failed、租约到期回收、校验与租户隔离、HTTP 队列接口）。
- 并发：连接池 4 条，8 线程各写 40 条共 320 条全部成功，结束后 `in_use=0`。
- 索引：2 万行、200 次等值查询，建索引前 `SCAN app_items`，建 `(tenant_id, title)` 索引后
  `SEARCH ... USING COVERING INDEX`；中位 1.4055ms → 0.1572ms，P95 1.8087ms → 0.2335ms。
- 迁移：重复执行为 0 条新应用；改过已应用的文件报校验和错误；坏迁移整份回滚，不留半张表。
- 备份恢复：恢复后回到快照时点的 3 行；改过的快照哈希不一致被拒绝，截断的快照完整性检查失败。
