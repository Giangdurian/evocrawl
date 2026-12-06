#!/usr/bin/env bash
# Dừng một lượt BlackWidow. Bước 1: ghi "0" vào run.flag (cách dừng có sẵn của BlackWidow: thoát sau bước đang làm).
# Bước 2: chờ tối đa $BW_STOP_GRACE giây (mặc định 120). Bước 3: tắt cả nhóm tiến trình (python + chromedriver +
# Chrome; BlackWidow không tự đóng Chrome) và Chrome còn sót (nhận ra nhờ hồ sơ nằm trong thư mục lượt).
# Dùng:  bash repro/bw_stop.sh [thư_mục_lượt]        (mặc định bw-runs/current; dừng tay thì tắt luôn bộ hẹn giờ)
#        bash repro/bw_stop.sh --deadline EPOCH DIR  (bw_run.sh tự gọi: chờ tới giờ rồi dừng)
set -uo pipefail
source "$(dirname "$0")/env.sh"

reason=manual
if [ "${1:-}" = "--deadline" ]; then
  deadline=$2; run=$3; reason=deadline
  while [ "$(date +%s)" -lt "$deadline" ]; do sleep 5; done
else
  run=$(readlink -f "${1:-$BW_RUNS/current}")
  [ -f "$run/timer.pid" ] && kill "$(cat "$run/timer.pid")" 2>/dev/null
fi
[ -d "$run" ] || { echo "Không thấy thư mục lượt $run"; exit 1; }
[ -f "$run/end_epoch" ] && { echo "Lượt $(basename "$run") đã dừng từ trước"; exit 0; }

alive() { kill -0 "$1" 2>/dev/null; }
log() { echo "$(date '+%F %T') $*" | tee -a "$run/stop.log"; }

log "Dừng ($reason): ghi 0 vào run.flag"
date +%s > "$run/stop_requested_epoch"
for d in "$run"/p*/; do echo 0 > "$d/run.flag"; done
grace=${BW_STOP_GRACE:-120}
for ((t = 0; t < grace; t += 2)); do
  any=0
  for f in "$run"/p*/pid; do alive "$(cat "$f")" && any=1; done
  [ "$any" = 0 ] && break
  sleep 2
done
for f in "$run"/p*/pid; do
  p=$(cat "$f"); name=$(basename "$(dirname "$f")")
  if alive "$p"; then log "$name chưa thoát sau ${grace}s -> tắt cưỡng bức"; else log "$name đã tự thoát"; fi
  kill -TERM -- "-$p" 2>/dev/null   # cả nhóm: chromedriver và Chrome vẫn còn dù python đã thoát
done
sleep 3
for f in "$run"/p*/pid; do kill -KILL -- "-$(cat "$f")" 2>/dev/null; done
pkill -f -- "--user-data-dir=$run/" && log "Đã tắt Chrome còn sót"
date +%s > "$run/end_epoch"
log "Đã dừng lượt $(basename "$run")"
