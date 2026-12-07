#!/usr/bin/env bash
# One-screen status of an EvoCrawl run.
# Usage:  bash repro/status.sh      (or: watch -n 60 bash repro/status.sh)
set -uo pipefail
source "$(dirname "$0")/env.sh"
cd "$EVO_ROOT"

echo "== $(date '+%Y-%m-%d %H:%M:%S')   ITERATIONS=$(grep -oP '^ITERATIONS=\K[0-9]+' crawl/monit.py) (x10 min)"

# ---- Processes ----
# `pm2 jlist` starts a new daemon if none is running, so only call it when one is
tmp=$(mktemp); pgrep -f "^PM2 v[0-9.]+: God Daemon" >/dev/null && pm2 jlist >"$tmp" 2>/dev/null
python3 -I - "$tmp" <<'EOF'
import json, sys, time, subprocess
try: procs = json.load(open(sys.argv[1]))
except Exception: procs = []
if not procs: print("pm2  : (no processes)")
# pm2 only measures the bash wrapper; sum RSS over the whole tree (TestCafe node + Chrome)
kids, rss = {}, {}
for line in subprocess.run(["ps", "-eo", "pid=,ppid=,rss="], capture_output=True, text=True).stdout.split("\n"):
    if line.strip():
        pid, ppid, r = map(int, line.split())
        kids.setdefault(ppid, []).append(pid); rss[pid] = r
def tree_rss(pid):
    return rss.get(pid, 0) + sum(tree_rss(c) for c in kids.get(pid, []))
for p in procs:
    e = p["pm2_env"]; up = (time.time()*1000 - e.get("pm_uptime", 0)) / 60000
    pid = p.get("pid", 0)   # stopped processes have pid 0, whose tree is the whole machine
    ram = f"{tree_rss(pid)/1024:6.0f} MB" if pid and e["status"] == "online" else "     -"
    print(f"pm2  : {p['name']:<15} {e['status']:<8} restart={e.get('restart_time', 0):<3} "
          f"uptime={up:5.1f} min  tree RAM={ram}")
EOF
rm -f "$tmp"
echo "screen: $(screen -ls 2>/dev/null | grep -oE 'pts-[a-z-]+' | tr '\n' ' ')"

# ---- Crawler state (files in data/$APP) ----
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
print(f"PM   : {lines('sim_exploredpages.txt')} pages visited | queue {len(q['_heap']) if q else '?'} | "
      f"at {sc.get('page','?') if sc else '?'}")

pq, gen, vis = load("pqueue.json"), load("next_gen.json"), load("visitedpages.json")
dep, pop = load("dependantelements.json") or {}, load("new_seq_population.json") or []
cur = pq["_heap"][0]["key"] if pq and pq["_heap"] else "(queue empty)"
fs = [s.get("fs") for s in pop if isinstance(s, dict) and isinstance(s.get("fs"), (int, float))]
print(f"ESM  : generation {gen} | page {cur}")
print(f"       queue {len(pq['_heap']) if pq else '?'} | known pages {len(vis) if vis else 0} | "
      f"DepMap {len(dep)} revealing -> {sum(len(v) for v in dep.values())} revealed elements | "
      f"population fitness: max {max(fs) if fs else '-'}, {len(fs)} sequences")

ins = load("insertions.json", I) or {}
pre = app[:2]
print(f"DB   : marker values found in DB: PM (s{pre}) {len(ins.get('s'+pre, []))} | ESM (e{pre}) {len(ins.get('e'+pre, []))}")
EOF

# ---- Server side (shared with BlackWidow) ----
bash "$(dirname "$0")/server_metrics.sh"
