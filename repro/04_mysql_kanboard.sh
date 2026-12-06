#!/usr/bin/env bash
# Bước 4: dựng MySQL 5.7 (bật binlog) + Kanboard 1.2.22 (có đo độ phủ) bằng Docker. Không cần sudo
# (chỉ cần user thuộc nhóm docker; trên cloud là Docker rootless).
# Khác README (không ảnh hưởng thí nghiệm):
#   - dùng mạng Docker riêng $DOCKER_NET: Kanboard gọi MySQL bằng tên 'mysql-test' thay vì IP 172.17.0.x
#   - dữ liệu MySQL nằm trong Docker volume $MYSQL_VOLUME thay vì thư mục bind (reset bằng `docker volume rm`)
#   - Kanboard chỉ mở ở 127.0.0.1:$KANBOARD_PORT (không lộ admin/admin ra mạng LAN)
set -euo pipefail
source "$(dirname "$0")/env.sh"

# Chưa đăng nhập lại sau khi thêm vào nhóm docker -> tự chạy lại qua `sg docker`
if ! docker info >/dev/null 2>&1 && id -nG "$USER" | grep -qw docker; then
  exec sg docker -c "bash '$0' $*"
fi

docker network inspect "$DOCKER_NET" >/dev/null 2>&1 || docker network create "$DOCKER_NET"

# ---- MySQL 5.7 với binary log (tham số mysqld giữ nguyên như README) ----
# Máy mới: kéo đúng bản image đã dùng trên laptop (theo digest) rồi gắn tên mysql:5.7-debian mà các script dùng
if ! docker image inspect mysql:5.7-debian >/dev/null 2>&1; then
  docker pull "mysql@$MYSQL_DIGEST"
  docker tag "mysql@$MYSQL_DIGEST" mysql:5.7-debian
fi
if ! docker container inspect "$MYSQL_CONT" >/dev/null 2>&1; then
  echo ">> Tạo container $MYSQL_CONT"
  docker run -d --name "$MYSQL_CONT" -e MYSQL_ROOT_PASSWORD=root --network "$DOCKER_NET" \
    -v "$MYSQL_VOLUME":/var/lib/mysql mysql:5.7-debian \
    mysqld --datadir=/var/lib/mysql --server-id=1 --log-bin=/var/lib/mysql/mysql-bin.log \
           --binlog-ignore-db=mysql --binlog-ignore-db=information_schema
fi
docker start "$MYSQL_CONT" >/dev/null
echo -n ">> Chờ MySQL sẵn sàng"
# Lần đầu, entrypoint chạy một server tạm không mở TCP; kết nối qua 127.0.0.1 chỉ thành công khi server thật đã lên
for i in $(seq 1 90); do
  docker exec "$MYSQL_CONT" mysql -h127.0.0.1 -uroot -proot -e 'SELECT 1' >/dev/null 2>&1 && break
  echo -n "."; sleep 2
done; echo
docker exec "$MYSQL_CONT" mysql -h127.0.0.1 -uroot -proot -e 'CREATE DATABASE IF NOT EXISTS kanboard;' 2>/dev/null
docker exec "$MYSQL_CONT" mysql -h127.0.0.1 -uroot -proot -e "SHOW VARIABLES LIKE 'log_bin';" 2>/dev/null

# Script đọc binlog: inputs_detection/c_insert.sh gọi /home/docker_log_convert.sh trong container,
# script đó ghi ra /home/data/log.txt -> thư mục /home/data phải có sẵn (README không nhắc).
docker cp "$EVO_ROOT/inputs_detection/docker_log_convert.sh" "$MYSQL_CONT":/home/
docker exec "$MYSQL_CONT" mkdir -p /home/data

# ---- Kanboard 1.2.22 + Xdebug coverage ----
if ! docker image inspect "$KANBOARD_IMAGE" >/dev/null 2>&1; then
  echo ">> Build image $KANBOARD_IMAGE (mất vài phút)"
  docker build -t "$KANBOARD_IMAGE" "$EVO_ROOT/experiments/kanboard"
fi
if ! docker container inspect "$KANBOARD_CONT" >/dev/null 2>&1; then
  echo ">> Tạo container $KANBOARD_CONT"
  docker run -d --name "$KANBOARD_CONT" -p 127.0.0.1:"$KANBOARD_PORT":80 --network "$DOCKER_NET" "$KANBOARD_IMAGE"
fi
docker start "$KANBOARD_CONT" >/dev/null

# config.php: DB_DRIVER=mysql, DB_USERNAME=root, DB_PASSWORD=root, DB_HOSTNAME=mysql-test (như README, đổi IP thành tên)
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

# ---- Kiểm tra: trang đăng nhập phải trả về form có #form-username (login.js dùng selector này) ----
echo -n ">> Chờ Kanboard"
for i in $(seq 1 30); do
  kanboard_up && { echo " OK"; break; }
  echo -n "."; sleep 2
done
kanboard_up \
  && echo "Kanboard chạy ở http://localhost:$KANBOARD_PORT/ (admin/admin)" \
  || { echo "Kanboard CHƯA lên, xem: docker logs $KANBOARD_CONT"; exit 1; }
docker exec "$MYSQL_CONT" mysql -h127.0.0.1 -uroot -proot -e 'SELECT COUNT(*) AS so_bang FROM information_schema.tables WHERE table_schema="kanboard";' 2>/dev/null
