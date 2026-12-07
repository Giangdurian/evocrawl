"""Metrics of ONE archived run (results/<app>-<config>-r<N>-<date>/), used by analyze.py.

Reads the archive only. Slow intermediate results (covered lines with the time each was first seen) are cached in
<archive>/analysis_cache/ (not in SHA256SUMS, safe to delete, rebuilt when coverages.tar.gz changes).
Time marks: t0 = first request of the run (earliest coverage file); all marks (8h, 12h, ...) count from t0.
"""
import bisect, calendar, collections, gzip, io, json, math, os, re, shutil, statistics, subprocess, sys, tarfile, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import forms_server, sqldump  # noqa: E402

EVO_ROOT = os.environ.get("EVO_ROOT", os.path.dirname(os.path.dirname(HERE)))
NAME_TS = re.compile(r"-(\d+(?:\.\d+)?)\.json$")
PREFIX = "/var/www/html/"
INF = float("inf")

# Records counted for R5: table -> (name/title column, creation time column or None)
RECORDS = {"kanboard": {"projects": ("name", "last_modified"), "tasks": ("title", "date_creation"),
                        "subtasks": ("title", None), "comments": ("comment", "date_creation")},
           "wordpress": {"wp_posts": ("post_title", None), "wp_comments": ("comment_content", None)}}


def who(text, app):
    """Which module filled in this text: PM (s<app[:2]>…), ESM (e<app[:2]>…), BlackWidow (jAEkPot…)."""
    t = (text or "").lower()
    pre = app[:2]
    if re.search(rf"\bs{pre}\d", t) or t.startswith("s" + pre):
        return "PM"
    if re.search(rf"\be{pre}\d", t) or t.startswith("e" + pre):
        return "ESM"
    if "jaekpot" in t:
        return "BW"
    return "khác"


def local_epoch(y, mo, d, h, mi, s, tz):
    return calendar.timegm((y, mo, d, h, mi, s, 0, 0, 0)) - tz


