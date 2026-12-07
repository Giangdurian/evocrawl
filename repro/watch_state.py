"""Logs EvoCrawl state changes. Read only.

The EvoCrawl state files are overwritten constantly. This script checks their mtime every 0.5 s, re-reads a file
only when it changed, and appends a JSON line to <run>/events.jsonl whenever the value changes:
  flag      inputs_detection/data/a_flag.json: "waiting" (ESM asks for a binlog read) / "done" (reader finished).
            The ESM waits at most 10 x 1 s; one round = t(done) - t(waiting) (R8).
            rewrite = true: the file was written again with the same status.
  ins       a_insertions.json: PM / ESM marker values seen in the DB
  gen       data/<app>/a_next_gen.json: ESM generation
  esm_page  head of the ESM queue (a_pqueue.json) and queue length
  esm_done  ESM pages finished (a_ev_exploredpages.json)
  depmap    a_dependantelements.json: revealing elements / revealed elements
  fitness   a_new_seq_population.json: best fitness and number of sequences
  pm_page   current PM page (a_sim_crawler_cache.json) and PM pages visited
Partially written JSON is skipped and read again later. Crawler.sh deletes data/<app> at start; missing files are
waited for. Exits when <run>/snapshot.done or <run>/snapshot.stop exists.
Usage:  python3 -I repro/watch_state.py <run_dir> [--poll 0.5]
"""
import argparse, json, os, time

EVO_ROOT = os.environ.get("EVO_ROOT", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def load(path):
    with open(path) as f:
        return json.load(f)


def count_lines(path):
    with open(path, "rb") as f:
        return sum(1 for _ in f)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("run")
    ap.add_argument("--poll", type=float, default=0.5)
    args = ap.parse_args()
    run = os.path.realpath(args.run)
    meta = load(os.path.join(run, "run.json"))
    app = meta["app"]
    pre = app[:2]
    D = os.path.join(EVO_ROOT, "data", app)
    I = os.path.join(EVO_ROOT, "inputs_detection", "data")

    # event name -> (file, reader); values are dicts, logged when they differ from the last one
    def flag(p):
        return {"status": load(p).get("status")}

    def ins(p):
        d = load(p)
        return {"pm": len(d.get("s" + pre, [])), "esm": len(d.get("e" + pre, []))}

    def gen(p):
        return {"gen": load(p)}

    def esm_page(p):
        h = load(p)["_heap"]
        return {"page": h[0]["key"] if h else "", "queue": len(h)}

    def esm_done(p):
        return {"n": len(load(p))}

    def depmap(p):
        d = load(p)
        return {"keys": len(d), "total": sum(len(v) for v in d.values() if isinstance(v, list))}

    def fitness(p):
        pop = load(p)
        fs = [s.get("fs") for s in pop if isinstance(s, dict) and isinstance(s.get("fs"), (int, float))]
        return {"max": max(fs) if fs else None, "n": len(fs)}

    def pm_page(p):
        return {"page": load(p).get("page"), "explored": count_lines(os.path.join(D, "a_sim_exploredpages.txt"))
                if os.path.exists(os.path.join(D, "a_sim_exploredpages.txt")) else 0}

    watch = {"flag": (f"{I}/a_flag.json", flag), "ins": (f"{I}/a_insertions.json", ins),
             "gen": (f"{D}/a_next_gen.json", gen), "esm_page": (f"{D}/a_pqueue.json", esm_page),
             "esm_done": (f"{D}/a_ev_exploredpages.json", esm_done), "depmap": (f"{D}/a_dependantelements.json", depmap),
             "fitness": (f"{D}/a_new_seq_population.json", fitness), "pm_page": (f"{D}/a_sim_crawler_cache.json", pm_page)}
    mt, last = {}, {}
    out = open(os.path.join(run, "events.jsonl"), "a")
    out.write(json.dumps({"t": round(time.time(), 3), "kind": "start", "poll": args.poll}) + "\n"); out.flush()
    n = 0
    while True:
        n += 1
        if n % 10 == 0 and (os.path.exists(os.path.join(run, "snapshot.done")) or
                            os.path.exists(os.path.join(run, "snapshot.stop"))):
            break
        for kind, (path, fn) in watch.items():
            try:
                st = os.stat(path)
            except FileNotFoundError:
                if mt.get(kind) is not None:
                    mt[kind] = None
                    out.write(json.dumps({"t": round(time.time(), 3), "kind": kind, "missing": True}) + "\n")
                continue
            key = (st.st_mtime_ns, st.st_size)
            if mt.get(kind) == key:
                continue
            try:
                val = fn(path)
            except Exception:
                continue                       # partially written: retry next time (mt not updated)
            mt[kind] = key
            t = round(time.time(), 3)
            if val != last.get(kind):
                last[kind] = val
                out.write(json.dumps({"t": t, "kind": kind, **val}, ensure_ascii=False) + "\n")
            elif kind == "flag":
                out.write(json.dumps({"t": t, "kind": kind, **val, "rewrite": True}) + "\n")
        out.flush()
        time.sleep(args.poll)
    out.write(json.dumps({"t": round(time.time(), 3), "kind": "end"}) + "\n")


if __name__ == "__main__":
    main()
