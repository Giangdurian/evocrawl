"""Reduces a decoded MySQL binlog to a TSV of writes (for R4 forms, R5 records, R6 settings).

Input (stdin): mysqlbinlog --base64-output=decode-rows -v mysql-bin.0*
Output (stdout), one line per written row:
  epoch  op  table  has_crawler_text  tokens  c1  c2  w1  w2
  - op: INSERT / UPDATE / DELETE
  - has_crawler_text: 1 if the after image (SET part) contains text filled in by a crawler
    (EvoCrawl: s<app[:2]>###### / e<app[:2]>######; BlackWidow: jAEkPot..., jaekpot@localhost.com)
  - tokens: matching tokens, comma separated
  - c1, c2: first two columns of the after image (DELETE: before image). Kanboard: settings = (option, value),
    projects = (id, name), tasks = (id, title). Cut to 200 characters.
  - w1, w2: first two columns of the before image (UPDATE only), to see which settings really changed (R6)
Tables in --skip (default sessions: Kanboard writes the session on every request) are dropped but still scanned.
Last two lines:
  "#skipped <table>=<count>"
  "#all_tokens tok,tok,..."  every EvoCrawl token (s<app[:2]>/e<app[:2]> + >= 3 digits) anywhere in the binlog,
                             skipped tables included, as the original reader (extract_injected_inputs.py) scans it.
Usage:  mysqlbinlog ... | python3 -I binlog_extract.py --app kanboard | gzip > binlog_writes.tsv.gz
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
    evo_re = re.compile(rf"[se]{pre}\d{{3,}}")      # as the original reader (lower case, any digit count); parse.py drops tokens < 6 chars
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
            cur[6] = cur[4]; cur[3] = "set"; cur[4] = {}; continue   # UPDATE: WHERE = before image, SET = after image
        m = COL.match(line)
        if m:
            idx = int(m.group(1))
            use = cur[3] in ("set", "where")       # the UPDATE's WHERE moves to before when SET appears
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
