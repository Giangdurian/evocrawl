#!/usr/bin/env bash
# Bước 3: cài các gói npm vào evocrawl/node_modules bằng Node 12. Không cần sudo.
# Danh sách theo README, thêm 2 gói README không ghi nhưng evolutionarycrawler.js import trực tiếp:
#   async (L17: import { seq } from 'async')  và  lodash (L18: import { round } from 'lodash').
# Theo README chúng "tình cờ" có nhờ pm2 cài cục bộ / TestCafe; ở đây pm2 cài global nên ghi rõ ra.
set -euo pipefail
source "$(dirname "$0")/env.sh"
cd "$EVO_ROOT"

[ "$(node -v 2>/dev/null)" = "v$NODE_VERSION" ] || { echo "Chưa có Node $NODE_VERSION: chạy repro/02_tools.sh trước"; exit 1; }

npm install --no-fund --no-audit \
  ./testcafe-current.tgz \
  kafkajs@1.14.0 \
  jsdom@19.0.0 \
  rrweb@2.0.0-alpha.1 \
  difflib \
  async@3 \
  lodash@4

# Ghi lại phiên bản thực tế đã cài (để cài y hệt trên cloud).
# Không có package.json nên npm 6 báo "extraneous" cho gói con và trả mã 1: bỏ qua, không phải lỗi.
# Bỏ dòng đầu (đường dẫn thư mục, khác nhau giữa các máy) để file chỉ đổi khi phiên bản gói đổi.
npm ls --depth=0 2>/dev/null | tail -n +2 | tee "$EVO_ROOT/repro/npm-versions.txt" || true

echo "== TestCafe thấy những trình duyệt nào (cần có 'chrome'):"
node node_modules/testcafe/bin/testcafe.js --list-browsers
