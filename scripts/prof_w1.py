import json, math, os, re, statistics, subprocess, sys, time

VX = os.environ["VX"]
OUT = os.environ["OUT"]
PHASES = set(os.environ.get("PHASES", "block,alloc,bench").split(","))
NAME = os.environ.get("CORPUS", "corpus")
BT = os.environ.get("BENCHTIME", "100ms")
FPBT = os.environ.get("FPBENCHTIME", "50ms")
FPCOUNT = os.environ.get("FPCOUNT", "6")
FPPROC = os.environ.get("FPPROC", "1")
os.makedirs(OUT, exist_ok=True)


def run(cmd, timeout=1800, env=None, cwd=None):
    e = dict(os.environ)
    if env:
        e.update(env)
    t = time.perf_counter()
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=e, cwd=cwd)
        return p.returncode, time.perf_counter() - t, p.stdout, p.stderr
    except subprocess.TimeoutExpired:
        return -9, time.perf_counter() - t, "", "timeout"


def pkgs():
    rc, _, out, _ = run(["go", "list", "-f", "{{if or .TestGoFiles .XTestGoFiles}}{{.ImportPath}}|{{.Dir}}{{end}}", "./..."])
    return [tuple(l.split("|")) for l in out.splitlines() if "|" in l]


def raw_samples(path):
    rc, _, out, err = run(["go", "tool", "pprof", "-raw", path])
    if rc != 0:
        return [], [], {}
    lines = out.splitlines()
    types = []
    samples = []
    locs = {}
    cur = None
    sec = ""
    for i, l in enumerate(lines):
        if l.startswith("Samples:"):
            sec = "s"
            types = lines[i + 1].split()
            continue
        if l.startswith("Locations"):
            sec = "l"
            continue
        if l.startswith("Mappings"):
            sec = ""
            continue
        if sec == "s":
            m = re.match(r"^\s+([\d\s-]+?):\s+([\d\s]*)$", l)
            if m and not l.strip().startswith(("bytes", "thread")):
                vals = [int(x) for x in m.group(1).split()]
                stack = [int(x) for x in m.group(2).split()]
                if len(vals) == len(types):
                    samples.append((vals, stack))
        elif sec == "l":
            m = re.match(r"^\s+(\d+): 0x[0-9a-f]+ M=\d+ (\S+)", l)
            if m:
                cur = int(m.group(1))
                locs[cur] = [m.group(2)]
            elif cur is not None:
                m2 = re.match(r"^\s+(\S+) \S+:\d+:\d+ s=\d+", l)
                if m2:
                    locs[cur].append(m2.group(1))
    return types, samples, locs


def prof_total_flat(path, col):
    types, samples, locs = raw_samples(path)
    idx = next((i for i, t in enumerate(types) if t.startswith(col + "/")), None)
    if idx is None:
        return 0, {}
    total = 0
    flat = {}
    for vals, stack in samples:
        v = vals[idx]
        total += v
        if stack:
            fn = locs.get(stack[0], ["?"])[0]
            flat[fn] = flat.get(fn, 0) + v
    return total, flat


def frame_head(fn):
    if "(" in fn:
        return None
    fn = fn[fn.rfind("/") + 1:]
    i = fn.find(".")
    if i < 0:
        return None
    fn = fn[i + 1:]
    for k, ch in enumerate(fn):
        if ch in ".-":
            return fn[:k]
    return fn


def owner_sums(path, col, names):
    types, samples, locs = raw_samples(path)
    idx = next((i for i, t in enumerate(types) if t.startswith(col + "/")), None)
    out = {}
    if idx is None:
        return out
    for vals, stack in samples:
        owner = None
        for lid in reversed(stack):
            for fn in reversed(locs.get(lid, [])):
                h = frame_head(fn)
                if h in names:
                    owner = h
                    break
            if owner:
                break
        if owner:
            out[owner] = out.get(owner, 0) + vals[idx]
    return out


def all_sum(path, col):
    types, samples, locs = raw_samples(path)
    idx = next((i for i, t in enumerate(types) if t.startswith(col + "/")), None)
    return 0 if idx is None else sum(v[idx] for v, _ in samples)


def cosine(a, b, keys):
    xs = [a.get(k, 0) for k in keys]
    ys = [b.get(k, 0) for k in keys]
    na = math.sqrt(sum(x * x for x in xs))
    nb = math.sqrt(sum(y * y for y in ys))
    if na == 0 or nb == 0:
        return None
    return sum(x * y for x, y in zip(xs, ys)) / (na * nb)


def add(into, d):
    for k, v in d.items():
        into[k] = into.get(k, 0) + v


def load(path):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return None


def vx_tests(extra, name, timeout=1500):
    path = os.path.join(OUT, name + ".json")
    rc, wall, _, err = run([VX, "tests", "-j", "1", "-runs", "1", "-format", "json", "-o", path] + os.environ.get("VXEXTRA", "").split() + extra + ["./..."], timeout)
    return rc, wall, load(path), err[-400:]


