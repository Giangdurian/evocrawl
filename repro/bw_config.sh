#!/usr/bin/env bash
# Sinh file cấu hình cho BlackWidow đã vá: $BW_RUNS/config-<app>.json (bản vá đọc qua biến BW_CONFIG).
# Mọi giá trị lấy từ utils-evo/login_information.json, tức là GIỐNG EvoCrawl:
#   - URL bắt đầu    = login_information.json[<app>]
#   - tài khoản      = "crawler" / "password"  (EvoCrawl MODE=0 đăng nhập bằng đúng cặp này)
#   - từ khóa chặn   = heavy_pages + logout_keywords (so khớp chuỗi con, phân biệt hoa thường, như check_url_keywords)
#   - tắt bộ dò lỗ hổng (paper §V.A)
# Dùng:  bash repro/bw_config.sh [app]      (mặc định $APP)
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
    if t not in terms:          # bỏ trùng, giữ thứ tự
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
print(f"Đã ghi {out}")
print(f"  start_url {cfg['start_url']} | tài khoản {cfg['username']} | {len(terms)} từ khóa chặn | "
      f"tắt bộ dò: {cfg['disable_detector']} | chrome_args {cfg['chrome_args']}")
EOF
