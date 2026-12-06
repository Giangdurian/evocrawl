#!/usr/bin/env bash
# Bước 7: chạy EvoCrawl trên Kanboard (cấu hình #1) đúng như README:
#   ./start_process.sh -i 1 -a kanboard -m Crawler -s 1
# start_process.sh: khởi động Kafka (zookeeper + broker) trong screen, chạy monit.py (-> Crawler.sh -> pm2),
# rồi chạy bộ đọc binlog extract_injected_inputs.py. Mọi tiến trình chạy nền trong screen/pm2.
# Lưu ý: với -s 1, start_process.sh XÓA /tmp/kafka-logs/* và TẮT mọi phiên screen có chữ "pts" trong tên.
# Mỗi lượt một thư mục evo-runs/<YYYYmmdd-HHMMSS>/ (evo-runs/current trỏ tới lượt mới nhất):
#   run.json (cờ trong crawl/Crawler.sh, ITERATIONS, giờ bắt đầu, múi giờ, phiên bản), snapshot.csv/jsonl
#   (repro/snapshot.py, mỗi $SNAPSHOT_INTERVAL giây), events.jsonl (repro/watch_state.py: a_flag.json, thế hệ, trang ESM...)
# Dùng:  bash repro/07_run.sh            (từ chối nếu server còn dữ liệu lượt trước: chạy reset.sh trước)
set -euo pipefail
source "$(dirname "$0")/env.sh"
cd "$EVO_ROOT"

# c_insert.sh gọi `docker exec` -> các tiến trình con cần quyền nhóm docker
if ! docker info >/dev/null 2>&1 && id -nG "$USER" | grep -qw docker; then
  exec sg docker -c "bash '$0' $*"
fi

# Kiểm tra trước khi chạy
command -v pm2 >/dev/null || { echo "Thiếu pm2: chạy 02_tools.sh"; exit 1; }
[ -d node_modules/testcafe ] || { echo "Thiếu node_modules: chạy 03_npm.sh"; exit 1; }
# Chỉ xem container có chạy không: gửi request kiểm tra sẽ sinh thêm file coverage và dòng access log sau reset
[ "$(docker inspect -f '{{.State.Running}}' "$KANBOARD_CONT" 2>/dev/null)" = true ] \
  || { echo "Kanboard chưa chạy: chạy reset.sh hoặc 04_mysql_kanboard.sh"; exit 1; }
docker exec "$MYSQL_CONT" test -x /home/docker_log_convert.sh || { echo "Thiếu docker_log_convert.sh trong $MYSQL_CONT"; exit 1; }
grep -q "localhost:$KANBOARD_PORT" utils-evo/login_information.json || { echo "Chưa cấu hình: chạy 05_config.sh"; exit 1; }
ncov=$(docker exec "$KANBOARD_CONT" sh -c 'find /var/www/codecoverage/coverages -maxdepth 1 -type f | wc -l')
[ "$ncov" = 0 ] || { echo "Server còn $ncov file coverage của lượt trước: archive (repro/archive.sh) rồi reset (repro/reset.sh)"; exit 1; }

# ---- Thư mục lượt + run.json ----
run="$EVO_RUNS/$(date +%Y%m%d-%H%M%S)"
mkdir -p "$run"
python3 -I - "$run" "$APP" "$(date +%s)" "$(date +%z)" crawl/Crawler.sh crawl/monit.py \
  "$(node --version)" "$(google-chrome --version)" "$(git -C "$EVO_ROOT" rev-parse HEAD 2>/dev/null || echo -)" <<'EOF2'
import json, sys, socket, datetime, re, hashlib, os
run, app, start, tz, crawler_sh, monit, node, chrome, git = sys.argv[1:]
start = int(start)
src = open(crawler_sh).read()
flags = dict(re.findall(r"^\s+([A-Z_]+)=(\S+)\s*$", src, re.M))
iters = int(re.search(r"^ITERATIONS=(\d+)", open(monit).read(), re.M).group(1))
tz_s = (1 if tz[0] == "+" else -1) * (int(tz[1:3]) * 3600 + int(tz[3:5]) * 60)
iso = lambda t: datetime.datetime.fromtimestamp(t).astimezone().isoformat(timespec="seconds")
sha = lambda p: hashlib.sha256(open(p, "rb").read()).hexdigest()
# start_process.sh: ~70 s khởi động Kafka + Crawler.sh `sleep 1m` trước khi monit.py bắt đầu đếm ITERATIONS x 600 s
planned = start + 130 + iters * 600
json.dump({"crawler": "evocrawl", "config": "evocrawl" if flags.get("TRACK_DEPENDENCY") == "1" else "nodt",
           "app": app, "host": socket.gethostname(), "start": iso(start), "start_epoch": start,
           "tz_offset": tz_s, "iterations": iters, "hours": iters / 6, "planned_end_epoch": planned,
           "planned_end": iso(planned), "start_process_args": f"-i 1 -a {app} -m Crawler -s 1",
           "crawler_sh_flags": flags, "crawler_sh_sha256": sha(crawler_sh), "monit_sha256": sha(monit),
           "node": node, "pm2": os.environ.get("PM2_VERSION"), "chrome": chrome,
           "kafka": os.environ.get("KAFKA_VERSION"), "git_head": git},
          open(f"{run}/run.json", "w"), indent=1)
EOF2
ln -sfn "$run" "$EVO_RUNS/current"
echo ">> Lượt $(basename "$run"): $(python3 -I -c 'import json,sys; m=json.load(open(sys.argv[1])); print(m["config"], "| TRACK_DEPENDENCY =", m["crawler_sh_flags"].get("TRACK_DEPENDENCY"), "| dự kiến dừng", m["planned_end"])' "$run/run.json")"
# Snapshot + bộ ghi trạng thái: chạy nền ngoài screen (start_process.sh -s 1 tắt mọi screen tên có "pts")
setsid nohup python3 -I "$EVO_ROOT/repro/snapshot.py" "$run" >"$run/snapshot.log" 2>&1 </dev/null &
echo $! > "$run/snapshot.pid"
setsid nohup python3 -I "$EVO_ROOT/repro/watch_state.py" "$run" >"$run/watch_state.log" 2>&1 </dev/null &
echo $! > "$run/watch_state.pid"

# Tắt hẳn pm2 daemon cũ (nếu có) để daemon mới nhận đúng PATH (Node 12, google-chrome) từ env.sh
pm2 kill >/dev/null 2>&1 || true
echo "ITERATIONS = $(grep -oP '^ITERATIONS=\K[0-9]+' crawl/monit.py) vòng x 10 phút"
./start_process.sh -i 1 -a "$APP" -m Crawler -s 1

echo
echo "Đã khởi động lượt $run. Theo dõi:"
echo "  pm2 ls                 # aSC_$APP (PM) và aEC2_$APP (ESM)"
echo "  pm2 logs --lines 50    # log trực tiếp"
echo "  screen -ls             # pts-zookeeper, pts-broker, pts-monit-$APP, pts-insert-observer"
echo "  ls data/$APP/          # file trạng thái của crawler"
echo "  tail $run/snapshot.csv   # snapshot mỗi $SNAPSHOT_INTERVAL giây; events.jsonl = mỗi lần trạng thái đổi"
echo "Hết giờ (monit.py tự pm2 stop) -> bash repro/stop.sh -> bash repro/archive.sh $run --rep N"
echo "Nhớ: source repro/env.sh trước khi gõ pm2 trong terminal mới."
