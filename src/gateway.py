# -*- coding: utf-8 -*-
"""轻量 LLM 多模型调用网关（纯标准库，零第三方依赖）。

职责：
1) 多 provider 顺序接入 + 主备降级（主模型失败自动切到下一个 provider）；
2) 429 / 5xx / 超时 / 网络错误退避重试（流式只在首段输出前重试）；
3) 每次调用写一条 JSONL Trace：trace_id、provider、model、耗时、Token 估算、成本估算、错误码、是否降级；
4) 进程内 Prometheus 指标：调用次数、成功率、重试次数、降级次数、Token 估算、延迟分位、按 provider 统计。

配置来源（优先级从高到低）：
- 环境变量 RAG_PROVIDERS_JSON：JSON 数组，便于容器/CI 注入，例如
  [{"name":"glm","base_url":"https://open.bigmodel.cn/api/paas/v4","model":"glm-4.7-flash","api_key":"..."},
   {"name":"deepseek","base_url":"https://api.deepseek.com/v1","model":"deepseek-chat","api_key":"..."}]
- llm_config.json 里的 providers 数组；
- 旧的单模型字段 api_key/base_url/model（自动视为单 provider，兼容原用法）。

开关：RAG_USE_GATEWAY=1 强制走网关；llm_config.json 含 providers 时自动启用。
"""
from __future__ import annotations

import json
import math
import os
import socket
import threading
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_TRACE = os.path.join(HERE, "agent", "data", "gateway_trace.jsonl")
RETRYABLE_HTTP = (429, 500, 502, 503, 504)

SYSTEM_DEFAULT = (
    "你是项目文档问答助手。只能依据给出的资料回答，不能凭常识补充。"
    "资料里没有的就说“文档里没有写”，不要猜。"
)


def estimate_tokens(text: str) -> int:
    """粗略 Token 估算：CJK 字符按 1 token，其它字符按 4 字符 1 token。

    不引入 tiktoken 等依赖，用于成本/用量趋势观测；误差在可接受范围内。
    """
    if not text:
        return 0
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    other = len(text) - cjk
    return max(1, int(math.ceil(cjk + other / 4.0)))


def _now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def provider_key(provider: dict) -> str:
    return str(provider.get("name") or provider.get("model") or "unknown")


class CircuitBreaker:
    """单个 provider 的熔断器：连续失败达到阈值后打开，冷却后半开探测。"""

    def __init__(self, failure_threshold: int = 5, cooldown_s: float = 30.0, clock=None):
        self.failure_threshold = max(1, int(failure_threshold))
        self.cooldown_s = max(0.0, float(cooldown_s))
        self._clock = clock or time.monotonic
        self._lock = threading.Lock()
        self.state = "closed"          # closed | open | half_open
        self.failures = 0
        self.open_until = 0.0
        self._probe_in_flight = False
        self.opened_times = 0

    def allow(self) -> bool:
        with self._lock:
            now = self._clock()
            if self.state == "closed":
                return True
            if self.state == "open":
                if now >= self.open_until:
                    self.state = "half_open"
                    self._probe_in_flight = True
                    return True
                return False
            # half_open：只放行一个探测请求
            if not self._probe_in_flight:
                self._probe_in_flight = True
                return True
            return False

    def record_success(self) -> None:
        with self._lock:
            self.state = "closed"
            self.failures = 0
            self._probe_in_flight = False

    def record_failure(self) -> None:
        with self._lock:
            self.failures += 1
            if self.state == "half_open" or self.failures >= self.failure_threshold:
                if self.state != "open":
                    self.opened_times += 1
                self.state = "open"
                self.open_until = self._clock() + self.cooldown_s
                self._probe_in_flight = False

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "state": self.state,
                "failures": self.failures,
                "opened_times": self.opened_times,
            }


