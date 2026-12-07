#!/usr/bin/env bash
# Server-side counters for any crawler: coverage files, binlog size, DB rows, Apache requests, RAM. Read only.
set -uo pipefail
source "$(dirname "$0")/env.sh"

dk() {  # docker, also when the current session is not yet in the docker group
  if docker info >/dev/null 2>&1; then docker "$@"; else sg docker -c "docker $(printf '%q ' "$@")"; fi
}

cov=$(dk exec "$KANBOARD_CONT" sh -c 'ls /var/www/codecoverage/coverages | wc -l' 2>/dev/null)
binlog=$(dk exec "$MYSQL_CONT" sh -c 'du -cb /var/lib/mysql/mysql-bin.0* | tail -1 | cut -f1' 2>/dev/null)
rows=$(dk exec "$MYSQL_CONT" mysql -h127.0.0.1 -uroot -proot -N -e \
  "SELECT CONCAT('projects=',(SELECT COUNT(*) FROM kanboard.projects),' tasks=',(SELECT COUNT(*) FROM kanboard.tasks),
   ' subtasks=',(SELECT COUNT(*) FROM kanboard.subtasks),' comments=',(SELECT COUNT(*) FROM kanboard.comments),
   ' users=',(SELECT COUNT(*) FROM kanboard.users))" 2>/dev/null)
# Combined log format: $6 = "\"METHOD", $7 = URL, $9 = status
acc=$(dk exec "$KANBOARD_CONT" awk '{n++} $6=="\"POST"{p++} $7 ~ /action=logout/{l++} $9 >= 500{e++}
  END{printf "request %d | POST %d | logout %d | 5xx %d", n, p, l, e}' /var/log/apache2/access.log 2>/dev/null)
echo "Server: coverage files ${cov:-?} | binlog $(( ${binlog:-0} / 1024 )) KB | $rows"
echo "Access: ${acc:-?}"
free -h | awk 'NR==2{print "RAM   : used " $3 " / " $2 ", available " $7}'
