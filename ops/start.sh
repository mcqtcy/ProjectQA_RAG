#!/usr/bin/env bash
# 启动本地问答服务（后台常驻），写 PID 文件，等 /health 通过才算启动成功。
# 用法：bash ops/start.sh [端口]     默认 8765
set -euo pipefail

BASE="$(cd "$(dirname "$0")/.." && pwd)"
PORT="${1:-${PORT:-8765}}"
LOG_DIR="${LOG_DIR:-$BASE/ops/logs}"
PID_FILE="$BASE/ops/web_ui.pid"

mkdir -p "$LOG_DIR"

if [ -f "$PID_FILE" ] && kill -0 "$(cat "$PID_FILE")" 2>/dev/null; then
  echo "已在运行，PID=$(cat "$PID_FILE")，地址 http://127.0.0.1:$PORT"
  exit 0
fi

if command -v ss >/dev/null 2>&1 && ss -ltn 2>/dev/null | grep -q ":$PORT "; then
  echo "端口 $PORT 已被占用，先查：ss -ltnp | grep $PORT"
  exit 1
fi

cd "$BASE/src"
nohup python web_ui.py >"$LOG_DIR/web_ui.log" 2>&1 &
echo $! > "$PID_FILE"

for i in $(seq 1 30); do
  if curl -fsS "http://127.0.0.1:$PORT/health" >/dev/null 2>&1; then
    echo "启动成功：http://127.0.0.1:$PORT （PID=$(cat "$PID_FILE")）"
    echo "日志：$LOG_DIR/web_ui.log"
    exit 0
  fi
  sleep 1
done

echo "30 秒内没通过健康检查，日志尾部："
tail -n 20 "$LOG_DIR/web_ui.log" || true
exit 1