class TokenBucket:
    """进程内令牌桶限流：rate_per_sec 为每秒补充令牌数，capacity 为桶容量。"""

    def __init__(self, rate_per_sec: float, capacity: float | None = None, clock=None):
        self.rate = float(rate_per_sec)
        self.capacity = float(capacity if capacity is not None else max(1.0, self.rate))
        self._clock = clock or time.monotonic
        self._tokens = self.capacity
        self._last = self._clock()
        self._lock = threading.Lock()

    def allow(self, cost: float = 1.0) -> bool:
        if self.rate <= 0:
            return True
        with self._lock:
            now = self._clock()
            elapsed = max(0.0, now - self._last)
            self._last = now
            self._tokens = min(self.capacity, self._tokens + elapsed * self.rate)
            if self._tokens >= cost:
                self._tokens -= cost
                return True
            return False


class GatewayMetrics:
    """进程内指标，线程安全；重启清零。"""

    def __init__(self, window: int = 1000):
        self._lock = threading.Lock()
        self._window = window
        self.requests = 0
        self.successes = 0
        self.failures = 0
        self.retries = 0
        self.fallbacks = 0
        self.circuit_skips = 0
        self.rate_limited = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.latencies: list[float] = []
        self.by_provider: dict[str, dict[str, int]] = {}

    def record(self, provider: str, ok: bool, latency_ms: float, retry: bool,
               fallback: bool, prompt_tokens: int, completion_tokens: int) -> None:
        with self._lock:
            self.requests += 1
            if ok:
                self.successes += 1
            else:
                self.failures += 1
            if retry:
                self.retries += 1
            if fallback:
                self.fallbacks += 1
            self.prompt_tokens += int(prompt_tokens or 0)
            self.completion_tokens += int(completion_tokens or 0)
            self.latencies.append(latency_ms)
            if len(self.latencies) > self._window:
                del self.latencies[: len(self.latencies) - self._window]
            p = self.by_provider.setdefault(provider or "unknown", {"requests": 0, "ok": 0, "fail": 0})
            p["requests"] += 1
            p["ok" if ok else "fail"] += 1

    def record_circuit_skip(self) -> None:
        with self._lock:
            self.circuit_skips += 1

    def record_rate_limited(self) -> None:
        with self._lock:
            self.rate_limited += 1

    def snapshot(self) -> dict:
        with self._lock:
            lat = sorted(self.latencies)

            def pct(p: float) -> float:
                if not lat:
                    return 0.0
                k = min(len(lat) - 1, int(round((p / 100.0) * (len(lat) - 1))))
                return round(lat[k], 2)

            return {
                "requests_total": self.requests,
                "success_total": self.successes,
                "failures_total": self.failures,
                "error_rate_pct": round(self.failures * 100.0 / self.requests, 2) if self.requests else 0.0,
                "retries_total": self.retries,
                "fallbacks_total": self.fallbacks,
                "circuit_skips_total": self.circuit_skips,
                "rate_limited_total": self.rate_limited,
                "prompt_tokens_est_total": self.prompt_tokens,
                "completion_tokens_est_total": self.completion_tokens,
                "latency_ms": {
                    "p50": pct(50), "p95": pct(95), "p99": pct(99),
                    "max": round(lat[-1], 2) if lat else 0.0,
                    "samples": len(lat),
                },
                "by_provider": {k: dict(v) for k, v in self.by_provider.items()},
            }

    def prometheus(self) -> str:
        s = self.snapshot()
        lines = [
            "# HELP llm_gateway_requests_total 网关累计调用次数（含重试与降级尝试）",
            "# TYPE llm_gateway_requests_total counter",
            "llm_gateway_requests_total %d" % s["requests_total"],
            "# HELP llm_gateway_success_total 调用成功次数",
            "# TYPE llm_gateway_success_total counter",
            "llm_gateway_success_total %d" % s["success_total"],
            "# HELP llm_gateway_failures_total 调用失败次数",
            "# TYPE llm_gateway_failures_total counter",
            "llm_gateway_failures_total %d" % s["failures_total"],
            "# HELP llm_gateway_retries_total 重试次数",
            "# TYPE llm_gateway_retries_total counter",
            "llm_gateway_retries_total %d" % s["retries_total"],
            "# HELP llm_gateway_fallbacks_total 降级到备用 provider 的次数",
            "# TYPE llm_gateway_fallbacks_total counter",
            "llm_gateway_fallbacks_total %d" % s["fallbacks_total"],
            "# HELP llm_gateway_circuit_skips_total 因熔断器打开被跳过的 provider 次数",
            "# TYPE llm_gateway_circuit_skips_total counter",
            "llm_gateway_circuit_skips_total %d" % s["circuit_skips_total"],
            "# HELP llm_gateway_rate_limited_total 被本地令牌桶限流拒绝的请求数",
            "# TYPE llm_gateway_rate_limited_total counter",
            "llm_gateway_rate_limited_total %d" % s["rate_limited_total"],
            "# HELP llm_gateway_prompt_tokens_est_total 输入 Token 估算总量",
            "# TYPE llm_gateway_prompt_tokens_est_total counter",
            "llm_gateway_prompt_tokens_est_total %d" % s["prompt_tokens_est_total"],
            "# HELP llm_gateway_completion_tokens_est_total 输出 Token 估算总量",
            "# TYPE llm_gateway_completion_tokens_est_total counter",
            "llm_gateway_completion_tokens_est_total %d" % s["completion_tokens_est_total"],
            "# HELP llm_gateway_latency_ms 调用耗时（毫秒）",
            "# TYPE llm_gateway_latency_ms gauge",
        ]
        for k in ("p50", "p95", "p99", "max"):
            lines.append('llm_gateway_latency_ms{quantile="%s"} %s' % (k, s["latency_ms"][k]))
        for name, stat in sorted(s["by_provider"].items()):
            safe = name.replace('"', "_")
            lines.append('llm_gateway_requests_by_provider{provider="%s"} %d' % (safe, stat["requests"]))
            lines.append('llm_gateway_failures_by_provider{provider="%s"} %d' % (safe, stat["fail"]))
        return "\n".join(lines) + "\n"


