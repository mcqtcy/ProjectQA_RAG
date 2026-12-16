#!/usr/bin/env bash
# 停止本地问答服务：先 TERM 再 KILL，确保端口释放干净。
set -euo pipefail

BASE="$(cd "$(dirname "$0")/.." && pwd)"
PID_FILE="$BASE/ops/web_ui.pid"

if [ ! -f "$PID_FILE" ]; then
  echo "没有 PID 文件，可能没在运行"
  exit 0
fi

PID="$(cat "$PID_FILE")"
if ! kill -0 "$PID" 2>/dev/null; then
  echo "进程 $PID 不在了，清掉 PID 文件"
  rm -f "$PID_FILE"
  exit 0
fi

echo "发送 TERM 给 $PID ..."
kill "$PID" 2>/dev/null || true
for i in $(seq 1 10); do
  if ! kill -0 "$PID" 2>/dev/null; then
    rm -f "$PID_FILE"
    echo "已停止"
    exit 0
  fi
  sleep 1
done

echo "10 秒没退出，强制 KILL"
kill -9 "$PID" 2>/dev/null || true
rm -f "$PID_FILE"
echo "已强制停止"
