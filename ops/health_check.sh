#!/usr/bin/env bash
# 健康检查：/health 看活没活（索引是否就绪），/metrics 看错误率与延迟分位。
# 退出码：0 健康；1 探活失败；2 错误率超阈值。
set -uo pipefail

PORT="${PORT:-8765}"
BASE="http://127.0.0.1:$PORT"
ERR_RATE_LIMIT="${ERR_RATE_LIMIT:-5}"

HEALTH="$(curl -fsS --max-time 5 "$BASE/health" 2>/dev/null)"
if [ -z "$HEALTH" ]; then
  echo "[FAIL] 探活失败：$BASE/health 无响应"
  exit 1
fi
echo "[OK] $HEALTH"

METRICS="$(curl -fsS --max-time 5 "$BASE/metrics.json" 2>/dev/null)"
if [ -z "$METRICS" ]; then
  echo "[WARN] /metrics 无响应（服务活着但指标端点异常）"
  exit 0
fi

RATE="$(printf '%s' "$METRICS" | python -c "import json,sys;print(json.load(sys.stdin).get('error_rate_pct',0))")"
P95="$(printf '%s' "$METRICS" | python -c "import json,sys;print(json.load(sys.stdin)['latency_ms']['p95'])")"
echo "[METRIC] 错误率=$RATE%  P95延迟=$P95ms"

if python -c "import sys;sys.exit(0 if float('$RATE') <= float('$ERR_RATE_LIMIT') else 1)"; then
  exit 0
fi
echo "[FAIL] 错误率 $RATE% 超过阈值 $ERR_RATE_LIMIT%"
exit 2
