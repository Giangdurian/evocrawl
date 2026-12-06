#!/usr/bin/env bash
# Chạy BlackWidow (cấu hình #3/#6): $BW_NPROC tiến trình song song (paper §V.A: 2), mỗi tiến trình một thư mục
# làm việc riêng (bw-runs/<lượt>/pN), một Chrome + chromedriver + phiên đăng nhập riêng.
# Tự dừng sau N giờ: bộ hẹn giờ (bw_stop.sh --deadline) ghi "0" vào run.flag rồi tắt hẳn các tiến trình.
# Dùng:  bash repro/bw_run.sh 12                 (số giờ; số thập phân được: 0.5 = 30 phút)
#        BW_NPROC=1 bash repro/bw_run.sh 0.05    (thử nhanh 1 tiến trình, 3 phút)
# Nên chạy bash repro/reset.sh ngay trước đó.
set -euo pipefail
source "$(dirname "$0")/env.sh"
cd "$EVO_ROOT"
hours="${1:?Cần số giờ, ví dụ: bash repro/bw_run.sh 12}"
secs=$(python3 -I -c "import sys; print(int(float(sys.argv[1]) * 3600))" "$hours")
cfg="$BW_RUNS/config-$APP.json"

# ---- Kiểm tra trước ----
[ -x "$BW_VENV/bin/python" ] && [ -f "$BW_HOME/crawl.py" ] || { echo "Chưa cài: bash repro/bw_install.sh"; exit 1; }
command -v chromedriver >/dev/null || { echo "Không thấy chromedriver trong PATH"; exit 1; }
[ -f "$cfg" ] || bash "$EVO_ROOT/repro/bw_config.sh" "$APP"
# Chỉ xem container có chạy không: gửi request kiểm tra sẽ sinh thêm file coverage và dòng access log
[ "$(docker inspect -f '{{.State.Running}}' "$KANBOARD_CONT" 2>/dev/null)" = true ] \
  || { echo "Container $KANBOARD_CONT không chạy (bash repro/reset.sh)"; exit 1; }
if [ -d "$BW_RUNS/current" ]; then
  for f in "$BW_RUNS/current"/p*/pid; do
    if [ -f "$f" ] && kill -0 "$(cat "$f")" 2>/dev/null; then
      echo "Lượt BlackWidow trước còn chạy ($f). Dừng: bash repro/bw_stop.sh"; exit 1
    fi
  done
fi
ncov=$(docker exec "$KANBOARD_CONT" sh -c 'find /var/www/codecoverage/coverages -maxdepth 1 -type f | wc -l')
[ "$ncov" = 0 ] || { echo "Server còn $ncov file coverage của lượt trước: archive (repro/archive.sh) rồi reset (repro/reset.sh)"; exit 1; }
if pgrep -f "^PM2 v[0-9.]+: God Daemon" >/dev/null && pm2 jlist 2>/dev/null | python3 -I -c \
   "import json,sys; sys.exit(0 if any(p['pm2_env']['status']=='online' for p in json.load(sys.stdin)) else 1)"; then
  echo "EvoCrawl (pm2) đang chạy trên cùng app. Dừng trước: bash repro/stop.sh"; exit 1
fi

# ---- Tạo thư mục lượt + metadata ----
run="$BW_RUNS/$(date +%Y%m%d-%H%M%S)"
mkdir -p "$run"
cp "$cfg" "$run/config.json"
start=$(date +%s); deadline=$((start + secs))
python3 -I - "$run" "$APP" "$start" "$deadline" "$hours" "$BW_NPROC" "$BW_COMMIT" \
  "$(sha256sum "$EVO_ROOT/repro/bw/blackwidow.patch" | cut -c1-64)" "$("$BW_VENV/bin/python" --version 2>&1)" \
  "$("$BW_VENV/bin/pip" freeze --disable-pip-version-check | grep -i '^selenium==' )" \
  "$(chromedriver --version | cut -d' ' -f2)" "$(google-chrome --version)" "$(date +%z)" \
  "$(git -C "$EVO_ROOT" rev-parse HEAD 2>/dev/null || echo -)" <<'EOF'
import json, sys, socket, datetime
run, app, start, deadline, hours, nproc, commit, patch, py, sel, drv, chrome, tz, git = sys.argv[1:]
tz_s = (1 if tz[0] == "+" else -1) * (int(tz[1:3]) * 3600 + int(tz[3:5]) * 60)
iso = lambda t: datetime.datetime.fromtimestamp(int(t)).astimezone().isoformat(timespec="seconds")
json.dump({"crawler": "blackwidow", "config": "bw", "app": app, "host": socket.gethostname(),
           "start": iso(start), "start_epoch": int(start), "deadline": iso(deadline), "deadline_epoch": int(deadline),
           "planned_end_epoch": int(deadline), "tz_offset": tz_s,
           "hours": float(hours), "nproc": int(nproc), "bw_commit": commit, "patch_sha256": patch,
           "python": py, "selenium": sel, "chromedriver": drv, "chrome": chrome, "git_head": git},
          open(f"{run}/run.json", "w"), indent=1)
EOF
url=$(python3 -I -c "import json,sys; print(json.load(open(sys.argv[1]))['start_url'])" "$run/config.json")

# ---- Khởi động các tiến trình ----
for i in $(seq 1 "$BW_NPROC"); do
  d="$run/p$i"
  cp -a "$BW_HOME" "$d"
  # setsid: mỗi tiến trình một nhóm (bash + python + chromedriver + Chrome) để bw_stop.sh tắt gọn cả nhóm
  # (không viết `cd && lệnh &`: dấu & sẽ đưa cả cd xuống nền và file pid bị ghi sai thư mục)
  # Vỏ bash ghi mã thoát của python vào exit_code nếu python TỰ thoát (bị bw_stop.sh tắt thì không có file này)
  # -> snapshot.py phân biệt BW tự kết thúc (mã 0 + graph_mathematica.txt) với crash.
  ( cd "$d" || exit 1
    BW_CONFIG="$run/config.json" setsid nohup bash -c '"$0" -u crawl.py --url "$1"; echo $? > exit_code' \
      "$BW_VENV/bin/python" "$url" >stdout.log 2>&1 </dev/null &
    echo $! > pid )
  echo ">> p$i: pid $(cat "$d/pid"), thư mục $d"
done
setsid nohup bash "$EVO_ROOT/repro/bw_stop.sh" --deadline "$deadline" "$run" >"$run/timer.log" 2>&1 </dev/null &
echo $! > "$run/timer.pid"
ln -sfn "$run" "$BW_RUNS/current"
setsid nohup python3 -I "$EVO_ROOT/repro/snapshot.py" "$run" >"$run/snapshot.log" 2>&1 </dev/null &
echo $! > "$run/snapshot.pid"
echo ">> Bắt đầu $(date -d "@$start" '+%F %T'), tự dừng lúc $(date -d "@$deadline" '+%F %T') (${hours} giờ)"
echo "   Theo dõi: bash repro/bw_status.sh  (snapshot mỗi ${SNAPSHOT_INTERVAL}s: $run/snapshot.csv)"
echo "   Dừng sớm: bash repro/bw_stop.sh   |   Sau khi dừng: bash repro/archive.sh $run --rep N"
