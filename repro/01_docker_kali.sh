#!/usr/bin/env bash
# Kali laptop only: Docker from the Kali repository (sudo). Ubuntu hosts use 01_host_ubuntu.sh.
set -euo pipefail

sudo apt-get update
apt-get install -s docker.io docker-buildx | grep -E '^[0-9]+ upgraded'   # dry run: shows whether packages get upgraded
sudo apt-get install -y docker.io docker-buildx
sudo systemctl enable --now docker
sudo usermod -aG docker "$USER"

echo "Done. Log out and back in for the docker group to apply."
echo "Until then, use:  sg docker -c '<command>'"
sg docker -c 'docker run --rm hello-world' | grep -m1 'Hello from Docker'