def phase_block():
    res = {"corpus": NAME, "packages": []}
    rc, wall, data, err = vx_tests(["-block", "-mutex", "-top", "100"], "block.vx")
    res["vx_rc"] = rc
    res["vx_err"] = err
    if data is None:
        return res
    per = {}
    vxflat = {"block": {}, "mutex": {}}
    for t in (data.get("tests") or []) + (data.get("shared") or []):
        p = per.setdefault(t["package"], {"block": 0, "mutex": 0, "block_shared": 0, "mutex_shared": 0, "block_idle": 0, "mutex_idle": 0, "block_rt": 0, "mutex_rt": 0})
        bucket = {"(shared)": "_shared", "(background idle)": "_idle", "(runtime)": "_rt"}.get(t["name"], "")
        p["block" + bucket] += t.get("block_ns", 0)
        p["mutex" + bucket] += t.get("mutex_ns", 0)
        for key, fld in (("block", "top_block"), ("mutex", "top_mutex")):
            for s in t.get(fld) or []:
                vxflat[key][s["name"]] = vxflat[key].get(s["name"], 0) + s["flat"]
    natflat = {"A": {"block": {}, "mutex": {}}, "B": {"block": {}, "mutex": {}}}
    for imp, d in pkgs():
        row = {"package": imp}
        for tag in ("A", "B"):
            b = os.path.join(OUT, "nat.%s.block" % tag)
            m = os.path.join(OUT, "nat.%s.mutex" % tag)
            for f in (b, m):
                if os.path.exists(f):
                    os.remove(f)
            run(["go", "test", "-count=1", "-run", "^Test", "-blockprofile", b, "-mutexprofile", m, imp], 900)
            for key, f in (("block", b), ("mutex", m)):
                tot, flat = prof_total_flat(f, "delay") if os.path.exists(f) else (0, {})
                row["%s_%s" % (key, tag)] = tot
                add(natflat[tag][key], flat)
        v = per.get(imp, {})
        for k in ("block", "mutex", "block_shared", "mutex_shared", "block_idle", "mutex_idle", "block_rt", "mutex_rt"):
            row["vx_" + k] = v.get(k, 0)
        res["packages"].append(row)
    res["cos"] = {}
    for key in ("block", "mutex"):
        top = sorted(natflat["A"][key].items(), key=lambda kv: -kv[1])[:20]
        keys = [k for k, _ in top]
        res["cos"][key] = {"vx_A": cosine(vxflat[key], natflat["A"][key], keys), "A_B": cosine(natflat["A"][key], natflat["B"][key], keys), "keys": len(keys)}
    walls = {"with": [], "without": []}
    for _ in range(3):
        rc1, w1, _, _ = run([VX, "tests", "-j", "1", "-runs", "1", "-format", "json", "-o", os.devnull, "-block", "-mutex", "./..."], 1500)
        rc2, w2, _, _ = run([VX, "tests", "-j", "1", "-runs", "1", "-format", "json", "-o", os.devnull, "./..."], 1500)
        walls["with"].append(w1)
        walls["without"].append(w2)
    res["cost"] = walls
    return res


def parse_native_bench(text):
    out = {}
    for l in text.splitlines():
        f = l.split()
        if len(f) >= 4 and f[0].startswith("Benchmark") and len(f) % 2 == 0:
            try:
                vals = {f[i + 1]: float(f[i]) for i in range(2, len(f), 2)}
            except ValueError:
                continue
            if "ns/op" not in vals:
                continue
            out.setdefault(re.sub(r"-\d+$", "", f[0]), []).append(vals)
    return out


