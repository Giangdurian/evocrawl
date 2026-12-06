#!/usr/bin/env bash
# Archive một lượt chạy (kế hoạch 5.3 bước 3) vào results/<app>-<cấu hình>-r<lần>-<ngày>/. BẮT BUỘC trước reset.sh.
#
#   server/  coverages.tar.gz       thư mục coverages/ của container (giữ tên file: chứa mốc thời gian request)
#            access.log.gz, error.log.gz   log Apache
#            <db>.sql.gz            mysqldump cả database (có bảng settings)
#            settings.tsv           cài đặt cuối lượt (Kanboard: bảng settings)
#            row_counts.tsv         số hàng mỗi bảng cuối lượt
#            binlog.tar.gz          binlog MySQL (mysql-bin.0* + index) ; binlog_list.txt
#            binlog_writes.tsv.gz   binlog rút gọn (repro/analysis/binlog_extract.py; bỏ bảng sessions)
#   client/  EvoCrawl: data_<app>.tar.gz, inputs_detection_data.tar.gz (trừ log.txt = bản giải mã file binlog cuối,
#                      dựng lại được từ binlog.tar.gz), pm2_logs.tar.gz (~/.pm2/logs + pm2.log)
#            BlackWidow: bw_run.tar.gz (thư mục lượt, trừ hồ sơ Chrome và server/)
#   run/     các file nhỏ của thư mục lượt: run.json, snapshot.csv/jsonl, events.jsonl, anomaly.json, *_epoch, log...
#            + git_status.txt, git.diff, reset_state.json (nếu có)
#   metadata.json, archive.log, SHA256SUMS
# Ghi vào <đích>.partial rồi mới đổi tên -> thư mục không có đuôi .partial là archive hoàn chỉnh.
# Xong thì ghi <thư_mục_lượt>/archived (reset.sh kiểm file này).
#
# Dùng:  bash repro/archive.sh <thư_mục_lượt> --rep N [--note "ghi chú sự cố"] [--dest DIR]
#        bash repro/archive.sh <thư_mục_lượt> --rep N --from-saved DIR
#             (dữ liệu server đã lưu tay trong DIR: coverages.tar.gz, access.log.gz, error.log[.gz], <db>.sql.gz,
#              binlog.tar.gz; binlog được giải mã trong một container dùng một lần từ image MySQL sẵn có, không mạng)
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
    -h|--help) sed -n '2,25p' "$0"; exit 0 ;;
    *) run=$(readlink -f "$1"); shift ;;
  esac
done
dest=$(realpath -m "$dest")
[ -f "$run/run.json" ] || { echo "Không thấy $run/run.json (cần thư mục lượt trong evo-runs/ hoặc bw-runs/)"; exit 1; }
[[ "$rep" =~ ^[0-9]+$ ]] || { echo "Cần --rep N (lần chạy thứ mấy của cấu hình này; 0 = chạy thử)"; exit 1; }
[ -z "$saved" ] || [ -d "$saved" ] || { echo "Không thấy thư mục $saved"; exit 1; }
[ ! -f "$run/archived" ] || { echo "Lượt đã archive: $(cat "$run/archived")"; exit 1; }

meta() { python3 -I -c "import json,sys; print(json.load(open(sys.argv[1])).get(sys.argv[2], ''))" "$run/run.json" "$1"; }
crawler=$(meta crawler); app=$(meta app); start=$(meta start_epoch); config=$(meta config)
[ -n "$config" ] || config=$([ "$crawler" = blackwidow ] && echo bw || echo evocrawl)
[ "$app" = "$APP" ] || { echo "Lượt của app $app nhưng env.sh đang là APP=$APP"; exit 1; }
db=${APP_DB:-$app}
name="$app-$config-r$rep-$(date -d "@$start" +%Y%m%d)"
out="$dest/$name"
[ ! -e "$out" ] || { echo "Đã có $out"; exit 1; }

# ---- Crawler phải dừng hẳn, snapshot/bộ ghi đã thoát ----
for f in "$run/snapshot.pid" "$run/watch_state.pid"; do
  if [ -f "$f" ] && cat "/proc/$(cat "$f")/cmdline" 2>/dev/null | tr '\0' ' ' | grep -q "$(basename "$f" .pid).py"; then
    echo "$(basename "$f" .pid) của lượt vẫn chạy. Dừng lượt trước (EvoCrawl: bash repro/stop.sh; BW: bash repro/bw_stop.sh)"; exit 1
  fi
done
if [ "$crawler" = evocrawl ]; then
  if pgrep -f "^PM2 v[0-9.]+: God Daemon" >/dev/null && pm2 jlist 2>/dev/null | python3 -I -c \
     "import json,sys; sys.exit(0 if any(p['pm2_env']['status']=='online' for p in json.load(sys.stdin)) else 1)"; then
    echo "EvoCrawl (pm2) còn chạy. Dừng trước: bash repro/stop.sh"; exit 1
  fi
else
  for f in "$run"/p*/pid; do
    if [ -f "$f" ] && kill -0 "$(cat "$f")" 2>/dev/null; then echo "BlackWidow còn chạy ($f)"; exit 1; fi
  done
fi

