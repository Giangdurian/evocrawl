#!/usr/bin/env bash
# Quick check (~30 s): TestCafe with headless Chrome can log in to Kanboard.
# Same browser and flags as crawl/simCrawler.sh and evoCrawler.sh.
set -euo pipefail
source "$(dirname "$0")/env.sh"
cd "$EVO_ROOT"

kanboard_up || { echo "Kanboard is not running: run 04_mysql_kanboard.sh"; exit 1; }
KANBOARD_URL="http://localhost:$KANBOARD_PORT/" \
node node_modules/testcafe/bin/testcafe.js 'chrome --headless' repro/smoke/kanboard_login.js \
  -e -u --disable-multiple-windows -q --ajax-request-timeout 4000 --selector-timeout 2000
