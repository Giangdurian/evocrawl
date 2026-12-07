#!/usr/bin/env bash
# npm packages in evocrawl/node_modules (Node 12).
# async and lodash are not in the README but evolutionarycrawler.js imports them; the original setup
# gets them indirectly through a local pm2 install.
set -euo pipefail
source "$(dirname "$0")/env.sh"
cd "$EVO_ROOT"

[ "$(node -v 2>/dev/null)" = "v$NODE_VERSION" ] || { echo "Node $NODE_VERSION not found: run repro/02_tools.sh first"; exit 1; }

npm install --no-fund --no-audit \
  ./testcafe-current.tgz \
  kafkajs@1.14.0 \
  jsdom@19.0.0 \
  rrweb@2.0.0-alpha.1 \
  difflib \
  async@3 \
  lodash@4

# Record installed versions. Without package.json npm 6 exits 1 ("extraneous"); not an error.
# The first line (install path) is dropped so the file only changes when versions change.
npm ls --depth=0 2>/dev/null | tail -n +2 | tee "$EVO_ROOT/repro/npm-versions.txt" || true

echo "== Browsers found by TestCafe (needs 'chrome'):"
node node_modules/testcafe/bin/testcafe.js --list-browsers