def phase_alloc():
    res = {"corpus": NAME}
    rc, wall, data, err = vx_tests(["-top", "5", "-alloc"], "alloc.vx")
    res["vx_rc"], res["vx_err"] = rc, err
    if data is None:
        return res
    tests = [t for t in data.get("tests") or []]
    passed = [t for t in tests if t["passed"]]
    res["tests"] = len(tests)
    res["passed"] = len(passed)
    res["alloc_nonzero"] = sum(1 for t in passed if t.get("alloc_bytes", 0) > 0)
    res["zero_alloc_tests"] = [t["package"] + "." + t["name"] for t in passed if t.get("alloc_bytes", 0) == 0][:30]
    big = sorted([t for t in passed if t.get("alloc_bytes", 0) >= 65536], key=lambda t: -t["alloc_bytes"])
    approx = [t for t in big if t.get("alloc_approx")]
    res["approx_excluded"] = len(approx)
    big = [t for t in big if not t.get("alloc_approx")][:20]
    byPkg = {}
    for t in passed:
        byPkg.setdefault(t["package"], set()).add(t["name"])
    native = {}
    rows = []
    for t in big:
        imp = t["package"]
        if imp not in native:
            f = os.path.join(OUT, "pkg.mem")
            if os.path.exists(f):
                os.remove(f)
            run(["go", "test", "-count=1", "-run", "^Test", "-memprofile", f, "-memprofilerate", "1", imp], 1500)
            native[imp] = owner_sums(f, "alloc_space", byPkg[imp]) if os.path.exists(f) else {}
        nat = native[imp].get(t["name"], 0)
        rows.append({"test": imp + "." + t["name"], "vx": t["alloc_bytes"], "native_net": nat})
    res["agree"] = rows
    pk = []
    for imp, names in byPkg.items():
        f = os.path.join(OUT, "pkgt.mem")
        if os.path.exists(f):
            os.remove(f)
        run(["go", "test", "-count=1", "-run", "^Test", "-memprofile", f, "-memprofilerate", "1", imp], 1500)
        if not os.path.exists(f):
            continue
        ovh = os.path.join(OUT, "pkgo.mem")
        if os.path.exists(ovh):
            os.remove(ovh)
        run(["go", "test", "-count=1", "-run", "^$", "-memprofile", ovh, "-memprofilerate", "1", imp], 900)
        pk.append({"package": imp, "vx_sum": sum(t["alloc_bytes"] for t in passed if t["package"] == imp), "native_total": all_sum(f, "alloc_space"), "native_owned": sum(owner_sums(f, "alloc_space", names).values()), "native_idle_run": all_sum(ovh, "alloc_space") if os.path.exists(ovh) else 0})
    res["pkg_totals"] = pk
    walls = {"alloc": [], "noalloc": [], "isolate": []}
    for _ in range(3):
        walls["alloc"].append(run([VX, "tests", "-j", "1", "-runs", "1", "-alloc", "-format", "json", "-o", os.devnull, "./..."], 1500)[1])
        walls["noalloc"].append(run([VX, "tests", "-j", "1", "-runs", "1", "-no-alloc", "-format", "json", "-o", os.devnull, "./..."], 1500)[1])
    walls["isolate"].append(run([VX, "tests", "-isolate", "-runs", "1", "-format", "json", "-o", os.devnull, "./..."], 2400)[1])
    res["cost"] = walls
    if NAME in ("cobra", "uuid", "golang-lru"):
        b = os.path.join(OUT, "alloc.budget.json")
        if os.path.exists(b):
            os.remove(b)
        run([VX, "tests", "-j", "1", "-budget", b, "-update", "-format", "json", "-o", os.devnull, "./..."], 2400)
        fp = []
        for i in range(5):
            o = os.path.join(OUT, "alloc.fp%d.json" % i)
            rc, w, _, _ = run([VX, "tests", "-j", "1", "-budget", b, "-format", "json", "-o", o, "./..."], 2400)
            d = load(o) or {}
            fp.append({"rc": rc, "regressions": [(v["test"], v["metric"], v["base"], v["now"]) for v in d.get("verdicts") or [] if v.get("regression")]})
        res["budget_fp"] = fp
    return res


def has_bench():
    rc, _, out, _ = run(["grep", "-rl", "--include=*_test.go", "^func Benchmark", "."])
    return bool(out.strip())


def med(xs):
    return statistics.median(xs) if xs else 0


def bench_summary(parsed):
    return {k: {m: med([s[m] for s in v if m in s]) for m in ("ns/op", "B/op", "allocs/op")} for k, v in parsed.items()}


def vx_bench(extra, name, timeout=3000, env=None):
    path = os.path.join(OUT, name + ".json")
    rc, wall, _, err = run([VX, "bench", "-keep-going", "-format", "json", "-o", path] + extra + ["./..."], timeout, env)
    return rc, wall, load(path), err[-400:]


def phase_bench():
    res = {"corpus": NAME}
    if not has_bench():
        res["no_benchmarks"] = True
        return res
    native_cmd = ["go", "test", "-p", "1", "-run", "^$", "-bench", ".", "-benchmem", "-benchtime", BT, "-count", "10", "./..."]
    rc1, w1, o1, e1 = run(native_cmd, 3000)
    rc2, w2, d2, e2 = vx_bench(["-count", "10", "-benchtime", BT], "bench.vx")
    rc3, w3, o3, e3 = run(native_cmd, 3000)
    res["rc"] = [rc1, rc2, rc3]
    res["wall"] = {"native1": w1, "vx": w2, "native2": w3}
    res["err"] = [e1[-300:], e2, e3[-300:]]
    n1, n3 = bench_summary(parse_native_bench(o1)), bench_summary(parse_native_bench(o3))
    vx = {}
    for r in (d2 or {}).get("benchmarks") or []:
        vx[r["name"]] = {"ns/op": med(r["ns_op"]), "B/op": med(r.get("bytes_op") or []), "allocs/op": med(r.get("allocs_op") or [])}
    rows = []
    for k, a in n1.items():
        if k in vx and k in n3:
            rows.append({"name": k, "native1": a, "native2": n3[k], "vx": vx[k]})
    res["rows"] = rows
    res["native_only"] = len(set(n1) - set(vx))
    res["vx_only"] = len(set(vx) - set(n1))
    res["fp"] = bench_fp()
    res["detect"] = bench_detect(d2)
    return res


