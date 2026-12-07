#!/usr/bin/env bash
# Stops a BlackWidow run: writes "0" to run.flag (BlackWidow's own stop signal, exits after the current step),
# waits up to $BW_STOP_GRACE seconds (default 120), then kills each process group (python, chromedriver, Chrome;
# BlackWidow does not close Chrome) and any Chrome left with a profile inside the run directory.
# Usage:  bash repro/bw_stop.sh [run_dir]            (default bw-runs/current; also cancels the timer)
#         bash repro/bw_stop.sh --deadline EPOCH DIR (used by bw_run.sh: wait until EPOCH, then stop)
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
[ -d "$run" ] || { echo "Run directory not found: $run"; exit 1; }
[ -f "$run/end_epoch" ] && { echo "Run $(basename "$run") already stopped"; exit 0; }

alive() { kill -0 "$1" 2>/dev/null; }
log() { echo "$(date '+%F %T') $*" | tee -a "$run/stop.log"; }

log "Stop ($reason): writing 0 to run.flag"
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
  if alive "$p"; then log "$name still running after ${grace}s, killing"; else log "$name exited"; fi
  kill -TERM -- "-$p" 2>/dev/null   # whole group: chromedriver and Chrome outlive python
done
sleep 3
for f in "$run"/p*/pid; do kill -KILL -- "-$(cat "$f")" 2>/dev/null; done
pkill -f -- "--user-data-dir=$run/" && log "Killed leftover Chrome"
date +%s > "$run/end_epoch"
log "Stopped run $(basename "$run")"
