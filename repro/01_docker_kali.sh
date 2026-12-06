#!/usr/bin/env bash
# Bước 1 (CHỈ cho laptop Kali): cài Docker từ kho của Kali. CẦN sudo.
# Máy cloud Ubuntu 22.04 (máy A): dùng 01_host_ubuntu.sh thay cho file này.
# Đã chạy 06/12/2026: giả lập trước cho thấy 10 gói mới, 0 gói bị nâng cấp.
set -euo pipefail

sudo apt-get update
apt-get install -s docker.io docker-buildx | grep -E '^[0-9]+ upgraded'   # xem trước: có nâng cấp gói nào không
sudo apt-get install -y docker.io docker-buildx
sudo systemctl enable --now docker
sudo usermod -aG docker "$USER"

echo "Xong. Đăng xuất rồi đăng nhập lại để nhóm 'docker' có hiệu lực."
echo "Trước khi đăng nhập lại, chạy tạm qua:  sg docker -c '<lệnh>'"
sg docker -c 'docker run --rm hello-world' | grep -m1 'Hello from Docker'
