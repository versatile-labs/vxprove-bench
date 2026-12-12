import json, os, statistics, subprocess, sys, time

os.environ["PHASES"] = "none"
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import prof_w1 as w

VX = os.environ["VX"]
OUT = os.environ["OUT"]
NAME = os.environ["CORPUS"]
PK = os.environ["PKGS"].split()
NATREPS = int(os.environ.get("NATREPS", "6"))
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


def phase_exact():
    res = {"corpus": NAME, "pkgs": PK}
    runs = []
    for i in range(2):
        rc, wall, data, err = vx(["-top", "1", "-alloc"], "exact%d" % i)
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
            w.run(["go", "test", "-count=1", "-run", "^Test", "-memprofile", f, "-memprofilerate", "1", imp], 1500)
            rs.append(w.owner_pairs(f, names) if os.path.exists(f) else {})
            TIMES["native_runs"] = TIMES.get("native_runs", 0) + 1
            if time.time() - t0 > 900 and i >= 2:
                break
        for n in names:
            nat[(imp, n)] = [r.get(n, (0, 0)) for r in rs]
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
    res.update({"times": TIMES, "total": total, "equal": equal, "inside": inside, "agree": equal + inside, "misses": len(misses), "miss_list": misses[:40], "native_loo_outside": out, "native_loo_total": lo, "native_reps": NATREPS})
    return res


def phase_stable():
    import collections
    res = {"corpus": NAME, "walls": []}
    runs = []
    for i in range(3):
        rc, wall, data, err = vx(["-top", "1", "-alloc", "-alloc-stable"], "stable%d" % i)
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
            if key(r, n) != mode and not r[n].get("alloc_stable_varies"):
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
            w.run(["go", "test", "-count=1", "-run", "^Test", "-memprofile", f, "-memprofilerate", "1", imp], 1500)
            runs.append(w.owner_pairs(f, names) if os.path.exists(f) else {})
        for n in sorted(names):
            res["tests"][imp + "." + n] = [list(r.get(n, (0, 0))) for r in runs]
    vals = list(res["tests"].values())
    res["identical"] = sum(1 for v in vals if len({tuple(x) for x in v}) == 1)
    res["total"] = len(vals)
    return res


for ph, fn in (("exact", phase_exact), ("stable", phase_stable), ("cpuwall", phase_cpuwall), ("drift", phase_drift)):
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
