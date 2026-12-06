"""Snapshot nền cho một lượt chạy (kế hoạch 5.3 bước 2; mục 6.0 R7, R10). Chỉ đọc, không đụng crawler.

Mỗi --interval giây (mặc định $SNAPSHOT_INTERVAL = 300) ghi 1 dòng vào <lượt>/snapshot.jsonl (đầy đủ) và
<lượt>/snapshot.csv (các cột chính):
  - phía server: số file coverage + dung lượng, binlog (số file, byte), số bản ghi DB, access log (request, POST,
    logout, 5xx), RAM/CPU của 2 container;
  - máy: RAM dùng/còn, CPU trung bình cả máy trong khoảng vừa qua, load, ổ đĩa còn trống;
  - EvoCrawl: trạng thái pm2 (online/restart/RAM/CPU cả cây), monit.py/bộ đọc binlog/Kafka còn sống không,
    PM (trang đã thăm, hàng đợi, trang đang ở), ESM (thế hệ, trang đang xử lý, hàng đợi, DepMap, fitness),
    giá trị đánh dấu đã vào DB, trạng thái a_flag.json;
  - BlackWidow: mỗi tiến trình còn sống không, RAM/CPU, số bước get/form/event, URL GET khác nhau, lỗi,
    cạnh còn lại trong đồ thị (đọc log qua repro/bw/bw_status.py, file trạng thái riêng .snapshot_state.json).

Tự kết thúc (ghi snapshot.done):
  - có file <lượt>/snapshot.stop (stop.sh tạo);
  - EvoCrawl: pm2 đã từng online rồi không còn tiến trình nào online (kiểm 2 lần cách 20 giây; monit.py dừng crawler
    bằng `pm2 stop` sau ITERATIONS x 10 phút) -> ghi crawlers_stopped_epoch;
  - BlackWidow: có file end_epoch (bw_stop.sh ghi sau khi tắt hẳn).
Ghi <lượt>/anomaly.json (không tự chuyển lượt, lịch 12 giờ giữ nguyên):
  - EvoCrawl dừng trước giờ dự kiến (start + ITERATIONS x 600 giây) hoặc 15 phút vẫn chưa online;
  - tiến trình BlackWidow thoát trước khi bw_stop.sh yêu cầu dừng: "tự kết thúc" nếu có graph_mathematica.txt và
    mã thoát 0 (BW hết việc), ngược lại "crash" (kèm vài dòng cuối stdout.log).
Dùng:  python3 -I repro/snapshot.py <thư_mục_lượt> [--interval 300] [--once]
"""
import argparse, csv, datetime, json, os, re, shutil, subprocess, sys, time, traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "bw"))
import bw_status  # noqa: E402  (mã của repro, không phải mã tải về)

EVO_ROOT = os.environ.get("EVO_ROOT", os.path.dirname(HERE))
K = os.environ.get("KANBOARD_CONT", "kanboard_ins")
M = os.environ.get("MYSQL_CONT", "mysql-test")
ROW_TABLES = {"kanboard": ["projects", "tasks", "subtasks", "comments", "users"],
              "wordpress": ["wp_posts", "wp_comments", "wp_users", "wp_terms"]}

_USE_SG = None


def sh(cmd, timeout=120):
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return r.stdout.strip() if r.returncode == 0 else None


def dk(*args, timeout=120):
    """docker, kể cả khi phiên hiện tại chưa nhận nhóm docker (khi đó đi qua sg docker)."""
    global _USE_SG
    if _USE_SG is None:
        _USE_SG = subprocess.run(["docker", "info"], capture_output=True).returncode != 0
    if _USE_SG:
        import shlex
        return sh(["sg", "docker", "-c", "docker " + " ".join(shlex.quote(a) for a in args)], timeout)
    return sh(["docker", *args], timeout)


def num(s):
    try:
        return int(s)
    except Exception:
        try:
            return float(s)
        except Exception:
            return None


