#!/usr/bin/env bash
# 日志轮转：按大小切分并保留最近 N 份（默认单份 5MB、保留 5 份）。
# 不引入 logrotate 配置，直接在脚本里做，Windows 的 Git Bash 也能跑。
set -euo pipefail

BASE="$(cd "$(dirname "$0")/.." && pwd)"
LOG_DIR="${LOG_DIR:-$BASE/ops/logs}"
MAX_SIZE_MB="${MAX_SIZE_MB:-5}"
KEEP="${KEEP:-5}"

mkdir -p "$LOG_DIR"
rotated=0
for f in "$LOG_DIR"/*.log; do
  [ -e "$f" ] || continue
  size_mb=$(( $(wc -c < "$f") / 1024 / 1024 ))
  if [ "$size_mb" -ge "$MAX_SIZE_MB" ]; then
    ts="$(date +%Y%m%d-%H%M%S)"
    mv "$f" "$f.$ts"
    rotated=$(( rotated + 1 ))
  fi
done

for f in $(ls -1t "$LOG_DIR"/*.log.* 2>/dev/null | tail -n +$(( KEEP + 1 ))); do
  rm -f "$f"
done

echo "轮转完成：切分 $rotated 个文件，保留最近 $KEEP 份，目录 $LOG_DIR"
