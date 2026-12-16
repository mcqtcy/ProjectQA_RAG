# 运维脚本与速查（纯标准库，无需额外依赖）

这一目录回答的问题是：**服务怎么起来、怎么探活、怎么看指标、出事怎么处置。**
全部用 bash + curl + 标准库 Python 实现，不引入 supervisord / Prometheus client 这类外部组件。

## 一分钟上手

```bash
bash ops/start.sh            # 后台启动，PID 写到 ops/web_ui.pid
bash ops/health_check.sh     # 探活 + 看错误率/P95
bash ops/log_rotate.sh       # 日志按 5MB 切分，保留 5 份
bash ops/stop.sh             # TERM → 等待 → 必要时 KILL，端口释放干净
```

## 端口与地址

| 用途 | 地址 |
|---|---|
| 问答页 | http://127.0.0.1:8765 |
| 运行看板 | http://127.0.0.1:8765/runs |
| 管理页 | http://127.0.0.1:8766 |
| 探活 | http://127.0.0.1:8765/health |
| 指标（Prometheus 文本） | http://127.0.0.1:8765/metrics |
| 指标（JSON） | http://127.0.0.1:8765/metrics.json |

## 指标怎么读

| 指标 | 含义 | 异常怎么处置 |
|---|---|---|
| `http_requests_total` | 累计请求数 | 长时间为 0 说明上游没打过来，或服务刚重启 |
| `http_errors_total` | 状态码 ≥ 400 的请求数 | 突增先看 `by_status` 是 404 还是 500 |
| `http_request_duration_ms{quantile="p95"}` | P95 延迟 | 飙升通常是检索走了向量通道（需加载 vectors.json），或索引损坏 |
| `http_responses_total{status="404"}` | 404 计数 | 爬虫或探活打错路径 |
| `process_uptime_seconds` | 进程存活秒数 | 频繁归零说明进程在崩着重启 |

指标只统计**本进程内**的请求，重启清零、不落库——刻意不为了"看指标去写库"，避免新增故障点。

## 常见故障处置

| 现象 | 原因 | 处置 |
|---|---|---|
| 启动超时，日志报"找不到索引" | 没建索引 | `cd src && python build_index.py` 再启动 |
| 端口被占用 | 上一次没退干净 | `ss -ltnp | grep 8765` 找 PID，再 `bash ops/stop.sh` |
| /health 返回 degraded | 索引文件缺失 | 同上，重建索引 |
| 探活通但页面 500 | 索引损坏或语料被改坏 | `cd src && python rerun_all.py` 跑六步复跑自检 |
| 向量通道不可用提示 | 没配 llm_config.json 或 vectors.json 缺失 | 属预期降级：自动回退词法检索，不影响主链路 |
| 日志暴涨 | 长跑未轮转 | `bash ops/log_rotate.sh`，并加 crontab：`0 3 * * * /opt/ProjectQA_RAG/ops/log_rotate.sh` |

## 与 CI 的关系

仓库根目录有 `.github/workflows/ci.yml`，每次 push 跑：

1. `python rerun_all.py` —— 六步离线复跑（建索引→评测集自检→答案评测→出处核验→检索评测→文档质检）
2. `python -m unittest test_agent_guard.py` —— Agent 护栏与异常兜底单测

即"**上线前的回归门禁 = 本地六步复跑**"：本地跑通了，CI 才可能绿；CI 红了说明有人改了检索/评测/文档口径。

## systemd 常驻

`ops/rag-qa.service` 是单元示例（改 User 与路径后 `systemctl enable --now rag-qa`）。
选 systemd 而不是 supervisor 的原因：机器上本来就有的东西，不额外装。
`ProtectSystem=strict` + `ReadWritePaths` 做最小权限：除了日志目录和埋点目录，其余只读。
`Restart=on-failure` + `RestartSec=5` 保证崩溃后 5 秒自愈。

## 边界（说清楚，不夸大）

- 监控只覆盖本进程，没有分布式链路追踪；服务是单机单进程，不是高可用架构。
- 日志轮转是脚本实现的简易版，不是 logrotate 的完整语义（不处理 inotify 信号）。
- 没有做告警推送，指标要人主动看或自己接 Prometheus 抓 `/metrics`。