# ---------------------------------------------------------------- phía server + máy
def server(app):
    out = {}
    cov = dk("exec", K, "sh", "-c", "d=/var/www/codecoverage/coverages; "
             "find $d -maxdepth 1 -type f | wc -l; du -sb $d | cut -f1")
    if cov:
        p = cov.split()
        out["cov_files"], out["cov_bytes"] = num(p[0]), num(p[1]) if len(p) > 1 else None
    b = dk("exec", M, "sh", "-c", "ls /var/lib/mysql/mysql-bin.0* | wc -l; du -cb /var/lib/mysql/mysql-bin.0* | tail -1 | cut -f1")
    if b:
        p = b.split()
        out["binlog_files"], out["binlog_bytes"] = num(p[0]), num(p[1]) if len(p) > 1 else None
    db = os.environ.get("APP_DB", app)
    tables = ROW_TABLES.get(app, [])
    if tables:
        q = "SELECT " + ",".join(f"(SELECT COUNT(*) FROM `{db}`.`{t}`)" for t in tables)
        r = dk("exec", M, "mysql", "-h127.0.0.1", "-uroot", "-proot", "-N", "-e", q)
        if r:
            for t, v in zip(tables, r.split()):
                out["rows_" + t] = num(v)
    acc = dk("exec", K, "awk", '{n++} $6=="\\"POST"{p++} $7 ~ /action=logout/{l++} $9 >= 500{e++} '
             'END{printf "%d %d %d %d", n, p, l, e}', "/var/log/apache2/access.log")
    if acc:
        out["requests"], out["posts"], out["logouts"], out["http_5xx"] = map(num, acc.split())
    st = dk("stats", "--no-stream", "--format", "{{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}", K, M, timeout=60)
    if st:
        for line in st.splitlines():
            name, cpu, mem = line.split("\t")
            key = "kb" if name == K else "db"
            out[f"{key}_cpu_pct"] = num(cpu.rstrip("%"))
            m = re.match(r"([\d.]+)(\w+)", mem)
            if m:
                f = {"B": 1 / 2**20, "KiB": 1 / 1024, "MiB": 1, "GiB": 1024}.get(m.group(2), None)
                out[f"{key}_mem_mb"] = round(float(m.group(1)) * f) if f else None
    return out


class Machine:
    def __init__(self):
        self.prev = self._cpu()

    @staticmethod
    def _cpu():
        f = open("/proc/stat").readline().split()[1:]
        v = list(map(int, f))
        idle = v[3] + (v[4] if len(v) > 4 else 0)
        return sum(v), idle

    def sample(self):
        mi = {}
        for line in open("/proc/meminfo"):
            k, v = line.split(":")
            mi[k] = int(v.split()[0]) // 1024
        tot, idle = self._cpu()
        dt, di = tot - self.prev[0], idle - self.prev[1]
        self.prev = (tot, idle)
        du = shutil.disk_usage(EVO_ROOT)
        return {"ram_total_mb": mi["MemTotal"], "ram_used_mb": mi["MemTotal"] - mi["MemAvailable"],
                "ram_avail_mb": mi["MemAvailable"], "swap_used_mb": mi["SwapTotal"] - mi["SwapFree"],
                "cpu_pct_avg": round(100 * (1 - di / dt), 1) if dt > 0 else None,
                "load1": float(open("/proc/loadavg").read().split()[0]),
                "disk_free_gb": round(du.free / 2**30, 1)}


# ---------------------------------------------------------------- EvoCrawl
def _load(path):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return None


def _lines(path):
    try:
        with open(path, "rb") as f:
            return sum(1 for _ in f)
    except Exception:
        return None


PM2_PAT = r"^PM2 v[0-9.]+: God Daemon"   # neo đầu dòng lệnh: không khớp nhầm shell có chữ "God Daemon"
CRAWLER_PAT = r"^bash .*/crawl/(simCrawler|evoCrawler)\.sh$"   # vỏ bash mà pm2 chạy cho PM / ESM


def alive(pattern):
    return subprocess.run(["pgrep", "-f", "--", pattern], capture_output=True).returncode == 0


