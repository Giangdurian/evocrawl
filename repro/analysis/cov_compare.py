"""Compares code coverage of two runs, in the style of the paper's Table VII.

Input per run: coverages.tar.gz (tar of the container's coverages/) or a coverages/ directory.
Each request writes coverage-<name>-<microtime>.json = {PHP file: {line: value}}; value > 0 = executed,
-1 = not executed, -2 = dead code (the artifact's collect.py counts every value other than -1).
Request times come from the microtime in the file name. Windows start at the first request of each run.

Usage:  python3 -I cov_compare.py A.tar.gz B.tar.gz [--names EvoCrawl,BlackWidow] [--minutes 30] [--step 5]
Prints requests, lines, coverage growth per step, and A\\B, A∩B, B\\A.
"""
import argparse, json, os, re, sys, tarfile

NAME_TS = re.compile(r"-(\d+(?:\.\d+)?)\.json$")
PREFIX = "/var/www/html"


def iter_files(src):
    """(name, time, json content) for each coverage file."""
    if os.path.isdir(src):
        for n in os.listdir(src):
            if n.endswith(".json"):
                with open(os.path.join(src, n), "rb") as f:
                    yield n, f.read()
    else:
        with tarfile.open(src, "r:*") as tar:
            for m in tar:
                if m.isfile() and m.name.endswith(".json"):
                    yield os.path.basename(m.name), tar.extractfile(m).read()


def load(src):
    reqs = []   # (t, executed lines, collect.py-style lines)
    bad = 0
    for name, raw in iter_files(src):
        m = NAME_TS.search(name)
        if not m:
            bad += 1; continue
        try:
            data = json.loads(raw)
        except Exception:
            bad += 1; continue
        ex, col = set(), set()
        for f, lines in data.items():
            if not f.startswith(PREFIX):
                continue
            for ln, v in lines.items():
                if v != -1:
                    col.add((f, ln))
                if v > 0:
                    ex.add((f, ln))
        reqs.append((float(m.group(1)), ex, col))
    reqs.sort(key=lambda r: r[0])
    return reqs, bad


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("a"); ap.add_argument("b")
    ap.add_argument("--names", default="A,B")
    ap.add_argument("--minutes", type=float, default=None, help="only the first N minutes of each run")
    ap.add_argument("--step", type=float, default=5)
    args = ap.parse_args()
    na, nb = args.names.split(",")

    runs = {}
    for name, src in ((na, args.a), (nb, args.b)):
        reqs, bad = load(src)
        t0 = reqs[0][0]
        if args.minutes:
            reqs = [r for r in reqs if r[0] - t0 <= args.minutes * 60]
        runs[name] = (reqs, t0, bad)

    print(f"Window: {'first %g min' % args.minutes if args.minutes else 'whole run'} of each run, from the first request\n")
    sets = {}
    for name, (reqs, t0, bad) in runs.items():
        ex = set().union(*(r[1] for r in reqs)); col = set().union(*(r[2] for r in reqs))
        sets[name] = ex
        dur = (reqs[-1][0] - t0) / 60
        vendor = sum(1 for f, _ in ex if "/vendor/" in f)
        print(f"{name:<11}: {len(reqs)} requests in {dur:.1f} min (bad files {bad}) | executed lines {len(ex)} "
              f"(outside vendor/ {len(ex) - vendor}) | collect.py-style {len(col)} | {len({f for f, _ in ex})} PHP files")

    # Coverage growth over time
    horizon = args.minutes or max((r[-1][0] - t0) / 60 for r, t0, _ in runs.values())
    marks = []
    t = args.step
    while t < horizon + 1e-9:
        marks.append(t); t += args.step
    if not marks or marks[-1] < horizon:
        marks.append(horizon)
    print("\nExecuted lines (cumulative) over time:")
    print("minute    " + "".join(f"{m:>8g}" for m in marks))
    for name, (reqs, t0, _) in runs.items():
        cur, row, i = set(), [], 0
        for mk in marks:
            while i < len(reqs) and reqs[i][0] - t0 <= mk * 60:
                cur |= reqs[i][1]; i += 1
            row.append(len(cur))
        print(f"{name:<10}" + "".join(f"{v:>8}" for v in row))

    A, B = sets[na], sets[nb]
    print(f"\nTable VII style (A = {na}, B = {nb}):")
    print(f"  A\\B (only {na}) = {len(A - B)} | A∩B = {len(A & B)} | B\\A (only {nb}) = {len(B - A)}")
    if B:
        print(f"  {na} vs {nb}: {len(A) / len(B) - 1:+.0%}")


if __name__ == "__main__":
    main()
