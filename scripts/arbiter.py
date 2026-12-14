import concurrent.futures, csv, difflib, hashlib, json, os, re, shutil, subprocess, sys

OUT, CORPUS, ART = sys.argv[1], sys.argv[2], sys.argv[3]
WORKERS = int(os.environ.get("ARBITER_WORKERS", "4"))
RUNS = int(os.environ.get("ARBITER_RUNS", "3"))
TIMEOUT = os.environ.get("ARBITER_TIMEOUT", "10m")
PRE = os.environ.get("ARBITER_PREFIX", "uuid")
STATS = {}
os.makedirs(os.path.join(ART, "logs"), exist_ok=True)


def cls(s):
    return {"killed": "K", "survived": "S", "KILLED": "K", "LIVED": "S"}.get(s, s or "?")


def classify(output, code):
    if "[build failed]" in output or "[setup failed]" in output:
        return "compile-error"
    if "panic: test timed out" in output:
        return "timeout"
    if code == 0:
        return "survived"
    return "killed"


def resolve(work, rel, source):
    cands = []
    for root, dirs, files in os.walk(work):
        dirs[:] = [d for d in dirs if d not in ("vendor", ".git")]
        if rel in files:
            cands.append(os.path.join(root, rel))
    if len(cands) <= 1:
        return cands[0] if cands else os.path.join(work, rel)
    with open(source) as f:
        new = f.read().split("\n")
    best = None
    for c in cands:
        with open(c) as f:
            old = f.read().split("\n")
        d = sum(1 for t in difflib.ndiff(old, new) if t[0] in "+-")
        if best is None or d < best[0]:
            best = (d, c)
    return best[1]


def judge(job):
    jid, rel, source = job
    work = os.path.join(ART, "work", str(jid))
    shutil.copytree(CORPUS, work, symlinks=True, ignore=shutil.ignore_patterns(".git"))
    shutil.copyfile(source, resolve(work, rel, source))
    tdir = os.path.join(work, os.environ.get("ARBITER_SUBDIR", "."))
    results, log = [], []
    for i in range(RUNS):
        p = subprocess.run(["go", "test", "-count=1", "-timeout", TIMEOUT, "./..."], cwd=tdir, capture_output=True, text=True)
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
    peer = read_json(os.path.join(OUT, PRE + ".gorgon.peer.json"))["mutants"]
    vx = read_json(os.path.join(OUT, PRE + ".gorgon.vx.json"))["mutants"]
    emit = os.path.join(OUT, PRE + ".gorgon.emit")
    index = {}
    with open(os.path.join(emit, "index.tsv")) as f:
        for row in csv.reader(f, delimiter="\t"):
            index[(row[1], int(row[2]), int(row[3]), row[4])] = row[0]
    key = lambda m: (os.path.basename(m["file"]), m["line"], m["column"], m["operator"])
    pmap = {}
    for m in peer:
        pmap.setdefault(key(m), []).append(m)
    rows, jobs = [], []
    st = STATS.setdefault("gorgon", {"peer": len(peer), "ours": len(vx), "shared": 0, "agree": 0})
    for m in vx:
        k = key(m)
        cand = pmap.get(k)
        if not cand:
            continue
        p = cand.pop(0)
        st["shared"] += 1
        if cls(p["status"]) == cls(m["status"]):
            st["agree"] += 1
            continue
        name = index.get(k)
        row = {"id": "g%d" % m["id"], "file": k[0], "line": k[1], "col": k[2], "type": k[3], "peer": p["status"], "ours": m["status"], "source": name}
        rows.append(row)
        if name and os.path.exists(os.path.join(emit, "src", name)):
            with open(os.path.join(emit, "src", name)) as g:
                row["src"] = src_hash(g.read())
            jobs.append((row["id"], os.path.basename(m["file"]), os.path.join(emit, "src", name)))
    return rows, jobs


