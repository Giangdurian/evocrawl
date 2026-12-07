"""Runs the entries of a plan file one after another on the run machine.

Per entry: preflight (disk, containers) -> configuration (ITERATIONS via 05_config.sh, TRACK_DEPENDENCY in
crawl/Crawler.sh) -> reset.sh -> 07_run.sh or bw_run.sh -> health check every 60 s (campaign_watch.py) -> stop ->
archive.sh -> archive check.
On a fatal problem: stop the crawler, archive with an error note, stop the campaign (no reset, no next run).
Crawler still running 15 min past the planned end: force stop, archive, pause.
Also pauses after entries marked `pause` and when the archive check reports issues.

Plan file: one entry per line, `<config> <rep> <hours> [pause]`, config = evocrawl | nodt | bw; `#` starts a comment.
  evocrawl/nodt: ITERATIONS = hours x 6; nodt sets TRACK_DEPENDENCY=0 (restored to 1 afterwards)
  bw: bw_run.sh <hours>
State in campaign/<name>/: state.json (plan and entry status), status.json (health, every minute),
  alerts.jsonl (one line per new warning or error), campaign.log (output of all scripts).
Stop after the current entry:  touch campaign/<name>/stop_after_run

Usage (in tmux, from evocrawl/, after `source repro/env.sh`):
  python3 -I repro/campaign.py start <plan_file> [--name NAME] [--dest DIR]
  python3 -I repro/campaign.py resume <name>     continue after a pause, or re-attach to the running entry
                                                  if campaign.py was killed
  python3 -I repro/campaign.py status <name>
"""
import argparse, datetime, json, os, re, shutil, signal, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import campaign_watch as cw  # noqa: E402

EVO_ROOT = os.environ.get("EVO_ROOT") or sys.exit("source repro/env.sh first")
CAMP_ROOT = os.path.join(EVO_ROOT, "campaign")
CONFIGS = {"evocrawl": ("evocrawl", "1"), "nodt": ("evocrawl", "0"), "bw": ("blackwidow", None)}
CRAWLER_SH = os.path.join(EVO_ROOT, "crawl", "Crawler.sh")
POLL = 60


class Fatal(Exception):
    pass


def now_s():
    return time.strftime("%Y-%m-%d %H:%M:%S %Z")


