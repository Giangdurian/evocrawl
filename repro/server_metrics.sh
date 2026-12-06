#!/usr/bin/env bash
# Chỉ số phía server, dùng chung cho mọi crawler (EvoCrawl, BlackWidow): file coverage, binlog, số bản ghi DB,
# request trong access log Apache (tổng, POST, logout, lỗi 5xx), RAM máy. Chỉ đọc, không sửa gì.
# Dùng:  bash repro/server_metrics.sh       (status.sh và bw_status.sh gọi script này)
set -uo pipefail
source "$(dirname "$0")/env.sh"

dk() {  # docker, kể cả khi phiên hiện tại chưa nhận nhóm docker
  if docker info >/dev/null 2>&1; then docker "$@"; else sg docker -c "docker $(printf '%q ' "$@")"; fi
}

cov=$(dk exec "$KANBOARD_CONT" sh -c 'ls /var/www/codecoverage/coverages | wc -l' 2>/dev/null)
binlog=$(dk exec "$MYSQL_CONT" sh -c 'du -cb /var/lib/mysql/mysql-bin.0* | tail -1 | cut -f1' 2>/dev/null)
rows=$(dk exec "$MYSQL_CONT" mysql -h127.0.0.1 -uroot -proot -N -e \
  "SELECT CONCAT('projects=',(SELECT COUNT(*) FROM kanboard.projects),' tasks=',(SELECT COUNT(*) FROM kanboard.tasks),
   ' subtasks=',(SELECT COUNT(*) FROM kanboard.subtasks),' comments=',(SELECT COUNT(*) FROM kanboard.comments),
   ' users=',(SELECT COUNT(*) FROM kanboard.users))" 2>/dev/null)
# Access log dạng combined: $6 = "\"METHOD", $7 = URL, $9 = mã trạng thái
acc=$(dk exec "$KANBOARD_CONT" awk '{n++} $6=="\"POST"{p++} $7 ~ /action=logout/{l++} $9 >= 500{e++}
  END{printf "request %d | POST %d | logout %d | 5xx %d", n, p, l, e}' /var/log/apache2/access.log 2>/dev/null)
echo "Server: file coverage ${cov:-?} | binlog $(( ${binlog:-0} / 1024 )) KB | $rows"
echo "Access: ${acc:-?}"
free -h | awk 'NR==2{print "RAM  : dùng " $3 " / " $2 ", còn trống " $7}'
