import json, os, statistics, subprocess, sys, time

os.environ["PHASES"] = "none"
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import prof_w1 as w

VX = os.environ["VX"]
OUT = os.environ["OUT"]
NAME = os.environ["CORPUS"]
PK = os.environ["PKGS"].split()
NATREPS = int(os.environ.get("NATREPS", "12"))
STABLERUNS = os.environ.get("STABLERUNS", "2")
SERIESREPS = int(os.environ.get("SERIESREPS", "0"))
os.makedirs(OUT, exist_ok=True)


JOBS = os.environ.get("VXJOBS", "4")
TIMES = {}


def vx(extra, name, timeout=3000):
    path = os.path.join(OUT, name + ".json")
    rc, wall, _, err = w.run([VX, "tests", "-j", JOBS, "-runs", "1", "-format", "json", "-o", path] + extra + PK, timeout)
    try:
        data = json.load(open(path))
    except Exception:
        data = None
    return rc, wall, data, err[-400:]


def passed(data):
    return {(t["package"], t["name"]): t for t in (data or {}).get("tests") or [] if t["passed"]}


def go_env():
    rc, _, out, _ = w.run(["go", "env", "GOCACHE", "GOPATH", "GOMODCACHE"], 60)
    vals = out.split("\n")
    return dict(zip(("GOCACHE", "GOPATH", "GOMODCACHE"), vals[:3]))