class Campaign:
    def __init__(self, name):
        self.name = name
        self.dir = os.path.join(CAMP_ROOT, name)
        self.state_path = os.path.join(self.dir, "state.json")
        self.log = None

    # ---------------- logging and state ----------------
    def open_log(self):
        os.makedirs(self.dir, exist_ok=True)
        self.log = open(os.path.join(self.dir, "campaign.log"), "a", buffering=1)

    def say(self, msg):
        line = f"[campaign {now_s()}] {msg}"
        print(line, flush=True)
        if self.log:
            self.log.write(line + "\n")

    def load(self):
        with open(self.state_path) as f:
            self.st = json.load(f)

    def save(self):
        self.st["updated"] = now_s()
        tmp = self.state_path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self.st, f, indent=1, ensure_ascii=False)
        os.replace(tmp, self.state_path)

    def alert(self, level, msg, run=None):
        rec = {"t": int(time.time()), "time": now_s(), "level": level, "msg": msg, "run": run,
               "entry": self.st.get("current")}
        with open(os.path.join(self.dir, "alerts.jsonl"), "a") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        self.say(f"{level.upper()}: {msg}")

    def write_status(self, status):
        status = dict(status, campaign=self.name, campaign_status=self.st["status"], entry=self.st.get("current"),
                      total=len(self.st["entries"]))
        tmp = os.path.join(self.dir, "status.json.tmp")
        with open(tmp, "w") as f:
            json.dump(status, f, indent=1, ensure_ascii=False)
        os.replace(tmp, os.path.join(self.dir, "status.json"))

    def sh(self, args, check=True):
        """Runs a repro script with output to campaign.log; returns the exit code."""
        self.say("$ " + " ".join(args))
        r = subprocess.run(args, cwd=EVO_ROOT, stdout=self.log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        if check and r.returncode != 0:
            raise Fatal(f"{' '.join(args)} exited with {r.returncode}")
        return r.returncode

    # ---------------- configuration ----------------
    @staticmethod
    def set_track_dependency(v):
        src = open(CRAWLER_SH).read()
        new, n = re.subn(r"(?m)^(\s*TRACK_DEPENDENCY=)\d+\s*$", lambda mo: f"{mo.group(1)}{v}", src)
        if n != 1:
            raise Fatal(f"Crawler.sh: {n} TRACK_DEPENDENCY= lines, expected exactly 1")
        if new != src:
            open(CRAWLER_SH, "w").write(new)

    @staticmethod
    def iterations(hours):
        return max(1, round(hours * 6))

    # ---------------- one entry ----------------
    def current_target(self, crawler):
        link = os.path.join(EVO_ROOT, "evo-runs" if crawler == "evocrawl" else "bw-runs", "current")
        return os.path.realpath(link) if os.path.islink(link) else None

    def preflight(self, e):
        need = 20 if e["hours"] >= 1 else 5
        free = shutil.disk_usage(EVO_ROOT).free / 2**30
        if free < need:
            raise Fatal(f"disk free {free:.1f} GB, {need} GB needed for a {e['hours']} h run")
        if not cw.running(cw.M):
            raise Fatal(f"container {cw.M} is not running")

    def start_run(self, e):
        crawler, td = CONFIGS[e["config"]]
        self.preflight(e)
        if crawler == "evocrawl":
            self.set_track_dependency(td)
            self.sh(["bash", "repro/05_config.sh", str(self.iterations(e["hours"]))])
        before = self.current_target(crawler)
        self.sh(["bash", "repro/reset.sh"])
        if crawler == "evocrawl":
            self.sh(["bash", "repro/07_run.sh"])
        else:
            self.sh(["bash", "repro/bw_run.sh", str(e["hours"])])
        run = self.current_target(crawler)
        if not run or run == before:
            raise Fatal("no new run directory after start")
        meta = cw.load(os.path.join(run, "run.json")) or {}
        if meta.get("config") != e["config"]:
            raise Fatal(f"run.json has config {meta.get('config')}, plan says {e['config']}")
        return run

    def stop_run(self, crawler):
        if crawler == "evocrawl":
            rc = self.sh(["bash", "repro/stop.sh"], check=False)
            if rc not in (0, 141):          # 141: older stop.sh (SIGPIPE from status.sh | head), stopped anyway
                self.alert("warn", f"stop.sh exited with {rc}")
        else:
            self.sh(["bash", "repro/bw_stop.sh"], check=False)

    def wait_bw_exit(self, run, limit=180):
        t0 = time.time()
        while time.time() - t0 < limit:
            pids = [p for p in os.listdir(run) if p.startswith("p") and os.path.isfile(os.path.join(run, p, "pid"))]
            if not any(cw.pid_alive(os.path.join(run, p, "pid")) for p in pids):
                return True
            time.sleep(5)
        return False

    def monitor(self, run, crawler):
        """Watches until the run ends. Returns ('done'|'overtime', status) or raises Fatal."""
        meta = cw.load(os.path.join(run, "run.json")) or {}
        planned_end = meta.get("planned_end_epoch") or meta.get("deadline_epoch")
        prev, seen = None, set()
        while True:
            st = cw.check(run, prev)
            prev = st
            self.write_status(st)
            for item in st["fatal"] + st["warnings"]:
                if item["key"] not in seen:
                    seen.add(item["key"])
                    self.alert("fatal" if item in st["fatal"] else "warn", item["msg"], run)
            if st["fatal"]:
                raise Fatal("; ".join(f["msg"] for f in st["fatal"]))
            now = time.time()
            done = os.path.exists(os.path.join(run, "snapshot.done"))
            if crawler == "evocrawl":
                if done or (now > planned_end + 300 and not cw.alive(cw.CRAWLER_PAT)):
                    return "done", st
                if now > planned_end + 900:
                    return "overtime", st
            else:
                if done or os.path.exists(os.path.join(run, "end_epoch")):
                    return "done", st
                if now > planned_end + 900:
                    return "overtime", st
            time.sleep(POLL)

    def archive(self, run, e, note):
        args = ["bash", "repro/archive.sh", run, "--rep", str(e["rep"]), "--dest", self.st["dest"]]
        if note:
            args += ["--note", note]
        self.sh(args)
        marker = os.path.join(run, "archived")
        path = open(marker).read().split()[0] if os.path.exists(marker) else None
        if not path or not os.path.isfile(os.path.join(path, "SHA256SUMS")):
            raise Fatal("archive.sh finished but no archive with SHA256SUMS found")
        return path

    def post_check(self, path, e):
        """Issues found in the archive (empty list = fine)."""
        issues = []
        md = cw.load(os.path.join(path, "metadata.json")) or {}
        inc = md.get("incidents") or {}
        an = inc.get("anomalies") or []
        if an:
            issues.append(f"anomaly: {[a.get('type') for a in an]}")
        if e["config"] != "bw":
            ch = (md.get("times") or {}).get("crawl_hours")
            want = self.iterations(e["hours"]) / 6
            if isinstance(ch, (int, float)) and ch < 0.9 * want:
                issues.append(f"crawl time {ch} h < 90% of {want} h")
        miss = md.get("data_missing")
        if miss:
            issues.append(f"missing data: {miss}")
        return issues

    def run_entry(self, i, adopt_run=None):
        e = self.st["entries"][i]
        crawler, _ = CONFIGS[e["config"]]
        self.st["current"] = i
        label = f"entry {i + 1}/{len(self.st['entries'])}: {e['config']} r{e['rep']} {e['hours']} h"
        run = adopt_run
        try:
            if run:
                self.say(f"Re-attaching to {label}: {run}")
            else:
                self.say(f"Starting {label}")
                e.update(status="starting", started=now_s())
                self.save()
                run = self.start_run(e)
            e.update(status="running", run=run)
            self.save()
            self.alert("info", f"running {label} ({os.path.basename(run)})", run)
            how, st = self.monitor(run, crawler)
            note = None
            if how == "overtime":
                self.alert("warn", "15 min past the planned end: forcing a stop", run)
                note = "Campaign: forced stop, 15 min past the planned end"
            self.stop_run(crawler)
            if crawler == "blackwidow" and not self.wait_bw_exit(run):
                raise Fatal("BlackWidow still running 3 min after stop")
            e["status"] = "archiving"
            self.save()
            path = self.archive(run, e, note)
            issues = self.post_check(path, e) + (["forced stop (overtime)"] if how == "overtime" else [])
            e.update(status="archived", archive=path, ended=now_s(), issues=issues)
            self.save()
            self.alert("info", f"finished {label} -> {os.path.basename(path)}"
                       + (f" | check: {issues}" if issues else ""), run)
            return issues
        except Fatal as ex:
            e.update(status="failed", error=str(ex), ended=now_s(), run=run)
            self.st["status"] = "failed"
            self.save()
            self.alert("fatal", f"{label} failed: {ex}", run)
            if run:
                self.stop_run(crawler)
                if crawler == "blackwidow":
                    self.wait_bw_exit(run)
                try:
                    path = self.archive(run, e, f"ERROR (campaign): {ex}"[:300])
                    e["archive"] = path
                    self.alert("info", f"archived failed run -> {os.path.basename(path)} (no reset, campaign stopped)", run)
                except Exception as ex2:
                    self.alert("fatal", f"archiving the failed run failed: {ex2}; server data is intact, not reset", run)
                self.save()
            raise
        finally:
            # Restore only once the entry has ended (archive.sh has saved git.diff with TRACK_DEPENDENCY=0).
            # If campaign.py is killed mid-run, leave it: monit.py restarts crawlers through pm2, not Crawler.sh.
            if e["config"] == "nodt" and e.get("status") in ("archived", "failed"):
                try:
                    self.set_track_dependency("1")
                except Exception as ex3:
                    self.say(f"Could not restore TRACK_DEPENDENCY=1: {ex3}")

    def loop(self, adopt_index=None):
        self.st["status"] = "running"
        self.save()
        stop_file = os.path.join(self.dir, "stop_after_run")
        for i, e in enumerate(self.st["entries"]):
            if e["status"] == "archived":
                continue
            adopt = e.get("run") if (adopt_index == i) else None
            try:
                issues = self.run_entry(i, adopt)
            except Fatal:
                self.write_status({"health": "fatal", "t": int(time.time()), "time": now_s()})
                return 1
            last = all(x["status"] == "archived" for x in self.st["entries"])
            if last:
                break
            reason = None
            if os.path.exists(stop_file):
                os.remove(stop_file)
                reason = "stop_after_run file present"
            elif e.get("pause"):
                reason = "plan pauses after this entry"
            elif issues:
                reason = f"archive check: {issues}"
            if reason:
                self.st["status"] = "paused"
                self.st["paused_reason"] = reason
                self.save()
                self.alert("info", f"paused: {reason}. Continue: python3 -I repro/campaign.py resume {self.name}")
                self.write_status({"health": "paused", "t": int(time.time()), "time": now_s()})
                return 0
        self.st["status"] = "done"
        self.st.pop("paused_reason", None)
        self.save()
        self.alert("info", "campaign finished")
        self.write_status({"health": "done", "t": int(time.time()), "time": now_s()})
        return 0


def parse_plan(path):
    entries = []
    for n, line in enumerate(open(path), 1):
        line = line.split("#", 1)[0].split()
        if not line:
            continue
        if len(line) not in (3, 4) or line[0] not in CONFIGS or (len(line) == 4 and line[3] != "pause"):
            sys.exit(f"{path}:{n}: expected `<evocrawl|nodt|bw> <rep> <hours> [pause]`")
        entries.append({"config": line[0], "rep": int(line[1]), "hours": float(line[2]),
                        "pause": len(line) == 4, "status": "pending"})
    if not entries:
        sys.exit("Empty plan")
    return entries


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("start"); s.add_argument("plan"); s.add_argument("--name"); s.add_argument("--dest", default="results")
    r = sub.add_parser("resume"); r.add_argument("name")
    t = sub.add_parser("status"); t.add_argument("name")
    a = ap.parse_args()

    if a.cmd == "status":
        c = Campaign(a.name); c.load()
        print(json.dumps(c.st, indent=1, ensure_ascii=False))
        sp = os.path.join(c.dir, "status.json")
        if os.path.exists(sp):
            print(open(sp).read())
        return 0

    if a.cmd == "start":
        name = a.name or os.path.splitext(os.path.basename(a.plan))[0]
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", name):
            sys.exit(f"Invalid name: {name}")
        c = Campaign(name)
        if os.path.exists(c.state_path):
            sys.exit(f"Campaign {name} exists ({c.state_path}): use resume or another --name")
        os.makedirs(c.dir, exist_ok=True)
        shutil.copy(a.plan, os.path.join(c.dir, "plan.txt"))
        c.st = {"name": name, "plan": os.path.abspath(a.plan), "dest": os.path.abspath(a.dest),
                "created": now_s(), "status": "new", "entries": parse_plan(a.plan),
                "boot_id": open("/proc/sys/kernel/random/boot_id").read().strip()}
        c.open_log()
        c.save()
        adopt = None
    else:
        c = Campaign(a.name)
        c.load()
        c.open_log()
        if c.st["status"] == "done":
            sys.exit("Campaign already finished")
        adopt = None
        for i, e in enumerate(c.st["entries"]):
            if e["status"] in ("starting", "running", "archiving"):
                run = e.get("run")
                if e["status"] == "running" and run and os.path.isdir(run) and not os.path.exists(os.path.join(run, "archived")):
                    adopt = i      # campaign.py was killed mid-run: re-attach to that entry
                else:
                    sys.exit(f"Entry {i + 1} is {e['status']} (run={run}): check it by hand before continuing")
            if e["status"] == "failed":
                sys.exit(f"Entry {i + 1} failed ({e.get('error')}): once handled, set its status to pending in state.json")
        c.st.pop("paused_reason", None)

    def on_term(sig, frame):
        c.say(f"Signal {sig}: campaign.py exits, the running crawl continues; re-attach with resume")
        sys.exit(130)
    signal.signal(signal.SIGTERM, on_term)
    signal.signal(signal.SIGHUP, on_term)
    c.say(f"{a.cmd} campaign {c.name}: {len(c.st['entries'])} entries, archives in {c.st['dest']}")
    return c.loop(adopt)


if __name__ == "__main__":
    sys.exit(main())
