#!/usr/bin/env bash
# Đưa Kanboard về trạng thái ban đầu trước mỗi lượt (paper §V.A: reset mọi instance trước mỗi phiên crawl).
#   1. Xóa container Kanboard rồi tạo lại từ image: sạch file coverage, log Apache, thư mục data/ của Kanboard
#   2. Xóa và tạo lại database kanboard
#   3. Mở trang chủ 1 lần (qua 04_mysql_kanboard.sh) để Kanboard tự tạo bảng + tài khoản admin/admin
#   4. Xóa dấu vết lần mở đó: file coverage, access/error log, session trong DB, binlog (RESET MASTER)
#   5. Xóa dữ liệu phía client của lượt trước: data/<app>/, inputs_detection/data/*, /tmp/kafka-logs/*, log pm2
#   6. Ghi trạng thái ban đầu vào $EVO_ROOT/.reset_state.json (archive.sh chép vào run/reset_state.json)
# Giữ nguyên: image, volume MySQL (chỉ đụng DB kanboard), công cụ trong ~/opt, evo-runs/, bw-runs/, results/.
# Dùng:  bash repro/reset.sh            từ chối nếu còn crawler chạy, hoặc lượt mới nhất (evo-runs/current,
#                                       bw-runs/current) chưa archive (bài học 06/12/2026: mất dữ liệu lượt thử)
#        bash repro/reset.sh --force    bỏ qua kiểm tra archive (lượt hỏng, không cần giữ)
set -euo pipefail
source "$(dirname "$0")/env.sh"
cd "$EVO_ROOT"
force=0; [ "${1:-}" = "--force" ] && force=1

# ---- Không reset khi còn crawler chạy ----
if pgrep -f "^PM2 v[0-9.]+: God Daemon" >/dev/null && pm2 jlist 2>/dev/null | python3 -I -c \
   "import json,sys; sys.exit(0 if any(p['pm2_env']['status']=='online' for p in json.load(sys.stdin)) else 1)"; then
  echo "EvoCrawl (pm2) còn chạy. Dừng trước: bash repro/stop.sh"; exit 1
fi
for f in "$BW_RUNS"/current/p*/pid; do
  if [ -f "$f" ] && kill -0 "$(cat "$f")" 2>/dev/null; then
    echo "BlackWidow còn chạy ($f). Dừng trước: bash repro/bw_stop.sh"; exit 1
  fi
done
# ---- Không reset khi lượt mới nhất chưa archive ----
for cur in "$EVO_RUNS/current" "$BW_RUNS/current"; do
  r=$(readlink -f "$cur" 2>/dev/null || true)
  if [ -n "$r" ] && [ -d "$r" ] && [ ! -f "$r/archived" ]; then
    if [ "$force" = 1 ]; then echo "!! $r chưa archive, bỏ qua vì --force"
    else echo "Lượt $r chưa archive. Chạy: bash repro/archive.sh $r --rep N   (hoặc --force nếu bỏ lượt này)"; exit 1; fi
  fi
done

mysql_q() { docker exec "$MYSQL_CONT" mysql -h127.0.0.1 -uroot -proot -N -e "$1" 2>/dev/null; }

echo ">> Xóa container $KANBOARD_CONT (tạo lại từ image $KANBOARD_IMAGE)"
docker rm -f "$KANBOARD_CONT" >/dev/null 2>&1 || true
docker start "$MYSQL_CONT" >/dev/null
for i in $(seq 1 60); do mysql_q 'SELECT 1' >/dev/null && break; sleep 2; done
echo ">> Tạo lại database kanboard"
mysql_q 'DROP DATABASE IF EXISTS kanboard; CREATE DATABASE kanboard;'

out=$(mktemp)
bash "$EVO_ROOT/repro/04_mysql_kanboard.sh" >"$out" 2>&1 || { cat "$out"; rm -f "$out"; exit 1; }
grep -E "Kanboard chạy" "$out" || true; rm -f "$out"

echo ">> Xóa dấu vết lần mở trang đầu"
docker exec "$KANBOARD_CONT" sh -c 'find /var/www/codecoverage/coverages -type f -delete;
  : > /var/log/apache2/access.log; : > /var/log/apache2/error.log'
mysql_q 'DELETE FROM kanboard.sessions;' || true
mysql_q 'RESET MASTER;'

echo ">> Xóa dữ liệu phía client của lượt trước (đã archive)"
rm -rf "data/$APP"
rm -rf inputs_detection/data/* /tmp/kafka-logs/* 2>/dev/null || true
for f in "$HOME"/.pm2/logs/*-"$APP"-*.log "$HOME/.pm2/pm2.log"; do [ -f "$f" ] && : > "$f"; done

echo "== Sau reset"
echo "bảng trong DB kanboard: $(mysql_q "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='kanboard'")"
echo "users: $(mysql_q 'SELECT GROUP_CONCAT(username) FROM kanboard.users') | projects: $(mysql_q 'SELECT COUNT(*) FROM kanboard.projects') | tasks: $(mysql_q 'SELECT COUNT(*) FROM kanboard.tasks')"
ncov=$(docker exec "$KANBOARD_CONT" sh -c 'ls /var/www/codecoverage/coverages | wc -l')
nacc=$(docker exec "$KANBOARD_CONT" sh -c 'wc -l < /var/log/apache2/access.log')
echo "file coverage: $ncov | access log: $nacc dòng | binlog: $(mysql_q 'SHOW BINARY LOGS' | awk '{print $1 " " $2 " byte"}' | tr '\n' ' ')"

# ---- Trạng thái ban đầu -> .reset_state.json ----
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
print(f"Đã ghi trạng thái ban đầu: {out}")
EOF