def gremlins():
    def load(name):
        out = []
        for fl in read_json(os.path.join(OUT, name)).get("files") or []:
            for m in fl.get("mutations") or []:
                out.append({"file": fl["file_name"], "line": m["line"], "column": m["column"], "operator": m["type"], "status": m["status"]})
        return out
    peer = load(PRE + ".gremlins.peer.json")
    vx = load(PRE + ".gremlins.vx.json")
    emit = os.path.join(OUT, PRE + ".gremlins.emit")
    index = {}
    with open(os.path.join(emit, "index.tsv")) as f:
        for row in csv.reader(f, delimiter="\t"):
            index[(row[1], int(row[2]), int(row[3]), row[4])] = row[0]
    key = lambda m: (os.path.basename(m["file"]), m["line"], m["column"], m["operator"])
    pmap = {}
    for m in peer:
        pmap.setdefault(key(m), []).append(m)
    rows, jobs = [], []
    st = STATS.setdefault("gremlins", {"peer": len(peer), "ours": len(vx), "shared": 0, "agree": 0})
    for m in vx:
        k = key(m)
        cand = pmap.get(k)
        if not cand:
            continue
        p = cand.pop(0)
        st["shared"] += 1
        if cls(p["status"]) == cls(m["status"]):
            st["agree"] += 1
            continue
        name = index.get(k)
        row = {"id": "r%d" % len(rows), "file": k[0], "line": k[1], "col": k[2], "type": k[3], "peer": p["status"], "ours": m["status"], "source": name}
        rows.append(row)
        if name and os.path.exists(os.path.join(emit, "src", name)):
            with open(os.path.join(emit, "src", name)) as g:
                row["src"] = src_hash(g.read())
            jobs.append((row["id"], os.path.basename(m["file"]), os.path.join(emit, "src", name)))
    return rows, jobs


CANON = []


def canon_bin():
    if not CANON:
        out = os.path.join(os.environ.get("RUNNER_TEMP", "/tmp"), "canon-bin")
        d = os.path.join(os.path.dirname(os.path.abspath(__file__)), "canon")
        r = subprocess.run(["go", "build", "-o", out, "."], cwd=d, capture_output=True, text=True, env=dict(os.environ, GOWORK="off"))
        CANON.append(out if r.returncode == 0 else "")
    return CANON[0]


def gofmt(text):
    b = canon_bin()
    cmd = [b] if b else ["gofmt"]
    p = subprocess.run(cmd, input=text, capture_output=True, text=True)
    return p.stdout if p.returncode == 0 else text


def src_hash(text):
    return hashlib.sha256(gofmt(text).encode()).hexdigest()[:24]


def row_key(r):
    return (r["id"][0], r["file"], r["type"], str(r["line"]), str(r["col"]), r["src"])


def changes(original, mutated):
    flat = lambda l: re.sub(r"\s+", "", l)
    a, b = gofmt(original).split("\n"), gofmt(mutated).split("\n")
    out = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, [flat(x) for x in a], [flat(x) for x in b], autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        gone = tuple(flat(x) for x in a[i1:i2] if flat(x) and not flat(x).startswith("//"))
        came = tuple(flat(x) for x in b[j1:j2] if flat(x) and not flat(x).startswith("//"))
        if not gone and not came:
            continue
        out.append((i1, gone, came))
    return tuple(out)


REMOVALS = ("statement/remove", "branch/if", "branch/case", "branch/else", "loop/")


def removal(key):
    return tuple((c[0], c[1]) for c in key)


OURS = {1: "killed", 2: "survived", 3: "untested", 4: "timeout", 5: "compile-error", 6: "skipped", 7: "errored"}