def evocrawl(app):
    out = {"pm2": {}}
    if alive(PM2_PAT):        # không gọi `pm2 jlist` khi không có daemon: lệnh đó tự bật daemon mới
        raw = sh(["pm2", "jlist"], timeout=60)
        try:
            procs = json.loads(raw) if raw else []
        except Exception:
            procs = []
        kids, rss = bw_status.proc_table()
        trees = {}
        for p in procs:
            e = p["pm2_env"]
            pid = p.get("pid") or 0
            on = e.get("status") == "online" and pid
            trees[p["name"]] = bw_status.tree(pid, kids) if on else []
            out["pm2"][p["name"]] = {"status": e.get("status"), "restarts": e.get("restart_time", 0),
                                     "pid": pid, "rss_mb": round(sum(rss.get(x, 0) for x in trees[p["name"]]) / 1024)}
        t0 = {n: bw_status.ticks(ps) for n, ps in trees.items()}
        time.sleep(1)
        hz = os.sysconf("SC_CLK_TCK")
        for n, ps in trees.items():
            out["pm2"][n]["cpu_pct"] = round((bw_status.ticks(ps) - t0[n]) * 100 / hz)
    out["daemon"] = alive(PM2_PAT)
    out["monit"] = alive(f"^python3 monit.py --APP {app}")
    out["observer"] = alive("^python3 extract_injected_inputs.py")
    out["kafka"] = alive(r"^[^ ]*java .*kafka\.Kafka")
    out["zookeeper"] = alive("^[^ ]*java .*QuorumPeerMain")

    D = os.path.join(EVO_ROOT, "data", app)
    q, sc = _load(f"{D}/a_queue.json"), _load(f"{D}/a_sim_crawler_cache.json")
    out["pm_explored"] = _lines(f"{D}/a_sim_exploredpages.txt")
    out["pm_queue"] = len(q["_heap"]) if q else None
    out["pm_page"] = sc.get("page") if sc else None
    pq, ec = _load(f"{D}/a_pqueue.json"), _load(f"{D}/a_ev_crawler_cache.json")
    out["esm_gen"] = _load(f"{D}/a_next_gen.json")
    out["esm_page"] = (pq["_heap"][0]["key"] if pq["_heap"] else "") if pq else None
    out["esm_queue"] = len(pq["_heap"]) if pq else None
    out["esm_stat"] = ec.get("stat") if ec else None
    vis, exp = _load(f"{D}/a_visitedpages.json"), _load(f"{D}/a_ev_exploredpages.json")
    out["esm_known_pages"] = len(vis) if vis else None
    out["esm_done_pages"] = len(exp) if isinstance(exp, list) else None
    dep = _load(f"{D}/a_dependantelements.json")
    if isinstance(dep, dict):
        out["depmap_keys"] = len(dep)
        out["depmap_total"] = sum(len(v) for v in dep.values() if isinstance(v, list))
    pop = _load(f"{D}/a_new_seq_population.json")
    fs = [s.get("fs") for s in pop if isinstance(s, dict) and isinstance(s.get("fs"), (int, float))] if isinstance(pop, list) else []
    out["fitness_max"] = max(fs) if fs else None
    out["fitness_n"] = len(fs)
    I = os.path.join(EVO_ROOT, "inputs_detection", "data")
    ins = _load(f"{I}/a_insertions.json") or {}
    pre = app[:2]
    out["ins_pm"], out["ins_esm"] = len(ins.get("s" + pre, [])), len(ins.get("e" + pre, []))
    fl = _load(f"{I}/a_flag.json")
    out["flag"] = fl.get("status") if isinstance(fl, dict) else None
    return out


# ---------------------------------------------------------------- BlackWidow
def blackwidow(run):
    meta, procs = bw_status.collect(run, ".snapshot_state.json")
    out = {}
    for p in procs:
        lg = p["log"] or {}
        e = lg.get("edges", {})
        todo = p.get("todo") or (None, None, None)
        out[p["name"]] = {"alive": p["alive"], "rss_mb": round(p["rss_mb"]), "cpu_pct": round(p["cpu_pct"]),
                          "flag": p["flag"], "edges_get": e.get("get", 0), "edges_form": e.get("form", 0),
                          "edges_event": e.get("event", 0), "distinct_get": len(lg.get("get_urls", [])),
                          "logins": lg.get("logins", 0), "errors": lg.get("errors", 0), "toplevel": lg.get("toplevel", 0),
                          "edges_left": p.get("edges_left"), "todo_get": todo[0], "todo_form": todo[1],
                          "todo_event": todo[2], "log_bytes": lg.get("log_bytes", 0), "last_ts": lg.get("last_ts"),
                          "exit_code": p.get("exit_code"), "graph_written": p.get("graph_written")}
    return out