GATEWAY_METRICS = GatewayMetrics()


class LLMGateway:
    def __init__(self, providers=None, trace_path=None, max_retries=2, backoff_s=1.0,
                 timeout_s=30, metrics=None, logger=None, failure_threshold=5,
                 cooldown_s=30.0, rate_per_sec=0.0, rate_burst=None, budget_s=0.0,
                 clock=None, sleep=None):
        self.providers = [p for p in (providers or []) if p.get("api_key")]
        self.trace_path = trace_path or os.environ.get("RAG_GATEWAY_TRACE") or DEFAULT_TRACE
        self.max_retries = int(max_retries)
        self.backoff_s = float(backoff_s)
        self.timeout_s = float(timeout_s)
        self.metrics = metrics or GATEWAY_METRICS
        self.logger = logger or (lambda *a, **k: None)
        self._trace_lock = threading.Lock()
        self._clock = clock or time.monotonic
        self._sleep = sleep or time.sleep
        self.budget_s = max(0.0, float(budget_s or 0.0))
        self.circuits = {
            provider_key(p): CircuitBreaker(failure_threshold, cooldown_s, self._clock)
            for p in self.providers
        }
        self.rate_limiter = (
            TokenBucket(rate_per_sec, rate_burst, self._clock)
            if rate_per_sec and float(rate_per_sec) > 0 else None
        )

    def circuit_snapshot(self) -> dict:
        return {k: v.snapshot() for k, v in self.circuits.items()}

    # ---------- Trace ----------
    def _trace(self, row: dict) -> None:
        try:
            os.makedirs(os.path.dirname(self.trace_path), exist_ok=True)
            with self._trace_lock:
                with open(self.trace_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(row, ensure_ascii=False) + "\n")
        except Exception:
            pass

    def _record(self, *, trace_id, kind, provider, model, ok, http_status, attempt, latency_ms,
                prompt_tokens, completion_tokens, error, fallback_from, question_chars, answer_chars):
        completion = int(completion_tokens or 0)
        prompt = int(prompt_tokens or 0)
        cost = round((prompt * float(provider.get("price_in_per_1k", 0)) +
                      completion * float(provider.get("price_out_per_1k", 0))) / 1000.0, 6)
        row = {
            "ts": _now(),
            "trace_id": trace_id,
            "kind": kind,
            "provider": provider.get("name") or provider.get("model") or "unknown",
            "model": provider.get("model", ""),
            "ok": bool(ok),
            "http_status": http_status,
            "attempt": attempt + 1,
            "fallback_from": fallback_from,
            "latency_ms": round(latency_ms, 2),
            "prompt_tokens_est": prompt,
            "completion_tokens_est": completion,
            "total_tokens_est": prompt + completion,
            "cost_estimate": cost,
            "question_chars": question_chars,
            "answer_chars": answer_chars,
            "error": error[:300] if error else "",
        }
        self._trace(row)
        self.metrics.record(row["provider"], bool(ok), row["latency_ms"],
                            attempt > 0, bool(fallback_from), prompt, completion)
        return row

    def _record_rate_limited(self, trace_id, kind, question, prompt_tokens):
        row = {
            "ts": _now(),
            "trace_id": trace_id,
            "kind": kind,
            "provider": "gateway-ratelimit",
            "model": "",
            "ok": False,
            "http_status": 0,
            "attempt": 0,
            "fallback_from": None,
            "latency_ms": 0.0,
            "prompt_tokens_est": int(prompt_tokens or 0),
            "completion_tokens_est": 0,
            "total_tokens_est": int(prompt_tokens or 0),
            "cost_estimate": 0.0,
            "question_chars": len(question),
            "answer_chars": 0,
            "error": "local_rate_limit",
        }
        self._trace(row)
        self.metrics.record("gateway-ratelimit", False, 0.0, False, False,
                            int(prompt_tokens or 0), 0)
        self.metrics.record_rate_limited()
        return row

    def _deadline(self):
        return time.monotonic() + self.budget_s if self.budget_s > 0 else None

    @staticmethod
    def _attempt_timeout(deadline, default_timeout):
        if deadline is None:
            return default_timeout
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return 0.0
        return max(0.01, min(default_timeout, remaining))

    def _payload(self, provider, question, context, system, stream, temperature, max_tokens):
        payload = {
            "model": provider["model"],
            "temperature": temperature,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": "资料：\n%s\n\n问题：%s" % (context, question)},
            ],
        }
        if stream:
            payload["stream"] = True
        if max_tokens:
            payload["max_tokens"] = int(max_tokens)
        return payload

    def _post(self, provider, payload, question, context, system, timeout=None):
        req = urllib.request.Request(
            provider["base_url"].rstrip("/") + "/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + provider["api_key"]},
            method="POST",
        )
        return urllib.request.urlopen(req, timeout=timeout or self.timeout_s)

    def _sleep_before_retry(self, attempt, deadline):
        delay = self.backoff_s * (attempt + 1)
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            delay = min(delay, remaining)
        if delay > 0:
            self._sleep(delay)
        return True

    # ---------- 非流式 ----------
    def complete(self, question: str, context: str, system: str = SYSTEM_DEFAULT,
                 temperature: float = 0.1, max_tokens=None) -> str | None:
        if not self.providers:
            return None
        trace_id = uuid.uuid4().hex[:12]
        prompt_text = "%s\n%s\n%s" % (system, context, question)
        prompt_tokens = estimate_tokens(prompt_text)
        if self.rate_limiter is not None and not self.rate_limiter.allow():
            self._record_rate_limited(trace_id, "chat", question, prompt_tokens)
            self.logger("[gateway] 本地令牌桶限流，拒绝本次请求")
            return None
        deadline = self._deadline()
        fallback_from = None
        first_key = provider_key(self.providers[0])
        for pi, provider in enumerate(self.providers):
            pkey = provider_key(provider)
            breaker = self.circuits.get(pkey)
            if breaker is not None and not breaker.allow():
                self.metrics.record_circuit_skip()
                self.logger("[gateway] %s 熔断打开，跳过" % pkey)
                continue
            if pi > 0:
                fallback_from = first_key
            payload = self._payload(provider, question, context, system, False, temperature, max_tokens)
            for attempt in range(self.max_retries + 1):
                timeout = self._attempt_timeout(deadline, self.timeout_s)
                if timeout <= 0:
                    self._record(
                        trace_id=trace_id, kind="chat", provider=provider, model=provider.get("model", ""),
                        ok=False, http_status=0, attempt=attempt, latency_ms=0,
                        prompt_tokens=prompt_tokens, completion_tokens=0,
                        error="timeout_budget_exhausted", fallback_from=fallback_from,
                        question_chars=len(question), answer_chars=0,
                    )
                    break
                started = time.time()
                try:
                    with self._post(provider, payload, question, context, system, timeout=timeout) as r:
                        data = json.loads(r.read().decode("utf-8", "ignore"))
                    content = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
                    content = content.strip()
                    completion_tokens = estimate_tokens(content)
                    if breaker is not None:
                        breaker.record_success()
                    self._record(
                        trace_id=trace_id, kind="chat", provider=provider, model=provider.get("model", ""),
                        ok=True, http_status=200, attempt=attempt,
                        latency_ms=(time.time() - started) * 1000, prompt_tokens=prompt_tokens,
                        completion_tokens=completion_tokens, error="", fallback_from=fallback_from,
                        question_chars=len(question), answer_chars=len(content),
                    )
                    return content or None
                except urllib.error.HTTPError as e:
                    status = e.code
                    body = ""
                    try:
                        body = e.read().decode("utf-8", "ignore")[:300]
                    except Exception:
                        pass
                    try:
                        e.close()
                    except Exception:
                        pass
                    if breaker is not None:
                        breaker.record_failure()
                    retryable = status in RETRYABLE_HTTP
                    self._record(
                        trace_id=trace_id, kind="chat", provider=provider, model=provider.get("model", ""),
                        ok=False, http_status=status, attempt=attempt,
                        latency_ms=(time.time() - started) * 1000, prompt_tokens=prompt_tokens,
                        completion_tokens=0, error="HTTP %s %s" % (status, body or e.reason),
                        fallback_from=fallback_from, question_chars=len(question), answer_chars=0,
                    )
                    self.logger("[gateway] %s HTTP %s" % (provider.get("name"), status))
                    if retryable and attempt < self.max_retries and self._sleep_before_retry(attempt, deadline):
                        continue
                    break
                except (urllib.error.URLError, socket.timeout, TimeoutError, Exception) as e:
                    if breaker is not None:
                        breaker.record_failure()
                    self._record(
                        trace_id=trace_id, kind="chat", provider=provider, model=provider.get("model", ""),
                        ok=False, http_status=0, attempt=attempt,
                        latency_ms=(time.time() - started) * 1000, prompt_tokens=prompt_tokens,
                        completion_tokens=0, error=str(e), fallback_from=fallback_from,
                        question_chars=len(question), answer_chars=0,
                    )
                    self.logger("[gateway] %s 调用异常：%s" % (provider.get("name"), e))
                    if attempt < self.max_retries and self._sleep_before_retry(attempt, deadline):
                        continue
                    break
        return None

    # ---------- 流式 ----------
    def stream(self, question: str, context: str, system: str = SYSTEM_DEFAULT,
               temperature: float = 0.1, max_tokens=None):
        if not self.providers:
            return
        trace_id = uuid.uuid4().hex[:12]
        prompt_tokens = estimate_tokens("%s\n%s\n%s" % (system, context, question))
        if self.rate_limiter is not None and not self.rate_limiter.allow():
            self._record_rate_limited(trace_id, "stream", question, prompt_tokens)
            self.logger("[gateway] 本地令牌桶限流，拒绝本次流式请求")
            return
        deadline = self._deadline()
        fallback_from = None
        first_key = provider_key(self.providers[0])
        for pi, provider in enumerate(self.providers):
            pkey = provider_key(provider)
            breaker = self.circuits.get(pkey)
            if breaker is not None and not breaker.allow():
                self.metrics.record_circuit_skip()
                self.logger("[gateway] %s 熔断打开，跳过" % pkey)
                continue
            if pi > 0:
                fallback_from = first_key
            payload = self._payload(provider, question, context, system, True, temperature, max_tokens)
            for attempt in range(self.max_retries + 1):
                timeout = self._attempt_timeout(deadline, self.timeout_s)
                if timeout <= 0:
                    self._record(
                        trace_id=trace_id, kind="stream", provider=provider, model=provider.get("model", ""),
                        ok=False, http_status=0, attempt=attempt, latency_ms=0,
                        prompt_tokens=prompt_tokens, completion_tokens=0,
                        error="timeout_budget_exhausted", fallback_from=fallback_from,
                        question_chars=len(question), answer_chars=0,
                    )
                    break
                started = time.time()
                emitted_text = []
                status = 200
                err = ""
                try:
                    with self._post(provider, payload, question, context, system, timeout=timeout) as r:
                        for raw in r:
                            line = raw.decode("utf-8", "ignore").strip()
                            if not line.startswith("data:"):
                                continue
                            data = line[5:].strip()
                            if data == "[DONE]":
                                break
                            try:
                                obj = json.loads(data)
                            except ValueError:
                                continue
                            choices = obj.get("choices") or []
                            if not choices:
                                continue
                            piece = (choices[0].get("delta") or {}).get("content")
                            if piece:
                                emitted_text.append(piece)
                                yield piece
                    full = "".join(emitted_text)
                    if breaker is not None:
                        breaker.record_success()
                    self._record(
                        trace_id=trace_id, kind="stream", provider=provider, model=provider.get("model", ""),
                        ok=True, http_status=200, attempt=attempt,
                        latency_ms=(time.time() - started) * 1000, prompt_tokens=prompt_tokens,
                        completion_tokens=estimate_tokens(full), error="", fallback_from=fallback_from,
                        question_chars=len(question), answer_chars=len(full),
                    )
                    return
                except urllib.error.HTTPError as e:
                    status = e.code
                    try:
                        err = e.read().decode("utf-8", "ignore")[:300]
                    except Exception:
                        pass
                    try:
                        e.close()
                    except Exception:
                        pass
                    if breaker is not None:
                        breaker.record_failure()
                    self._record(
                        trace_id=trace_id, kind="stream", provider=provider, model=provider.get("model", ""),
                        ok=False, http_status=status, attempt=attempt,
                        latency_ms=(time.time() - started) * 1000, prompt_tokens=prompt_tokens,
                        completion_tokens=0, error="HTTP %s %s" % (status, err),
                        fallback_from=fallback_from, question_chars=len(question), answer_chars=0,
                    )
                    if status == 429 and not emitted_text and attempt < self.max_retries \
                            and self._sleep_before_retry(attempt, deadline):
                        continue
                    if not emitted_text:
                        break       # 首段输出前失败 → 尝试下一个 provider
                    return          # 已输出部分内容，不再重试/降级
                except (urllib.error.URLError, socket.timeout, TimeoutError, Exception) as e:
                    if breaker is not None:
                        breaker.record_failure()
                    self._record(
                        trace_id=trace_id, kind="stream", provider=provider, model=provider.get("model", ""),
                        ok=False, http_status=0, attempt=attempt,
                        latency_ms=(time.time() - started) * 1000, prompt_tokens=prompt_tokens,
                        completion_tokens=0, error=str(e), fallback_from=fallback_from,
                        question_chars=len(question), answer_chars=len(emitted_text),
                    )
                    if not emitted_text and attempt < self.max_retries \
                            and self._sleep_before_retry(attempt, deadline):
                        continue
                    if not emitted_text:
                        break
                    return


