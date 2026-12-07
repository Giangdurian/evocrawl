#!/usr/bin/env bash
# Starts EvoCrawl on Kanboard as in the README:  ./start_process.sh -i 1 -a kanboard -m Crawler -s 1
# start_process.sh starts Kafka in screen sessions, monit.py (-> Crawler.sh -> pm2) and the binlog reader.
# With -s 1 it deletes /tmp/kafka-logs/* and quits every screen session with "pts" in its name.
# Each run gets evo-runs/<YYYYmmdd-HHMMSS>/ (evo-runs/current = latest) with run.json (Crawler.sh flags,
# ITERATIONS, start, versions), snapshot.csv/jsonl (snapshot.py) and events.jsonl (watch_state.py).
# Usage:  bash repro/07_run.sh      (refuses if the server still holds data from the previous run)
set -euo pipefail
source "$(dirname "$0")/env.sh"
cd "$EVO_ROOT"

# c_insert.sh calls `docker exec`, so child processes need the docker group
if ! docker info >/dev/null 2>&1 && id -nG "$USER" | grep -qw docker; then
  exec sg docker -c "bash '$0' $*"
fi

# Preflight
command -v pm2 >/dev/null || { echo "pm2 not found: run 02_tools.sh"; exit 1; }
[ -d node_modules/testcafe ] || { echo "node_modules not found: run 03_npm.sh"; exit 1; }
# Only check that the container runs: an HTTP probe would add coverage files and access log lines after reset
[ "$(docker inspect -f '{{.State.Running}}' "$KANBOARD_CONT" 2>/dev/null)" = true ] \
  || { echo "Kanboard is not running: run reset.sh or 04_mysql_kanboard.sh"; exit 1; }
docker exec "$MYSQL_CONT" test -x /home/docker_log_convert.sh || { echo "docker_log_convert.sh missing in $MYSQL_CONT"; exit 1; }
grep -q "localhost:$KANBOARD_PORT" utils-evo/login_information.json || { echo "Not configured: run 05_config.sh"; exit 1; }
ncov=$(docker exec "$KANBOARD_CONT" sh -c 'find /var/www/codecoverage/coverages -maxdepth 1 -type f | wc -l')
[ "$ncov" = 0 ] || { echo "Server still has $ncov coverage files from the previous run: archive (repro/archive.sh), then reset (repro/reset.sh)"; exit 1; }

# ---- Run directory and run.json ----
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
# start_process.sh: ~70 s Kafka startup + `sleep 1m` in Crawler.sh before monit.py counts ITERATIONS x 600 s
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
echo ">> Run $(basename "$run"): $(python3 -I -c 'import json,sys; m=json.load(open(sys.argv[1])); print(m["config"], "| TRACK_DEPENDENCY =", m["crawler_sh_flags"].get("TRACK_DEPENDENCY"), "| planned end", m["planned_end"])' "$run/run.json")"
# Snapshot and state logger run outside screen (start_process.sh -s 1 quits screens named "pts")
setsid nohup python3 -I "$EVO_ROOT/repro/snapshot.py" "$run" >"$run/snapshot.log" 2>&1 </dev/null &
echo $! > "$run/snapshot.pid"
setsid nohup python3 -I "$EVO_ROOT/repro/watch_state.py" "$run" >"$run/watch_state.log" 2>&1 </dev/null &
echo $! > "$run/watch_state.pid"

# Kill any old pm2 daemon so the new one inherits PATH (Node 12, google-chrome) from env.sh
pm2 kill >/dev/null 2>&1 || true
echo "ITERATIONS = $(grep -oP '^ITERATIONS=\K[0-9]+' crawl/monit.py) rounds x 10 min"
./start_process.sh -i 1 -a "$APP" -m Crawler -s 1

echo
echo "Started run $run. Watch with:"
echo "  pm2 ls                 # aSC_$APP (PM) and aEC2_$APP (ESM)"
echo "  pm2 logs --lines 50    # live logs"
echo "  screen -ls             # pts-zookeeper, pts-broker, pts-monit-$APP, pts-insert-observer"
echo "  ls data/$APP/          # crawler state files"
echo "  tail $run/snapshot.csv   # every $SNAPSHOT_INTERVAL s; events.jsonl logs each state change"
echo "When monit.py has stopped the crawlers: bash repro/stop.sh, then bash repro/archive.sh $run --rep N"
echo "In a new terminal, source repro/env.sh before using pm2."