# ---------------------------------------------------------------- ghi ra
EVO_COLS = ["pm2.aSC_{app}.status", "pm2.aSC_{app}.restarts", "pm2.aSC_{app}.rss_mb", "pm2.aSC_{app}.cpu_pct",
            "pm2.aEC2_{app}.status", "pm2.aEC2_{app}.restarts", "pm2.aEC2_{app}.rss_mb", "pm2.aEC2_{app}.cpu_pct",
            "monit", "observer", "kafka", "pm_explored", "pm_queue", "pm_page", "esm_gen", "esm_page", "esm_queue",
            "esm_stat", "esm_known_pages", "esm_done_pages", "depmap_keys", "depmap_total", "fitness_max", "fitness_n",
            "ins_pm", "ins_esm", "flag"]
BW_COLS = ["alive", "rss_mb", "cpu_pct", "edges_get", "edges_form", "edges_event", "distinct_get", "logins",
           "errors", "toplevel", "edges_left", "todo_get", "todo_form", "todo_event", "log_bytes", "exit_code"]
SRV_COLS = ["cov_files", "cov_bytes", "binlog_files", "binlog_bytes", "requests", "posts", "logouts", "http_5xx",
            "kb_cpu_pct", "kb_mem_mb", "db_cpu_pct", "db_mem_mb"]
MAC_COLS = ["ram_used_mb", "ram_avail_mb", "swap_used_mb", "cpu_pct_avg", "load1", "disk_free_gb"]


def get(d, path):
    for k in path.split("."):
        if not isinstance(d, dict):
            return None
        d = d.get(k)
    return d


def columns(meta):
    app = meta["app"]
    cols = ["t", "time_local", "elapsed_min"] + [f"server.{c}" for c in SRV_COLS] + [f"machine.{c}" for c in MAC_COLS]
    if app in ROW_TABLES:
        cols[3:3] = [f"server.rows_{t}" for t in ROW_TABLES[app]]
    if meta["crawler"] == "evocrawl":
        cols += ["crawler." + c.format(app=app) for c in EVO_COLS]
    else:
        for i in range(1, int(meta.get("nproc", 2)) + 1):
            cols += [f"crawler.p{i}.{c}" for c in BW_COLS]
    return cols


def add_anomaly(run, kind, detail):
    path = os.path.join(run, "anomaly.json")
    items = _load(path) or []
    now = time.time()
    items.append({"t": int(now), "time_local": datetime.datetime.fromtimestamp(now).astimezone().isoformat(timespec="seconds"),
                  "type": kind, "detail": detail})
    with open(path + ".tmp", "w") as f:
        json.dump(items, f, indent=1, ensure_ascii=False)
    os.replace(path + ".tmp", path)
    print(f"{time.strftime('%F %T')} BẤT THƯỜNG {kind}: {detail}", flush=True)


