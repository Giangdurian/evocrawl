#!/usr/bin/env bash
# Writes $BW_RUNS/config-<app>.json for the patched BlackWidow (read through BW_CONFIG).
# Values come from utils-evo/login_information.json, as for EvoCrawl:
#   start URL = login_information.json[<app>], account = "crawler" / "password",
#   blocked URL terms = heavy_pages + logout_keywords (substring match, as in check_url_keywords),
#   vulnerability detector disabled (paper, Section V.A).
# Usage:  bash repro/bw_config.sh [app]      (default $APP)
set -euo pipefail
source "$(dirname "$0")/env.sh"
app="${1:-$APP}"
mkdir -p "$BW_RUNS"
out="$BW_RUNS/config-$app.json"

python3 -I - "$EVO_ROOT/utils-evo/login_information.json" "$app" "$out" "$CHROME_DIR/chrome" "$BW_CHROME_ARGS" <<'EOF'
import json, sys
src, app, out, chrome, chrome_args = sys.argv[1:]
li = json.load(open(src))
terms = []
for t in li["heavy_pages"] + li["logout_keywords"]:
    if t not in terms:          # dedupe, keep order
        terms.append(t)
cfg = {
    "app": app,
    "start_url": li[app],
    "username": li["crawler"],
    "password": li["password"],
    "blacklisted_terms": terms,
    "disable_detector": True,
    "chrome_binary": chrome,
    "chrome_args": chrome_args.split(),
    "profile_in_workdir": True,
}
json.dump(cfg, open(out, "w"), indent=1, ensure_ascii=False)
print(f"Wrote {out}")
print(f"  start_url {cfg['start_url']} | user {cfg['username']} | {len(terms)} blocked terms | "
      f"detector disabled: {cfg['disable_detector']} | chrome_args {cfg['chrome_args']}")
EOF
