"""Viết metadata.json cho một archive (archive.sh gọi). Kế hoạch 5.3 bước 3, mục 6.0 R10.

Dùng:  python3 -I repro/archive_meta.py <thư_mục_archive> <thư_mục_lượt> <lần> <tên> <live|thư_mục_đã_lưu> [ghi chú]
"""
import datetime, gzip, json, os, platform, re, socket, subprocess, sys, time

VN = datetime.timezone(datetime.timedelta(hours=7), "ICT")
LOG_TS = re.compile(r"\[(\d\d/\w{3}/\d{4}:\d\d:\d\d:\d\d) ([+-]\d{4})\]")


def iso(t, tz):
    return datetime.datetime.fromtimestamp(t, tz).isoformat(timespec="seconds") if t else None


def both(t):
    return {"epoch": t, "utc": iso(t, datetime.timezone.utc), "vn": iso(t, VN)} if t else None


def read_int(path):
    try:
        return int(float(open(path).read().split()[0]))
    except Exception:
        return None


def sh(cmd):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        return r.stdout.strip() if r.returncode == 0 else None
    except Exception:
        return None


def access_span(path):
    first = last = None
    n = 0
    try:
        with gzip.open(path, "rt", errors="replace") as f:
            for line in f:
                m = LOG_TS.search(line)
                if m:
                    n += 1
                    t = int(datetime.datetime.strptime(m.group(1) + " " + m.group(2), "%d/%b/%Y:%H:%M:%S %z").timestamp())
                    first = t if first is None else first
                    last = t
    except Exception:
        pass
    return first, last, n


