"""Tiến độ một lượt BlackWidow, chỉ đọc file (pid, logs/crawl-*.log, stdout.log, run.flag), không đụng vào BlackWidow.

BlackWidow không lưu đồ thị ra đĩa, nên tiến độ lấy từ log: mỗi bước nó ghi một dòng
  "Crawl (edge): [get] URL_nguồn -(get None[False])-> [get] URL_đích"
Đọc log theo kiểu nối tiếp (lưu vị trí đã đọc vào pN/.bw_status_state.json) để log nhiều GB vẫn nhanh.
Dùng:  python3 -I repro/bw/bw_status.py <thư_mục_lượt> [--json]
"""
import json, os, re, sys, time, glob, subprocess

EDGE = re.compile(r"Crawl \(edge\): .*? -\((\w+) .*\]\)-> \[([^\]]*)\] (.*)$")
TS = re.compile(r"^(\d{4}-\d\d-\d\d:\d\d:\d\d:\d\d)\t")
COUNTS = re.compile(r"^(\d+)\s*\|\s*(\d+)\s*\|\s*(\d+)\s*$")


def proc_table():
    kids, rss = {}, {}
    out = subprocess.run(["ps", "-eo", "pid=,ppid=,rss="], capture_output=True, text=True).stdout
    for line in out.splitlines():
        if line.strip():
            pid, ppid, r = map(int, line.split())
            kids.setdefault(ppid, []).append(pid)
            rss[pid] = r
    return kids, rss


def tree(pid, kids):
    res = [pid]
    for c in kids.get(pid, []):
        res += tree(c, kids)
    return res


def ticks(pids):
    t = 0
    for p in pids:
        try:
            f = open(f"/proc/{p}/stat").read().rsplit(")", 1)[1].split()
            t += int(f[11]) + int(f[12])   # utime + stime
        except Exception:
            pass
    return t


def scan_log(pdir, state_name=".bw_status_state.json"):
    """Đọc phần log mới từ lần trước; trả về bộ đếm tích lũy. Mỗi người đọc (bw_status.sh, snapshot.py) một
    file trạng thái riêng để không đếm chồng."""
    logs = sorted(glob.glob(os.path.join(pdir, "logs", "crawl-*.log")), key=os.path.getmtime)
    st_path = os.path.join(pdir, state_name)
    try:
        st = json.load(open(st_path))
    except Exception:
        st = {}
    if not logs:
        return None
    log = logs[-1]
    if st.get("log") != log:
        st = {"log": log, "offset": 0, "edges": {}, "get_urls": [], "logins": 0, "errors": 0,
              "toplevel": 0, "last_ts": None}
    urls = set(st["get_urls"])
    with open(log, "rb") as f:
        f.seek(st["offset"])
        data = f.read()
    cut = data.rfind(b"\n") + 1          # chỉ xử lý tới dòng hoàn chỉnh cuối cùng
    for raw in data[:cut].split(b"\n"):
        line = raw.decode("utf-8", "replace")
        m = TS.match(line)
        if m:
            st["last_ts"] = m.group(1)
        if "\tERROR\t" in line:
            st["errors"] += 1
            if "Top level error while crawling" in line:
                st["toplevel"] += 1
        if "Found login form" in line:
            st["logins"] += 1
        if "Crawl (edge): " in line:
            e = EDGE.search(line)
            if e:
                method, target = e.group(1), e.group(3).strip()
                st["edges"][method] = st["edges"].get(method, 0) + 1
                if method == "get":
                    urls.add(target)
    st["offset"] += cut
    st["get_urls"] = sorted(urls)
    json.dump(st, open(st_path, "w"))
    st["log_bytes"] = os.path.getsize(log)
    return st


def tail_stdout(pdir, nbytes=200000):
    res = {"edges_left": None, "todo": None}
    try:
        with open(os.path.join(pdir, "stdout.log"), "rb") as f:
            f.seek(0, 2); size = f.tell(); f.seek(max(0, size - nbytes))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except Exception:
        return res
    for line in lines:
        if line.startswith("Edges left: "):
            res["edges_left"] = int(line.split(": ")[1])
        m = COUNTS.match(line)
        if m:
            res["todo"] = tuple(map(int, m.groups()))
    return res


