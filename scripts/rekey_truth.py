import csv, hashlib, json, os, subprocess, sys

ROUND, OUT = sys.argv[1], sys.argv[2]
DST = sys.argv[3]
CANON = []


def canon_bin():
    if not CANON:
        out = os.path.join(os.environ.get("RUNNER_TEMP", "/tmp"), "canon-bin")
        d = os.path.join(os.path.dirname(os.path.abspath(__file__)), "canon")
        r = subprocess.run(["go", "build", "-o", out, "."], cwd=d, capture_output=True, text=True, env=dict(os.environ, GOWORK="off"))
        CANON.append(out if r.returncode == 0 else "")
    return CANON[0]


def src_hash(text):
    b = canon_bin()
    p = subprocess.run([b] if b else ["gofmt"], input=text, capture_output=True, text=True)
    return hashlib.sha256((p.stdout if p.returncode == 0 else text).encode()).hexdigest()[:24]


def read_json(p):
    with open(p) as f:
        return json.load(f)


def sources():
    out = {}
    peer = read_json(os.path.join(OUT, "uuid", "uuid.gm.peer.json"))
    n = 0
    for k, v in peer.items():
        if not isinstance(v, list):
            continue
        for e in v:
            out["m%d" % n] = e["mutator"]["mutatedSourceCode"]
            n += 1
    emit = os.path.join(OUT, "uuid", "uuid.gorgon.emit")
    index = {}
    with open(os.path.join(emit, "index.tsv")) as f:
        for row in csv.reader(f, delimiter="\t"):
            index[(row[1], int(row[2]), int(row[3]), row[4])] = row[0]
    vx = read_json(os.path.join(OUT, "uuid", "uuid.gorgon.vx.json"))["mutants"]
    for m in vx:
        k = (os.path.basename(m["file"]), m["line"], m["column"], m["operator"])
        name = index.get(k)
        path = os.path.join(emit, "src", name) if name else ""
        if path and os.path.exists(path):
            with open(path) as g:
                out["g%d" % m["id"]] = g.read()
    return out


src = sources()
rows = list(csv.DictReader(open(os.path.join(OUT, "arbiter", "truth.tsv")), delimiter="\t"))
with open(DST, "w") as f:
    w = csv.writer(f, delimiter="\t")
    w.writerow(["id", "file", "line", "col", "type", "peer", "ours", "truth", "runs", "src"])
    missing = 0
    for r in rows:
        text = src.get(r["id"])
        h = src_hash(text) if text is not None else ""
        missing += h == ""
        w.writerow([r["id"], r["file"], r["line"], r["col"], r["type"], r["peer"], r["ours"], r["truth"], r["runs"], h])
print(ROUND, len(rows), "rows,", missing, "without a recoverable source")