tmp="$out.partial"
rm -rf "$tmp"; mkdir -p "$tmp/server" "$tmp/client" "$tmp/run" "$dest"
log() { echo "$(date '+%F %T') $*" | tee -a "$tmp/archive.log"; }
mq() { docker exec -e MYSQL_PWD=root "$MYSQL_CONT" mysql -uroot -N -B -e "$1"; }
src_desc="lấy trực tiếp từ container"; [ -n "$saved" ] && src_desc="từ dữ liệu đã lưu $saved"
log "Archive $run -> $out ($crawler, cấu hình $config, lần $rep, $src_desc)"

# ================= server/ =================
if [ -z "$saved" ]; then
  for c in "$KANBOARD_CONT" "$MYSQL_CONT"; do
    [ "$(docker inspect -f '{{.State.Running}}' "$c" 2>/dev/null)" = true ] || { log "Container $c không chạy"; exit 1; }
  done
  # Dữ liệu trong container có đúng của lượt này không: file coverage sớm nhất phải sau giờ bắt đầu lượt
  read -r ncov tmin tmax < <(docker exec "$KANBOARD_CONT" sh -c 'ls /var/www/codecoverage/coverages' | python3 -I -c '
import re, sys
ts = [float(m.group(1)) for m in (re.search(r"-(\d+(?:\.\d+)?)\.json$", l) for l in sys.stdin) if m]
print(len(ts), int(min(ts)) if ts else 0, int(max(ts)) if ts else 0)')
  log "Container: $ncov file coverage, $(date -d "@$tmin" '+%F %T') -> $(date -d "@$tmax" '+%F %T'); lượt bắt đầu $(date -d "@$start" '+%F %T')"
  [ "$ncov" -gt 0 ] || { log "Không có file coverage nào"; exit 1; }
  if [ "$tmin" -lt $((start - 60)) ]; then
    log "File coverage sớm nhất trước giờ bắt đầu lượt: dữ liệu server không phải của lượt này (chưa reset?)"; exit 1
  fi
  need=$(( $(docker exec "$KANBOARD_CONT" du -sb /var/www/codecoverage/coverages | cut -f1) / 3 +
           $(docker exec "$MYSQL_CONT" sh -c 'du -cb /var/lib/mysql/mysql-bin.0* | tail -1 | cut -f1') / 2 ))
  free=$(df -B1 --output=avail "$dest" | tail -1)
  [ "$free" -gt "$need" ] || { log "Ổ đĩa còn $((free / 2**30)) GB, cần ước chừng $((need / 2**30)) GB"; exit 1; }

  log "coverage -> server/coverages.tar.gz"
  docker exec "$KANBOARD_CONT" tar -C /var/www/codecoverage -cf - coverages | gzip -6 > "$tmp/server/coverages.tar.gz"
  log "log Apache -> server/access.log.gz, error.log.gz"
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
  log "giải mã binlog -> server/binlog_writes.tsv.gz"
  docker exec "$MYSQL_CONT" sh -c 'mysqlbinlog --base64-output=decode-rows -v /var/lib/mysql/mysql-bin.0*' \
    | python3 -I repro/analysis/binlog_extract.py --app "$app" | gzip > "$tmp/server/binlog_writes.tsv.gz"
else
  for f in coverages.tar.gz access.log.gz "$db.sql.gz" binlog.tar.gz; do
    [ -f "$saved/$f" ] || { log "Thiếu $saved/$f"; exit 1; }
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
  docker image inspect "$img" >/dev/null || { log "Không có image $img trên máy (không tự tải)"; exit 1; }
  log "giải mã binlog trong container dùng một lần ($img, --network none) -> server/binlog_writes.tsv.gz"
  docker run --rm -i --pull never --network none --entrypoint sh "$img" -c \
    'mkdir -p /tmp/b && tar -xz -C /tmp/b && mysqlbinlog --base64-output=decode-rows -v $(find /tmp/b -name "mysql-bin.0*" | sort)' \
    < "$tmp/server/binlog.tar.gz" | python3 -I repro/analysis/binlog_extract.py --app "$app" | gzip > "$tmp/server/binlog_writes.tsv.gz"
fi

# ================= client/ =================
if [ "$crawler" = evocrawl ]; then
  log "data/$app, inputs_detection/data, log pm2 -> client/"
  [ -d "data/$app" ] || { log "Không thấy data/$app"; exit 1; }
  tar -C "$EVO_ROOT" -czf "$tmp/client/data_$app.tar.gz" "data/$app"
  tar -C "$EVO_ROOT" -czf "$tmp/client/inputs_detection_data.tar.gz" --exclude=log.txt inputs_detection/data
  pm2files=$(cd "$HOME/.pm2" 2>/dev/null && ls -d logs pm2.log 2>/dev/null | tr '\n' ' ' || true)
  [ -n "$pm2files" ] && tar -C "$HOME/.pm2" -czf "$tmp/client/pm2_logs.tar.gz" $pm2files
else
  log "thư mục lượt BlackWidow -> client/bw_run.tar.gz (trừ chrome-profile, server/)"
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
echo "$(date '+%F %T') Xong: $out ($(du -sh "$out" | cut -f1))"   # không ghi thêm vào archive: SHA256SUMS đã chốt
echo "Tiếp theo: chuyển về laptop (repro/fetch_results.sh), phân tích (repro/analysis/analyze.py), rồi mới reset.sh"
