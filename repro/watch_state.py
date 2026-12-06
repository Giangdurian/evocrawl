"""Bộ ghi thay đổi trạng thái EvoCrawl (kế hoạch 5.3 bước 2; mục 6.0 R7, R8). Chỉ đọc, không đụng crawler.

Các file trạng thái của EvoCrawl bị ghi đè liên tục; script này kiểm thời điểm sửa (mtime) mỗi 0,5 giây và chỉ
đọc lại file khi nó vừa đổi, rồi ghi 1 dòng JSON vào <lượt>/events.jsonl mỗi khi giá trị đổi:
  flag      inputs_detection/data/a_flag.json: "waiting" (ESM nhờ đọc binlog) / "done" (bộ đọc xong).
            ESM chỉ chờ tối đa 10 x 1 giây -> thời gian một vòng đọc = t(done) - t(waiting)  (R8).
            rewrite = true: file được ghi lại nhưng trạng thái không đổi (vd. ESM ghi "waiting" khi vòng trước chưa xong).
  ins       a_insertions.json: số giá trị đánh dấu PM / ESM đã thấy trong DB
  gen       data/<app>/a_next_gen.json: thế hệ ESM
  esm_page  trang đầu hàng đợi ESM (a_pqueue.json) + độ dài hàng đợi
  esm_done  số trang ESM đã xử lý xong (a_ev_exploredpages.json)
  depmap    a_dependantelements.json: số phần tử gây lộ / tổng phần tử bị lộ
  fitness   a_new_seq_population.json: fitness lớn nhất của quần thể, số chuỗi
  pm_page   trang PM đang ở (a_sim_crawler_cache.json) + số trang PM đã thăm
File JSON đọc dở (đang bị ghi) thì bỏ qua, lần sau đọc lại. Crawler.sh xóa data/<app> lúc bắt đầu: file mất thì chờ.
Kết thúc khi có <lượt>/snapshot.done hoặc <lượt>/snapshot.stop.
Dùng:  python3 -I repro/watch_state.py <thư_mục_lượt> [--poll 0.5]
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

    # tên sự kiện -> (file, hàm đọc giá trị); giá trị là dict, ghi khi khác lần trước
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
                continue                       # đang bị ghi dở: lần sau đọc lại (mt chưa cập nhật)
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
