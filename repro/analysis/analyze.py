"""Analyzes archived runs: metrics R1-R11 and figures F1, F2, written as report.md, CSV and PNG files.

Usage:  source repro/env.sh      (node 12 for the paper's deduplicate.js)
        python3 -I repro/analysis/analyze.py results/kanboard-*-r[1-3]-* [--marks 8h,12h] [--out DIR]
          --marks   time marks from the first request of each run (e.g. 30m,8h,12h); runs shorter than a mark
                    are left out of it (no extrapolation)
          --step    F1 curve step in minutes (default 10)
          --window  window for matching a POST with a DB write, seconds (default 1)
          --out     output directory (default results/analysis-<app>-<time>)
Each run is computed from its archive; the slow part (reading coverage) is cached in <archive>/analysis_cache/.
Across runs: mean ± standard deviation (n-1); Welch's t-test when each side has >= 2 runs; the line split (R2)
is computed both on the union of runs and as the mean over run pairs.
"""
import argparse, collections, csv, itertools, json, os, re, statistics, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import runs as R  # noqa: E402

LABEL = {"evocrawl": "EvoCrawl", "nodt": "EvoCrawl-nodt", "bw": "BlackWidow"}
ORDER = ["evocrawl", "nodt", "bw"]
COLOR = {"evocrawl": "#257de0", "bw": "#f47230", "nodt": "#00b894"}   # first 3 slots of the reference palette (all pairs validated)
TEXT, TEXT2, GRID, NEUTRAL = "#191919", "#666666", "#e6e6e6", "#b3b3b3"
PAIRS = [("evocrawl", "bw"), ("evocrawl", "nodt")]
PAPER = {"kanboard": {"R1": "EvoCrawl 15376, BlackWidow 5250 dòng (24h) -> +192% (Bảng VII); p = 0.000719 (Bảng III)",
                      "R2_bw": "10130 / 5246 / 4 (Bảng VII)", "R2_nodt": "4484 / 10892 / 246 (Bảng VIII)",
                      "R4": "17 / 5 / 0 -> 22 vs 5 (Bảng IV)"},
         "wordpress": {"R1": "+110% (Bảng VII); p = 0.00096 (Bảng III)", "R2_bw": "57398 / 45868 / 3368 (Bảng VII)",
                       "R2_nodt": "29676 / 73590 / 21738 (Bảng VIII)", "R4": "8 / 7 / 2 -> 15 vs 9 (Bảng IV)"}}


def parse_mark(s):
    m = re.fullmatch(r"([\d.]+)\s*([mh])", s.strip())
    if not m:
        raise SystemExit(f"Invalid mark: {s} (e.g. 30m, 8h)")
    return int(float(m.group(1)) * (60 if m.group(2) == "m" else 3600))


def mark_name(s):
    return f"{s // 3600:g}h" if s % 3600 == 0 else f"{s / 60:g}m"


def md_table(head, rows):
    out = ["| " + " | ".join(map(str, head)) + " |", "|" + "|".join("---" for _ in head) + "|"]
    out += ["| " + " | ".join("" if v is None else str(v) for v in r) + " |" for r in rows]
    return "\n".join(out)


def msd(xs, fmt="{:.0f}"):
    xs = [x for x in xs if x is not None]
    if not xs:
        return "–"
    if len(xs) == 1:
        return f"{fmt.format(xs[0])} (n=1)"
    return f"{fmt.format(statistics.mean(xs))} ± {fmt.format(statistics.stdev(xs))} (n={len(xs)})"


def welch(a, b):
    if len(a) < 2 or len(b) < 2:
        return None, f"chưa đủ lượt (n = {len(a)} và {len(b)}; cần ≥ 2 mỗi bên)"
    try:
        from scipy import stats
    except Exception:
        return None, "thiếu scipy"
    if statistics.pstdev(a) == 0 and statistics.pstdev(b) == 0:
        return None, "phương sai bằng 0"
    t, p = stats.ttest_ind(a, b, equal_var=False)
    return p, f"t = {t:.2f}, p = {p:.3g}"


