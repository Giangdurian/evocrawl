#!/usr/bin/env bash
# Bước 1 (máy cloud Ubuntu 22.04, ví dụ máy A trên Azure): chuẩn bị hệ thống. CẦN sudo. Chạy lại được nhiều lần.
#   1. tạm dừng tự cập nhật (apt-daily, apt-daily-upgrade, snap refresh) suốt đợt chạy: cập nhật tự động có thể
#      khởi động lại containerd/dockerd giữa lượt. Bật lại khi xong cả đợt:  bash repro/01_host_ubuntu.sh --resume-updates
#   2. apt full-upgrade một lần (không hỏi; giữ file cấu hình đang có, ví dụ cấu hình ssh của Azure)
#   3. công cụ (git curl unzip xz-utils rsync tmux python3) + thư viện hệ thống cho Chrome for Testing 131
#      (danh sách lấy từ file deb.deps trong gói Chrome; 02_tools.sh kiểm lại bằng ldd)
#   4. Docker của Ubuntu (docker.io, kèm docker-buildx nếu kho có), thêm user vào nhóm docker,
#      /etc/docker/daemon.json: live-restore (dockerd khởi động lại thì container vẫn chạy) + giới hạn log container
#   5. swap 4 GB (/swapfile), vm.swappiness=10: lưới an toàn chống bị giết vì hết RAM (máy 16 GB, không có swap)
# Giờ hệ thống giữ nguyên UTC (run.json ghi tz_offset, phần phân tích tự đổi giờ).
# Sau khi chạy: nếu script báo cần khởi động lại (kernel/thư viện mới) thì `sudo reboot`, rồi đăng nhập lại
# (để nhóm docker có hiệu lực) và chạy tiếp 02_tools.sh, 03_npm.sh, 04, 05, 06, bw_install.sh, bw_config.sh.
# Dùng:  bash repro/01_host_ubuntu.sh [--resume-updates]
set -euo pipefail

. /etc/os-release
[ "$ID" = ubuntu ] || { echo "Script này viết cho Ubuntu (máy này: $PRETTY_NAME)"; exit 1; }

if [ "${1:-}" = "--resume-updates" ]; then
  sudo systemctl enable --now apt-daily.timer apt-daily-upgrade.timer
  if command -v snap >/dev/null; then sudo snap refresh --unhold >/dev/null 2>&1 || true; fi
  systemctl list-timers 'apt-daily*' --no-pager
  echo "Đã bật lại tự cập nhật."
  exit 0
fi
[ "$VERSION_ID" = "22.04" ] || echo "!! Script viết và kiểm cho 22.04; máy này $VERSION_ID (24.04: tên gói libasound2t64, Chrome có thể cần --no-sandbox)"

# apt không hỏi gì; needrestart chỉ liệt kê dịch vụ cần khởi động lại (không tự làm); giữ file cấu hình cũ
APT=(sudo env DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l apt-get -y -q
     -o DPkg::Lock::Timeout=900 -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold)

echo ">> 1. Tạm dừng tự cập nhật trong suốt đợt chạy"
sudo systemctl disable --now apt-daily.timer apt-daily-upgrade.timer
if command -v snap >/dev/null; then sudo snap refresh --hold >/dev/null 2>&1 || true; fi

echo ">> 2. apt full-upgrade (một lần, trước khi chạy)"
"${APT[@]}" update
"${APT[@]}" full-upgrade

echo ">> 3. Công cụ + thư viện cho Chrome for Testing"
"${APT[@]}" install git curl unzip xz-utils rsync tmux python3 \
  ca-certificates fonts-liberation libasound2 libatk-bridge2.0-0 libatk1.0-0 libatspi2.0-0 libcairo2 libcups2 \
  libcurl4 libdbus-1-3 libdrm2 libexpat1 libgbm1 libglib2.0-0 libgtk-3-0 libnspr4 libnss3 libpango-1.0-0 \
  libudev1 libvulkan1 libx11-6 libxcb1 libxcomposite1 libxdamage1 libxext6 libxfixes3 libxkbcommon0 libxrandr2 \
  wget xdg-utils

echo ">> 4. Docker"
pkgs=(docker.io)
[ -n "$(apt-cache policy docker-buildx 2>/dev/null | awk '/Candidate:/{print $2}' | grep -v none)" ] && pkgs+=(docker-buildx)
"${APT[@]}" install "${pkgs[@]}"
want='{"live-restore": true, "log-driver": "json-file", "log-opts": {"max-size": "50m", "max-file": "3"}}'
if [ "$(cat /etc/docker/daemon.json 2>/dev/null)" != "$want" ]; then
  [ -s /etc/docker/daemon.json ] && sudo cp /etc/docker/daemon.json "/etc/docker/daemon.json.bak.$(date +%s)"
  sudo mkdir -p /etc/docker
  echo "$want" | sudo tee /etc/docker/daemon.json >/dev/null
  sudo systemctl restart docker
fi
sudo systemctl enable --now docker >/dev/null 2>&1
id -nG "$USER" | grep -qw docker || sudo usermod -aG docker "$USER"

echo ">> 5. Swap 4 GB"
if [ -z "$(swapon --show=NAME --noheadings)" ]; then
  sudo fallocate -l 4G /swapfile
  sudo chmod 600 /swapfile
  sudo mkswap /swapfile >/dev/null
  sudo swapon /swapfile
fi
grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null
echo 'vm.swappiness=10' | sudo tee /etc/sysctl.d/99-evocrawl.conf >/dev/null
sudo sysctl -q -p /etc/sysctl.d/99-evocrawl.conf

echo "== Kết quả"
echo "os       $PRETTY_NAME, kernel $(uname -r), giờ $(date +%Z)"
echo "docker   $(sudo docker version -f '{{.Server.Version}}') | buildx: $(sudo docker buildx version 2>/dev/null | head -1 || echo không)"
echo "         daemon.json: $(cat /etc/docker/daemon.json)"
echo "swap     $(swapon --show=NAME,SIZE --noheadings | tr -s ' ') | swappiness $(cat /proc/sys/vm/swappiness)"
echo "tự cập nhật: apt-daily $(systemctl is-enabled apt-daily.timer 2>/dev/null), apt-daily-upgrade $(systemctl is-enabled apt-daily-upgrade.timer 2>/dev/null)"
if [ -f /var/run/reboot-required ]; then
  echo "!! CẦN KHỞI ĐỘNG LẠI: $(tr '\n' ' ' < /var/run/reboot-required.pkgs 2>/dev/null)"
fi
id -nG | grep -qw docker || echo "Đăng xuất rồi đăng nhập lại (hoặc khởi động lại) để nhóm 'docker' có hiệu lực."