def tail(path, n=8):
    try:
        with open(path, "rb") as f:
            f.seek(0, 2); f.seek(max(0, f.tell() - 20000))
            return f.read().decode("utf-8", "replace").splitlines()[-n:]
    except Exception:
        return []


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("run")
    ap.add_argument("--interval", type=int, default=int(os.environ.get("SNAPSHOT_INTERVAL", 300)))
    ap.add_argument("--once", action="store_true", help="ghi 1 dòng rồi thoát (thử)")
    args = ap.parse_args()
    run = os.path.realpath(args.run)
    meta = json.load(open(os.path.join(run, "run.json")))
    app, crawler = meta["app"], meta["crawler"]
    cols = columns(meta)
    csv_path, jl_path = os.path.join(run, "snapshot.csv"), os.path.join(run, "snapshot.jsonl")
    new_csv = not os.path.exists(csv_path)
    fcsv = open(csv_path, "a", newline="")
    w = csv.writer(fcsv)
    if new_csv:
        w.writerow([c.split(".", 1)[-1] if c.startswith(("server.", "machine.")) else c.replace("crawler.", "")
                    for c in cols])
    fjl = open(jl_path, "a")
    mac = Machine()
    planned_end = meta.get("planned_end_epoch") or meta.get("deadline_epoch")
    seen_online, flagged, reason = False, set(), None
    print(f"{time.strftime('%F %T')} snapshot {crawler} {os.path.basename(run)} mỗi {args.interval}s", flush=True)

    def take():
        row = {"t": int(time.time())}
        row["time_local"] = datetime.datetime.fromtimestamp(row["t"]).astimezone().isoformat(timespec="seconds")
        row["elapsed_min"] = round((row["t"] - meta["start_epoch"]) / 60, 1)
        errs = {}
        for key, fn in (("server", lambda: server(app)), ("machine", mac.sample),
                        ("crawler", (lambda: evocrawl(app)) if crawler == "evocrawl" else (lambda: blackwidow(run)))):
            try:
                row[key] = fn()
            except Exception as e:
                row[key] = {}
                errs[key] = f"{type(e).__name__}: {e}"
                traceback.print_exc()
        if errs:
            row["errors"] = errs
        fjl.write(json.dumps(row, ensure_ascii=False) + "\n"); fjl.flush()
        w.writerow([get(row, c) for c in cols]); fcsv.flush()
        return row

    def pm2_online(row):
        return any(v.get("status") == "online" for v in get(row, "crawler.pm2").values()) if get(row, "crawler.pm2") else False

    nxt = time.time()
    while True:
        row = take()
        now = row["t"]
        if os.path.exists(os.path.join(run, "snapshot.stop")):
            reason = "snapshot.stop"
        elif crawler == "evocrawl":
            if pm2_online(row):
                seen_online = True
            elif seen_online:
                time.sleep(20)                          # tránh bắt nhầm lúc monit.py đang `pm2 restart`
                row = take()
                if not pm2_online(row):
                    stopped = now
                    open(os.path.join(run, "crawlers_stopped_epoch"), "w").write(f"{stopped}\n")
                    if planned_end and stopped < planned_end - 120:
                        add_anomaly(run, "evocrawl_stopped_early",
                                    {"stopped_epoch": stopped, "planned_end_epoch": planned_end,
                                     "minutes_early": round((planned_end - stopped) / 60, 1),
                                     "monit_alive": row["crawler"].get("monit"), "pm2": row["crawler"].get("pm2")})
                    reason = "pm2-stopped"
            elif now - meta["start_epoch"] > 900 and "never_online" not in flagged:
                flagged.add("never_online")
                add_anomaly(run, "evocrawl_not_online_after_15min", {"pm2": row["crawler"].get("pm2")})
        else:
            if os.path.exists(os.path.join(run, "end_epoch")):
                reason = "end_epoch"
            elif not os.path.exists(os.path.join(run, "stop_requested_epoch")):
                procs = row.get("crawler", {})
                for name, p in procs.items():
                    if not p.get("alive") and name not in flagged:
                        flagged.add(name)
                        natural = p.get("exit_code") == 0 and p.get("graph_written")
                        add_anomaly(run, "bw_process_exited_before_deadline",
                                    {"proc": name, "kind": "tự kết thúc (hết việc)" if natural else "crash/không rõ",
                                     "exit_code": p.get("exit_code"), "graph_mathematica": p.get("graph_written"),
                                     "edges": [p.get("edges_get"), p.get("edges_form"), p.get("edges_event")],
                                     "stdout_tail": tail(os.path.join(run, name, "stdout.log"))})
                if procs and all(not p.get("alive") for p in procs.values()) and "all" not in flagged:
                    flagged.add("all")
                    add_anomaly(run, "bw_all_exited_before_deadline",
                                {"minutes_before_deadline": round((meta["deadline_epoch"] - now) / 60, 1),
                                 "note": "giữ nguyên lịch: bw_stop.sh vẫn dừng đúng giờ, lượt sau bắt đầu theo lịch"})
        if reason or args.once:
            break
        nxt += args.interval
        k = 0
        while time.time() < nxt:
            if os.path.exists(os.path.join(run, "snapshot.stop")) or \
               (crawler != "evocrawl" and os.path.exists(os.path.join(run, "end_epoch"))):
                break
            # EvoCrawl: kiểm nhẹ mỗi 30 giây (pgrep, không gọi pm2) -> crawlers_stopped_epoch chính xác tới ~30 giây
            k += 1
            if crawler == "evocrawl" and seen_online and k % 6 == 0 and not alive(CRAWLER_PAT):
                break
            time.sleep(5)
    done = {"t": int(time.time()), "reason": reason or "once"}
    if not args.once:
        json.dump(done, open(os.path.join(run, "snapshot.done"), "w"))
    print(f"{time.strftime('%F %T')} snapshot kết thúc: {done['reason']}", flush=True)


if __name__ == "__main__":
    main()