class Run:
    def __init__(self, path):
        self.path = os.path.realpath(path)
        self.meta = json.load(open(os.path.join(self.path, "metadata.json")))
        self.rj = self.meta["run"]
        self.name = self.meta["name"]
        self.app = self.meta["app"]
        self.config = self.meta.get("config") or self.rj.get("config")
        self.crawler = self.meta["crawler"]
        self.rep = self.meta["rep"]
        self.host = self.rj.get("host") or (self.meta.get("machine") or {}).get("hostname") or "?"   # host that crawled
        self.tz = self.rj.get("tz_offset", 25200)
        self.cache = os.path.join(self.path, "analysis_cache")
        os.makedirs(self.cache, exist_ok=True)
        self._cov = None
        self._reqs = None
        self._writes = None
        self._dump = None

    def f(self, *p):
        return os.path.join(self.path, *p)

    # ------------------------------------------------------------ coverage (R1, R2, F1, R11)
    def coverage(self):
        """-> dict: t0, t_last, n_files, bad, times (list), first (dict (file, line) -> [t_exec, t_collect])."""
        if self._cov:
            return self._cov
        src = self.f("server", "coverages.tar.gz")
        st = os.stat(src)
        tag = f"{st.st_size}:{int(st.st_mtime)}"
        cp = os.path.join(self.cache, "cov_firstseen.tsv.gz")
        if os.path.exists(cp):
            with gzip.open(cp, "rt") as fh:
                head = json.loads(fh.readline()[1:])
                if head.get("src") == tag:
                    first = {}
                    for line in fh:
                        fl, ln, te, tc = line.rstrip("\n").split("\t")
                        first[(fl, ln)] = [float(te) if te else INF, float(tc) if tc else INF]
                    with gzip.open(os.path.join(self.cache, "cov_times.txt.gz"), "rt") as ft:
                        times = [float(x) for x in ft]
                    self._cov = dict(head, times=times, first=first)
                    return self._cov
        print(f"  [{self.name}] reading coverages.tar.gz ({st.st_size / 1e6:.0f} MB compressed), cached afterwards",
              file=sys.stderr, flush=True)
        first, times, bad = {}, [], 0
        t_start = time.time()
        with tarfile.open(src, "r:gz") as tar:
            for m in tar:
                if not (m.isfile() and m.name.endswith(".json")):
                    continue
                mt = NAME_TS.search(m.name)
                try:
                    data = json.loads(tar.extractfile(m).read())
                except Exception:
                    bad += 1
                    continue
                if not mt or not isinstance(data, dict):
                    bad += 1
                    continue
                t = float(mt.group(1))
                times.append(t)
                for fl, lines in data.items():
                    if not fl.startswith(PREFIX):
                        continue
                    fl = fl[len(PREFIX):]
                    for ln, v in lines.items():
                        if v == -1:
                            continue
                        e = first.get((fl, ln))
                        if e is None:
                            first[(fl, ln)] = [t if v > 0 else INF, t]
                        else:
                            if v > 0 and t < e[0]:
                                e[0] = t
                            if t < e[1]:
                                e[1] = t
        times.sort()
        head = {"src": tag, "t0": times[0] if times else None, "t_last": times[-1] if times else None,
                "n_files": len(times), "bad": bad}
        with gzip.open(cp, "wt") as fh:
            fh.write("#" + json.dumps(head) + "\n")
            for (fl, ln), (te, tc) in first.items():
                fh.write(f"{fl}\t{ln}\t{'' if te == INF else te}\t{'' if tc == INF else tc}\n")
        with gzip.open(os.path.join(self.cache, "cov_times.txt.gz"), "wt") as ft:
            ft.write("".join(f"{t}\n" for t in times))
        print(f"  [{self.name}] {len(times)} coverage files, {len(first)} lines, {time.time() - t_start:.0f} s",
              file=sys.stderr, flush=True)
        self._cov = dict(head, times=times, first=first)
        return self._cov

    @property
    def t0(self):
        return self.coverage()["t0"]

    @property
    def length_s(self):
        c = self.coverage()
        return c["t_last"] - c["t0"]

    def covers(self, mark_s):
        """Whether the run reaches this mark (2 min tolerance: the last request can come slightly before the stop)."""
        return mark_s <= self.length_s + 120

    def lines_at(self, mark_s, kind="exec", vendor=True):
        """Lines covered in [t0, t0 + mark]. kind: exec (value > 0) | collect (value != -1, as collect.py)."""
        c = self.coverage()
        lim = c["t0"] + mark_s
        i = 0 if kind == "exec" else 1
        return {k for k, v in c["first"].items() if v[i] <= lim and (vendor or "vendor/" not in k[0])}

    def curve(self, step_s, until_s):
        """Cumulative covered lines (> 0) over time: list of (minute, lines)."""
        c = self.coverage()
        ts = sorted(v[0] - c["t0"] for v in c["first"].values() if v[0] != INF)
        out, k = [], 0
        while k * step_s <= until_s + 1e-9:
            out.append((k * step_s / 60, bisect.bisect_right(ts, k * step_s)))
            k += 1
        return out

    # ------------------------------------------------------------ server: access log, binlog, dump
    def reqs(self):
        if self._reqs is None:
            self._reqs = forms_server.parse_access(self.f("server", "access.log.gz"))
        return self._reqs

    def writes(self):
        if self._writes is None:
            self._writes = forms_server.load_writes(self.f("server", "binlog_writes.tsv.gz"))
        return self._writes

    def write_rows(self):
        """All binlog_writes rows: dicts t, op, table, has_text, tokens, c1, c2, w1, w2 (plus # lines)."""
        rows, tail = [], {}
        with gzip.open(self.f("server", "binlog_writes.tsv.gz"), "rt", errors="replace") as fh:
            for line in fh:
                if line.startswith("#"):
                    if line.startswith("#skipped") or line.startswith("#all_tokens"):
                        k, _, v = line[1:].rstrip("\n").partition(" ")
                        tail[k] = v
                    continue
                p = line.rstrip("\n").split("\t") + [""] * 9
                if p[0] in ("", "None"):
                    continue
                rows.append({"t": int(p[0]), "op": p[1], "table": p[2], "has_text": p[3] == "1", "tokens": p[4],
                             "c1": p[5], "c2": p[6], "w1": p[7], "w2": p[8]})
        return rows, tail

    def dump(self):
        if self._dump is None:
            db = [x for x in os.listdir(self.f("server")) if x.endswith(".sql.gz")][0]
            self._dump = sqldump.load(self.f("server", db), only=set(RECORDS.get(self.app, {})) | {"settings"})
        return self._dump

    def client_member(self, tarname, suffix):
        """Reads one member of client/<tarname> whose name ends with suffix -> bytes or None."""
        p = self.f("client", tarname)
        if not os.path.exists(p):
            return None
        with tarfile.open(p, "r:gz") as tar:
            for m in tar:
                if m.isfile() and m.name.endswith(suffix):
                    return tar.extractfile(m).read()
        return None

    # ------------------------------------------------------------ R4 form
    def forms(self, mark_s, window=1):
        r = forms_server.compute(self.reqs(), self.writes(), window, start=int(self.t0), minutes=mark_s / 60)
        rnd = self._randoms()
        r["ok_paper_norm"] = len({paper_normalize(u, self.app, rnd) for u, a in r["per_action"].items() if a["ok"]})
        return r

    def _randoms(self):
        try:
            return json.load(open(os.path.join(EVO_ROOT, "inputs_detection", "randoms.json"))).get(self.app, {})
        except Exception:
            return {}

    def forms_paper(self):
        """The paper's method (EvoCrawl only): parse.py + deduplicate.js in a temporary directory, with
        a) the reader's own a_insertions.json (it only decodes the LAST binlog file each round)
        b) insertions recomputed from the whole binlog (#all_tokens line of binlog_writes)."""
        if self.crawler != "evocrawl":
            return None
        node = shutil.which("node")
        parse_py = os.path.join(EVO_ROOT, "inputs_detection", "parse.py")
        dedup_js = os.path.join(EVO_ROOT, "inputs_detection", "deduplicate.js")
        rnd = os.path.join(EVO_ROOT, "inputs_detection", "randoms.json")
        if not (node and os.path.exists(parse_py) and os.path.exists(dedup_js)):
            return {"error": "node or inputs_detection/parse.py, deduplicate.js not found"}
        app, pre = self.app, self.app[:2]
        sim = self.client_member(f"data_{app}.tar.gz", "/a_sim_form_texts.json")
        ev = self.client_member(f"data_{app}.tar.gz", "/a_ev_form_texts.json")
        orig = self.client_member("inputs_detection_data.tar.gz", "/a_insertions.json")
        _, tail = self.write_rows()
        toks = [t for t in tail.get("all_tokens", "").split(",") if t]
        full = {"s" + pre: sorted(t for t in toks if t.startswith("s")), "e" + pre: sorted(t for t in toks if t.startswith("e"))}
        out = {}
        for label, ins in (("insertions_goc", json.loads(orig) if orig else None), ("insertions_binlog_day_du", full)):
            if ins is None:
                out[label] = {"error": "no a_insertions.json"}
                continue
            with tempfile.TemporaryDirectory() as d:
                os.makedirs(f"{d}/data/{app}")
                os.makedirs(f"{d}/inputs_detection/data/{app}")
                open(f"{d}/data/{app}/a_sim_form_texts.json", "wb").write(sim or b"{}")
                open(f"{d}/data/{app}/a_ev_form_texts.json", "wb").write(ev or b"{}")
                ins = {**{"s" + pre: [], "e" + pre: []}, **ins}
                json.dump(ins, open(f"{d}/inputs_detection/data/a_insertions.json", "w"))
                shutil.copy(rnd, f"{d}/inputs_detection/randoms.json")
                cwd = f"{d}/inputs_detection"
                r1 = subprocess.run([sys.executable, "-I", parse_py, app], cwd=cwd, capture_output=True, text=True)
                r2 = subprocess.run([node, dedup_js, app], cwd=cwd, capture_output=True, text=True)
                res = {"n_insertions": {k: len(ins.get(k, [])) for k in ("s" + pre, "e" + pre)}}
                for k in (f"s{pre}", f"e{pre}", "all"):
                    try:
                        res[k] = json.load(open(f"{cwd}/data/{app}/{k}_{app}.json"))
                    except Exception:
                        res[k] = None
                try:
                    res["de"] = sorted(json.load(open(f"{cwd}/data/{app}/de_{app}.json")))
                except Exception:
                    res["de"] = None
                if r1.returncode or r2.returncode:
                    res["stderr"] = (r1.stdout + r1.stderr + r2.stdout + r2.stderr)[-800:]
                out[label] = res
        return out

    # ------------------------------------------------------------ R5 records
    def records(self):
        d = self.dump()
        rows, _ = self.write_rows()
        res = {}
        for table, (name_col, t_col) in RECORDS.get(self.app, {}).items():
            items = sqldump.dicts(d.get(table, {"cols": [], "rows": []}))
            by = collections.Counter(who(x.get(name_col), self.app) for x in items)
            times = sorted(int(x[t_col]) for x in items if t_col and str(x.get(t_col) or "").isdigit() and int(x[t_col]) > 0)
            ins = [r for r in rows if r["table"] == table and r["op"] == "INSERT"]
            res[table] = {"final": len(items), "by_module": dict(by),
                          "first_created_min": round((times[0] - self.t0) / 60, 1) if times else None,
                          "binlog_inserts": len(ins), "binlog_deletes": sum(1 for r in rows if r["table"] == table and r["op"] == "DELETE"),
                          "first_insert_min": round((ins[0]["t"] - self.t0) / 60, 1) if ins else None,
                          "examples": [str(x.get(name_col))[:40] for x in items[:5]]}
        return res

    # ------------------------------------------------------------ R6 settings
    def settings_changes(self):
        """Settings whose final value differs from the initial one. Initial value: run/reset_state.json if present,
        otherwise the before image (w2) of the first UPDATE in the binlog; an INSERT without before image = new setting."""
        rows, _ = self.write_rows()
        final = {}
        p = self.f("server", "settings.tsv")
        if os.path.exists(p):
            for line in open(p, errors="replace"):
                k, _, v = line.rstrip("\n").partition("\t")
                final[k] = v
        initial, src = None, "ảnh trước trong binlog"
        rs = self.f("run", "reset_state.json")
        note = self.meta.get("reset_state_note") or ""
        if os.path.exists(rs) and ("matches" in note or "khớp" in note):   # "khớp": archives made before 2026-12-07
            initial, src = json.load(open(rs)).get("settings"), "reset_state.json"
        first_before, first_change, writes = {}, {}, collections.Counter()
        for r in rows:
            if r["table"] != "settings":
                continue
            k = r["c1"]
            writes[k] += 1
            if r["op"] == "UPDATE":
                first_before.setdefault(k, r["w2"])
                if r["c2"] != r["w2"] and k not in first_change:
                    first_change[k] = r
            elif r["op"] == "INSERT":
                first_before.setdefault(k, None)
                first_change.setdefault(k, r)
        init = initial if initial is not None else first_before
        out = []
        for k in sorted(set(final) | set(first_change)):
            a, b = (init.get(k) if isinstance(init, dict) else None), final.get(k)
            if a == b or (a is None and k not in first_change):
                continue
            fc = first_change.get(k)
            out.append({"option": k, "before": a, "after": b, "writes": writes[k],
                        "first_change_min": round((fc["t"] - self.t0) / 60, 1) if fc else None,
                        "crawler_text": who(b, self.app) != "khác"})
        return {"source_initial": src, "changes": out}

    # ------------------------------------------------------------ R7 ESM behaviour (EvoCrawl)
    def esm_pages(self):
        raw = self.client_member(f"data_{self.app}.tar.gz", "/ev.log")
        if raw is None:
            return None
        tz = self.tz
        start = self.rj["start_epoch"]
        lt = time.gmtime(start + tz)
        midnight = local_epoch(lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, tz)
        TL = re.compile(r"^(\d{1,2}):(\d\d):(\d\d) ([AP]M):\s+(.*)$")
        pages, cur, prev_t, day, want_url, restarts = [], None, None, 0, False, 0
        for line in raw.decode("utf-8", "replace").splitlines():
            m = TL.match(line)
            if not m:
                continue
            h, mi, s, ap, msg = int(m.group(1)), int(m.group(2)), int(m.group(3)), m.group(4), m.group(5)
            h = h % 12 + (12 if ap == "PM" else 0)
            t = midnight + day * 86400 + h * 3600 + mi * 60 + s
            if prev_t is not None and t < prev_t - 6 * 3600:
                day += 1
                t += 86400
            prev_t = t
            if msg.startswith('"login status: "'):
                want_url = True
                continue
            if want_url and msg.startswith('"http'):
                want_url = False
                if cur:
                    cur["end"] = t
                    cur["finished"] = False
                    pages.append(cur)
                cur = {"url": msg.strip('"'), "start": t, "gens": 0, "best": None, "queue": None, "finished": None}
                continue
            want_url = False
            if cur is None:
                # a cache load at startup (before the first page) is normal; count only later ones
                if "Loaded cache successfully" in msg and pages:
                    restarts += 1
                continue
            if msg.startswith('"exploit queue size = '):
                cur["queue"] = int(re.sub(r"\D", "", msg) or 0)
            elif msg.startswith('"Generation : '):
                cur["gens"] += 1
            elif msg.startswith('"seq ') and " score: " in msg:
                sc = float(msg.rsplit(" ", 1)[1].strip('"'))
                cur["best"] = sc if cur["best"] is None else max(cur["best"], sc)
            elif msg.startswith('"finish current page"'):
                cur["end"], cur["finished"] = t, True
                pages.append(cur)
                cur = None
            elif "Loaded cache successfully" in msg:
                restarts += 1
        if cur:
            cur["end"], cur["finished"] = prev_t, False
            pages.append(cur)
        t0 = self.t0
        for p in pages:
            p["start_min"] = round((p["start"] - t0) / 60, 1)
            p["minutes"] = round((p["end"] - p["start"]) / 60, 1)
        return {"pages": pages, "esm_resumes": restarts}

    def timeline(self):
        """Time series for R7/R10 from snapshot.jsonl, else from status_trace.txt (older runs, Vietnamese status.sh output)."""
        snaps = []
        p = self.f("run", "snapshot.jsonl")
        if os.path.exists(p):
            snaps = [json.loads(l) for l in open(p) if l.strip()]
        if snaps:
            return {"source": "snapshot.jsonl", "rows": snaps}
        p = self.f("run", "status_trace.txt")
        if not os.path.exists(p):
            return {"source": None, "rows": []}
        rows, cur = [], None
        H = re.compile(r"^== (?:BlackWidow \S+ \(\w+\) \| )?(\d{4})-(\d\d)-(\d\d) (\d\d):(\d\d):(\d\d)")
        for line in open(p, errors="replace"):
            m = H.match(line)
            if m:
                cur = {"t": local_epoch(*map(int, m.groups()), self.tz), "crawler": {}, "server": {}, "machine": {}}
                rows.append(cur)
                continue
            if cur is None:
                continue
            c, s, mac = cur["crawler"], cur["server"], cur["machine"]
            if line.startswith("pm2  :"):
                mm = re.search(r"pm2  : (\S+)\s+(\S+)\s+restart=(\d+).*RAM cả cây=\s*(\d+)", line)
                if mm:
                    c.setdefault("pm2", {})[mm.group(1)] = {"status": mm.group(2), "restarts": int(mm.group(3)),
                                                          "rss_mb": int(mm.group(4))}
            elif line.startswith("PM   :"):
                mm = re.search(r"đã thăm (\d+) trang \| hàng đợi (\d+)", line)
                if mm:
                    c["pm_explored"], c["pm_queue"] = int(mm.group(1)), int(mm.group(2))
            elif line.startswith("ESM  :"):
                mm = re.search(r"thế hệ (\S+)", line)
                c["esm_gen"] = mm.group(1) if mm else None
            elif "DepMap" in line:
                mm = re.search(r"hàng đợi (\S+) \| trang đã biết (\d+) \| DepMap (\d+) phần tử gây lộ -> (\d+)", line)
                if mm:
                    c["esm_queue"] = int(mm.group(1)) if mm.group(1).isdigit() else None
                    c["depmap_keys"], c["depmap_total"] = int(mm.group(3)), int(mm.group(4))
                mm = re.search(r"max (\S+),", line)
                if mm and mm.group(1) != "-":
                    c["fitness_max"] = float(mm.group(1))
            elif re.match(r"^p\d+\s+:", line):
                mm = re.search(r"^(p\d+)\s+: .*RAM cả cây (\d+) MB \| CPU (\d+)%", line)
                if mm:
                    c[mm.group(1)] = {"rss_mb": int(mm.group(2)), "cpu_pct": int(mm.group(3)), "alive": "ĐÃ THOÁT" not in line}
            elif line.startswith("Server:"):
                mm = re.search(r"file coverage (\d+) \| binlog (\d+) KB", line)
                if mm:
                    s["cov_files"], s["binlog_bytes"] = int(mm.group(1)), int(mm.group(2)) * 1024
            elif line.startswith("RAM  :"):
                mm = re.search(r"dùng ([\d.]+)Gi", line)
                if mm:
                    mac["ram_used_mb"] = round(float(mm.group(1)) * 1024)
        return {"source": "status_trace.txt (lượt chưa có snapshot)", "rows": rows}

    # ------------------------------------------------------------ R8 binlog rounds
    def binlog_rounds(self):
        p = self.f("run", "events.jsonl")
        if not os.path.exists(p):
            return None
        ev = [json.loads(l) for l in open(p) if l.strip()]
        # The reader writes "waiting" at startup and answers it itself, so rounds before the first ESM page are skipped
        esm_start = next((e["t"] for e in ev if e.get("kind") == "esm_page" and e.get("page")), None)
        rounds, pending, overwritten, unanswered, skipped = [], None, 0, 0, 0
        for e in ev:
            if e.get("kind") != "flag":
                continue
            if esm_start is None or e["t"] < esm_start:
                skipped += 1
                continue
            st = e.get("status")
            if st == "waiting":
                if pending is not None and e.get("rewrite"):
                    overwritten += 1
                    continue
                if pending is not None:
                    unanswered += 1
                pending = e["t"]
            elif st == "done" and pending is not None:
                rounds.append((pending, e["t"] - pending))
                pending = None
        if pending is not None:
            unanswered += 1                    # round still open when the run ended
        d = [x[1] for x in rounds]
        return {"rounds": len(d), "over_10s": sum(1 for x in d if x > 10),
                "median_s": round(statistics.median(d), 2) if d else None, "max_s": round(max(d), 2) if d else None,
                "p90_s": round(sorted(d)[math.ceil(0.9 * len(d)) - 1], 2) if d else None,   # nearest-rank
                "overwritten_waiting": overwritten, "waiting_without_done": unanswered,
                "flag_events_before_esm": skipped,
                "series": [(round((t - self.t0) / 60, 2), round(x, 2)) for t, x in rounds]}

    # ------------------------------------------------------------ R9 BlackWidow
    def bw_behavior(self, step_s=600):
        p = self.f("client", "bw_run.tar.gz")
        if not os.path.exists(p):
            return None
        TS = re.compile(r"^(\d{4})-(\d\d)-(\d\d):(\d\d):(\d\d):(\d\d)\t")
        EDGE = re.compile(r"Crawl \(edge\): .*? -\((\w+) .*\]\)-> \[([^\]]*)\] (.*)$")
        out = {}
        with tarfile.open(p, "r:gz") as tar:
            for m in tar:
                mm = re.search(r"/(p\d+)/logs/crawl-[\d.]+\.log$", m.name)
                if not (m.isfile() and mm):
                    continue
                proc = mm.group(1)
                d = out.setdefault(proc, {"edges": collections.Counter(), "buckets": collections.defaultdict(collections.Counter),
                                          "get_urls": set(), "get_paths": collections.Counter(), "last": {},
                                          "form_quota_first": None, "errors": 0, "toplevel": 0, "url_first": {}})
                t = None
                for raw in tar.extractfile(m):
                    line = raw.decode("utf-8", "replace")
                    tm = TS.match(line)
                    if tm:
                        t = local_epoch(*map(int, tm.groups()), self.tz)
                    if t is None:
                        continue
                    if "\tERROR\t" in line:
                        d["errors"] += 1
                        d["toplevel"] += "Top level error while crawling" in line
                    if "visited more than 10 times" in line and d["form_quota_first"] is None:
                        d["form_quota_first"] = t
                    if "Crawl (edge): " in line:
                        e = EDGE.search(line.rstrip("\n"))
                        if not e:
                            continue
                        meth, url = e.group(1), e.group(3).strip()
                        d["edges"][meth] += 1
                        d["buckets"][int((t - self.t0) // step_s)][meth] += 1
                        d["last"][meth] = t
                        if meth == "get":
                            if url not in d["get_urls"]:
                                d["get_urls"].add(url)
                                d["url_first"][url] = t
                            d["get_paths"][re.sub(r"^https?://[^/]+", "", url).split("?")[0] or "/"] += 1
        res = {}
        for proc, d in sorted(out.items()):
            res[proc] = {"edges": dict(d["edges"]), "distinct_get": len(d["get_urls"]),
                         "last_min": {k: round((v - self.t0) / 60, 1) for k, v in d["last"].items()},
                         "form_quota_first_min": round((d["form_quota_first"] - self.t0) / 60, 1) if d["form_quota_first"] else None,
                         "get_per_path": d["get_paths"].most_common(5), "errors": d["errors"], "toplevel": d["toplevel"],
                         "buckets": {k * step_s // 60: dict(v) for k, v in sorted(d["buckets"].items())},
                         "new_get_url_last_min": round((max(d["url_first"].values()) - self.t0) / 60, 1) if d["url_first"] else None}
        return res

    # ------------------------------------------------------------ R10 environment, R11 raw data
    def environment(self):
        tl = self.timeline()
        rows = tl["rows"]
        ram = [r.get("machine", {}).get("ram_used_mb") for r in rows if r.get("machine", {}).get("ram_used_mb")]
        cpu = [r.get("machine", {}).get("cpu_pct_avg") for r in rows if r.get("machine", {}).get("cpu_pct_avg") is not None]
        crawler_rss, restarts = collections.defaultdict(list), {}
        for r in rows:
            c = r.get("crawler", {})
            for name, v in (c.get("pm2") or {}).items():
                if v.get("rss_mb"):
                    crawler_rss[name].append(v["rss_mb"])
                restarts[name] = v.get("restarts")
            for name, v in c.items():
                if re.match(r"^p\d+$", name) and isinstance(v, dict) and v.get("rss_mb"):
                    crawler_rss[name].append(v["rss_mb"])
        stat = lambda xs: {"mean": round(statistics.mean(xs)), "max": max(xs)} if xs else None
        return {"machine": self.meta.get("machine"), "versions": self.meta.get("versions"), "source": tl["source"],
                "n_rows": len(rows), "ram_used_mb": stat(ram), "cpu_pct_avg": stat(cpu),
                "crawler_rss_mb": {k: stat(v) for k, v in crawler_rss.items()}, "pm2_restarts": restarts or None,
                "incidents": self.meta.get("incidents"), "data_missing": self.meta.get("data_missing")}

    def raw_counts(self):
        reqs = self.reqs()
        binlog = 0
        p = self.f("server", "binlog_list.txt")
        if os.path.exists(p):
            for line in open(p):
                parts = line.split("\t")
                if parts[0].startswith("mysql-bin.0") and len(parts) > 1 and parts[1].strip().isdigit():
                    binlog += int(parts[1])
        files = self.meta.get("files", {})
        return {"coverage_files": self.coverage()["n_files"], "coverage_bad": self.coverage()["bad"],
                "requests": len(reqs), "posts": sum(1 for r in reqs if r[1] == "POST"),
                "http_5xx": sum(1 for r in reqs if r[3] >= 500), "binlog_bytes": binlog,
                "archive_bytes": sum(files.values()), "crawl_hours": round(self.length_s / 3600, 2)}


def paper_normalize(url, app, randoms):
    """Normalizes an action like the paper's deduplicate.js: replaces values of the parameters in randoms.json[app],
    values containing jk/api/s<app[:2]>/e<app[:2]>, and numeric path segments."""
    marks = ["jk", "api", "s" + app[:2], "e" + app[:2]]
    url = re.sub(r"^https?://[^/]+", "", url)
    frag = url.split("#", 1)
    path, _, q = frag[0].partition("?")
    path = "/".join("token" if (any(m in c for m in marks) or c.isdigit()) else c for c in path.split("/"))
    params = []
    for kv in q.split("&") if q else []:
        k, _, v = kv.partition("=")
        params.append(f"{k}=token" if (k in randoms or any(m in v for m in marks)) else kv)
    return path + ("?" + "&".join(params) if q else "")