def plot_curves(curves, out_png, title):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(7.5, 4.2), dpi=150)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(NEUTRAL)
    ax.tick_params(colors=TEXT2, labelsize=8)
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    for cfg in ORDER:
        if cfg not in curves:
            continue
        reps = curves[cfg]
        n = min(len(c) for c in reps)
        xs = [reps[0][i][0] for i in range(n)]
        ys = [[c[i][1] for c in reps] for i in range(n)]
        mean = [statistics.mean(v) for v in ys]
        if len(reps) > 1:
            ax.fill_between(xs, [min(v) for v in ys], [max(v) for v in ys], color=COLOR[cfg], alpha=0.15, linewidth=0)
        ax.plot(xs, mean, color=COLOR[cfg], linewidth=2, solid_capstyle="round",
                label=f"{LABEL[cfg]} (n={len(reps)})")
        ax.annotate(f"{LABEL[cfg]}  {mean[-1]:,.0f}".replace(",", "."), (xs[-1], mean[-1]), xytext=(6, 0),
                    textcoords="offset points", va="center", fontsize=8, color=TEXT)
    ax.set_xlabel("phút từ request đầu tiên", color=TEXT2, fontsize=9)
    ax.set_ylabel("dòng PHP đã chạy (tích lũy)", color=TEXT2, fontsize=9)
    ax.set_title(title, color=TEXT, fontsize=10, loc="left")
    ax.legend(frameon=False, fontsize=8, labelcolor=TEXT, loc="lower right")
    ax.margins(x=0.02)
    ax.set_ylim(bottom=0)                  # zero baseline, no exaggerated differences
    xmax = ax.get_xlim()[1]
    ax.set_xlim(right=xmax * 1.12)          # room for end-of-line labels
    fig.tight_layout()
    fig.savefig(out_png)
    plt.close(fig)


