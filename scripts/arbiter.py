import concurrent.futures, csv, hashlib, json, os, re, shutil, subprocess, sys

OUT, CORPUS, ART = sys.argv[1], sys.argv[2], sys.argv[3]
WORKERS = int(os.environ.get("ARBITER_WORKERS", "4"))
RUNS = int(os.environ.get("ARBITER_RUNS", "3"))
TIMEOUT = os.environ.get("ARBITER_TIMEOUT", "10m")
os.makedirs(os.path.join(ART, "logs"), exist_ok=True)


def cls(s):
    return {"killed": "K", "survived": "S"}.get(s, s or "?")


def classify(output, code):
    if "[build failed]" in output or "[setup failed]" in output:
        return "compile-error"
    if "panic: test timed out" in output:
        return "timeout"
    if code == 0:
        return "survived"
    return "killed"


def judge(job):
    jid, rel, source = job
    work = os.path.join(ART, "work", str(jid))
    shutil.copytree(CORPUS, work, symlinks=True, ignore=shutil.ignore_patterns(".git"))
    shutil.copyfile(source, os.path.join(work, rel))
    results, log = [], []
    for i in range(RUNS):
        p = subprocess.run(["go", "test", "-count=1", "-timeout", TIMEOUT, "./..."], cwd=work, capture_output=True, text=True)
        out = p.stdout + p.stderr
        c = classify(out, p.returncode)
        results.append(c)
        log.append("== run %d: %s (exit %d)\n%s" % (i + 1, c, p.returncode, out[-3000:]))
        if c == "compile-error":
            break
    shutil.rmtree(work, ignore_errors=True)
    truth = results[0] if len(set(results)) == 1 else "flaky"
    with open(os.path.join(ART, "logs", "%s.txt" % jid), "w") as f:
        f.write("\n".join(log))
    return jid, truth, ",".join(results)


def read_json(p):
    with open(p) as f:
        return json.load(f)


def gorgon():
    peer = read_json(os.path.join(OUT, "uuid.gorgon.peer.json"))["mutants"]
    vx = read_json(os.path.join(OUT, "uuid.gorgon.vx.json"))["mutants"]
    emit = os.path.join(OUT, "uuid.gorgon.emit")
    index = {}
    with open(os.path.join(emit, "index.tsv")) as f:
        for row in csv.reader(f, delimiter="\t"):
            index[(row[1], int(row[2]), int(row[3]), row[4])] = row[0]
    key = lambda m: (os.path.basename(m["file"]), m["line"], m["column"], m["operator"])
    pmap = {}
    for m in peer:
        pmap.setdefault(key(m), []).append(m)
    rows, jobs = [], []
    for m in vx:
        k = key(m)
        cand = pmap.get(k)
        if not cand:
            continue
        p = cand.pop(0)
        if cls(p["status"]) == cls(m["status"]):
            continue
        name = index.get(k)
        row = {"id": "g%d" % m["id"], "file": k[0], "line": k[1], "col": k[2], "type": k[3], "peer": p["status"], "ours": m["status"], "source": name}
        rows.append(row)
        if name and os.path.exists(os.path.join(emit, "src", name)):
            jobs.append((row["id"], os.path.basename(m["file"]), os.path.join(emit, "src", name)))
    return rows, jobs


def mutesting():
    def parse(path):
        out = {}
        for line in open(path, errors="replace"):
            m = re.match(r'^(PASS|FAIL|SKIP|UNKOWN)(?: exit code| exit)? "[^"]*/([^/"]+)\.(\d+)" with checksum ([0-9a-f]+)', line)
            if not m:
                m = re.match(r'^(UNKOWN) exit code for "[^"]*/([^/"]+)\.(\d+)" with checksum ([0-9a-f]+)', line)
            if m:
                out[(m.group(2), int(m.group(3)))] = (m.group(1), m.group(4))
        return out
    po, vo = parse(os.path.join(OUT, "uuid.gm.peer.out")), parse(os.path.join(OUT, "uuid.gm.vx.out"))
    peer = read_json(os.path.join(OUT, "uuid.gm.peer.json"))
    src = {}
    for k, v in peer.items():
        if isinstance(v, list):
            for e in v:
                m = re.search(r'"[^"]*/([^/"]+)\.(\d+)"', e["processOutput"])
                if m:
                    src[(m.group(1), int(m.group(2)))] = (e["mutator"]["mutatorName"], e["mutator"]["originalFilePath"], e["mutator"]["mutatedSourceCode"], e["mutator"]["originalStartLine"])
    verdict = {"PASS": "killed", "FAIL": "survived", "SKIP": "skipped", "UNKOWN": "errored"}
    rows, jobs = [], []
    for k, (pv, pc) in sorted(po.items()):
        vv = vo.get(k)
        ours = verdict[vv[0]] if vv else "absent"
        if cls(verdict[pv]) == cls(ours):
            continue
        s = src.get(k)
        if not s:
            continue
        jid = "m%s.%d" % k
        rows.append({"id": jid, "file": k[0], "line": s[3], "col": 0, "type": s[0], "peer": verdict[pv], "ours": ours, "source": ""})
        path = os.path.join(ART, "src", jid + ".go")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(s[2])
        jobs.append((jid, os.path.basename(s[1]), path))
    return rows, jobs


def main():
    rows, jobs = [], []
    for fn in (gorgon, mutesting):
        try:
            r, j = fn()
            rows += r
            jobs += j
        except Exception as e:
            print("skip", fn.__name__, e)
    done = {}
    with concurrent.futures.ThreadPoolExecutor(WORKERS) as ex:
        for jid, truth, runs in ex.map(judge, jobs):
            done[jid] = (truth, runs)
    with open(os.path.join(ART, "truth.tsv"), "w") as f:
        w = csv.writer(f, delimiter="\t")
        w.writerow(["id", "file", "line", "col", "type", "peer", "ours", "truth", "runs"])
        for r in rows:
            t, runs = done.get(r["id"], ("no-source", ""))
            w.writerow([r["id"], r["file"], r["line"], r["col"], r["type"], r["peer"], r["ours"], t, runs])
    tally = {}
    for r in rows:
        t = done.get(r["id"], ("no-source", ""))[0]
        tally.setdefault((r["id"][0], r["peer"], r["ours"], t), 0)
        tally[(r["id"][0], r["peer"], r["ours"], t)] += 1
    with open(os.path.join(ART, "truth-table.txt"), "w") as f:
        for k in sorted(tally):
            f.write("%s peer=%s ours=%s truth=%s: %d\n" % (*k, tally[k]))
    print(open(os.path.join(ART, "truth-table.txt")).read())


main()
