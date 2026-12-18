# 多模型调用网关、Trace 与可观测性

## 网关能力与配置

ProjectQA_RAG 的 `gateway.py` 是纯标准库实现的轻量多模型调用网关。配置优先级：环境变量 `RAG_PROVIDERS_JSON` 高于 `llm_config.json` 的 providers 数组，高于旧单模型字段 api_key、base_url、model。未配置 providers 且未设置 `RAG_USE_GATEWAY=1` 时保持原单模型路径。网关支持多 provider 主备顺序调用：单个 provider 遇到 429、5xx、超时按 max_retries 退避重试，仍失败就自动切换到下一个 provider，返回实际命中的 provider 与模型。

## 韧性机制

网关增强能力包括：每个 provider 独立熔断器，记录失败阈值与冷却时间，打开后跳过该 provider，冷却结束后进入半开探测；令牌桶限流控制请求速率；单次调用总超时预算，每次尝试的超时取单次超时与剩余预算的较小值，预算耗尽直接停止尝试。所有阈值都可通过配置与单元测试覆盖。

## Trace 与指标

每次网关调用生成 trace_id，并向 `src/agent/data/gateway_trace.jsonl` 追加一条 JSONL，字段包括 provider、model、kind（complete 或 stream）、ok、http_status、attempt、fallback_from、latency_ms、prompt_tokens_est、completion_tokens_est、total_tokens_est、cost_estimate、question_chars、answer_chars、error。Token 与成本按中英文字符启发式估算，不是精确账单。指标通过 `/metrics` 暴露 Prometheus 文本、通过 `/metrics.json` 的 llm_gateway 字段返回 JSON 快照，包含请求数、成功失败、重试、降级、熔断跳过、限流、token 合计、延迟分位与按 provider 分布。`trace_report.py` 可对 JSONL Trace 做聚合报表，web_ui 提供 `/traces.json` 与 `/traces` 查看页。

## 测试与限制

网关单测使用本地假上游与临时 Trace 文件，不联网，覆盖 token 估算、旧配置兼容、429 重试、5xx 与超时降级、全失败、流式重试降级、指标、熔断、限流、超时预算与 ask 路由。限制：单进程内存指标与本地 JSONL Trace，没有接入 OpenTelemetry 与 Prometheus 服务端，没有分布式链路追踪与分布式限流；Dockerfile 已编写并在镜像构建期校验索引，但本机未装 Docker，未实际执行镜像构建。