def mutesting():
    peer = read_json(os.path.join(OUT, PRE + ".gm.peer.json"))
    emit = os.path.join(OUT, PRE + ".gm.emit")
    originals = {}
    entries = []
    for k, v in peer.items():
        if not isinstance(v, list) or k not in ("killed", "escaped"):
            continue
        for e in v:
            mu = e["mutator"]
            originals.setdefault(os.path.basename(mu["originalFilePath"]), mu["originalSourceCode"])
            entries.append(("killed" if k == "killed" else "survived", e))
    ours = {}
    N_OURS = [0]
    with open(os.path.join(emit, "index.tsv")) as f:
        for row in csv.reader(f, delimiter="\t"):
            path = os.path.join(emit, "src", row[0])
            if row[1] not in originals or not os.path.exists(path):
                continue
            with open(path) as g:
                key = (row[1], changes(originals[row[1]], g.read()))
            N_OURS[0] += 1
            verdict = (row[4], OURS.get(int(row[5]), "errored"))
            ours.setdefault(key, []).append(verdict)
            if row[4].startswith(REMOVALS):
                ours.setdefault((key[0], removal(key[1])), []).append(verdict)
    rows, jobs = [], []
    st = STATS.setdefault("go-mutesting", {"peer": len(entries), "ours": N_OURS[0], "shared": 0, "agree": 0})
    for n, (pv, e) in enumerate(entries):
        mu = e["mutator"]
        base = os.path.basename(mu["originalFilePath"])
        key = (base, changes(mu["originalSourceCode"], mu["mutatedSourceCode"]))
        got = ours.get(key)
        if not got and mu["mutatorName"].startswith(REMOVALS):
            got = ours.get((base, removal(key[1])))
        mine = got.pop(0)[1] if got else "no-emitted-source"
        if got is not None and mine != "no-emitted-source":
            st["shared"] += 1
        if (pv == "killed" and mine in ("killed", "timeout")) or (pv == "survived" and mine == "survived"):
            st["agree"] += 1
        if (pv == "killed" and mine in ("killed", "timeout")) or (pv == "survived" and mine == "survived"):
            continue
        jid = "m%d" % n
        rows.append({"id": jid, "file": base, "line": mu["originalStartLine"], "col": 0, "type": mu["mutatorName"], "peer": pv, "ours": mine, "source": "", "src": src_hash(mu["mutatedSourceCode"])})
        path = os.path.join(ART, "src", jid + ".go")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(mu["mutatedSourceCode"])
        jobs.append((jid, base, path))
    return rows, jobs


def main():
    rows, jobs = [], []
    for fn in (gorgon, mutesting, gremlins):
        try:
            r, j = fn()
            rows += r
            jobs += j
        except Exception as e:
            print("skip", fn.__name__, e)
    done = {}
    known = os.environ.get("ARBITER_KNOWN_TRUTH")
    if known:
        memo, legacy = {}, 0
        for path in known.split(","):
            with open(path) as f:
                for r in csv.DictReader(f, delimiter="\t"):
                    if r["truth"] in ("no-source", ""):
                        continue
                    if not r.get("src"):
                        legacy += 1
                        continue
                    k = row_key(r)
                    if k in memo and memo[k][0] != r["truth"] and "flaky" not in (memo[k][0], r["truth"]):
                        raise SystemExit("known-truth key collision with different truth: %r: %s vs %s" % (k, memo[k][0], r["truth"]))
                    memo[k] = (r["truth"], r["runs"])
        seen = {}
        for r in rows:
            if "src" not in r:
                continue
            k = row_key(r)
            if k in seen and seen[k] != r["id"] and r["id"][0] == "g":
                raise SystemExit("two gorgon rows share one key: %r: %s %s" % (k, seen[k], r["id"]))
            seen[k] = r["id"]
            if k in memo:
                done[r["id"]] = memo[k]
        jobs = [j for j in jobs if j[0] not in done]
        print("known truth for", len(done), "rows (keyed by file, type, position and mutated-source hash); ignored", legacy, "legacy rows without a source hash; judging", len(jobs))
    with concurrent.futures.ThreadPoolExecutor(WORKERS) as ex:
        for jid, truth, runs in ex.map(judge, jobs):
            done[jid] = (truth, runs)
    with open(os.path.join(ART, "truth.tsv"), "w") as f:
        w = csv.writer(f, delimiter="\t")
        w.writerow(["id", "file", "line", "col", "type", "peer", "ours", "truth", "runs", "src"])
        for r in rows:
            t, runs = done.get(r["id"], ("no-source", ""))
            w.writerow([r["id"], r["file"], r["line"], r["col"], r["type"], r["peer"], r["ours"], t, runs, r.get("src", "")])
    tally = {}
    for r in rows:
        t = done.get(r["id"], ("no-source", ""))[0]
        tally.setdefault((r["id"][0], r["peer"], r["ours"], t), 0)
        tally[(r["id"][0], r["peer"], r["ours"], t)] += 1
    with open(os.path.join(ART, "truth-table.txt"), "w") as f:
        for k in sorted(tally):
            f.write("%s peer=%s ours=%s truth=%s: %d\n" % (*k, tally[k]))
    with open(os.path.join(ART, "stats.json"), "w") as f:
        json.dump(STATS, f, indent=1)
    print(open(os.path.join(ART, "truth-table.txt")).read())
    print(json.dumps(STATS))


main()
