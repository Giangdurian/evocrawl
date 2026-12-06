#!/usr/bin/env bash
# Bước 5: cấu hình EvoCrawl cho Kanboard. Không cần sudo.
# Cách dùng:  bash repro/05_config.sh [ITERATIONS]
#   ITERATIONS = số vòng 10 phút của monit.py. Chạy thử 30 phút: 3 (mặc định). Chạy thật 8 giờ: 48.
#   (monit.py gốc để 143 ~ 24 giờ.)
set -euo pipefail
source "$(dirname "$0")/env.sh"
cd "$EVO_ROOT"
N="${1:-3}"

# 1) URL đăng nhập Kanboard: bản gốc trỏ về máy của tác giả (evocrawl-test.csl.toronto.edu:8300)
sed -i -E "s#\"kanboard\": *\"[^\"]*\"#\"kanboard\":\"http://localhost:$KANBOARD_PORT/\"#" utils-evo/login_information.json
grep -n '"kanboard"' utils-evo/login_information.json
grep -nE '"(crawler|password)"' utils-evo/login_information.json   # phải là admin / admin

# 2) Thời lượng chạy
sed -i -E "s/^ITERATIONS=[0-9]+/ITERATIONS=$N/" crawl/monit.py
grep -n '^ITERATIONS=' crawl/monit.py

# 3) Thư mục dữ liệu cho bộ đọc binlog (README: mkdir inputs_detection/data)
mkdir -p inputs_detection/data

# 4) Cờ của cấu hình #1 (EvoCrawl đầy đủ): giữ nguyên Crawler.sh, chỉ in ra để đối chiếu
grep -nE '^\s*(INPUTS_DETECTION|TRACK_DEPENDENCY|MODE|BLIND)=' crawl/Crawler.sh
