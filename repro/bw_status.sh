#!/usr/bin/env bash
# Tóm tắt một lượt BlackWidow: từng tiến trình (còn chạy?, RAM, CPU, số bước theo loại, URL đã thăm, đăng nhập lại,
# lỗi, phần còn lại trong đồ thị) + chỉ số phía server (coverage, DB, POST trong access log).
# Dùng:  bash repro/bw_status.sh [thư_mục_lượt]      (mặc định bw-runs/current)
#        watch -n 60 bash repro/bw_status.sh
set -uo pipefail
source "$(dirname "$0")/env.sh"
run=$(readlink -f "${1:-$BW_RUNS/current}")
[ -f "$run/run.json" ] || { echo "Không thấy lượt BlackWidow ở $run"; exit 1; }
python3 -I "$EVO_ROOT/repro/bw/bw_status.py" "$run"
bash "$EVO_ROOT/repro/server_metrics.sh"
