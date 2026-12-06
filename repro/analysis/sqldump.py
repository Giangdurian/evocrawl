"""Đọc file mysqldump (.sql hoặc .sql.gz) mà không cần MySQL: tên cột lấy từ CREATE TABLE, hàng lấy từ INSERT INTO
(cả kiểu nhiều hàng trên một dòng của mysqldump mặc định lẫn --skip-extended-insert).

Dùng như thư viện:  load(path, only={"projects", "tasks"}) -> {bảng: {"cols": [...], "rows": [tuple, ...]}}
Dùng dòng lệnh:
  python3 -I sqldump.py kanboard.sql.gz --counts                       # số hàng mỗi bảng
  python3 -I sqldump.py kanboard.sql.gz --table settings --cols option,value   # TSV
"""
import argparse, gzip, re, sys

CREATE = re.compile(r"^CREATE TABLE `([^`]+)`")
COLDEF = re.compile(r"^\s+`([^`]+)`\s")
INSERT = re.compile(r"^INSERT INTO `([^`]+)`(?: \([^)]*\))? VALUES ")
TOKEN = re.compile(r"\(|\)|,|'(?:[^'\\]|\\.|'')*'|[^,()']+")
ESC = {"0": "\0", "n": "\n", "r": "\r", "t": "\t", "Z": "\x1a", "b": "\b"}
UNESC = re.compile(r"\\(.)|''")


def _unquote(tok):
    return UNESC.sub(lambda m: ESC.get(m.group(1), m.group(1)) if m.group(1) is not None else "'", tok[1:-1])


def parse_values(s):
    rows, row, depth = [], None, 0
    for m in TOKEN.finditer(s):
        t = m.group(0)
        if t == "(":
            row, depth = [], 1
        elif t == ")":
            if row is not None:
                rows.append(tuple(row))
            row, depth = None, 0
        elif t == ",":
            continue
        elif row is not None:
            if t[0] == "'":
                row.append(_unquote(t))
            else:
                t = t.strip()
                row.append(None if t == "NULL" else t)
    return rows


def _open(path):
    return gzip.open(path, "rt", encoding="utf-8", errors="replace") if path.endswith(".gz") else \
        open(path, encoding="utf-8", errors="replace")


def load(path, only=None):
    res, cur = {}, None
    with _open(path) as f:
        for line in f:
            m = CREATE.match(line)
            if m:
                cur = m.group(1)
                res.setdefault(cur, {"cols": [], "rows": []})["cols"] = []
                continue
            if cur is not None:
                c = COLDEF.match(line)
                if c:
                    res[cur]["cols"].append(c.group(1))
                    continue
                if line.startswith(")"):
                    cur = None
                    continue
            m = INSERT.match(line)
            if m:
                t = m.group(1)
                if only is not None and t not in only:
                    res.setdefault(t, {"cols": [], "rows": []}).setdefault("skipped_lines", 0)
                    res[t]["skipped_lines"] += 1
                    continue
                res.setdefault(t, {"cols": [], "rows": []})["rows"].extend(parse_values(line[m.end():]))
    return res


def dicts(table):
    cols = table["cols"]
    return [dict(zip(cols, r)) for r in table["rows"]]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dump")
    ap.add_argument("--counts", action="store_true")
    ap.add_argument("--table")
    ap.add_argument("--cols")
    args = ap.parse_args()
    if args.counts:
        for t, d in sorted(load(args.dump).items()):
            print(f"{t}\t{len(d['rows'])}")
        return
    if args.table:
        d = load(args.dump, {args.table}).get(args.table, {"cols": [], "rows": []})
        want = args.cols.split(",") if args.cols else d["cols"]
        for r in dicts(d):
            print("\t".join("" if r.get(c) is None else str(r.get(c)).replace("\t", " ").replace("\n", " ") for c in want))


if __name__ == "__main__":
    main()