def bench_fp():
    b = os.path.join(OUT, "bench.budget.json")
    if os.path.exists(b):
        os.remove(b)
    args = ["-count", FPCOUNT, "-processes", FPPROC, "-benchtime", FPBT]
    vx_bench(args + ["-budget", b, "-update"], "bench.fp.base")
    reps = []
    for i in range(5):
        rc, w, d, err = vx_bench(args + ["-budget", b], "bench.fp%d" % i)
        reps.append({"rc": rc, "regressions": [(v["test"], v["metric"], v["base"], v["now"], v.get("p")) for v in (d or {}).get("verdicts") or [] if v.get("regression")], "err": err})
    return reps


def find_bench_loop(imp_dir, fname):
    for fn in sorted(os.listdir(imp_dir)):
        if not fn.endswith("_test.go"):
            continue
        p = os.path.join(imp_dir, fn)
        src = open(p).read()
        m = re.search(r"^func %s\(b \*testing\.B\) \{\n" % re.escape(fname), src, re.M)
        if not m:
            continue
        end = src.find("\n}\n", m.end())
        body = src[m.end():end]
        if "b.Run(" in body or "RunParallel" in body:
            return None
        lm = re.search(r"^\s*for [^\n]*b\.(?:N|Loop\(\))[^\n]*\{\n", body, re.M)
        if not lm:
            return None
        pos = m.end() + lm.end()
        pkg = re.search(r"^package (\w+)", src, re.M).group(1)
        return p, pos, pkg
    return None


def bench_detect(d2, paired=False):
    out = {"candidates": 0}
    cands = []
    for r in (d2 or {}).get("benchmarks") or []:
        if "/" in r["name"]:
            continue
        m = med(r["ns_op"])
        if 2000 <= m <= 2_000_000:
            cands.append((m, r))
    cands.sort(key=lambda x: -x[0])
    rc, _, listing, _ = run(["go", "list", "-f", "{{.ImportPath}}|{{.Dir}}", "./..."])
    dirs = dict(l.split("|") for l in listing.splitlines() if "|" in l)
    chosen = None
    for m, r in cands:
        d = dirs.get(r["package"])
        if d and (loc := find_bench_loop(d, r["name"])):
            chosen = (m, r, d, loc)
            break
    if not chosen:
        out["skipped"] = "no simple benchmark loop between 2us and 2ms"
        return out
    m, r, d, (path, pos, pkg) = chosen
    out["target"] = r["package"] + "." + r["name"]
    out["base_ns"] = m
    src = open(path).read()
    open(path, "w").write(src[:pos] + "\t\tvxSpin()\n" + src[pos:])
    helper = os.path.join(d, "vxspin_test.go")
    open(helper, "w").write('package %s\n\nimport (\n\t"os"\n\t"strconv"\n\t"time"\n)\n\nvar vxSpinNS = func() time.Duration {\n\tv, _ := strconv.ParseInt(os.Getenv("VXPROF_SPIN_NS"), 10, 64)\n\treturn time.Duration(v)\n}()\n\nfunc vxSpin() {\n\tif vxSpinNS > 0 {\n\t\tfor t := time.Now(); time.Since(t) < vxSpinNS; {\n\t\t}\n\t}\n}\n' % pkg)
    try:
        imp = r["package"]
        b = os.path.join(OUT, "detect.budget.json")
        if os.path.exists(b):
            os.remove(b)
        args = ["-count", FPCOUNT, "-processes", FPPROC, "-benchtime", FPBT]
        if not paired:
            run([VX, "bench", "-keep-going", "-format", "json", "-o", os.devnull] + args + ["-budget", b, "-update", imp], 1500)
        spin = str(int(0.25 * m))
        out["spin_ns"] = spin
        reps = []
        for i in range(5):
            o = os.path.join(OUT, "detect.%d.json" % i)
            gate = ["-against", "HEAD"] if paired else ["-budget", b]
            rc, w, _, err = run([VX, "bench", "-keep-going", "-format", "json", "-o", o] + args + gate + [imp], 3000, {"VXPROF_SPIN_NS": spin})
            dd = load(o) or {}
            regs = [(v["test"], v["metric"], v["delta_pct"]) for v in dd.get("verdicts") or [] if v.get("regression")]
            reps.append({"rc": rc, "regressions": regs})
        out["reps"] = reps
    finally:
        os.remove(helper)
        run(["git", "checkout", "-q", "--", "."])
    return out


