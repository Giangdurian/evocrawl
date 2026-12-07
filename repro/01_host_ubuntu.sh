#!/usr/bin/env bash
# Host setup for Ubuntu 22.04 (sudo, safe to re-run):
#   1. pause automatic updates (apt-daily timers, snap refresh), which can restart containerd/dockerd mid-run;
#      re-enable afterwards with --resume-updates
#   2. one non-interactive apt full-upgrade, keeping existing config files
#   3. tools and the libraries Chrome for Testing 131 needs (from its deb.deps; 02_tools.sh checks with ldd)
#   4. docker.io (+ docker-buildx if available), docker group, daemon.json with live-restore and log limits
#   5. 4 GB swap with vm.swappiness=10, as a guard against the OOM killer
# The timezone stays UTC (run.json records tz_offset). Reboot if asked, log in again, then run 02_tools.sh onwards.
# Usage:  bash repro/01_host_ubuntu.sh [--resume-updates]
set -euo pipefail

. /etc/os-release
[ "$ID" = ubuntu ] || { echo "This script is for Ubuntu (this host: $PRETTY_NAME)"; exit 1; }

if [ "${1:-}" = "--resume-updates" ]; then
  sudo systemctl enable --now apt-daily.timer apt-daily-upgrade.timer
  if command -v snap >/dev/null; then sudo snap refresh --unhold >/dev/null 2>&1 || true; fi
  systemctl list-timers 'apt-daily*' --no-pager
  echo "Automatic updates re-enabled."
  exit 0
fi
[ "$VERSION_ID" = "22.04" ] || echo "!! Tested on 22.04; this host is $VERSION_ID (24.04: package libasound2t64, Chrome may need --no-sandbox)"

# Non-interactive apt; needrestart only lists services; existing config files are kept
APT=(sudo env DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l apt-get -y -q
     -o DPkg::Lock::Timeout=900 -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold)

echo ">> 1. Pausing automatic updates"
sudo systemctl disable --now apt-daily.timer apt-daily-upgrade.timer
if command -v snap >/dev/null; then sudo snap refresh --hold >/dev/null 2>&1 || true; fi

echo ">> 2. apt full-upgrade"
"${APT[@]}" update
"${APT[@]}" full-upgrade

echo ">> 3. Tools and Chrome for Testing libraries"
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

echo "== Result"
echo "os       $PRETTY_NAME, kernel $(uname -r), timezone $(date +%Z)"
echo "docker   $(sudo docker version -f '{{.Server.Version}}') | buildx: $(sudo docker buildx version 2>/dev/null | head -1 || echo none)"
echo "         daemon.json: $(cat /etc/docker/daemon.json)"
echo "swap     $(swapon --show=NAME,SIZE --noheadings | tr -s ' ') | swappiness $(cat /proc/sys/vm/swappiness)"
echo "auto updates: apt-daily $(systemctl is-enabled apt-daily.timer 2>/dev/null), apt-daily-upgrade $(systemctl is-enabled apt-daily-upgrade.timer 2>/dev/null)"
if [ -f /var/run/reboot-required ]; then
  echo "!! REBOOT REQUIRED: $(tr '\n' ' ' < /var/run/reboot-required.pkgs 2>/dev/null)"
fi
id -nG | grep -qw docker || echo "Log out and back in (or reboot) for the docker group to apply."
