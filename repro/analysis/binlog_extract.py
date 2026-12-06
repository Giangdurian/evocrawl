"""Rút gọn binlog MySQL đã giải mã thành bảng TSV các lần ghi (dùng cho R4 form, R5 bản ghi, R6 cài đặt).

Đầu vào (stdin): mysqlbinlog --base64-output=decode-rows -v mysql-bin.0*
Đầu ra (stdout), mỗi dòng một hàng bị ghi:
  epoch  thao_tác  bảng  có_chữ_crawler  token  c1  c2  w1  w2
  - thao_tác: INSERT / UPDATE / DELETE
  - có_chữ_crawler: 1 nếu ảnh SAU khi ghi (phần SET) chứa văn bản crawler điền
    (EvoCrawl: s<app[:2]>###### / e<app[:2]>######; BlackWidow: jAEkPot..., jaekpot@localhost.com)
  - token: các token khớp (cách nhau dấu phẩy)
  - c1, c2: giá trị 2 cột đầu của ảnh sau (DELETE: ảnh trước). Kanboard: settings = (option, value),
    projects = (id, name), tasks = (id, title). Cắt 200 ký tự.
  - w1, w2: 2 cột đầu của ảnh trước (chỉ UPDATE) -> biết cài đặt nào thật sự đổi giá trị (R6)
Bỏ bảng trong --skip (mặc định sessions: Kanboard ghi session mỗi request), nhưng vẫn quét token trong đó.
Hai dòng cuối:
  "#skipped <bảng>=<số>"
  "#all_tokens tok,tok,..."  mọi token EvoCrawl (s<app[:2]>/e<app[:2]> + >= 3 chữ số) ở BẤT KỲ đâu trong binlog,
                             kể cả bảng bị bỏ: giống cách bộ đọc gốc (extract_injected_inputs.py) quét cả file.
Dùng:  mysqlbinlog ... | python3 -I binlog_extract.py --app kanboard | gzip > binlog_writes.tsv.gz
"""
import argparse, calendar, re, sys, time, collections

EV = re.compile(r"^#(\d{6}\s+\d{1,2}:\d\d:\d\d) server id")
ROW = re.compile(r"^### (INSERT INTO|UPDATE|DELETE FROM) `([^`]+)`\.`([^`]+)`")
COL = re.compile(r"^###   @(\d+)=(.*)$")


def clean(v):
    v = v.strip()
    if len(v) >= 2 and v[0] == "'" and v[-1] == "'":
        v = v[1:-1]
    return v.replace("\t", " ").replace("\n", " ").replace("\r", " ")[:200]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--app", required=True)
    ap.add_argument("--skip", default="sessions")
    args = ap.parse_args()
    pre = args.app[:2]
    token_re = re.compile(rf"(?:s|e){pre}\d{{6}}|(?i:jaekpot)[A-Za-z@.]*")
    evo_re = re.compile(rf"[se]{pre}\d{{3,}}")      # bộ đọc gốc: chữ thường, đếm mọi số chữ số; parse.py bỏ token < 6 ký tự
    all_tokens = set()
    skip = set(args.skip.split(","))
    skipped = collections.Counter()
    out = sys.stdout
    out.write("#epoch\top\ttable\thas_text\ttokens\tc1\tc2\tw1\tw2\n")

    ev_t = None
    cur = None          # [t, op, table, section, cols{}, tokens[], before{}]

    def flush():
        if cur is None:
            return
        t, op, table, _, cols, toks, before = cur
        out.write(f"{t}\t{op}\t{table}\t{1 if toks else 0}\t{','.join(toks)}\t"
                  f"{cols.get(1, '')}\t{cols.get(2, '')}\t{before.get(1, '')}\t{before.get(2, '')}\n")

    for line in sys.stdin:
        if line.startswith("#") and not line.startswith("###"):
            m = EV.match(line)
            if m:
                flush(); cur = None
                ev_t = calendar.timegm(time.strptime(" ".join(m.group(1).split()), "%y%m%d %H:%M:%S"))
            continue
        if not line.startswith("###"):
            continue
        if pre in line or pre.upper() in line:
            all_tokens.update(evo_re.findall(line.lower()))
        m = ROW.match(line)
        if m:
            flush(); cur = None
            op, table = m.group(1).split()[0], m.group(3)
            if table in skip:
                skipped[table] += 1
                continue
            cur = [ev_t, op, table, None, {}, [], {}]
            continue
        if cur is None:
            continue
        s = line.strip()
        if s == "### WHERE":
            cur[3] = "where"; continue
        if s == "### SET":
            cur[6] = cur[4]; cur[3] = "set"; cur[4] = {}; continue   # UPDATE: WHERE = ảnh trước, SET = ảnh sau
        m = COL.match(line)
        if m:
            idx = int(m.group(1))
            use = cur[3] in ("set", "where")       # WHERE của UPDATE được chuyển sang before khi gặp SET
            if use and idx <= 2:
                cur[4][idx] = clean(m.group(2))
            if cur[3] == "set":
                for tok in token_re.findall(m.group(2)):
                    if tok not in cur[5]:
                        cur[5].append(tok)
    flush()
    out.write("#skipped " + " ".join(f"{k}={v}" for k, v in skipped.items()) + "\n")
    out.write("#all_tokens " + ",".join(sorted(all_tokens)) + "\n")


if __name__ == "__main__":
    main()