def owner_pairs(path, names):
    types, samples, locs = raw_samples(path)
    ib = next((i for i, t in enumerate(types) if t.startswith("alloc_space/")), None)
    io = next((i for i, t in enumerate(types) if t.startswith("alloc_objects/")), None)
    out = {}
    if ib is None or io is None:
        return out
    for vals, stack in samples:
        owner = None
        for lid in reversed(stack):
            for fn in reversed(locs.get(lid, [])):
                h = frame_head(fn)
                if h in names:
                    owner = h
                    break
            if owner:
                break
        if owner:
            b, o = out.get(owner, (0, 0))
            out[owner] = (b + vals[ib], o + vals[io])
    return out


def phase_stable():
    import collections
    res = {"corpus": NAME, "runs": 5, "walls": []}
    runs = []
    for i in range(5):
        rc, wall, data, err = vx_tests(["-top", "1", "-alloc", "-alloc-stable"], "stable.vx%d" % i)
        res["walls"].append(wall)
        if data is None:
            res["vx_err"] = err
            return res
        runs.append({(t["package"], t["name"]): t for t in data.get("tests") or []})
    names = sorted(set.intersection(*[set(r) for r in runs]))
    has = [n for n in names if all("alloc_stable_bytes" in r[n] for r in runs)]
    key = lambda r, n: (r[n]["alloc_stable_bytes"], r[n].get("alloc_stable_objects"))
    same = [n for n in has if len({key(r, n) for r in runs}) == 1]
    silent, causes, flagged = set(), collections.Counter(), []
    for n in has:
        if n in same:
            continue
        mode = collections.Counter(key(r, n) for r in runs).most_common(1)[0][0]
        for r in runs:
            if key(r, n) != mode and not r[n].get("alloc_stable_varies"):
                silent.add(n)
            if r[n].get("alloc_stable_varies"):
                causes[r[n].get("alloc_stable_varies_by", "")[:90]] += 1
        flagged.append({"test": n[0] + "." + n[1], "values": [list(key(r, n)) for r in runs], "flags": [bool(r[n].get("alloc_stable_varies")) for r in runs]})
    res.update({"tests": len(names), "with_stable": len(has), "identical": len(same), "differing": len(has) - len(same), "silent": sorted(a + "." + b for a, b in silent), "causes": dict(causes), "differing_list": flagged, "passed": sum(1 for n in names if all(r[n]["passed"] for r in runs))})
    return res


def phase_exact():
    res = {"corpus": NAME, "misses": [], "varying": [], "total": 0, "stable": 0, "native_exact": 0, "native_varies": 0, "native_equal": 0, "varies_inside": 0, "agree": 0}
    vruns = []
    for i in range(5):
        rc, wall, data, err = vx_tests(["-top", "1", "-alloc"], "exact.vx%d" % i)
        if data is None:
            res["vx_err"] = err
            return res
        vruns.append({(t["package"], t["name"]): t for t in data.get("tests") or [] if t["passed"]})
    keys = [k for k in vruns[0] if all(k in r for r in vruns)]
    val = lambda r, k: (r[k].get("alloc_bytes", 0), r[k].get("alloc_objects", 0))
    byPkg = {}
    for k in keys:
        byPkg.setdefault(k[0], set()).add(k[1])
    nat = {}
    for imp, names in byPkg.items():
        runs = []
        for i in range(15):
            f = os.path.join(OUT, "exact.mem")
            if os.path.exists(f):
                os.remove(f)
            run(["go", "test", "-count=1", "-run", "^Test", "-memprofile", f, "-memprofilerate", "1", imp], 1500)
            runs.append(owner_pairs(f, names) if os.path.exists(f) else {})
        for n in names:
            nat[(imp, n)] = [r.get(n, (0, 0)) for r in runs]
    for k in keys:
        res["total"] += 1
        vs = [val(r, k) for r in vruns]
        stable = all(v == vs[0] for v in vs)
        ns = nat[k]
        ndet = all(n == ns[0] for n in ns)
        if stable:
            res["stable"] += 1
        else:
            res["varying"].append({"test": k[0] + "." + k[1], "vx": vs, "gcs": [r[k].get("alloc_gcs", 0) for r in vruns], "approx": bool(vruns[0][k].get("alloc_approx"))})
        if ndet:
            res["native_exact"] += 1
            if vs[0] == ns[0]:
                res["native_equal"] += 1
            else:
                res["misses"].append({"test": k[0] + "." + k[1], "vx": vs[0], "gcs": vruns[0][k].get("alloc_gcs", 0), "native": ns[0], "approx": bool(vruns[0][k].get("alloc_approx"))})
        else:
            res["native_varies"] += 1
            if all(min(n[j] for n in ns) <= vs[0][j] <= max(n[j] for n in ns) for j in (0, 1)):
                res["varies_inside"] += 1
            else:
                res["misses"].append({"test": k[0] + "." + k[1], "vx": vs[0], "native_range": [[min(n[j] for n in ns), max(n[j] for n in ns)] for j in (0, 1)]})
    res["agree"] = res["native_equal"] + res["varies_inside"]
    out = tot = 0
    for k in keys:
        ns = nat[k]
        for i in range(len(ns)):
            rest = ns[:i] + ns[i + 1:]
            tot += 1
            if not all(min(n[j] for n in rest) <= ns[i][j] <= max(n[j] for n in rest) for j in (0, 1)):
                out += 1
    res["native_loo_outside"], res["native_loo_total"] = out, tot
    return res