def collect(run, state_name=".bw_status_state.json"):
    meta = json.load(open(os.path.join(run, "run.json")))
    kids, rss = proc_table()
    procs = []
    for pdir in sorted(glob.glob(os.path.join(run, "p[0-9]*"))):
        p = {"name": os.path.basename(pdir), "dir": pdir}
        try:
            p["pid"] = int(open(os.path.join(pdir, "pid")).read())
            os.kill(p["pid"], 0); p["alive"] = True
        except Exception:
            p["alive"] = False
        p["pids"] = tree(p["pid"], kids) if p["alive"] else []
        p["rss_mb"] = sum(rss.get(x, 0) for x in p["pids"]) / 1024
        try:
            p["flag"] = open(os.path.join(pdir, "run.flag")).read().strip()
        except Exception:
            p["flag"] = "?"
        p["log"] = scan_log(pdir, state_name)
        try:
            p["exit_code"] = int(open(os.path.join(pdir, "exit_code")).read())   # chỉ có khi python tự thoát
        except Exception:
            p["exit_code"] = None
        p["graph_written"] = os.path.exists(os.path.join(pdir, "graph_mathematica.txt"))  # BW tự kết thúc
        p.update(tail_stdout(pdir))
        procs.append(p)
    # CPU tức thời: lấy mẫu 1 giây
    t0 = {p["name"]: ticks(p["pids"]) for p in procs}
    time.sleep(1)
    hz = os.sysconf("SC_CLK_TCK")
    for p in procs:
        p["cpu_pct"] = (ticks(p["pids"]) - t0[p["name"]]) * 100 / hz
    return meta, procs


def main():
    run = os.path.realpath(sys.argv[1])
    meta, procs = collect(run)
    now = time.time()
    ended = os.path.exists(os.path.join(run, "end_epoch"))
    if "--json" in sys.argv:      # cho script snapshot sau này
        out = []
        for p in procs:
            lg = dict(p["log"] or {})
            lg["distinct_get"] = len(lg.pop("get_urls", []))
            item = {k: v for k, v in p.items() if k not in ("pids", "log")}
            item["log"] = lg
            out.append(item)
        print(json.dumps({"time": int(now), "ended": ended, "meta": meta, "procs": out}))
        return
    el = (now - meta["start_epoch"]) / 60
    left = (meta["deadline_epoch"] - now) / 60
    print(f"== BlackWidow {os.path.basename(run)} ({meta['app']}) | {time.strftime('%F %T')} | đã chạy {el:.1f} phút | "
          + ("ĐÃ DỪNG" if ended else f"tự dừng sau {left:.1f} phút"))
    sets = []
    for p in procs:
        lg = p["log"] or {}
        e = lg.get("edges", {})
        age = "-"
        if lg.get("last_ts"):
            t = time.mktime(time.strptime(lg["last_ts"], "%Y-%m-%d:%H:%M:%S"))
            age = f"{now - t:.0f} s"
        state = f"chạy pid {p['pid']}" if p["alive"] else "ĐÃ THOÁT"
        print(f"{p['name']:<5}: {state} | RAM cả cây {p['rss_mb']:.0f} MB | CPU {p['cpu_pct']:.0f}% | "
              f"log {lg.get('log_bytes', 0) / 1e6:.1f} MB, dòng cuối cách {age} | run.flag={p['flag']}")
        print(f"       bước đã đi {sum(e.values())} ({', '.join(f'{k} {v}' for k, v in sorted(e.items())) or '-'}) | "
              f"URL GET khác nhau {len(lg.get('get_urls', []))} | đăng nhập lại {lg.get('logins', 0)} | "
              f"lỗi {lg.get('errors', 0)} (lỗi vòng ngoài {lg.get('toplevel', 0)})")
        todo = p["todo"]
        print(f"       còn trong đồ thị: GET {todo[0]} | FORM {todo[1]} | EVENT {todo[2]}" if todo else
              "       còn trong đồ thị: ?")
        sets.append(set(lg.get("get_urls", [])))
    if len(sets) >= 2:
        both = set.intersection(*sets); allu = set.union(*sets)
        print(f"Trùng : {len(both)} / {len(allu)} URL GET có ở mọi tiến trình (seed ngẫu nhiên cố định = 6)")


if __name__ == "__main__":
    main()
