#!/usr/bin/env bash
# Archives a run into results/<app>-<config>-r<N>-<date>/. Required before reset.sh.
#
#   server/  coverages.tar.gz       the container's coverages/ (file names hold the request timestamps)
#            access.log.gz, error.log.gz   Apache logs
#            <db>.sql.gz            mysqldump of the database
#            settings.tsv           final settings (Kanboard: settings table)
#            row_counts.tsv         final row count per table
#            binlog.tar.gz          MySQL binlog (mysql-bin.0* + index); binlog_list.txt
#            binlog_writes.tsv.gz   decoded writes (analysis/binlog_extract.py; sessions table dropped)
#   client/  EvoCrawl: data_<app>.tar.gz, inputs_detection_data.tar.gz (without log.txt, which can be rebuilt
#                      from the binlog), pm2_logs.tar.gz
#            BlackWidow: bw_run.tar.gz (run directory without Chrome profiles and server/)
#   run/     small files of the run directory (run.json, snapshots, events.jsonl, anomaly.json, *_epoch, logs),
#            git_status.txt, git.diff, reset_state.json
#   metadata.json, archive.log, SHA256SUMS
# Written to <dest>.partial and renamed when complete. Afterwards <run_dir>/archived is written (checked by reset.sh).
#
# Usage:  bash repro/archive.sh <run_dir> --rep N [--note "incident note"] [--dest DIR]
#         bash repro/archive.sh <run_dir> --rep N --from-saved DIR
#              (server data saved by hand in DIR: coverages.tar.gz, access.log.gz, error.log[.gz], <db>.sql.gz,
#               binlog.tar.gz; the binlog is decoded in a throwaway container from the local MySQL image, no network)
set -euo pipefail
source "$(dirname "$0")/env.sh"
cd "$EVO_ROOT"
if ! docker info >/dev/null 2>&1 && id -nG "$USER" | grep -qw docker; then
  exec sg docker -c "bash $(printf '%q ' "$0" "$@")"
fi

run=""; rep=""; saved=""; note=""; dest="$RESULTS_DIR"
while [ $# -gt 0 ]; do
  case "$1" in
    --rep) rep=$2; shift 2 ;;
    --from-saved) saved=$(readlink -f "$2"); shift 2 ;;
    --note) note=$2; shift 2 ;;
    --dest) dest=$2; shift 2 ;;
    -h|--help) sed -n '2,22p' "$0"; exit 0 ;;
    *) run=$(readlink -f "$1"); shift ;;
  esac
done
dest=$(realpath -m "$dest")
[ -f "$run/run.json" ] || { echo "$run/run.json not found (expected a run directory in evo-runs/ or bw-runs/)"; exit 1; }
[[ "$rep" =~ ^[0-9]+$ ]] || { echo "--rep N required (repetition of this configuration; 0 = trial)"; exit 1; }
[ -z "$saved" ] || [ -d "$saved" ] || { echo "Directory not found: $saved"; exit 1; }
[ ! -f "$run/archived" ] || { echo "Run already archived: $(cat "$run/archived")"; exit 1; }

meta() { python3 -I -c "import json,sys; print(json.load(open(sys.argv[1])).get(sys.argv[2], ''))" "$run/run.json" "$1"; }
crawler=$(meta crawler); app=$(meta app); start=$(meta start_epoch); config=$(meta config)
[ -n "$config" ] || config=$([ "$crawler" = blackwidow ] && echo bw || echo evocrawl)
[ "$app" = "$APP" ] || { echo "Run is for app $app but env.sh has APP=$APP"; exit 1; }
db=${APP_DB:-$app}
name="$app-$config-r$rep-$(date -d "@$start" +%Y%m%d)"
out="$dest/$name"
[ ! -e "$out" ] || { echo "Already exists: $out"; exit 1; }

# ---- The crawler, snapshot and state logger must have stopped ----
for f in "$run/snapshot.pid" "$run/watch_state.pid"; do
  if [ -f "$f" ] && cat "/proc/$(cat "$f")/cmdline" 2>/dev/null | tr '\0' ' ' | grep -q "$(basename "$f" .pid).py"; then
    echo "$(basename "$f" .pid) is still running. Stop the run first (EvoCrawl: bash repro/stop.sh; BW: bash repro/bw_stop.sh)"; exit 1
  fi
done
if [ "$crawler" = evocrawl ]; then
  if pgrep -f "^PM2 v[0-9.]+: God Daemon" >/dev/null && pm2 jlist 2>/dev/null | python3 -I -c \
     "import json,sys; sys.exit(0 if any(p['pm2_env']['status']=='online' for p in json.load(sys.stdin)) else 1)"; then
    echo "EvoCrawl (pm2) is running. Stop it first: bash repro/stop.sh"; exit 1
  fi