def timed(cmd, n=3):
    ws = []
    for _ in range(n):
        ws.append(run(cmd, 3000)[1])
    return ws


def tm(cmd, env=None):
    import tempfile
    e = dict(os.environ)
    if env:
        e.update(env)
    with tempfile.TemporaryFile() as errf:
        t = time.perf_counter()
        p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=errf, env=e)
        _, st, ru = os.wait4(p.pid, 0)
        w = time.perf_counter() - t
    return {"wall": w, "cpu": ru.ru_utime + ru.ru_stime, "rss_kb": int(ru.ru_maxrss), "rc": os.waitstatus_to_exitcode(st)}


def tm_native(pk, flags, env=None, novet=False):
    tot = {"wall": 0.0, "cpu": 0.0, "rss_kb": 0}
    for imp in pk:
        r = tm(["go", "test"] + (["-vet=off"] if novet else []) + ["-count=1", "-run", "^Test"] + flags + [imp], env)
        tot["wall"] += r["wall"]
        tot["cpu"] += r["cpu"]
        tot["rss_kb"] = max(tot["rss_kb"], r["rss_kb"])
    return tot


def tm_native_par(pk, flags, env=None, novet=False):
    import concurrent.futures as cf
    t = time.perf_counter()
    n = os.cpu_count() or 2
    with cf.ThreadPoolExecutor(n) as ex:
        rs = list(ex.map(lambda imp: tm(["go", "test"] + (["-vet=off"] if novet else []) + ["-count=1", "-run", "^Test"] + flags + [imp], env), pk))
    return {"wall": time.perf_counter() - t, "cpu": sum(r["cpu"] for r in rs), "rss_kb": max([r["rss_kb"] for r in rs] or [0])}


def phase_wallq():
    res = {"corpus": NAME, "reps": 5, "rows": []}
    pk = [imp for imp, _ in pkgs()]
    base = [VX, "tests", "-runs", "1", "-format", "json", "-o", os.devnull, "-j", "1"]
    run(base + ["-no-alloc", "./..."], 3000)
    def nat(flags, vet):
        return tm_native(pk, flags, None, novet=not vet)
    modes = {
        "A": (["-blockprofile", os.path.join(OUT, "q.b"), "-mutexprofile", os.path.join(OUT, "q.m")], ["-no-alloc", "-block", "-mutex"]),
        "C0": (["-cpuprofile", os.path.join(OUT, "q.cpu")], []),
        "B": (["-memprofile", os.path.join(OUT, "q.mem"), "-memprofilerate", "1"], ["-alloc"]),
    }
    for rep in range(5):
        row = {}
        for m, (nf, vf) in modes.items():
            row["native_vet_" + m] = nat(nf, True)
            row["native_novet_" + m] = nat(nf, False)
            row["vx_" + m] = tm(base + vf + ["./..."])
        res["rows"].append(row)
    return res


