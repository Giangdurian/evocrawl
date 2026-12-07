#!/usr/bin/env bash
# MySQL 5.7 with binlog and Kanboard 1.2.22 with Xdebug coverage, in Docker (user in the docker group).
# Differences from the README, with no effect on the experiment:
#   - Docker network $DOCKER_NET: Kanboard reaches MySQL as 'mysql-test' instead of 172.17.0.x
#   - MySQL data in the named volume $MYSQL_VOLUME instead of a bind mount
#   - Kanboard listens on 127.0.0.1:$KANBOARD_PORT only
set -euo pipefail
source "$(dirname "$0")/env.sh"

# Not logged in again since joining the docker group: re-run through `sg docker`
if ! docker info >/dev/null 2>&1 && id -nG "$USER" | grep -qw docker; then
  exec sg docker -c "bash '$0' $*"
fi

docker network inspect "$DOCKER_NET" >/dev/null 2>&1 || docker network create "$DOCKER_NET"

# ---- MySQL 5.7 with binary log (mysqld arguments as in the README) ----
# New host: pull the pinned digest and tag it as mysql:5.7-debian
if ! docker image inspect mysql:5.7-debian >/dev/null 2>&1; then
  docker pull "mysql@$MYSQL_DIGEST"
  docker tag "mysql@$MYSQL_DIGEST" mysql:5.7-debian
fi
if ! docker container inspect "$MYSQL_CONT" >/dev/null 2>&1; then
  echo ">> Creating container $MYSQL_CONT"
  docker run -d --name "$MYSQL_CONT" -e MYSQL_ROOT_PASSWORD=root --network "$DOCKER_NET" \
    -v "$MYSQL_VOLUME":/var/lib/mysql mysql:5.7-debian \
    mysqld --datadir=/var/lib/mysql --server-id=1 --log-bin=/var/lib/mysql/mysql-bin.log \
           --binlog-ignore-db=mysql --binlog-ignore-db=information_schema
fi
docker start "$MYSQL_CONT" >/dev/null
echo -n ">> Waiting for MySQL"
# On first start the entrypoint runs a temporary server without TCP; 127.0.0.1 only works once the real one is up
for i in $(seq 1 90); do
  docker exec "$MYSQL_CONT" mysql -h127.0.0.1 -uroot -proot -e 'SELECT 1' >/dev/null 2>&1 && break
  echo -n "."; sleep 2
done; echo
docker exec "$MYSQL_CONT" mysql -h127.0.0.1 -uroot -proot -e 'CREATE DATABASE IF NOT EXISTS kanboard;' 2>/dev/null
docker exec "$MYSQL_CONT" mysql -h127.0.0.1 -uroot -proot -e "SHOW VARIABLES LIKE 'log_bin';" 2>/dev/null

# Binlog reader: inputs_detection/c_insert.sh calls /home/docker_log_convert.sh in the container, which writes
# /home/data/log.txt, so /home/data must exist (not in the README).
docker cp "$EVO_ROOT/inputs_detection/docker_log_convert.sh" "$MYSQL_CONT":/home/
docker exec "$MYSQL_CONT" mkdir -p /home/data

# ---- Kanboard 1.2.22 + Xdebug coverage ----
if ! docker image inspect "$KANBOARD_IMAGE" >/dev/null 2>&1; then
  echo ">> Building image $KANBOARD_IMAGE (a few minutes)"
  docker build -t "$KANBOARD_IMAGE" "$EVO_ROOT/experiments/kanboard"
fi
if ! docker container inspect "$KANBOARD_CONT" >/dev/null 2>&1; then
  echo ">> Creating container $KANBOARD_CONT"
  docker run -d --name "$KANBOARD_CONT" -p 127.0.0.1:"$KANBOARD_PORT":80 --network "$DOCKER_NET" "$KANBOARD_IMAGE"
fi
docker start "$KANBOARD_CONT" >/dev/null

# config.php as in the README, with the container name instead of the IP
docker exec "$KANBOARD_CONT" bash -c "
  cd /var/www/html
  [ -f config.php ] || cp config.default.php config.php
  sed -i -E \
    -e \"s/define\('DB_DRIVER', *'[^']*'\)/define('DB_DRIVER', 'mysql')/\" \
    -e \"s/define\('DB_USERNAME', *'[^']*'\)/define('DB_USERNAME', 'root')/\" \
    -e \"s/define\('DB_PASSWORD', *'[^']*'\)/define('DB_PASSWORD', 'root')/\" \
    -e \"s/define\('DB_HOSTNAME', *'[^']*'\)/define('DB_HOSTNAME', '$MYSQL_CONT')/\" \
    config.php
  chown www-data:www-data config.php
  grep -E \"define\('DB_(DRIVER|USERNAME|PASSWORD|HOSTNAME|NAME)'\" config.php
"

# ---- Check: the login page must contain #form-username (used by login.js) ----
echo -n ">> Waiting for Kanboard"
for i in $(seq 1 30); do
  kanboard_up && { echo " OK"; break; }
  echo -n "."; sleep 2
done
kanboard_up \
  && echo "Kanboard is running at http://localhost:$KANBOARD_PORT/ (admin/admin)" \
  || { echo "Kanboard is not up, see: docker logs $KANBOARD_CONT"; exit 1; }
docker exec "$MYSQL_CONT" mysql -h127.0.0.1 -uroot -proot -e 'SELECT COUNT(*) AS n_tables FROM information_schema.tables WHERE table_schema="kanboard";' 2>/dev/null
