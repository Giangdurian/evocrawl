"""Đếm form submit thành công bằng phương pháp phía server (kế hoạch mục 6.3, mục 6.0 R4), dùng chung cho mọi crawler.

Form submit thành công = có request POST tới `action` của form, và trong [t, t + CỬA_SỔ] giây có lần ghi
(INSERT/UPDATE/DELETE) vào một bảng không nằm trong danh sách bỏ qua (sessions đã bị bỏ khi rút gọn binlog).
Kèm theo: lần ghi đó có chứa văn bản crawler điền không. Paper đếm theo thuộc tính `action` → in cả số action
nguyên văn lẫn số action đã thay giá trị id/csrf bằng *.

Đầu vào: access log Apache (có thể .gz) và binlog_writes.tsv(.gz) do binlog_extract.py sinh ra.
Hai nguồn cùng múi giờ (container dùng UTC), độ phân giải 1 giây.
Dùng:  python3 -I forms_server.py access.log.gz binlog_writes.tsv.gz [--window 1] [--start EPOCH --minutes N]
"""
import argparse, calendar, collections, gzip, re, time

LOG = re.compile(r'\[(\d\d/\w{3}/\d{4}:\d\d:\d\d:\d\d) ([+-]\d{4})\] "(\w+) (\S+) [^"]*" (\d{3})')
SKIP_ACTIONS = re.compile(r"controller=AuthController&action=check|wp-login\.php")   # đăng nhập: khai báo sẵn, không tính
ID_PARAM = re.compile(r"((?:^|[?&])(?:[a-z_]*_id|id|csrf_token|token|_wpnonce)=)[^&]*")


def _open(path):
    return gzip.open(path, "rt", errors="replace") if path.endswith(".gz") else open(path, errors="replace")


def parse_access(path):
    """Trả về list (epoch, phương thức, url, mã) cho mọi request."""
    reqs = []
    with _open(path) as f:
        for line in f:
            m = LOG.search(line)
            if m:
                t = calendar.timegm(time.strptime(m.group(1), "%d/%b/%Y:%H:%M:%S"))
                reqs.append((t, m.group(3), m.group(4), int(m.group(5))))
    return reqs


def load_writes(path):
    """binlog_writes.tsv -> dict giây -> list (bảng, thao tác, có_chữ)."""
    writes = collections.defaultdict(list)
    with _open(path) as f:
        for line in f:
            if line.startswith("#"):
                continue
            p = line.rstrip("\n").split("\t")
            if len(p) >= 4 and p[0] != "None":
                writes[int(p[0])].append((p[2], p[1], p[3] == "1"))
    return writes


def normalize(url):
    return ID_PARAM.sub(r"\1*", url)


def compute(reqs, writes, window=1, start=None, minutes=None):
    posts = [r for r in reqs if r[1] == "POST"]
    if start is not None and minutes is not None:
        posts = [p for p in posts if start <= p[0] <= start + minutes * 60]
    per_action = collections.OrderedDict()
    for t, _, url, status in posts:
        if SKIP_ACTIONS.search(url):
            continue
        hit = [w for s in range(t, t + window + 1) for w in writes.get(s, [])]
        a = per_action.setdefault(url, {"post": 0, "ok": 0, "text": 0, "tables": collections.Counter(),
                                        "first_ok": None})
        a["post"] += 1
        if hit:
            a["ok"] += 1
            a["text"] += any(w[2] for w in hit)
            a["tables"].update(w[0] for w in hit)
            if a["first_ok"] is None:
                a["first_ok"] = t
    ok = [u for u, a in per_action.items() if a["ok"]]
    ok_text = [u for u, a in per_action.items() if a["text"]]
    return {
        "posts": sum(a["post"] for a in per_action.values()),
        "actions": len(per_action),
        "ok_raw": len(ok), "ok_norm": len({normalize(u) for u in ok}),
        "ok_text_raw": len(ok_text), "ok_text_norm": len({normalize(u) for u in ok_text}),
        "ok_norm_set": sorted({normalize(u) for u in ok}),
        "per_action": {u: {**a, "tables": dict(a["tables"])} for u, a in per_action.items()},
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("access"); ap.add_argument("writes")
    ap.add_argument("--window", type=int, default=1)
    ap.add_argument("--start", type=float); ap.add_argument("--minutes", type=float)
    args = ap.parse_args()
    r = compute(parse_access(args.access), load_writes(args.writes), args.window, args.start, args.minutes)
    print(f"POST (không tính đăng nhập): {r['posts']} | action khác nhau: {r['actions']}")
    print(f"Form thành công (có ghi DB ≤{args.window}s): {r['ok_raw']} action nguyên văn, {r['ok_norm']} sau khi bỏ id/csrf")
    print(f"  trong đó lần ghi có văn bản crawler: {r['ok_text_raw']} nguyên văn, {r['ok_text_norm']} sau khi bỏ id/csrf")
    print(f"\n{'POST':>5} {'ghi DB':>6} {'có chữ':>6}  action  -> bảng bị ghi")
    for u, a in sorted(r["per_action"].items(), key=lambda x: -x[1]["post"]):
        tabs = ", ".join(f"{k}×{v}" for k, v in sorted(a["tables"].items(), key=lambda x: -x[1])[:4])
        print(f"{a['post']:>5} {a['ok']:>6} {a['text']:>6}  {u[:95]}  -> {tabs}")


if __name__ == "__main__":
    main()