def unique_dir(parent, width):
    import secrets
    width = max(width, 1)
    while True:
        name = "".join(secrets.token_hex(8) for _ in range(width // 16 + 1))[:width]
        d = os.path.join(parent, name)
        try:
            os.mkdir(d, 0o700)
            return d
        except FileExistsError:
            continue


def same_env():
    import tempfile
    real = os.environ.get("HOME", "")
    base = tempfile.gettempdir()
    home = unique_dir(base, len(real) - len(base) - 1)
    env = {"HOME": home}
    for v in ("XDG_CACHE_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_RUNTIME_DIR"):
        val = os.environ.get(v, "")
        if not val:
            continue
        if real and val.startswith(real):
            d = home + val[len(real):]
            os.makedirs(d, mode=0o700, exist_ok=True)
        else:
            d = unique_dir(home, len(val) - len(home) - 1)
        env[v] = d
    env.update({k: v for k, v in go_env().items() if v})
    cpus = sorted(os.sched_getaffinity(0))
    if "GOMAXPROCS" not in os.environ:
        env["GOMAXPROCS"] = str(len(cpus))
    return home, env, cpus


def native_run(imp, mem):
    import shutil
    home, env, cpus = same_env()
    cmd = ["go", "test", "-vet=off", "-count=1", "-run", "^Test", "-memprofile", mem, "-memprofilerate", "1", imp]
    if len(cpus) >= 2 and shutil.which("taskset"):
        half = cpus[:(len(cpus) + 1) // 2]
        cmd = ["taskset", "-c", ",".join(map(str, half))] + cmd
    try:
        w.run(cmd, 1500, env=env)
    finally:
        shutil.rmtree(home, ignore_errors=True)


def phase_exact():
    res = {"corpus": NAME, "pkgs": PK}
    runs = []
    for i in range(2):
        extra = ["-top", "1", "-alloc"] + (["-alloc-native-reps", str(SERIESREPS)] if i == 0 and SERIESREPS else [])
        rc, wall, data, err = vx(extra, "exact%d" % i)
        TIMES.setdefault("vx_exact", []).append(wall)
        if data is None:
            res["vx_err"] = err
            return res
        runs.append(passed(data))
    keys = [k for k in runs[0] if all(k in r for r in runs)]
    byPkg = {}
    for k in keys:
        byPkg.setdefault(k[0], set()).add(k[1])
    nat = {}
    t0 = time.time()
    for imp, names in byPkg.items():
        rs = []
        for i in range(NATREPS):
            tr = time.time()
            f = os.path.join(OUT, "exact.mem")
            if os.path.exists(f):
                os.remove(f)
            native_run(imp, f)
            rs.append(w.owner_pairs(f, names) if os.path.exists(f) else {})
            TIMES["native_runs"] = TIMES.get("native_runs", 0) + 1
            if time.time() - t0 > 900 and i >= 2:
                break
        for n in names:
            nat[(imp, n)] = [r.get(n, (0, 0)) for r in rs]
    json.dump({k[0] + "." + k[1]: v for k, v in nat.items()}, open(os.path.join(OUT, "exact.native.json"), "w"))
    total = equal = inside = 0
    misses = []
    for k in keys:
        total += 1
        v = (runs[0][k].get("alloc_bytes", 0), runs[0][k].get("alloc_objects", 0))
        ns = nat[k]
        if len(set(ns)) == 1:
            if v == ns[0]:
                equal += 1
                continue
            misses.append({"test": k[0] + "." + k[1], "vx": v, "native": ns[0]})
        elif all(min(n[j] for n in ns) <= v[j] <= max(n[j] for n in ns) for j in (0, 1)):
            inside += 1
        else:
            misses.append({"test": k[0] + "." + k[1], "vx": v, "native_range": [[min(n[j] for n in ns), max(n[j] for n in ns)] for j in (0, 1)]})
    out = lo = 0
    for k in keys:
        ns = nat[k]
        for i in range(len(ns)):
            rest = ns[:i] + ns[i + 1:]
            if not rest:
                continue
            lo += 1
            if not all(min(n[j] for n in rest) <= ns[i][j] <= max(n[j] for n in rest) for j in (0, 1)):
                out += 1
    TIMES["native_total"] = time.time() - t0
    series_total = series_equal = series_inside = 0
    for k in keys:
        ser = [tuple(x) for x in runs[0][k].get("alloc_native_series") or []]
        if len(ser) < 3:
            continue
        series_total += 1
        v = (runs[0][k].get("alloc_bytes", 0), runs[0][k].get("alloc_objects", 0))
        if len(set(ser)) == 1:
            series_equal += v == ser[0]
        elif all(min(n[j] for n in ser) <= v[j] <= max(n[j] for n in ser) for j in (0, 1)):
            series_inside += 1
    res.update({"times": TIMES, "total": total, "equal": equal, "inside": inside, "agree": equal + inside, "misses": len(misses), "miss_list": misses, "native_loo_outside": out, "native_loo_total": lo, "native_reps": NATREPS, "series_total": series_total, "series_agree_circular": series_equal + series_inside, "series_reps": SERIESREPS})
    return res


def phase_stable():
    import collections
    res = {"corpus": NAME, "walls": []}
    runs = []
    for i in range(3):
        rc, wall, data, err = vx(["-top", "1", "-alloc", "-alloc-stable", "-runs", STABLERUNS], "stable%d" % i)
        res["walls"].append(wall)
        if data is None:
            res["vx_err"] = err
            return res
        runs.append({(t["package"], t["name"]): t for t in data.get("tests") or []})
    names = sorted(set.intersection(*[set(r) for r in runs]))
    has = [n for n in names if all("alloc_stable_bytes" in r[n] for r in runs)]
    key = lambda r, n: (r[n]["alloc_stable_bytes"], r[n].get("alloc_stable_objects"))
    same = [n for n in has if len({key(r, n) for r in runs}) == 1]
    silent, causes = set(), collections.Counter()
    for n in has:
        if n in same:
            continue
        mode = collections.Counter(key(r, n) for r in runs).most_common(1)[0][0]
        for r in runs:
            if key(r, n) != mode and not r[n].get("variable"):
                silent.add(n)
            if r[n].get("alloc_stable_varies"):
                causes[r[n].get("alloc_stable_varies_by", "")[:60]] += 1
    skipped = sum(1 for n in names if "alloc_stable_skipped" in runs[0][n])
    res.update({"tests": len(names), "with_stable": len(has), "identical": len(same), "differing": len(has) - len(same), "skipped_huge": skipped, "silent": sorted(a + "." + b for a, b in silent), "causes": dict(causes)})
    return res


def phase_cpuwall():
    res = {"corpus": NAME, "vx": [], "native": [], "native_pkgs": [], "vx_timings": []}
    w.run([VX, "tests", "-j", "1", "-runs", "1", "-format", "json", "-o", os.devnull] + PK, 3000)
    for _ in range(3):
        out = os.path.join(OUT, "cpu_vx.json")
        res["vx"].append(w.tm([VX, "tests", "-j", "1", "-runs", "1", "-format", "json", "-o", out] + PK)["wall"])
        try:
            res["vx_timings"].append(json.load(open(out)).get("timings"))
        except Exception:
            res["vx_timings"].append(None)
        t = 0.0
        per = {}
        for imp in PK:
            d = w.tm(["go", "test", "-vet=off", "-count=1", "-run", "^Test", "-cpuprofile", os.path.join(OUT, "c.cpu"), imp])["wall"]
            per[imp] = d
            t += d
        res["native"].append(t)
        res["native_pkgs"].append(per)
    res["vx_med"], res["native_med"] = statistics.median(res["vx"]), statistics.median(res["native"])
    return res


def phase_drift():
    import re
    pat = re.compile(os.environ.get("DRIFT_RE", "TestBuildModelList_|TestLifeCycleHook"))
    reps = int(os.environ.get("DRIFT_REPS", "6"))
    res = {"corpus": NAME, "reps": reps, "tests": {}}
    for imp in PK:
        rc, _, out, _ = w.run(["go", "test", "-list", "^Test", imp], 600)
        names = {n for n in (out or "").split() if n.startswith("Test") and pat.search(n)}
        if not names:
            continue
        runs = []
        for i in range(reps):
            f = os.path.join(OUT, "drift.mem")
            if os.path.exists(f):
                os.remove(f)
            native_run(imp, f)
            runs.append(w.owner_pairs(f, names) if os.path.exists(f) else {})
        for n in sorted(names):
            res["tests"][imp + "." + n] = [list(r.get(n, (0, 0))) for r in runs]
    vals = list(res["tests"].values())
    res["identical"] = sum(1 for v in vals if len({tuple(x) for x in v}) == 1)
    res["total"] = len(vals)
    return res


def phase_agree():
    import glob
    exact = [json.load(open(p)) for p in sorted(glob.glob(os.path.join(OUT, "exact[0-9].json")))]
    nat = json.load(open(os.path.join(OUT, "exact.native.json")))
    stables = []
    for p in sorted(glob.glob(os.path.join(OUT, "stable[0-9].json"))):
        try:
            stables.append(passed(json.load(open(p))))
        except Exception:
            pass
    flagged_stable = {k for r in stables for k, t in r.items() if t.get("alloc_stable_varies")}
    flagged = flagged_stable | {k for r in stables for k, t in r.items() if t.get("alloc_varies")}
    ex = passed(exact[0])
    ex1 = passed(exact[1]) if len(exact) > 1 else {}
    res = {"corpus": NAME, "tests": 0, "det": 0, "det_equal": 0, "var": 0, "var_flagged": 0, "var_flagged_stable_only": 0, "det_flagged_stable_only": 0, "det_flagged": 0, "inside": 0, "above": 0, "below": 0, "both": 0, "var_flagged_exact_disagree": 0, "var_exact_disagree": 0}
    rows = ["pkg\ttest\tvx_bytes\tvx_objs\tnat_bytes_min\tnat_bytes_max\tnat_objs_min\tnat_objs_max\tnat_distinct\tagree\tside\tflagged\texact_runs_differ\tcause"]
    for k, t in sorted(ex.items()):
        ns = nat.get(k[0] + "." + k[1])
        if not ns or len(ns) < 3:
            continue
        ns = [tuple(x) for x in ns]
        res["tests"] += 1
        v = (t.get("alloc_bytes", 0), t.get("alloc_objects", 0))
        det = len(set(ns)) == 1
        ok = v == ns[0] if det else all(min(n[j] for n in ns) <= v[j] <= max(n[j] for n in ns) for j in (0, 1))
        f = k in flagged
        differ = k in ex1 and (ex1[k].get("alloc_bytes", 0), ex1[k].get("alloc_objects", 0)) != v
        side = ""
        if not ok:
            hi = any(v[j] > max(n[j] for n in ns) for j in (0, 1))
            lo = any(v[j] < min(n[j] for n in ns) for j in (0, 1))
            side = "above" if hi and not lo else "below" if lo and not hi else "both"
            res[side] += 1
        if det:
            res["det"] += 1
            res["det_equal"] += ok
            res["det_flagged"] += f
            res["det_flagged_stable_only"] += k in flagged_stable
        else:
            res["var"] += 1
            res["var_flagged"] += f
            res["var_flagged_stable_only"] += k in flagged_stable
            res["var_exact_disagree"] += differ
            res["var_flagged_exact_disagree"] += f or differ
            res["inside"] += ok
        rows.append("\t".join(map(str, [k[0], k[1], v[0], v[1], min(n[0] for n in ns), max(n[0] for n in ns), min(n[1] for n in ns), max(n[1] for n in ns), len(set(ns)), int(ok), side, int(f), int(differ), (t.get("alloc_stable_varies_by") or "")[:40]])))
    res["agree"] = res["det_equal"] + res["inside"]
    open(os.path.join(OUT, "agree.tsv"), "w").write("\n".join(rows) + "\n")
    return res


for ph, fn in (("exact", phase_exact), ("stable", phase_stable), ("cpuwall", phase_cpuwall), ("agree", phase_agree), ("drift", phase_drift)):
    if ph in os.environ.get("TOPPHASES", "exact,stable,cpuwall").split(","):
        t_ph = time.time()
        try:
            r = fn()
        except Exception as e:
            r = {"corpus": NAME, "error": repr(e)}
        r["phase_wall"] = time.time() - t_ph
        print("PHASE", NAME, ph, "%.0fs" % r["phase_wall"], flush=True)
        with open(os.path.join(OUT, ph + ".result.json"), "w") as f:
            json.dump(r, f, indent=1)