# ---------- 配置加载与全局入口 ----------
def _read_json_config():
    path = os.environ.get("RAG_CONFIG") or os.path.join(HERE, "llm_config.json")
    if not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def load_gateway_config():
    """返回 (providers, options)。兼容旧的单模型配置；环境变量可覆盖。"""
    cfg = _read_json_config()
    raw = os.environ.get("RAG_PROVIDERS_JSON")
    if raw:
        try:
            providers = json.loads(raw)
        except Exception:
            providers = []
    elif isinstance(cfg.get("providers"), list) and cfg["providers"]:
        providers = cfg["providers"]
    else:
        providers = []
        if cfg.get("api_key"):
            providers = [{
                "name": cfg.get("model") or "default",
                "base_url": cfg.get("base_url") or "https://api.deepseek.com/v1",
                "model": cfg.get("model") or "deepseek-chat",
                "api_key": cfg.get("api_key"),
            }]
    # 环境变量覆盖第一个 provider（兼容原 RAG_API_KEY/RAG_BASE_URL/RAG_MODEL 以及备用 *FALLBACK_*）
    env_key = os.environ.get("RAG_API_KEY") or os.environ.get("OPENAI_API_KEY")
    env_base = os.environ.get("RAG_BASE_URL")
    env_model = os.environ.get("RAG_MODEL")
    if providers and (env_key or env_base or env_model):
        providers[0] = dict(providers[0])
        if env_key:
            providers[0]["api_key"] = env_key
        if env_base:
            providers[0]["base_url"] = env_base
        if env_model:
            providers[0]["model"] = env_model
    fb_key = os.environ.get("RAG_FALLBACK_API_KEY")
    fb_base = os.environ.get("RAG_FALLBACK_BASE_URL")
    fb_model = os.environ.get("RAG_FALLBACK_MODEL")
    if fb_key and fb_base and fb_model:
        providers.append({"name": "fallback-" + fb_model, "base_url": fb_base,
                          "model": fb_model, "api_key": fb_key})
    if os.environ.get("RAG_DISABLE_LLM"):
        providers = []
    opts = {
        "max_retries": int(os.environ.get("RAG_GATEWAY_MAX_RETRIES", cfg.get("max_retries", 2))),
        "backoff_s": float(os.environ.get("RAG_GATEWAY_BACKOFF", cfg.get("backoff_s", 1.0))),
        "timeout_s": float(os.environ.get("RAG_GATEWAY_TIMEOUT", cfg.get("timeout_s", 30))),
        "trace_path": os.environ.get("RAG_GATEWAY_TRACE") or cfg.get("trace_path") or DEFAULT_TRACE,
        "failure_threshold": int(os.environ.get("RAG_GATEWAY_CB_THRESHOLD", cfg.get("failure_threshold", 5))),
        "cooldown_s": float(os.environ.get("RAG_GATEWAY_CB_COOLDOWN", cfg.get("cooldown_s", 30.0))),
        "rate_per_sec": float(os.environ.get("RAG_GATEWAY_RATE", cfg.get("rate_per_sec", 20.0))),
        "rate_burst": float(os.environ.get("RAG_GATEWAY_BURST", cfg.get("rate_burst", 40.0))),
        "budget_s": float(os.environ.get("RAG_GATEWAY_BUDGET", cfg.get("budget_s", 60.0))),
    }
    return providers, opts