else
  for f in "$run"/p*/pid; do
    if [ -f "$f" ] && kill -0 "$(cat "$f")" 2>/dev/null; then echo "BlackWidow is running ($f)"; exit 1; fi
  done
fi

tmp="$out.partial"
rm -rf "$tmp"; mkdir -p "$tmp/server" "$tmp/client" "$tmp/run" "$dest"
log() { echo "$(date '+%F %T') $*" | tee -a "$tmp/archive.log"; }
mq() { docker exec -e MYSQL_PWD=root "$MYSQL_CONT" mysql -uroot -N -B -e "$1"; }
src_desc="live from the containers"; [ -n "$saved" ] && src_desc="from saved data in $saved"
log "Archive $run -> $out ($crawler, config $config, rep $rep, $src_desc)"

# ================= server/ =================
if [ -z "$saved" ]; then
  for c in "$KANBOARD_CONT" "$MYSQL_CONT"; do
    [ "$(docker inspect -f '{{.State.Running}}' "$c" 2>/dev/null)" = true ] || { log "Container $c is not running"; exit 1; }
  done
  # The server data must belong to this run: the earliest coverage file must not predate the run start
  read -r ncov tmin tmax < <(docker exec "$KANBOARD_CONT" sh -c 'ls /var/www/codecoverage/coverages' | python3 -I -c '
import re, sys
ts = [float(m.group(1)) for m in (re.search(r"-(\d+(?:\.\d+)?)\.json$", l) for l in sys.stdin) if m]
print(len(ts), int(min(ts)) if ts else 0, int(max(ts)) if ts else 0)')
  log "Container: $ncov coverage files, $(date -d "@$tmin" '+%F %T') -> $(date -d "@$tmax" '+%F %T'); run started $(date -d "@$start" '+%F %T')"
  [ "$ncov" -gt 0 ] || { log "No coverage files"; exit 1; }
  if [ "$tmin" -lt $((start - 60)) ]; then
    log "Earliest coverage file predates the run start: server data is not from this run (no reset?)"; exit 1
  fi
  need=$(( $(docker exec "$KANBOARD_CONT" du -sb /var/www/codecoverage/coverages | cut -f1) / 3 +
           $(docker exec "$MYSQL_CONT" sh -c 'du -cb /var/lib/mysql/mysql-bin.0* | tail -1 | cut -f1') / 2 ))
  free=$(df -B1 --output=avail "$dest" | tail -1)
  [ "$free" -gt "$need" ] || { log "Free disk $((free / 2**30)) GB, about $((need / 2**30)) GB needed"; exit 1; }

  log "coverage -> server/coverages.tar.gz"
  docker exec "$KANBOARD_CONT" tar -C /var/www/codecoverage -cf - coverages | gzip -6 > "$tmp/server/coverages.tar.gz"
  log "Apache logs -> server/access.log.gz, error.log.gz"
  docker exec "$KANBOARD_CONT" cat /var/log/apache2/access.log | gzip > "$tmp/server/access.log.gz"
  docker exec "$KANBOARD_CONT" cat /var/log/apache2/error.log | gzip > "$tmp/server/error.log.gz"
  log "mysqldump $db -> server/$db.sql.gz"
  docker exec -e MYSQL_PWD=root "$MYSQL_CONT" mysqldump -uroot --single-transaction --skip-extended-insert \
    --databases "$db" | gzip > "$tmp/server/$db.sql.gz"
  case "$app" in
    kanboard)  mq "SELECT \`option\`, value FROM \`$db\`.settings ORDER BY \`option\`" > "$tmp/server/settings.tsv" ;;
    wordpress) mq "SELECT option_name, LEFT(option_value, 500) FROM \`$db\`.wp_options ORDER BY option_name" > "$tmp/server/settings.tsv" ;;
  esac
  q=$(mq "SET SESSION group_concat_max_len = 1000000;
          SELECT GROUP_CONCAT(CONCAT('SELECT ''', table_name, ''', COUNT(*) FROM \`$db\`.\`', table_name, '\`') SEPARATOR ' UNION ALL ')
          FROM information_schema.tables WHERE table_schema = '$db'")
  mq "$q" > "$tmp/server/row_counts.tsv"
  log "binlog -> server/binlog.tar.gz"
  mq "SHOW BINARY LOGS" > "$tmp/server/binlog_list.txt"
  docker exec "$MYSQL_CONT" sh -c 'cd /var/lib/mysql && tar -cf - mysql-bin.0* mysql-bin.index' | gzip > "$tmp/server/binlog.tar.gz"
  log "decoding binlog -> server/binlog_writes.tsv.gz"
  docker exec "$MYSQL_CONT" sh -c 'mysqlbinlog --base64-output=decode-rows -v /var/lib/mysql/mysql-bin.0*' \
    | python3 -I repro/analysis/binlog_extract.py --app "$app" | gzip > "$tmp/server/binlog_writes.tsv.gz"
else
  for f in coverages.tar.gz access.log.gz "$db.sql.gz" binlog.tar.gz; do
    [ -f "$saved/$f" ] || { log "Missing $saved/$f"; exit 1; }
    cp -p "$saved/$f" "$tmp/server/"
  done
  if [ -f "$saved/error.log.gz" ]; then cp -p "$saved/error.log.gz" "$tmp/server/";
  elif [ -f "$saved/error.log" ]; then gzip -c "$saved/error.log" > "$tmp/server/error.log.gz"; fi
  case "$app" in
    kanboard) python3 -I repro/analysis/sqldump.py "$tmp/server/$db.sql.gz" --table settings --cols option,value \
                | sort > "$tmp/server/settings.tsv" ;;
  esac
  python3 -I repro/analysis/sqldump.py "$tmp/server/$db.sql.gz" --counts > "$tmp/server/row_counts.tsv"
  tar -tzvf "$tmp/server/binlog.tar.gz" | awk '{print $6 "\t" $3}' > "$tmp/server/binlog_list.txt"
  img=$(docker inspect -f '{{.Config.Image}}' "$MYSQL_CONT")
  docker image inspect "$img" >/dev/null || { log "Image $img not present locally (not pulled automatically)"; exit 1; }
  log "decoding binlog in a throwaway container ($img, --network none) -> server/binlog_writes.tsv.gz"
  docker run --rm -i --pull never --network none --entrypoint sh "$img" -c \
    'mkdir -p /tmp/b && tar -xz -C /tmp/b && mysqlbinlog --base64-output=decode-rows -v $(find /tmp/b -name "mysql-bin.0*" | sort)' \
    < "$tmp/server/binlog.tar.gz" | python3 -I repro/analysis/binlog_extract.py --app "$app" | gzip > "$tmp/server/binlog_writes.tsv.gz"
fi

# ================= client/ =================
if [ "$crawler" = evocrawl ]; then
  log "data/$app, inputs_detection/data, pm2 logs -> client/"
  [ -d "data/$app" ] || { log "data/$app not found"; exit 1; }
  tar -C "$EVO_ROOT" -czf "$tmp/client/data_$app.tar.gz" "data/$app"
  tar -C "$EVO_ROOT" -czf "$tmp/client/inputs_detection_data.tar.gz" --exclude=log.txt inputs_detection/data
  pm2files=$(cd "$HOME/.pm2" 2>/dev/null && ls -d logs pm2.log 2>/dev/null | tr '\n' ' ' || true)
  [ -n "$pm2files" ] && tar -C "$HOME/.pm2" -czf "$tmp/client/pm2_logs.tar.gz" $pm2files
else
  log "BlackWidow run directory -> client/bw_run.tar.gz (without chrome-profile, server/)"
  tar -C "$(dirname "$run")" -czf "$tmp/client/bw_run.tar.gz" --exclude='*/chrome-profile' --exclude="$(basename "$run")/server" \
    --exclude='*/__pycache__' "$(basename "$run")"
fi

# ================= run/ + metadata =================
find "$run" -maxdepth 1 -type f ! -name '*.pid' -exec cp -p {} "$tmp/run/" \;
git -C "$EVO_ROOT" status --porcelain > "$tmp/run/git_status.txt" 2>/dev/null || true
git -C "$EVO_ROOT" diff > "$tmp/run/git.diff" 2>/dev/null || true
if [ -f "$EVO_ROOT/.reset_state.json" ]; then cp -p "$EVO_ROOT/.reset_state.json" "$tmp/run/reset_state.json"; fi
log "metadata.json"
python3 -I repro/archive_meta.py "$tmp" "$run" "$rep" "$name" "${saved:-live}" "$note"
log "SHA256SUMS"
(cd "$tmp" && find . -type f ! -name SHA256SUMS -printf '%P\n' | LC_ALL=C sort | xargs -d '\n' sha256sum > SHA256SUMS)
mv "$tmp" "$out"
echo "$out $(date +%s)" > "$run/archived"
echo "$(date '+%F %T') Done: $out ($(du -sh "$out" | cut -f1))"   # not logged into the archive: SHA256SUMS is final
echo "Next: copy off the machine (repro/fetch_results.sh), analyze (repro/analysis/analyze.py), then reset.sh"
