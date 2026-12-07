#!/usr/bin/env bash
# EvoCrawl configuration for Kanboard.
# Usage:  bash repro/05_config.sh [ITERATIONS]
#   ITERATIONS = number of 10-minute rounds in monit.py (default 3; the original value 143 is ~24 h).
set -euo pipefail
source "$(dirname "$0")/env.sh"
cd "$EVO_ROOT"
N="${1:-3}"

# Login URL (the original points to the authors' host)
sed -i -E "s#\"kanboard\": *\"[^\"]*\"#\"kanboard\":\"http://localhost:$KANBOARD_PORT/\"#" utils-evo/login_information.json
grep -n '"kanboard"' utils-evo/login_information.json
grep -nE '"(crawler|password)"' utils-evo/login_information.json   # expected: admin / admin

# Run length
sed -i -E "s/^ITERATIONS=[0-9]+/ITERATIONS=$N/" crawl/monit.py
grep -n '^ITERATIONS=' crawl/monit.py

# Data directory of the binlog reader
mkdir -p inputs_detection/data

# Crawler flags, printed for the record
grep -nE '^\s*(INPUTS_DETECTION|TRACK_DEPENDENCY|MODE|BLIND)=' crawl/Crawler.sh