def phase_wall():
    res = {"corpus": NAME}
    pk = [imp for imp, _ in pkgs()]
    run([VX, "tests", "-j", "1", "-runs", "1", "-block", "-mutex", "-format", "json", "-o", os.devnull, "./..."], 3000)
    nat = {"A": [], "B": [], "A_novet": [], "B_novet": []}
    for _ in range(3):
        for nv, sfx in ((False, ""), (True, "_novet")):
            vf = ["-vet=off"] if nv else []
            t = 0.0
            for imp in pk:
                t += run(["go", "test"] + vf + ["-count=1", "-run", "^Test", "-blockprofile", os.path.join(OUT, "w.b"), "-mutexprofile", os.path.join(OUT, "w.m"), imp], 1500)[1]
            nat["A" + sfx].append(t)
            t = 0.0
            for imp in pk:
                t += run(["go", "test"] + vf + ["-count=1", "-run", "^Test", "-memprofile", os.path.join(OUT, "w.mem"), "-memprofilerate", "1", imp], 1500)[1]
            nat["B" + sfx].append(t)
    res["native"] = nat
    base = [VX, "tests", "-runs", "1", "-format", "json", "-o", os.devnull]
    res["vx_A_j1"] = timed(base + ["-j", "1", "-no-alloc", "-block", "-mutex", "./..."])
    res["vx_A_jN"] = timed(base + ["-no-alloc", "-block", "-mutex", "./..."])
    res["vx_B_j1"] = timed(base + ["-j", "1", "-alloc", "./..."])
    res["vx_B_jN"] = timed(base + ["-alloc", "./..."])
    res["vx_C0_j1"] = timed(base + ["-j", "1", "./..."])
    res["vx_C0_jN"] = timed(base + ["./..."])
    nc = {"serial": [], "par": [], "serial_novet": [], "par_novet": []}
    for _ in range(3):
        for nv, sfx in ((False, ""), (True, "_novet")):
            vf = ["-vet=off"] if nv else []
            t = 0.0
            for imp in pk:
                t += run(["go", "test"] + vf + ["-count=1", "-run", "^Test", "-cpuprofile", os.path.join(OUT, "w.cpu"), imp], 1500)[1]
            nc["serial" + sfx].append(t)
            nc["par" + sfx].append(tm_native_par(pk, ["-cpuprofile", os.path.join(OUT, "w.cpu")], novet=nv)["wall"])
    res["native_C0"] = nc
    res["native_B_par"] = [tm_native_par(pk, ["-memprofile", os.path.join(OUT, "w.mem"), "-memprofilerate", "1"])["wall"] for _ in range(3)]
    res["native_B_par_novet"] = [tm_native_par(pk, ["-memprofile", os.path.join(OUT, "w.mem"), "-memprofilerate", "1"], novet=True)["wall"] for _ in range(3)]
    res["packages"] = len(pk)
    mp = os.path.join(OUT, "r.")
    res["res_native_A"] = tm_native(pk, ["-blockprofile", mp + "b", "-mutexprofile", mp + "m"])
    res["res_native_A_novet"] = tm_native(pk, ["-blockprofile", mp + "b", "-mutexprofile", mp + "m"], novet=True)
    res["res_native_B"] = tm_native(pk, ["-memprofile", mp + "mem", "-memprofilerate", "1"])
    res["res_native_B_novet"] = tm_native(pk, ["-memprofile", mp + "mem", "-memprofilerate", "1"], novet=True)
    base = [VX, "tests", "-runs", "1", "-format", "json", "-o", os.devnull]
    res["res_vx_A_j1"] = tm(base + ["-j", "1", "-no-alloc", "-block", "-mutex", "./..."])
    res["res_vx_B_j1"] = tm(base + ["-j", "1", "-alloc", "./..."])
    res["res_vx_A_jN"] = tm(base + ["-no-alloc", "-block", "-mutex", "./..."])
    res["res_vx_B_jN"] = tm(base + ["-alloc", "./..."])
    res["res_native_B_par"] = tm_native_par(pk, ["-memprofile", mp + "mem", "-memprofilerate", "1"])
    res["res_native_C0"] = tm_native(pk, ["-cpuprofile", mp + "cpu"])
    res["res_native_C0_novet"] = tm_native(pk, ["-cpuprofile", mp + "cpu"], novet=True)
    res["res_native_B_par_novet"] = tm_native_par(pk, ["-memprofile", mp + "mem", "-memprofilerate", "1"], novet=True)
    res["res_vx_C0_j1"] = tm(base + ["-j", "1", "./..."])
    res["res_vx_C0_jN"] = tm(base + ["./..."])
    cold = {}
    for side in ("native_first", "vx_first"):
        order = [("native", None), ("vx", None)] if side == "native_first" else [("vx", None), ("native", None)]
        cold[side] = {}
        gc = os.path.join(OUT, "gocache." + side)
        hm = os.path.join(OUT, "home." + side)
        os.makedirs(hm, exist_ok=True)
        env = {"GOCACHE": gc, "XDG_CACHE_HOME": hm}
        for who, _ in order:
            if who == "native":
                cold[side]["native"] = tm_native(pk, ["-memprofile", mp + "mem", "-memprofilerate", "1"], env)
            else:
                cold[side]["vx"] = tm(base + ["-j", "1", "-alloc", "./..."], env)
        for who in ("native", "vx"):
            if who == "native":
                cold[side]["native_warm"] = tm_native(pk, ["-memprofile", mp + "mem", "-memprofilerate", "1"], env)
            else:
                cold[side]["vx_warm"] = tm(base + ["-j", "1", "-alloc", "./..."], env)
        run(["rm", "-rf", gc, hm])
    res["rss_matrix"] = cold
    return res


