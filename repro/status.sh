#!/usr/bin/env bash
# In tóm tắt trạng thái lượt chạy trên một màn hình (KE_HOACH_TAI_HIEN.md mục 11).
# Dùng:  bash repro/status.sh           hoặc theo dõi liên tục:  watch -n 60 bash repro/status.sh
set -uo pipefail
source "$(dirname "$0")/env.sh"
cd "$EVO_ROOT"

echo "== $(date '+%Y-%m-%d %H:%M:%S')   ITERATIONS=$(grep -oP '^ITERATIONS=\K[0-9]+' crawl/monit.py) (x10 phút)"

# ---- Tiến trình ----
# `pm2 jlist` tự bật pm2 daemon mới nếu chưa có -> chỉ gọi khi daemon đang chạy
tmp=$(mktemp); pgrep -f "^PM2 v[0-9.]+: God Daemon" >/dev/null && pm2 jlist >"$tmp" 2>/dev/null
python3 -I - "$tmp" <<'EOF'
import json, sys, time, subprocess
try: procs = json.load(open(sys.argv[1]))
except Exception: procs = []
if not procs: print("pm2  : (không có tiến trình)")
# pm2 chỉ đo vỏ bash (simCrawler.sh/evoCrawler.sh); cộng RSS cả cây con (node TestCafe + Chrome)
kids, rss = {}, {}
for line in subprocess.run(["ps", "-eo", "pid=,ppid=,rss="], capture_output=True, text=True).stdout.split("\n"):
    if line.strip():
        pid, ppid, r = map(int, line.split())
        kids.setdefault(ppid, []).append(pid); rss[pid] = r
def tree_rss(pid):
    return rss.get(pid, 0) + sum(tree_rss(c) for c in kids.get(pid, []))
for p in procs:
    e = p["pm2_env"]; up = (time.time()*1000 - e.get("pm_uptime", 0)) / 60000
    pid = p.get("pid", 0)   # tiến trình đã dừng có pid 0: không cộng RAM (cây của pid 0 là cả máy)
    ram = f"{tree_rss(pid)/1024:6.0f} MB" if pid and e["status"] == "online" else "     -"
    print(f"pm2  : {p['name']:<15} {e['status']:<8} restart={e.get('restart_time', 0):<3} "
          f"uptime={up:5.1f} phút  RAM cả cây={ram}")
EOF
rm -f "$tmp"
echo "screen: $(screen -ls 2>/dev/null | grep -oE 'pts-[a-z-]+' | tr '\n' ' ')"

# ---- Trạng thái crawler (đọc file trong data/$APP) ----
python3 -I - "data/$APP" "inputs_detection/data" "$APP" <<'EOF'
import json, os, sys
D, I, app = sys.argv[1], sys.argv[2], sys.argv[3]
def load(name, folder=D):
    try:
        with open(os.path.join(folder, "a_" + name)) as f: return json.load(f)
    except Exception: return None
def lines(name):
    try: return sum(1 for _ in open(os.path.join(D, "a_" + name)))
    except Exception: return 0

q, sc = load("queue.json"), load("sim_crawler_cache.json")
print(f"PM   : đã thăm {lines('sim_exploredpages.txt')} trang | hàng đợi {len(q['_heap']) if q else '?'} | "
      f"đang ở {sc.get('page','?') if sc else '?'}")

pq, gen, vis = load("pqueue.json"), load("next_gen.json"), load("visitedpages.json")
dep, pop = load("dependantelements.json") or {}, load("new_seq_population.json") or []
cur = pq["_heap"][0]["key"] if pq and pq["_heap"] else "(hàng đợi rỗng)"
fs = [s.get("fs") for s in pop if isinstance(s, dict) and isinstance(s.get("fs"), (int, float))]
print(f"ESM  : thế hệ {gen} | trang đang xử lý {cur}")
print(f"       hàng đợi {len(pq['_heap']) if pq else '?'} | trang đã biết {len(vis) if vis else 0} | "
      f"DepMap {len(dep)} phần tử gây lộ -> {sum(len(v) for v in dep.values())} phần tử | "
      f"fitness quần thể: max {max(fs) if fs else '-'}, {len(fs)} chuỗi")

ins = load("insertions.json", I) or {}
pre = app[:2]
print(f"DB   : giá trị đánh dấu đã vào DB: PM (s{pre}) {len(ins.get('s'+pre, []))} | ESM (e{pre}) {len(ins.get('e'+pre, []))}")
EOF

# ---- Phía server (dùng chung với BlackWidow) ----
bash "$(dirname "$0")/server_metrics.sh"
