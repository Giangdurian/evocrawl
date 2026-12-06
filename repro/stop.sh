#!/usr/bin/env bash
# Dừng mọi tiến trình nền của một lượt chạy: 2 crawler (pm2), monit.py, bộ đọc binlog, Kafka (zookeeper + broker).
# KHÔNG đụng tới container MySQL/Kanboard và dữ liệu (data/, coverage, binlog) để còn thu kết quả.
# Dùng:  bash repro/stop.sh            thêm --containers để dừng luôn 2 container (dữ liệu vẫn giữ)
set -uo pipefail
source "$(dirname "$0")/env.sh"
cd "$EVO_ROOT"

run=$(readlink -f "$EVO_RUNS/current" 2>/dev/null || true)
{ [ -n "$run" ] && [ -d "$run" ] && [ ! -f "$run/archived" ]; } || run=""   # lượt đã archive: không ghi thêm gì vào
[ -n "$run" ] && [ ! -f "$run/stop_sh_epoch" ] && date +%s > "$run/stop_sh_epoch"   # archive so với giờ dự kiến

pm2 kill >/dev/null 2>&1 && echo "Đã tắt pm2 (aSC_$APP, aEC2_$APP)"
for s in $(screen -ls 2>/dev/null | grep -oE '[0-9]+\.pts-[a-z-]+'); do
  screen -S "$s" -X quit && echo "Đã đóng screen $s"
done
# Kafka / zookeeper chạy trong screen ở trên; dọn nốt nếu còn sót tiến trình java của Kafka
# Mẫu neo đầu dòng lệnh (^…java): không khớp nhầm shell nào có chữ "kafka" trong lệnh. Broker mất zookeeper có thể
# treo khi tắt -> chờ 15 giây rồi tắt cưỡng bức.
kpat="^[^ ]*java .*kafka_2\.13-$KAFKA_VERSION"
if pgrep -f "$kpat" >/dev/null; then
  pkill -f "$kpat"
  for i in $(seq 1 15); do pgrep -f "$kpat" >/dev/null || break; sleep 1; done
  pkill -KILL -f "$kpat" 2>/dev/null
  echo "Đã dừng Kafka còn sót"
fi
# Chrome headless của TestCafe có thể sống sót sau `pm2 kill` (mồ côi, ~2 GB RAM; gặp 06/12/2026)
tc_profile="^[^ ]*chrome.*--user-data-dir=/tmp/testcafe/chrome-profile"
pgrep -f -- "$tc_profile" >/dev/null && { pkill -f -- "$tc_profile"; echo "Đã tắt Chrome của TestCafe còn sót"; }

# Snapshot + bộ ghi trạng thái của lượt: báo dừng (snapshot ghi dòng cuối rồi thoát), chờ tối đa 30 giây
if [ -n "$run" ]; then
  touch "$run/snapshot.stop"
  for f in "$run/snapshot.pid" "$run/watch_state.pid"; do
    [ -f "$f" ] || continue
    p=$(cat "$f"); name=$(basename "$f" .pid)
    ours() { cat "/proc/$p/cmdline" 2>/dev/null | tr '\0' ' ' | grep -q "$name.py"; }   # pid có thể đã bị dùng lại
    for i in $(seq 1 30); do ours || break; sleep 1; done
    ours && kill "$p" && echo "Đã tắt cưỡng bức $name"
  done
  echo "Đã dừng snapshot/bộ ghi của lượt $(basename "$run")"
fi

if [ "${1:-}" = "--containers" ]; then
  sg docker -c "docker stop $KANBOARD_CONT $MYSQL_CONT" && echo "Đã dừng container (chạy lại: bash repro/04_mysql_kanboard.sh)"
fi
# head đóng ống sau 4 dòng -> status.sh nhận SIGPIPE; với pipefail sẽ thành mã 141 dù đã dừng xong
bash "$(dirname "$0")/status.sh" | head -4 || true
