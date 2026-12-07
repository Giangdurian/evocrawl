#!/usr/bin/env bash
# Status of a BlackWidow run (per process and server side).
# Usage:  bash repro/bw_status.sh [run_dir]      (default bw-runs/current)
set -uo pipefail
source "$(dirname "$0")/env.sh"
run=$(readlink -f "${1:-$BW_RUNS/current}")
[ -f "$run/run.json" ] || { echo "No BlackWidow run in $run"; exit 1; }
python3 -I "$EVO_ROOT/repro/bw/bw_status.py" "$run"
bash "$EVO_ROOT/repro/server_metrics.sh"
