#!/usr/bin/env bash
# Runs BlackWidow with $BW_NPROC parallel processes (paper, Section V.A: 2), each with its own working directory
# (bw-runs/<run>/pN), Chrome, chromedriver and login session. A timer (bw_stop.sh --deadline) stops it after N hours.
# Usage:  bash repro/bw_run.sh 12                 (hours, decimals allowed)
#         BW_NPROC=1 bash repro/bw_run.sh 0.05    (quick test, 1 process, 3 minutes)
# Run bash repro/reset.sh first.
set -euo pipefail
source "$(dirname "$0")/env.sh"
cd "$EVO_ROOT"
hours="${1:?hours required, e.g. bash repro/bw_run.sh 12}"
secs=$(python3 -I -c "import sys; print(int(float(sys.argv[1]) * 3600))" "$hours")
cfg="$BW_RUNS/config-$APP.json"

# ---- Preflight ----
[ -x "$BW_VENV/bin/python" ] && [ -f "$BW_HOME/crawl.py" ] || { echo "Not installed: bash repro/bw_install.sh"; exit 1; }
command -v chromedriver >/dev/null || { echo "chromedriver not found in PATH"; exit 1; }
[ -f "$cfg" ] || bash "$EVO_ROOT/repro/bw_config.sh" "$APP"
# Only check that the container runs: an HTTP probe would add coverage files and access log lines
[ "$(docker inspect -f '{{.State.Running}}' "$KANBOARD_CONT" 2>/dev/null)" = true ] \
  || { echo "Container $KANBOARD_CONT is not running (bash repro/reset.sh)"; exit 1; }
if [ -d "$BW_RUNS/current" ]; then
  for f in "$BW_RUNS/current"/p*/pid; do
    if [ -f "$f" ] && kill -0 "$(cat "$f")" 2>/dev/null; then
      echo "Previous BlackWidow run is still running ($f). Stop: bash repro/bw_stop.sh"; exit 1
    fi
  done
fi
ncov=$(docker exec "$KANBOARD_CONT" sh -c 'find /var/www/codecoverage/coverages -maxdepth 1 -type f | wc -l')
[ "$ncov" = 0 ] || { echo "Server still has $ncov coverage files from the previous run: archive (repro/archive.sh), then reset (repro/reset.sh)"; exit 1; }
if pgrep -f "^PM2 v[0-9.]+: God Daemon" >/dev/null && pm2 jlist 2>/dev/null | python3 -I -c \
   "import json,sys; sys.exit(0 if any(p['pm2_env']['status']=='online' for p in json.load(sys.stdin)) else 1)"; then
  echo "EvoCrawl (pm2) is running on the same app. Stop it first: bash repro/stop.sh"; exit 1
fi

# ---- Run directory and metadata ----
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

# ---- Start the processes ----
for i in $(seq 1 "$BW_NPROC"); do
  d="$run/p$i"
  cp -a "$BW_HOME" "$d"
  # setsid: one process group per crawler (bash, python, chromedriver, Chrome) so bw_stop.sh can kill it whole.
  # (`cd && cmd &` would background the cd too and write the pid file in the wrong directory.)
  # The bash wrapper writes exit_code only when python exits by itself (not when bw_stop.sh kills it), so
  # snapshot.py can tell a normal finish (0 + graph_mathematica.txt) from a crash.
  ( cd "$d" || exit 1
    BW_CONFIG="$run/config.json" setsid nohup bash -c '"$0" -u crawl.py --url "$1"; echo $? > exit_code' \
      "$BW_VENV/bin/python" "$url" >stdout.log 2>&1 </dev/null &
    echo $! > pid )
  echo ">> p$i: pid $(cat "$d/pid"), directory $d"
done
setsid nohup bash "$EVO_ROOT/repro/bw_stop.sh" --deadline "$deadline" "$run" >"$run/timer.log" 2>&1 </dev/null &
echo $! > "$run/timer.pid"
ln -sfn "$run" "$BW_RUNS/current"
setsid nohup python3 -I "$EVO_ROOT/repro/snapshot.py" "$run" >"$run/snapshot.log" 2>&1 </dev/null &
echo $! > "$run/snapshot.pid"
echo ">> Started $(date -d "@$start" '+%F %T'), stops at $(date -d "@$deadline" '+%F %T') (${hours} h)"
echo "   Status: bash repro/bw_status.sh  (snapshot every ${SNAPSHOT_INTERVAL}s: $run/snapshot.csv)"
echo "   Stop early: bash repro/bw_stop.sh   |   Afterwards: bash repro/archive.sh $run --rep N"
