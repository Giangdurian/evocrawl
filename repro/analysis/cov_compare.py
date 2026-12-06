"""So sánh độ phủ mã giữa hai lượt chạy (kế hoạch mục 6.2), cùng cách trình bày Bảng VII của paper.

Đầu vào mỗi lượt: file coverages.tar.gz (tar của thư mục coverages/ trong container) hoặc thư mục coverages/.
Mỗi request sinh 1 file coverage-<tên>-<microtime>.json = {file PHP: {dòng: giá trị}}; giá trị > 0 = đã chạy,
-1 = chưa chạy, -2 = code chết (collect.py của artifact tính mọi giá trị khác -1).
Thời điểm request lấy từ microtime trong tên file. Cửa sổ thời gian tính từ request đầu tiên của mỗi lượt.

Dùng:  python3 -I cov_compare.py A.tar.gz B.tar.gz [--names EvoCrawl,BlackWidow] [--minutes 30] [--step 5]
In ra: số request, số dòng, đường tăng độ phủ theo từng mốc, và A\\B, A∩B, B\\A.
"""
import argparse, json, os, re, sys, tarfile

NAME_TS = re.compile(r"-(\d+(?:\.\d+)?)\.json$")
PREFIX = "/var/www/html"


def iter_files(src):
    """Trả về (tên, thời điểm, nội dung json) cho mỗi file coverage."""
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
    reqs = []   # (t, set dòng chạy, set dòng kiểu collect.py)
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
    ap.add_argument("--minutes", type=float, default=None, help="chỉ tính N phút đầu của mỗi lượt")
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

    print(f"Cửa sổ: {'%g phút đầu' % args.minutes if args.minutes else 'toàn bộ'} của mỗi lượt, tính từ request đầu tiên\n")
    sets = {}
    for name, (reqs, t0, bad) in runs.items():
        ex = set().union(*(r[1] for r in reqs)); col = set().union(*(r[2] for r in reqs))
        sets[name] = ex
        dur = (reqs[-1][0] - t0) / 60
        vendor = sum(1 for f, _ in ex if "/vendor/" in f)
        print(f"{name:<11}: {len(reqs)} request trong {dur:.1f} phút (file lỗi {bad}) | dòng đã chạy {len(ex)} "
              f"(ngoài vendor/ {len(ex) - vendor}) | kiểu collect.py {len(col)} | {len({f for f, _ in ex})} file PHP")

    # Đường tăng độ phủ theo thời gian
    horizon = args.minutes or max((r[-1][0] - t0) / 60 for r, t0, _ in runs.values())
    marks = []
    t = args.step
    while t < horizon + 1e-9:
        marks.append(t); t += args.step
    if not marks or marks[-1] < horizon:
        marks.append(horizon)
    print("\nDòng đã chạy (cộng dồn) theo thời gian:")
    print("phút      " + "".join(f"{m:>8g}" for m in marks))
    for name, (reqs, t0, _) in runs.items():
        cur, row, i = set(), [], 0
        for mk in marks:
            while i < len(reqs) and reqs[i][0] - t0 <= mk * 60:
                cur |= reqs[i][1]; i += 1
            row.append(len(cur))
        print(f"{name:<10}" + "".join(f"{v:>8}" for v in row))

    A, B = sets[na], sets[nb]
    print(f"\nKiểu Bảng VII (A = {na}, B = {nb}):")
    print(f"  A\\B (chỉ {na}) = {len(A - B)} | A∩B = {len(A & B)} | B\\A (chỉ {nb}) = {len(B - A)}")
    if B:
        print(f"  {na} so với {nb}: {len(A) / len(B) - 1:+.0%}")


if __name__ == "__main__":
    main()