def gateway_enabled() -> bool:
    """显式 RAG_USE_GATEWAY=1，或 llm_config.json 配置了 providers 数组时启用。"""
    if os.environ.get("RAG_DISABLE_LLM"):
        return False
    if os.environ.get("RAG_USE_GATEWAY") == "1":
        return True
    cfg = _read_json_config()
    return isinstance(cfg.get("providers"), list) and bool(cfg["providers"]) or bool(os.environ.get("RAG_PROVIDERS_JSON"))


_GATEWAY_CACHE_LOCK = threading.Lock()
_GATEWAY_CACHE_KEY = None
_GATEWAY_INSTANCE = None


def reset_gateway_cache() -> None:
    """测试用：清空全局网关实例缓存（熔断/限流状态随实例重置）。"""
    global _GATEWAY_CACHE_KEY, _GATEWAY_INSTANCE
    with _GATEWAY_CACHE_LOCK:
        _GATEWAY_CACHE_KEY = None
        _GATEWAY_INSTANCE = None


def get_gateway() -> LLMGateway:
    """按当前配置缓存网关实例，使熔断器与令牌桶状态跨请求生效。"""
    global _GATEWAY_CACHE_KEY, _GATEWAY_INSTANCE
    providers, opts = load_gateway_config()
    key = json.dumps({"providers": providers, "opts": opts}, sort_keys=True, ensure_ascii=False)
    with _GATEWAY_CACHE_LOCK:
        if _GATEWAY_INSTANCE is None or key != _GATEWAY_CACHE_KEY:
            _GATEWAY_INSTANCE = LLMGateway(providers=providers, **opts)
            _GATEWAY_CACHE_KEY = key
        return _GATEWAY_INSTANCE


def complete(question, context, system=SYSTEM_DEFAULT, **kwargs):
    return get_gateway().complete(question, context, system=system, **kwargs)


def stream(question, context, system=SYSTEM_DEFAULT, **kwargs):
    yield from get_gateway().stream(question, context, system=system, **kwargs)


def metrics_snapshot():
    return GATEWAY_METRICS.snapshot()


def metrics_prometheus():
    return GATEWAY_METRICS.prometheus()