def plot_split(bars, out_png, title):
    """bars: list (nhãn, cfg_a, cfg_b, chỉ_a, cả_hai, chỉ_b)."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(7.5, 0.9 + 0.75 * len(bars)), dpi=150)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(NEUTRAL)
    ax.tick_params(colors=TEXT2, labelsize=8)
    ax.grid(axis="x", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    for i, (lab, a, b, only_a, both, only_b) in enumerate(bars):
        y = len(bars) - 1 - i
        left = 0
        for val, col, name in ((only_a, COLOR[a], f"chỉ {LABEL[a]}"), (both, NEUTRAL, "cả hai"),
                               (only_b, COLOR[b], f"chỉ {LABEL[b]}")):
            ax.barh(y, val, left=left, height=0.55, color=col, edgecolor="white", linewidth=2)
            if val > 0:
                txt = f"{name}\n{val:,.0f}".replace(",", ".")
                inside = val > 0.12 * (only_a + both + only_b)
                ax.text(left + val / 2 if inside else left + val + 40, y, txt, va="center",
                        ha="center" if inside else "left", fontsize=7, color=TEXT)
            left += val
    ax.set_yticks(range(len(bars)))
    ax.set_yticklabels([b[0] for b in reversed(bars)], fontsize=8, color=TEXT)
    ax.set_xlabel("số dòng PHP", color=TEXT2, fontsize=9)
    ax.set_title(title, color=TEXT, fontsize=10, loc="left")
    fig.tight_layout()
    fig.savefig(out_png)
    plt.close(fig)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("runs", nargs="+")
    ap.add_argument("--marks", default="8h,12h")
    ap.add_argument("--step", type=float, default=10)
    ap.add_argument("--window", type=int, default=1)
    ap.add_argument("--out")
    ap.add_argument("--allow-duplicate-reps", action="store_true",
                    help="accept several runs with the same config and rep (e.g. trial runs on two hosts)")
    args = ap.parse_args()

    runs = [R.Run(p) for p in args.runs]
    apps = {r.app for r in runs}
    if len(apps) != 1:
        raise SystemExit(f"All runs must be for the same app, got: {apps}")
    app = apps.pop()
    # The same run given twice (e.g. fetched into two directories) would be counted twice
    seen = {}
    for r in runs:
        k = (r.host, r.rj.get("start_epoch"))
        if k in seen:
            raise SystemExit(f"Same run given twice: {seen[k]} and {r.path}")
        seen[k] = r.path
    dup = collections.defaultdict(list)
    for r in runs:
        dup[(r.config, r.rep)].append(f"{r.path} ({r.host})")
    dup = {k: v for k, v in dup.items() if len(v) > 1}
    if dup and not args.allow_duplicate_reps:
        raise SystemExit("Several runs with the same config and rep:\n" + "\n".join(
            f"  {c} r{n}: " + ", ".join(v) for (c, n), v in dup.items()) + "\nUse --allow-duplicate-reps if intended.")
    names = collections.Counter(r.name for r in runs)
    for r in runs:
        if names[r.name] > 1:
            # keeps report rows and summary.json keys distinct
            r.name = f"{r.name}@{r.host}-{time.strftime('%H%M', time.gmtime(r.rj.get('start_epoch') or 0))}UTC"
    runs.sort(key=lambda r: (ORDER.index(r.config) if r.config in ORDER else 9, r.rep))
    groups = {c: [r for r in runs if r.config == c] for c in ORDER if any(r.config == c for r in runs)}
    marks = [parse_mark(m) for m in args.marks.split(",")]
    out = args.out or os.path.join(os.environ.get("RESULTS_DIR", os.path.dirname(runs[0].path)),
                                   f"analysis-{app}-{time.strftime('%Y%m%d-%H%M')}")
    os.makedirs(out, exist_ok=True)
    print(f"Analyzing {len(runs)} runs ({app}) -> {out}", file=sys.stderr)
    for r in runs:
        r.coverage()

    S = {"app": app, "marks": [mark_name(m) for m in marks],
         "runs": {r.name: {"host": r.host, "config": r.config, "rep": r.rep, "path": r.path} for r in runs}}
    rep = [f"# Kết quả phân tích — {app}", "",
           f"Tạo lúc {time.strftime('%Y-%m-%d %H:%M')} bằng `repro/analysis/analyze.py`. Mốc tính từ request đầu tiên "
           f"của mỗi lượt; lượt ngắn hơn mốc thì không tính ở mốc đó.", ""]
    rep += ["## Các lượt", "", md_table(
        ["lượt", "máy", "cấu hình", "lần", "bắt đầu (giờ VN)", "thời lượng crawl", "file coverage", "ghi chú / thiếu dữ liệu"],
        [[r.name, r.host, LABEL.get(r.config, r.config), r.rep, (r.meta["times"]["start"] or {}).get("vn", "")[:16],
          f"{r.length_s / 3600:.2f} h", r.coverage()["n_files"],
          "; ".join(([r.meta["incidents"].get("note")] if r.meta["incidents"].get("note") else []) +
                    r.meta.get("data_missing", []))[:300]] for r in runs]), ""]

    # ================= R1 =================
    rep += ["## R1 — Số dòng PHP được phủ (giá trị > 0)", ""]
    rows, r1 = [], {}
    for r in runs:
        vals = {}
        for m in marks:
            if r.covers(m):
                vals[m] = {"exec": len(r.lines_at(m)), "novendor": len(r.lines_at(m, vendor=False)),
                           "collect": len(r.lines_at(m, "collect"))}
        r1[r.name] = vals
        S["runs"].setdefault(r.name, {})["R1"] = {mark_name(k): v for k, v in vals.items()}
        rows.append([r.name] + [f"{vals[m]['exec']} / {vals[m]['novendor']} / {vals[m]['collect']}" if m in vals else "–"
                                for m in marks])
    rep += ["Mỗi ô: tất cả / bỏ `vendor/` / kiểu `collect.py` (giá trị khác −1, có tính dòng −2).", "",
            md_table(["lượt"] + [mark_name(m) for m in marks], rows), ""]
    rows = []
    for cfg, rs in groups.items():
        rows.append([LABEL[cfg]] + [(msd([r1[r.name][m]["exec"] for r in rs if m in r1[r.name]]) + "<br>bỏ vendor/: " +
                                     msd([r1[r.name][m]["novendor"] for r in rs if m in r1[r.name]]))
                                    if any(m in r1[r.name] for r in rs) else "–" for m in marks])
    rep += ["Trung bình ± độ lệch chuẩn:", "", md_table(["cấu hình"] + [mark_name(m) for m in marks], rows), ""]
    for a, b in PAIRS:
        if a in groups and b in groups:
            cells = []
            for m in marks:
                xa = [r1[r.name][m]["exec"] for r in groups[a] if m in r1[r.name]]
                xb = [r1[r.name][m]["exec"] for r in groups[b] if m in r1[r.name]]
                cells.append(f"{mark_name(m)}: {statistics.mean(xa) / statistics.mean(xb) - 1:+.0%}" if xa and xb else f"{mark_name(m)}: –")
            rep.append(f"- Mức tăng {LABEL[a]} so với {LABEL[b]} (trung bình): " + ", ".join(cells))
    rep += [f"- Paper: {PAPER.get(app, {}).get('R1', '–')}", ""]

    # ================= R2 + F2 =================
    rep += ["## R2 — Phân tách dòng giữa hai cấu hình (kiểu Bảng VII/VIII)", "",
            "*Hợp*: gộp tập dòng của mọi lượt mỗi cấu hình rồi so. *Theo cặp*: so từng cặp lượt (mọi tổ hợp), lấy trung "
            "bình ± độ lệch chuẩn. Paper không nói rõ dùng cách nào (mục 8).", ""]
    bars, r2 = [], {}
    for a, b in PAIRS:
        if a not in groups or b not in groups:
            continue
        rows = []
        for m in marks:
            ra = [r for r in groups[a] if r.covers(m)]
            rb = [r for r in groups[b] if r.covers(m)]
            if not ra or not rb:
                continue
            A = set().union(*(r.lines_at(m) for r in ra))
            B = set().union(*(r.lines_at(m) for r in rb))
            pw = [(len(x - y), len(x & y), len(y - x)) for x, y in
                  ((p.lines_at(m), q.lines_at(m)) for p, q in itertools.product(ra, rb))]
            r2[f"{a}_vs_{b}_{mark_name(m)}"] = {"union": [len(A - B), len(A & B), len(B - A)],
                                                "pairwise": pw, "n": [len(ra), len(rb)]}
            rows.append([mark_name(m), f"{len(A - B)} / {len(A & B)} / {len(B - A)}",
                         " / ".join(msd([p[i] for p in pw]) for i in range(3)), f"{len(ra)} × {len(rb)}"])
            bars.append((f"{LABEL[a]} vs {LABEL[b]} — {mark_name(m)}", a, b, len(A - B), len(A & B), len(B - A)))
        rep += [f"### {LABEL[a]} vs {LABEL[b]}", "",
                md_table(["mốc", f"hợp: chỉ {LABEL[a]} / cả hai / chỉ {LABEL[b]}", "theo cặp (trung bình ± sd)", "số lượt"], rows),
                "", f"Paper: {PAPER.get(app, {}).get('R2_' + b, '–')}", ""]
    S["R2"] = r2
    if bars:
        plot_split(bars, os.path.join(out, "F2_phan_tach_dong.png"), f"F2 — Phân tách dòng PHP ({app}, hợp các lượt)")
        with open(os.path.join(out, "F2_phan_tach_dong.csv"), "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["so_sanh", "chi_a", "ca_hai", "chi_b"])
            w.writerows([[b[0], b[3], b[4], b[5]] for b in bars])
        rep += ["![F2](F2_phan_tach_dong.png)", ""]

    # ================= R3 =================
    rep += ["## R3 — Kiểm định (Welch t-test trên số dòng mỗi lượt)", ""]
    rows, r3 = [], {}
    for a, b in PAIRS:
        if a in groups and b in groups:
            for m in marks:
                xa = [r1[r.name][m]["exec"] for r in groups[a] if m in r1[r.name]]
                xb = [r1[r.name][m]["exec"] for r in groups[b] if m in r1[r.name]]
                p, txt = welch(xa, xb)
                r3[f"{a}_vs_{b}_{mark_name(m)}"] = p
                rows.append([f"{LABEL[a]} vs {LABEL[b]}", mark_name(m), txt])
    S["R3"] = r3
    rep += [md_table(["so sánh", "mốc", "kết quả"], rows), "", f"Paper: Bảng III (xem R1). Paper không nêu tên phép kiểm định (mục 8).", ""]

    # ================= F1 =================
    step = args.step * 60
    curves = {}
    with open(os.path.join(out, "F1_duong_cong.csv"), "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["cau_hinh", "luot", "phut", "so_dong"])
        for cfg, rs in groups.items():
            curves[cfg] = []
            for r in rs:
                c = r.curve(step, r.length_s)
                curves[cfg].append(c)
                w.writerows([[cfg, r.name, f"{x:g}", y] for x, y in c])
    plot_curves(curves, os.path.join(out, "F1_duong_cong.png"),
                f"F1 — Độ phủ tích lũy theo thời gian ({app}; đường = trung bình, vùng = min–max)")
    rep += ["## F1 — Đường cong độ phủ", "", "![F1](F1_duong_cong.png)", "",
            f"Số liệu: `F1_duong_cong.csv` (mỗi {args.step:g} phút). Trung bình chỉ vẽ tới lượt ngắn nhất của mỗi cấu hình.", ""]

    # ================= R4 =================
    rep += ["## R4 — Form submit thành công", "",
            f"Phía server (mọi cấu hình): POST (trừ đăng nhập) có lần ghi DB (trừ bảng sessions) trong ≤ {args.window} giây. "
            "Đếm số `action` khác nhau: nguyên văn / chuẩn hóa kiểu `deduplicate.js` của paper; thêm số action mà lần ghi "
            "có chứa văn bản crawler điền.", ""]
    rows = []
    for r in runs:
        S["runs"][r.name]["R4"] = {}
        for m in marks:
            if not r.covers(m):
                continue
            f = r.forms(m, args.window)
            S["runs"][r.name]["R4"][mark_name(m)] = {k: f[k] for k in ("posts", "actions", "ok_raw", "ok_norm", "ok_paper_norm",
                                                                       "ok_text_norm", "ok_norm_set")}
            rows.append([r.name, mark_name(m), f["posts"], f["ok_raw"], f["ok_paper_norm"], f["ok_text_norm"],
                         "<br>".join(re.sub(r"^/\?controller=", "", u)[:60] for u in f["ok_norm_set"])])
    rep += [md_table(["lượt", "mốc", "POST", "action OK (nguyên văn)", "action OK (chuẩn hóa paper)", "có chữ crawler", "action (chuẩn hóa)"], rows), ""]
    rows = []
    for r in runs:
        fp = r.forms_paper()
        if fp is None:
            continue
        S["runs"][r.name]["R4_paper"] = fp
        if isinstance(fp.get("error"), str):
            rows.append([r.name, "–", fp["error"], "", "", "", ""])
            continue
        for label, v in fp.items():
            if "error" in v:
                rows.append([r.name, label, v["error"], "", "", "", ""])
                continue
            pre = app[:2]
            n = lambda k: len(v[k]) if isinstance(v.get(k), list) else "–"
            rows.append([r.name, label, f"{v['n_insertions']['s' + pre]} / {v['n_insertions']['e' + pre]}",
                         n("s" + pre), n("e" + pre), n("all"), n("de")])
    if rows:
        rep += ["Cách của paper (chỉ EvoCrawl, cả lượt, không cắt mốc được vì file văn bản form không có thời điểm): "
                "`parse.py` + `deduplicate.js`. *insertions_goc* = `a_insertions.json` của bộ đọc (chỉ giải mã file binlog "
                "cuối mỗi vòng); *insertions_binlog_day_du* = mọi token tìm thấy trong toàn bộ binlog.", "",
                md_table(["lượt", "insertions", "số token PM / ESM", "form PM", "form ESM", "gộp", "sau deduplicate (de_*.json)"], rows), ""]
    rep += [f"Paper: {PAPER.get(app, {}).get('R4', '–')}", ""]

    # ================= R5 =================
    rep += ["## R5 — Bản ghi crawler tạo ra (case study)", "",
            "Cuối lượt (dump) theo module: PM = `s" + app[:2] + "…`, ESM = `e" + app[:2] + "…`, BW = `jAEkPot`. "
            "Thời điểm tính bằng phút từ request đầu tiên. INSERT/DELETE đếm từ binlog (gồm cả bản ghi đã bị xóa).", ""]
    rows = []
    for r in runs:
        rec = r.records()
        S["runs"][r.name]["R5"] = rec
        for t, v in rec.items():
            rows.append([r.name, t, v["final"], ", ".join(f"{k} {n}" for k, n in sorted(v["by_module"].items())) or "–",
                         v["binlog_inserts"], v["binlog_deletes"], v["first_insert_min"] if v["first_insert_min"] is not None else "–"])
    rep += [md_table(["lượt", "bảng", "cuối lượt", "theo module", "INSERT", "DELETE", "INSERT đầu tiên (phút)"], rows), ""]

    # ================= R6 =================
    rep += ["## R6 — Cài đặt bị đổi", ""]
    for r in runs:
        sc = r.settings_changes()
        S["runs"][r.name]["R6"] = sc
        rows = [[c["option"], (c["before"] if c["before"] is not None else "(chưa có)")[:30], (c["after"] or "")[:30],
                 c["first_change_min"], c["writes"], "có" if c["crawler_text"] else ""] for c in sc["changes"]]
        rep += [f"**{r.name}** (giá trị đầu lấy từ {sc['source_initial']}): {len(rows)} cài đặt đổi", "",
                md_table(["cài đặt", "trước", "sau", "đổi lần đầu (phút)", "số lần ghi", "chữ crawler"], rows) if rows else "(không có)", ""]

    # ================= R7 =================
    evo = [r for r in runs if r.crawler == "evocrawl"]
    if evo:
        rep += ["## R7 — Hành vi ESM (EvoCrawl)", "",
                "Trang ESM đã xử lý, dựng từ `ev.log` (mỗi dòng có giờ): bắt đầu (phút), thời lượng, số thế hệ, fitness tốt "
                "nhất, độ dài hàng đợi ESM lúc bắt đầu trang.", ""]
        for r in evo:
            ep = r.esm_pages()
            tl = r.timeline()
            if ep is None:
                rep += [f"**{r.name}**: không có ev.log", ""]
                continue
            pages = ep["pages"]
            S["runs"][r.name]["R7"] = {"pages": [{k: p[k] for k in ("url", "start_min", "minutes", "gens", "best", "queue", "finished")}
                                                 for p in pages], "esm_resumes": ep["esm_resumes"], "timeline_source": tl["source"]}
            done = [p for p in pages if p["finished"]]
            rep += [f"**{r.name}**: {len(pages)} trang ({len(done)} xong trọn), {sum(p['gens'] for p in pages)} thế hệ, "
                    f"trung bình {statistics.mean([p['minutes'] for p in done]) if done else 0:.1f} phút/trang xong; "
                    f"ESM nạp lại cache (sau restart) {ep['esm_resumes']} lần.", "",
                    md_table(["#", "trang", "bắt đầu", "phút", "thế hệ", "fitness", "hàng đợi", "xong"],
                             [[i + 1, re.sub(r"^https?://[^/]+/?\??", "", p["url"])[:70] or "/", p["start_min"], p["minutes"],
                               p["gens"], p["best"], p["queue"], "✓" if p["finished"] else "dở"] for i, p in enumerate(pages)]), ""]
            rows = []
            for row in tl["rows"]:
                c = row.get("crawler", {})
                if c.get("pm_explored") is None and c.get("esm_gen") is None:
                    continue                    # row taken before the crawler started
                rows.append([round((row["t"] - r.t0) / 60, 1), c.get("pm_explored"), c.get("pm_queue"), c.get("esm_gen"),
                             c.get("esm_queue"), c.get("depmap_keys"), c.get("depmap_total"), c.get("fitness_max")])
            if rows:
                rep += [f"Theo thời gian (nguồn: {tl['source']}):", "",
                        md_table(["phút", "PM đã thăm", "hàng đợi PM", "thế hệ ESM", "hàng đợi ESM", "DepMap gây lộ",
                                  "DepMap bị lộ", "fitness max"], rows), ""]

    # ================= R8 =================
    if evo:
        rep += ["## R8 — Độ trễ vòng đọc binlog (a_flag.json)", "",
                "Một vòng = ESM ghi `waiting` → bộ đọc ghi `done`. ESM chỉ chờ tối đa 10 × 1 giây rồi dùng kết quả cũ.", ""]
        rows = []
        for r in evo:
            b = r.binlog_rounds()
            S["runs"][r.name]["R8"] = b
            if b is None:
                rows.append([r.name, "không có events.jsonl (lượt chạy trước khi có bộ ghi)", "", "", "", ""])
            else:
                rows.append([r.name, b["rounds"], b["over_10s"], b["median_s"], b["p90_s"], b["max_s"]])
        rep += [md_table(["lượt", "số vòng", "> 10 giây", "trung vị (s)", "p90 (s)", "max (s)"], rows), ""]

    # ================= R9 =================
    bw = [r for r in runs if r.crawler == "blackwidow"]
    if bw:
        rep += ["## R9 — Hành vi BlackWidow", "",
                "Từ log mỗi tiến trình. *GET cuối* / *form cuối*: phút của bước get/form cuối cùng (sau đó chỉ còn sự kiện JS). "
                "*Hạn mức form*: lần đầu BW ghi “visited more than 10 times”. Mỗi đường dẫn URL tối đa 120 GET.", ""]
        rows = []
        with open(os.path.join(out, "R9_bw_buoc_theo_thoi_gian.csv"), "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["luot", "tien_trinh", "phut_bat_dau", "get", "form", "event"])
            for r in bw:
                b = r.bw_behavior(step_s=int(args.step * 60))
                S["runs"][r.name]["R9"] = {p: {k: v for k, v in d.items() if k != "buckets"} for p, d in b.items()}
                for p, d in b.items():
                    e = d["edges"]
                    rows.append([r.name, p, e.get("get", 0), e.get("form", 0), e.get("event", 0), d["distinct_get"],
                                 d["last_min"].get("get"), d["new_get_url_last_min"], d["last_min"].get("form"),
                                 d["form_quota_first_min"], ", ".join(f"{k} {v}" for k, v in d["get_per_path"][:3]),
                                 f"{d['errors']} ({d['toplevel']})"])
                    for mn, cnt in d["buckets"].items():
                        w.writerow([r.name, p, mn, cnt.get("get", 0), cnt.get("form", 0), cnt.get("event", 0)])
        rep += [md_table(["lượt", "tiến trình", "get", "form", "event", "URL GET khác nhau", "GET cuối (phút)",
                          "URL GET mới cuối (phút)", "form cuối (phút)", "hạn mức form (phút)", "GET theo đường dẫn",
                          "lỗi (vòng ngoài)"], rows), "",
                f"Số bước theo từng khoảng {args.step:g} phút: `R9_bw_buoc_theo_thoi_gian.csv`.", ""]

    # ================= R10 =================
    rep += ["## R10 — Môi trường và độ ổn định", ""]
    rows = []
    for r in runs:
        e = r.environment()
        S["runs"][r.name]["R10"] = e
        m = e["machine"] or {}
        fmt = lambda s: f"{s['mean']} / {s['max']}" if s else "–"
        rows.append([r.name, f"{m.get('cpu_model', '')} ({m.get('cpus')} CPU), {m.get('ram_gb')} GB, {m.get('os')}",
                     fmt(e["ram_used_mb"]), fmt(e["cpu_pct_avg"]),
                     "; ".join(f"{k} {fmt(v)}" for k, v in e["crawler_rss_mb"].items()) or "–",
                     ", ".join(f"{k} {v}" for k, v in (e["pm2_restarts"] or {}).items()) or "–",
                     len((e["incidents"] or {}).get("anomalies") or []), e["source"] or "–"])
    rep += [md_table(["lượt", "máy", "RAM máy MB (TB/đỉnh)", "CPU máy % (TB/đỉnh)", "RAM crawler MB (TB/đỉnh)",
                      "pm2 restart", "bất thường", "nguồn"], rows), "",
            "Phiên bản: xem `metadata.json` → `versions`, `run` của từng lượt.", ""]

    # ================= R11 =================
    rep += ["## R11 — Dữ liệu thô", ""]
    rows = []
    for r in runs:
        c = r.raw_counts()
        S["runs"][r.name]["R11"] = c
        rows.append([r.name, c["crawl_hours"], c["coverage_files"], c["requests"], c["posts"], c["http_5xx"],
                     f"{c['binlog_bytes'] / 2**20:.0f}", f"{c['archive_bytes'] / 2**20:.0f}"])
    rep += [md_table(["lượt", "giờ crawl", "file coverage", "request", "POST", "5xx", "binlog (MB)", "archive nén (MB)"], rows), ""]

    with open(os.path.join(out, "report.md"), "w") as fh:
        fh.write("\n".join(rep) + "\n")
    with open(os.path.join(out, "summary.json"), "w") as fh:
        json.dump(S, fh, indent=1, ensure_ascii=False, default=lambda o: sorted(o) if isinstance(o, set) else str(o))
    print(os.path.join(out, "report.md"))


if __name__ == "__main__":
    main()