def phase_paired():
    res = {"corpus": NAME}
    if not has_bench():
        res["no_benchmarks"] = True
        return res
    reps = []
    for i in range(3):
        o = os.path.join(OUT, "paired.same%d.json" % i)
        rc, w, _, err = run([VX, "bench", "-keep-going", "-format", "json", "-o", o, "-against", "HEAD", "-benchtime", FPBT], 3000)
        d = load(o) or {}
        reps.append({"rc": rc, "wall": w, "regressions": [(v["test"], v["metric"], v.get("delta_pct")) for v in d.get("verdicts") or [] if v.get("regression")], "verdicts": len(d.get("verdicts") or []), "err": err[-300:]})
    res["same"] = reps
    rc, w, d2, err = vx_bench(["-count", FPCOUNT, "-processes", FPPROC, "-benchtime", FPBT], "paired.base")
    res["detect"] = bench_detect(d2, True)
    return res


def phase_benchwall():
    res = {"corpus": NAME}
    if not has_bench():
        res["no_benchmarks"] = True
        return res
    def native(args):
        return run(["go", "test", "-p", "1", "-run", "^$", "-bench", ".", "-benchmem"] + args + ["./..."], 3000)[1]
    def vx(args):
        return run([VX, "bench", "-keep-going", "-format", "json", "-o", os.devnull] + args + ["./..."], 3000)[1]
    vx(["-count", "1", "-benchtime", "1x"])
    native(["-count", "1", "-benchtime", "1x"])
    res["overhead"] = {"native": [native(["-count", "1", "-benchtime", "1x"]) for _ in range(5)], "vx": [vx(["-count", "1", "-benchtime", "1x"]) for _ in range(5)]}
    res["real"] = {"native": [], "vx": []}
    for _ in range(5):
        res["real"]["native"].append(native(["-count", "5", "-benchtime", BT]))
        res["real"]["vx"].append(vx(["-count", "5", "-benchtime", BT]))
    return res


def phase_trace():
    res = {"corpus": NAME}
    pk = [imp for imp, _ in pkgs()]
    out = os.path.join(OUT, "trace")
    os.makedirs(out, exist_ok=True)
    run([VX, "trace", "-o", out, "-format", "json", "./..."], 3000)
    nat, vx = [], []
    for i in range(3):
        t = 0.0
        for imp in pk:
            t += run(["go", "test", "-count=1", "-run", "^Test", "-trace", os.path.join(OUT, "n.trace"), imp], 1500)[1]
        nat.append(t)
        rc, w, o, e = run([VX, "trace", "-o", out, "-format", "json", "./..."], 3000)
        vx.append(w)
        if i == 0:
            try:
                d = json.loads(o)
                res["windows"] = sum(len(p["tests"]) for p in d["packages"])
                res["missing"] = [m for p in d["packages"] for m in p.get("missing") or []]
            except Exception as ex:
                res["parse_error"] = repr(ex)
    res["native"], res["vx"] = nat, vx
    return res


def phase_pgo():
    res = {"corpus": NAME}
    if not has_bench():
        res["no_benchmarks"] = True
        return res
    rc, _, out, _ = run(["grep", "-rl", "--include=*_test.go", "^func Benchmark", "."])
    d = os.path.dirname(out.split()[0])
    prof_file = os.path.join(OUT, "cpu.pgo")
    rc, _, _, err = run(["go", "test", "-run", "^$", "-bench", ".", "-benchtime", "200ms", "-cpuprofile", prof_file, "-o", os.path.join(OUT, "bench.test"), "./" + d.lstrip("./")], 1800)
    res["profile_rc"] = rc
    if rc != 0:
        res["err"] = err[-300:]
        return res
    path = os.path.join(OUT, "pgo.json")
    rc, wall, _, err = run([VX, "bench", "-keep-going", "-format", "json", "-o", path, "-against", "HEAD", "-base-pgo", "off", "-head-pgo", prof_file, "-count", "5", "-processes", "4", "-benchtime", FPBT, "./..."], 3000)
    j = load(path) or {}
    vs = j.get("verdicts") or []
    res["rc"], res["wall"], res["err"] = rc, wall, err[-300:]
    res["faster"] = [(v["test"], v.get("delta_pct")) for v in vs if v.get("improvement") and v["metric"] == "bench_ns_op"]
    res["regressions"] = [(v["test"], v["metric"], v.get("delta_pct")) for v in vs if v.get("regression")]
    res["benchmarks"] = len({v["test"] for v in vs})
    return res


for ph, fn in (("block", phase_block), ("alloc", phase_alloc), ("bench", phase_bench), ("exact", phase_exact), ("stable", phase_stable), ("wall", phase_wall), ("wallq", phase_wallq), ("benchwall", phase_benchwall), ("paired", phase_paired), ("trace", phase_trace), ("pgo", phase_pgo)):
    if ph in PHASES:
        try:
            r = fn()
        except Exception as e:
            r = {"corpus": NAME, "error": repr(e)}
        with open(os.path.join(OUT, ph + ".result.json"), "w") as f:
            json.dump(r, f, indent=1)
