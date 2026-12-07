#!/usr/bin/env bash
# Stops the background processes of an EvoCrawl run: both crawlers (pm2), monit.py, the binlog reader and Kafka.
# Containers and data (data/, coverage, binlog) are left in place for archiving.
# Usage:  bash repro/stop.sh [--containers]   (--containers also stops both containers; data is kept)
set -uo pipefail
source "$(dirname "$0")/env.sh"
cd "$EVO_ROOT"

run=$(readlink -f "$EVO_RUNS/current" 2>/dev/null || true)
{ [ -n "$run" ] && [ -d "$run" ] && [ ! -f "$run/archived" ]; } || run=""   # never write into an archived run
[ -n "$run" ] && [ ! -f "$run/stop_sh_epoch" ] && date +%s > "$run/stop_sh_epoch"   # compared with the planned end

pm2 kill >/dev/null 2>&1 && echo "Stopped pm2 (aSC_$APP, aEC2_$APP)"
for s in $(screen -ls 2>/dev/null | grep -oE '[0-9]+\.pts-[a-z-]+'); do
  screen -S "$s" -X quit && echo "Closed screen $s"
done
# Kafka and zookeeper run in the screens above; clean up any leftover Kafka JVM.
# The pattern is anchored on the java binary so it does not match shells mentioning "kafka". A broker that lost
# zookeeper can hang on shutdown, so it gets 15 s before SIGKILL.
kpat="^[^ ]*java .*kafka_2\.13-$KAFKA_VERSION"
if pgrep -f "$kpat" >/dev/null; then
  pkill -f "$kpat"
  for i in $(seq 1 15); do pgrep -f "$kpat" >/dev/null || break; sleep 1; done
  pkill -KILL -f "$kpat" 2>/dev/null
  echo "Stopped leftover Kafka"
fi
# TestCafe's headless Chrome can survive `pm2 kill` as an orphan (~2 GB RAM)
tc_profile="^[^ ]*chrome.*--user-data-dir=/tmp/testcafe/chrome-profile"
pgrep -f -- "$tc_profile" >/dev/null && { pkill -f -- "$tc_profile"; echo "Killed leftover TestCafe Chrome"; }

# Snapshot and state logger: ask them to stop (snapshot writes a last row), wait up to 30 s
if [ -n "$run" ]; then
  touch "$run/snapshot.stop"
  for f in "$run/snapshot.pid" "$run/watch_state.pid"; do
    [ -f "$f" ] || continue
    p=$(cat "$f"); name=$(basename "$f" .pid)
    ours() { cat "/proc/$p/cmdline" 2>/dev/null | tr '\0' ' ' | grep -q "$name.py"; }   # the pid may have been reused
    for i in $(seq 1 30); do ours || break; sleep 1; done
    ours && kill "$p" && echo "Killed $name"
  done
  echo "Stopped snapshot and state logger of run $(basename "$run")"
fi

if [ "${1:-}" = "--containers" ]; then
  sg docker -c "docker stop $KANBOARD_CONT $MYSQL_CONT" && echo "Stopped containers (restart: bash repro/04_mysql_kanboard.sh)"
fi
# head closes the pipe after 4 lines; status.sh then gets SIGPIPE, which pipefail turns into exit 141
bash "$(dirname "$0")/status.sh" | head -4 || true
