"""Runs on another machine: reads the campaign state over ssh every --every seconds (read only) and exits when
something needs attention:
  CHANGED      campaign or entry status changed (entry finished or failed, paused, campaign finished)
  ALERT        new warn/fatal line in alerts.jsonl
  UNREACHABLE  ssh failed 3 times in a row
  REVIEW       --review seconds passed without any of the above
Prints the reason, a status summary and the new alerts.
Usage:  python3 -I repro/campaign_poll.py <name> [--host evoa] [--root evocrawl] [--every 600] [--review 7200]
"""
import argparse, json, subprocess, sys, time

ap = argparse.ArgumentParser()
ap.add_argument("name")
ap.add_argument("--host", default="evoa")
ap.add_argument("--root", default="evocrawl", help="evocrawl directory on the run machine (relative to home)")
ap.add_argument("--every", type=int, default=600)
ap.add_argument("--review", type=int, default=7200)
a = ap.parse_args()
d = f"{a.root}/campaign/{a.name}"
SEP = "@@@SEP@@@"


def fetch():
    cmd = (f"cat {d}/state.json 2>/dev/null; echo {SEP}; cat {d}/status.json 2>/dev/null; echo {SEP}; "
           f"cat {d}/alerts.jsonl 2>/dev/null; true")  # alerts.jsonl may not exist yet
    r = subprocess.run(["ssh", "-o", "ConnectTimeout=20", "-o", "BatchMode=yes", a.host, cmd],
                       capture_output=True, text=True, timeout=90, stdin=subprocess.DEVNULL)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip()[:200])
    st_raw, status_raw, alerts_raw = (r.stdout.split(SEP) + ["", "", ""])[:3]
    st = json.loads(st_raw) if st_raw.strip() else {}
    status = json.loads(status_raw) if status_raw.strip() else {}
    alerts = [json.loads(x) for x in alerts_raw.splitlines() if x.strip().startswith("{")]
    return st, status, alerts


def sig(st):
    # only entries that finished or failed and campaign status changes; starting/running/archiving are ignored
    return (st.get("status"), tuple(e.get("status") if e.get("status") in ("archived", "failed") else "-"
                                    for e in st.get("entries", [])))


def summary(st, status):
    m = status.get("metrics", {})
    ents = st.get("entries", [])
    cur = st.get("current")
    e = ents[cur] if isinstance(cur, int) and cur < len(ents) else {}
    lines = [f"campaign {st.get('name')}: {st.get('status')}"
             + (f" ({st.get('paused_reason')})" if st.get("paused_reason") else "")
             + f" | entry {cur + 1 if isinstance(cur, int) else '-'}/{len(ents)}: {e.get('config')} r{e.get('rep')} "
             f"{e.get('hours')} h, {e.get('status')}",
             f"health at {status.get('time')}: {status.get('health')} | "
             f"{m.get('elapsed_min')}/{m.get('planned_min')} min | coverage {m.get('cov_files')} | "
             f"requests {m.get('requests')} | POST {m.get('posts')} | disk {m.get('disk_free_gb')} GB | "
             f"RAM avail {m.get('ram_avail_mb')} MB | swap {m.get('swap_used_mb')} MB"]
    if status.get("crawler") == "evocrawl":
        lines.append(f"  PM {m.get('pm_explored')} pages (queue {m.get('pm_queue')}) | ESM gen {m.get('esm_gen')} "
                     f"| DepMap {m.get('depmap_total')} | fitness {m.get('fitness_max')} | markers PM/ESM "
                     f"{m.get('ins_pm')}/{m.get('ins_esm')} | R8 {m.get('r8_rounds')} rounds, >10s {m.get('r8_over10')} "
                     f"| pm2 restart {m.get('pm2_restarts')}")
    elif status.get("crawler") == "blackwidow":
        lines.append("  BW " + " ".join(f"{k}={v}" for k, v in m.items() if k.startswith(("bw_", "p1", "p2", "end"))))
    for w in status.get("warnings", []) + status.get("fatal", []):
        lines.append(f"  ! {w.get('msg')}")
    lines.append("  archive: " + ", ".join(f"{x['config']} r{x['rep']}: {x.get('archive', '-').rsplit('/', 1)[-1]}"
                                         for x in ents if x.get("archive")))
    return "\n".join(lines)


t0, fails, base_sig, base_n = time.time(), 0, None, None
while True:
    try:
        st, status, alerts = fetch()
        fails = 0
    except Exception as ex:
        fails += 1
        if fails >= 3:
            print(f"UNREACHABLE: ssh {a.host} failed 3 times: {ex}")
            sys.exit(3)
        time.sleep(a.every)
        continue
    if not st:
        print(f"CHANGED: no campaign/{a.name}/state.json on {a.host}")
        sys.exit(0)
    bad = [x for x in alerts if x.get("level") in ("warn", "fatal")]
    if base_sig is None:
        base_sig, base_n = sig(st), len(bad)
        if st.get("status") in ("paused", "failed", "done"):
            print(f"CHANGED: campaign is {st.get('status')}\n{summary(st, status)}")
            sys.exit(0)
    elif sig(st) != base_sig:
        new = [x for x in alerts if x["t"] >= t0]
        print("CHANGED\n" + summary(st, status) + "\nevents since start:\n"
              + "\n".join(f"  [{x['time']}] {x['level']}: {x['msg']}" for x in new[-15:]))
        sys.exit(0)
    elif len(bad) > base_n:
        print("ALERT\n" + summary(st, status) + "\nnew alerts:\n"
              + "\n".join(f"  [{x['time']}] {x['level']}: {x['msg']}" for x in bad[base_n:]))
        sys.exit(0)
    if time.time() - t0 >= a.review:
        print("REVIEW\n" + summary(st, status))
        sys.exit(0)
    time.sleep(a.every)
