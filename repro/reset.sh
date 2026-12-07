#!/usr/bin/env bash
# Resets Kanboard before each run (paper, Section V.A):
#   1. recreate the Kanboard container from its image (no coverage files, Apache logs or Kanboard data)
#   2. drop and recreate the kanboard database
#   3. load the home page once (through 04_mysql_kanboard.sh) so Kanboard creates its tables and admin/admin
#   4. remove the traces of that request: coverage files, Apache logs, sessions, binlog (RESET MASTER)
#   5. delete client data of the previous run: data/<app>/, inputs_detection/data/*, /tmp/kafka-logs/*, pm2 logs
#   6. write the initial state to .reset_state.json (archive.sh copies it to run/reset_state.json)
# Images, the MySQL volume, tools, evo-runs/, bw-runs/ and results/ are kept.
# Usage:  bash repro/reset.sh            refuses while a crawler runs or the latest run is not archived
#         bash repro/reset.sh --force    skip the archive check (discard a failed run)
set -euo pipefail
source "$(dirname "$0")/env.sh"
cd "$EVO_ROOT"
force=0; [ "${1:-}" = "--force" ] && force=1

# ---- Refuse while a crawler is running ----
if pgrep -f "^PM2 v[0-9.]+: God Daemon" >/dev/null && pm2 jlist 2>/dev/null | python3 -I -c \
   "import json,sys; sys.exit(0 if any(p['pm2_env']['status']=='online' for p in json.load(sys.stdin)) else 1)"; then
  echo "EvoCrawl (pm2) is running. Stop it first: bash repro/stop.sh"; exit 1
fi
for f in "$BW_RUNS"/current/p*/pid; do
  if [ -f "$f" ] && kill -0 "$(cat "$f")" 2>/dev/null; then
    echo "BlackWidow is running ($f). Stop it first: bash repro/bw_stop.sh"; exit 1
  fi
done
# ---- Refuse when the latest run is not archived ----
for cur in "$EVO_RUNS/current" "$BW_RUNS/current"; do
  r=$(readlink -f "$cur" 2>/dev/null || true)
  if [ -n "$r" ] && [ -d "$r" ] && [ ! -f "$r/archived" ]; then
    if [ "$force" = 1 ]; then echo "!! $r is not archived, ignored (--force)"
    else echo "Run $r is not archived. Run: bash repro/archive.sh $r --rep N   (or --force to discard it)"; exit 1; fi
  fi
done

mysql_q() { docker exec "$MYSQL_CONT" mysql -h127.0.0.1 -uroot -proot -N -e "$1" 2>/dev/null; }

echo ">> Removing container $KANBOARD_CONT (recreated from $KANBOARD_IMAGE)"
docker rm -f "$KANBOARD_CONT" >/dev/null 2>&1 || true
docker start "$MYSQL_CONT" >/dev/null
for i in $(seq 1 60); do mysql_q 'SELECT 1' >/dev/null && break; sleep 2; done
echo ">> Recreating database kanboard"
mysql_q 'DROP DATABASE IF EXISTS kanboard; CREATE DATABASE kanboard;'

out=$(mktemp)
bash "$EVO_ROOT/repro/04_mysql_kanboard.sh" >"$out" 2>&1 || { cat "$out"; rm -f "$out"; exit 1; }
grep -E "Kanboard is running" "$out" || true; rm -f "$out"

echo ">> Removing traces of the first request"
docker exec "$KANBOARD_CONT" sh -c 'find /var/www/codecoverage/coverages -type f -delete;
  : > /var/log/apache2/access.log; : > /var/log/apache2/error.log'
mysql_q 'DELETE FROM kanboard.sessions;' || true
mysql_q 'RESET MASTER;'

echo ">> Deleting client data of the previous (archived) run"
rm -rf "data/$APP"
rm -rf inputs_detection/data/* /tmp/kafka-logs/* 2>/dev/null || true
for f in "$HOME"/.pm2/logs/*-"$APP"-*.log "$HOME/.pm2/pm2.log"; do [ -f "$f" ] && : > "$f"; done

echo "== After reset"
echo "tables in kanboard: $(mysql_q "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='kanboard'")"
echo "users: $(mysql_q 'SELECT GROUP_CONCAT(username) FROM kanboard.users') | projects: $(mysql_q 'SELECT COUNT(*) FROM kanboard.projects') | tasks: $(mysql_q 'SELECT COUNT(*) FROM kanboard.tasks')"
ncov=$(docker exec "$KANBOARD_CONT" sh -c 'ls /var/www/codecoverage/coverages | wc -l')
nacc=$(docker exec "$KANBOARD_CONT" sh -c 'wc -l < /var/log/apache2/access.log')
echo "coverage files: $ncov | access log: $nacc lines | binlog: $(mysql_q 'SHOW BINARY LOGS' | awk '{print $1 " " $2 " bytes"}' | tr '\n' ' ')"

# ---- Initial state -> .reset_state.json ----
q=$(mysql_q "SET SESSION group_concat_max_len = 1000000;
  SELECT GROUP_CONCAT(CONCAT('SELECT ''', table_name, ''', COUNT(*) FROM kanboard.\`', table_name, '\`') SEPARATOR ' UNION ALL ')
  FROM information_schema.tables WHERE table_schema = 'kanboard'")
python3 -I - "$EVO_ROOT/.reset_state.json" "$ncov" "$nacc" "$(mysql_q "$q")" \
  "$(mysql_q 'SELECT `option`, value FROM kanboard.settings ORDER BY `option`')" \
  "$(mysql_q 'SELECT id, username, role FROM kanboard.users')" "$(mysql_q 'SHOW BINARY LOGS')" <<'EOF'
import json, sys, time, datetime
out, ncov, nacc, counts, settings, users, binlogs = sys.argv[1:]
rows = lambda s: [l.split("\t") for l in s.splitlines() if l.strip()]
now = int(time.time())
json.dump({"epoch": now, "time": datetime.datetime.fromtimestamp(now).astimezone().isoformat(timespec="seconds"),
           "coverage_files": int(ncov), "access_lines": int(nacc),
           "row_counts": {t: int(c) for t, c in rows(counts)},
           "settings": {r[0]: (r[1] if len(r) > 1 else "") for r in rows(settings)},
           "users": rows(users), "binlogs": rows(binlogs)}, open(out, "w"), indent=1, ensure_ascii=False)
print(f"Wrote initial state: {out}")
EOF
