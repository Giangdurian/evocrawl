"""Health check of a running crawl. Read only. campaign.py calls check() every 60 s;
by hand:  python3 -I repro/campaign_watch.py <run_dir>

Returns health = ok | warn | fatal, the fatal and warning items (each with a fixed key, so only new ones are
reported) and the main counters (latest snapshot row plus a few live checks).

FATAL (campaign.py stops the run and the campaign):
  - Kanboard or MySQL container not running; less than 5 GB disk free
  - EvoCrawl stopped before the planned end or not online after 15 min (snapshot.py anomaly.json)
  - EvoCrawl: no crawler process in 3 consecutive checks before the planned end
WARN:
  - disk < 15 GB; available RAM < 1.5 GB; swap > 1 GB
  - no snapshot row for 3 intervals
  - EvoCrawl: coverage file count flat for 30 min; no new ESM generation for 2 h; pm2 restarts;
    monit.py, binlog reader or Kafka gone; a_flag 'waiting' > 60 s; binlog round > 10 s
  - crawler still running 10 min past the planned end (campaign.py forces a stop after 15 min)
  - BlackWidow: process crashed before the deadline; HTTP 5xx increased
"""
import json, os, shutil, subprocess, sys, time

EVO_ROOT = os.environ.get("EVO_ROOT", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
K = os.environ.get("KANBOARD_CONT", "kanboard_ins")
M = os.environ.get("MYSQL_CONT", "mysql-test")
INTERVAL = int(os.environ.get("SNAPSHOT_INTERVAL", 300))
CRAWLER_PAT = r"^bash .*/crawl/(simCrawler|evoCrawler)\.sh$"


def load(p):
    try:
        with open(p) as f:
            return json.load(f)
    except Exception:
        return None


def jsonl(p):
    out = []
    try:
        with open(p) as f:
            for line in f:
                try:
                    out.append(json.loads(line))
                except Exception:
                    pass
    except Exception:
        pass
    return out


def alive(pat):
    return subprocess.run(["pgrep", "-f", "--", pat], capture_output=True).returncode == 0


def pid_alive(pidfile):
    try:
        os.kill(int(open(pidfile).read().strip()), 0)
        return True
    except Exception:
        return False


def running(cont):
    r = subprocess.run(["docker", "inspect", "-f", "{{.State.Running}}", cont], capture_output=True, text=True)
    return r.returncode == 0 and r.stdout.strip() == "true"


def g(d, *path):
    for k in path:
        if not isinstance(d, dict):
            return None
        d = d.get(k)
    return d


def at_or_before(rows, t):
    """Last snapshot row with time <= t."""
    best = None
    for r in rows:
        if r.get("t", 0) <= t:
            best = r
    return best


def flag_rounds(events, esm_started):
    """a_flag waiting -> done rounds, ignoring those before the first ESM page (as in runs.py)."""
    rounds, pend = [], None
    for e in events:
        if e.get("kind") != "flag" or e.get("t", 0) < esm_started:
            continue
        if e.get("status") == "waiting":
            pend = pend or e["t"]
        elif e.get("status") == "done" and pend:
            rounds.append(e["t"] - pend)
            pend = None
    return rounds, pend


def check(run, prev=None):
    prev = prev or {}
    meta = load(os.path.join(run, "run.json")) or {}
    crawler, config = meta.get("crawler"), meta.get("config")
    now = time.time()
    start = meta.get("start_epoch", now)
    planned_end = meta.get("planned_end_epoch") or meta.get("deadline_epoch") or now
    done = os.path.exists(os.path.join(run, "snapshot.done"))
    rows = jsonl(os.path.join(run, "snapshot.jsonl"))
    last = rows[-1] if rows else {}
    fatal, warn, m = [], [], {}

    def F(key, msg):
        fatal.append({"key": key, "msg": msg})

    def W(key, msg):
        warn.append({"key": key, "msg": msg})

    # ---- host and containers (live) ----
    for c in (K, M):
        if not running(c):
            F(f"container_{c}", f"container {c} is not running")
    free_gb = round(shutil.disk_usage(EVO_ROOT).free / 2**30, 1)
    mi = {}
    for line in open("/proc/meminfo"):
        k, v = line.split(":")
        mi[k] = int(v.split()[0]) // 1024
    m.update(disk_free_gb=free_gb, ram_avail_mb=mi["MemAvailable"], swap_used_mb=mi["SwapTotal"] - mi["SwapFree"],
             load1=float(open("/proc/loadavg").read().split()[0]))
    if free_gb < 5:
        F("disk_critical", f"disk free {free_gb} GB (< 5)")
    elif free_gb < 15:
        W("disk_low", f"disk free {free_gb} GB (< 15)")
    if m["ram_avail_mb"] < 1500:
        W("ram_low", f"available RAM {m['ram_avail_mb']} MB (< 1500)")
    if m["swap_used_mb"] > 1024:
        W("swap_used", f"swap used {m['swap_used_mb']} MB")

    # ---- snapshot ----
    snap = os.path.join(run, "snapshot.jsonl")
    age = now - (os.path.getmtime(snap) if os.path.exists(snap) else start)
    m["snapshot_age_s"] = round(age)
    if not done and age > 3 * INTERVAL + 60:
        W("snapshot_stale", f"no snapshot row for {round(age / 60)} min (snapshot.py dead?)")
    m.update(elapsed_min=round((now - start) / 60, 1), planned_min=round((planned_end - start) / 60, 1),
             snapshot_rows=len(rows), snapshot_done=done)
    srv = last.get("server", {}) if last else {}
    for k in ("cov_files", "requests", "posts", "logouts", "http_5xx", "binlog_bytes",
              "rows_projects", "rows_tasks", "rows_subtasks", "rows_comments"):
        m[k] = srv.get(k)
    if (m.get("http_5xx") or 0) > (g(prev, "metrics", "http_5xx") or 0) and prev:
        W("http_5xx", f"HTTP 5xx up to {m['http_5xx']}")

    # ---- snapshot.py anomaly.json ----
    an = load(os.path.join(run, "anomaly.json")) or []
    m["anomalies"] = [a.get("type") for a in an]
    for a in an:
        t = a.get("type")
        if t in ("evocrawl_stopped_early", "evocrawl_not_online_after_15min"):
            F(t, f"{t}: {json.dumps(a.get('detail'), ensure_ascii=False)[:300]}")
        elif t == "bw_process_exited_before_deadline":
            kind = g(a, "detail", "kind") or ""
            if "crash" in kind:
                W(f"bw_crash_{g(a, 'detail', 'proc')}", f"BW {g(a, 'detail', 'proc')} exited before the deadline: {kind}, "
                  f"exit_code {g(a, 'detail', 'exit_code')}")

    cr = last.get("crawler", {}) if last else {}
    if crawler == "evocrawl":
        crawling = alive(CRAWLER_PAT)
        m["crawling"] = crawling
        down = (prev.get("crawler_down", 0) + 1) if (not crawling and not done and now < planned_end - 120) else 0
        m["crawler_down"] = down
        if down >= 3 and now - start > 300:
            F("crawler_gone", "no simCrawler/evoCrawler process for 3 min before the planned end")
        if crawling and now > planned_end + 600:
            W("overtime", f"crawler still running {round((now - planned_end) / 60)} min past the planned end (monit.py dead?)")
        pm2 = cr.get("pm2") or {}
        m["pm2"] = {n: v.get("status") for n, v in pm2.items()}
        m["pm2_restarts"] = sum(v.get("restarts", 0) for v in pm2.values())
        if prev and m["pm2_restarts"] > (g(prev, "metrics", "pm2_restarts") or 0):
            W(f"pm2_restart_{m['pm2_restarts']}", f"pm2 restarts up to {m['pm2_restarts']} (monit.py restarted a hung crawler?)")
        for k in ("pm_explored", "pm_queue", "esm_gen", "esm_page", "esm_queue", "depmap_total", "fitness_max",
                  "ins_pm", "ins_esm", "flag"):
            m[k] = cr.get(k)
        # live check (the snapshot row can be 5 min old); skipped for 3 min while start_process.sh starts up
        if crawling and not done and now - start > 180:
            app = meta.get("app", "kanboard")
            for k, name, pat in (("monit", "monit.py", f"^python3 monit.py --APP {app}"),
                                 ("observer", "binlog reader", "^python3 extract_injected_inputs.py"),
                                 ("kafka", "Kafka", r"^[^ ]*java .*kafka\.Kafka")):
                if not alive(pat):
                    W(f"{k}_dead", f"{name} is not running")
        # coverage flat for 30 min
        old = at_or_before(rows, now - 1800)
        if old and not done and now - start > 2400 and g(old, "server", "cov_files") == m.get("cov_files"):
            W("cov_flat", f"coverage file count flat at {m.get('cov_files')} for 30 min")
        # no new ESM generation for 2 h
        gens = [(r["t"], g(r, "crawler", "esm_gen")) for r in rows if g(r, "crawler", "esm_gen") is not None]
        if gens and not done and now - start > 7200:
            changed = max((t for (t, v), (_, pv) in zip(gens[1:], gens[:-1]) if v != pv), default=gens[0][0])
            m["esm_gen_unchanged_min"] = round((now - changed) / 60)
            if now - changed > 7200:
                W("esm_stuck", f"ESM at generation {gens[-1][1]} for {m['esm_gen_unchanged_min']} min")
        # binlog rounds (R8)
        ev = jsonl(os.path.join(run, "events.jsonl"))
        esm0 = min((e["t"] for e in ev if e.get("kind") == "esm_page"), default=float("inf"))
        rounds, pend = flag_rounds(ev, esm0)
        m["r8_rounds"], m["r8_over10"] = len(rounds), sum(1 for d in rounds if d > 10)
        m["r8_max_s"] = round(max(rounds), 1) if rounds else None
        if prev and m["r8_over10"] > (g(prev, "metrics", "r8_over10") or 0):
            W(f"r8_slow_{m['r8_over10']}", f"binlog rounds > 10 s: {m['r8_over10']} (max {m['r8_max_s']} s)")
        if pend and now - pend > 60 and not done:
            W("flag_stuck", f"a_flag 'waiting' for {round(now - pend)} s (binlog reader slow or dead)")
    elif crawler == "blackwidow":
        pids = sorted(p for p in os.listdir(run) if p.startswith("p") and os.path.isfile(os.path.join(run, p, "pid")))
        alive_n = sum(pid_alive(os.path.join(run, p, "pid")) for p in pids)
        m.update(bw_procs=len(pids), bw_alive=alive_n, end_epoch=os.path.exists(os.path.join(run, "end_epoch")))
        for p in pids:
            m[f"{p}_steps"] = [g(cr, p, k) for k in ("edges_get", "edges_form", "edges_event")]
        if alive_n and now > planned_end + 600:
            W("overtime", f"BW still running {round((now - planned_end) / 60)} min past the deadline (bw_stop.sh failed?)")

    health = "fatal" if fatal else ("warn" if warn else "ok")
    return {"t": int(now), "time": time.strftime("%Y-%m-%d %H:%M:%S %Z"), "run": run, "crawler": crawler,
            "config": config, "health": health, "fatal": fatal, "warnings": warn, "metrics": m,
            "crawler_down": m.get("crawler_down", 0)}


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(1)
    print(json.dumps(check(os.path.realpath(sys.argv[1])), ensure_ascii=False, indent=1))