def main():
    out, run, rep, name, mode = sys.argv[1:6]
    note = sys.argv[6] if len(sys.argv) > 6 else ""
    R = os.path.join(out, "run")
    rj = json.load(open(os.path.join(run, "run.json")))
    crawler = rj["crawler"]
    start = rj["start_epoch"]
    planned = rj.get("planned_end_epoch") or rj.get("deadline_epoch")

    if crawler == "blackwidow":
        end, end_src = read_int(os.path.join(run, "end_epoch")), "end_epoch (bw_stop.sh)"
    else:
        end, end_src = read_int(os.path.join(run, "crawlers_stopped_epoch")), "crawlers_stopped_epoch (snapshot: pm2 hết online)"
        if end is None:
            end, end_src = read_int(os.path.join(run, "stop_sh_epoch")), "stop_sh_epoch (stop.sh)"
    first, last, nreq = access_span(os.path.join(out, "server", "access.log.gz"))

    # ---- máy ----
    cpu = None
    for line in (sh(["lscpu"]) or "").splitlines():
        if line.startswith("Model name:"):
            cpu = line.split(":", 1)[1].strip()
    mem = None
    for line in open("/proc/meminfo"):
        if line.startswith("MemTotal:"):
            mem = round(int(line.split()[1]) / 2**20, 1)
    osname = None
    try:
        for line in open("/etc/os-release"):
            if line.startswith("PRETTY_NAME="):
                osname = line.split("=", 1)[1].strip().strip('"')
    except Exception:
        pass
    machine = {"hostname": socket.gethostname(), "cpu_model": cpu, "cpus": os.cpu_count(), "ram_gb": mem,
               "os": osname, "kernel": platform.release(), "tz": time.strftime("%Z %z"),
               "docker": sh(["docker", "version", "-f", "{{.Server.Version}}"]),
               "note": "máy chạy archive.sh" + ("" if socket.gethostname() == rj.get("host") else
                                                f" — KHÁC máy chạy lượt ({rj.get('host')})")}

    versions = {k: os.environ.get(k) for k in ("NODE_VERSION", "PM2_VERSION", "CHROME_VERSION", "KAFKA_VERSION",
                                               "JRE_VERSION", "BW_COMMIT", "BW_PYTHON_VERSION", "SELENIUM_VERSION")}
    # image Docker (id + digest kho) và PHP/Xdebug trong container: hai máy build image riêng thì so được ở đây
    kimg = os.environ.get("KANBOARD_IMAGE", "kanboard_cov_image")
    versions["images"] = {img: sh(["docker", "image", "inspect", "-f", "{{.Id}} {{range .RepoDigests}}{{.}} {{end}}", img])
                          for img in (kimg, "mysql:5.7-debian")}
    versions["php_xdebug"] = sh(["docker", "exec", os.environ.get("KANBOARD_CONT", "kanboard_ins"), "php", "-r",
                                 "echo PHP_VERSION, ' xdebug ', phpversion('xdebug');"])
    root = os.environ.get("EVO_ROOT", ".")
    git = {"head": sh(["git", "-C", root, "rev-parse", "HEAD"]),
           "diff_stat": (sh(["git", "-C", root, "diff", "--stat"]) or "").splitlines()[-1:] or None,
           "changed_or_untracked": len(open(os.path.join(R, "git_status.txt")).read().splitlines())
           if os.path.exists(os.path.join(R, "git_status.txt")) else None,
           "files": "run/git_status.txt, run/git.diff"}

    # ---- trạng thái sau reset ----
    rs, rs_note = None, "không có .reset_state.json (lượt trước khi reset.sh ghi trạng thái ban đầu)"
    p = os.path.join(R, "reset_state.json")
    if os.path.exists(p):
        rs = json.load(open(p))
        t = rs.get("epoch", 0)
        if t > start or start - t > 6 * 3600:
            rs_note = f"reset_state.json ghi lúc {iso(t, VN)}, không khớp giờ bắt đầu lượt -> có thể của lần reset khác"
        else:
            rs_note = "khớp (reset trước khi bắt đầu lượt)"

    # ---- sự cố + dữ liệu có/thiếu ----
    def jl(path):
        try:
            return [json.loads(l) for l in open(path) if l.strip()]
        except Exception:
            return []
    snaps = jl(os.path.join(R, "snapshot.jsonl"))
    events = jl(os.path.join(R, "events.jsonl"))
    incidents = {"note": note or None}
    try:
        incidents["anomalies"] = json.load(open(os.path.join(R, "anomaly.json")))
    except Exception:
        incidents["anomalies"] = []
    if snaps:
        last_row = snaps[-1].get("crawler", {})
        if crawler == "evocrawl":
            incidents["pm2_restarts"] = {k: v.get("restarts") for k, v in last_row.get("pm2", {}).items()}
        incidents["snapshot_errors"] = sum(1 for s in snaps if s.get("errors"))
    for f in ("stop.log", "timer.log"):
        if os.path.exists(os.path.join(R, f)):
            incidents[f] = open(os.path.join(R, f)).read().strip().splitlines()
    stop_sh = read_int(os.path.join(run, "stop_sh_epoch"))
    stopped = read_int(os.path.join(run, "crawlers_stopped_epoch"))
    if crawler == "evocrawl" and stop_sh and planned and stop_sh < planned - 120 and not (stopped and stopped < stop_sh):
        incidents["manual_early_stop"] = {"stop_sh": both(stop_sh), "minutes_before_planned": round((planned - stop_sh) / 60, 1)}
    if crawler == "blackwidow" and planned and end and read_int(os.path.join(run, "stop_requested_epoch")):
        req = read_int(os.path.join(run, "stop_requested_epoch"))
        if req < planned - 60:
            incidents["manual_early_stop"] = {"stop_requested": both(req), "minutes_before_deadline": round((planned - req) / 60, 1)}

    missing = []
    if not snaps:
        fb = " (có status_trace.txt thay thế một phần)" if os.path.exists(os.path.join(R, "status_trace.txt")) else ""
        missing.append("snapshot.jsonl: R7/R10 theo thời gian chỉ dựng lại được một phần" + fb)
    if crawler == "evocrawl" and not events:
        missing.append("events.jsonl: không có R8 (độ trễ vòng đọc binlog); R7 dựng lại từ ev.log")
    if rj.get("reconstructed"):
        missing.append("run.json dựng lại sau khi chạy: " + rj.get("reconstructed_note", ""))

    counts = {}
    try:
        for line in open(os.path.join(out, "server", "row_counts.tsv")):
            t, c = line.rstrip("\n").split("\t")
            counts[t] = int(c)
    except Exception:
        pass
    files = {}
    for d, _, fs in os.walk(out):
        for f in fs:
            p = os.path.join(d, f)
            files[os.path.relpath(p, out)] = os.path.getsize(p)

    meta = {
        "name": name, "app": rj["app"], "config": rj.get("config"), "crawler": crawler, "rep": int(rep),
        "archived": both(int(time.time())), "archive_mode": "live (lấy trực tiếp từ container)" if mode == "live"
        else f"from-saved: {mode}",
        "times": {"start": both(start), "end": both(end), "end_source": end_src, "planned_end": both(planned),
                  "planned_hours": rj.get("hours"), "wall_hours": round((end - start) / 3600, 3) if end else None,
                  "first_request": both(first), "last_request": both(last),
                  "crawl_hours": round((last - first) / 3600, 3) if first and last else None, "requests": nreq,
                  "tz_offset_of_run": rj.get("tz_offset")},
        "machine": machine, "versions": versions, "git": git,
        "reset_state": rs, "reset_state_note": rs_note,
        "incidents": incidents, "data_missing": missing,
        "data_available": {"snapshot_rows": len(snaps), "events": len(events)},
        "final_row_counts": counts, "run": rj, "files": dict(sorted(files.items())),
    }
    json.dump(meta, open(os.path.join(out, "metadata.json"), "w"), indent=1, ensure_ascii=False)


if __name__ == "__main__":
    main()
