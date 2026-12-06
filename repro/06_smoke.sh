#!/usr/bin/env bash
# Bước 6: kiểm tra nhanh (~30 giây) trước khi chạy dài: TestCafe + Chrome headless đăng nhập được Kanboard.
# Cùng trình duyệt và cờ như crawl/simCrawler.sh, evoCrawler.sh.
set -euo pipefail
source "$(dirname "$0")/env.sh"
cd "$EVO_ROOT"

kanboard_up || { echo "Kanboard chưa chạy: chạy 04_mysql_kanboard.sh"; exit 1; }
KANBOARD_URL="http://localhost:$KANBOARD_PORT/" \
node node_modules/testcafe/bin/testcafe.js 'chrome --headless' repro/smoke/kanboard_login.js \
  -e -u --disable-multiple-windows -q --ajax-request-timeout 4000 --selector-timeout 2000
