#!/usr/bin/env python3
import json, os, re, statistics, subprocess, sys, time

os.environ["GOFLAGS"] = (os.environ.get("GOFLAGS", "") + " -vet=off").strip()
SPEEDUP = 0.5
MIN_GAIN = 3.0
NOISE_MULT = 3.0
CPU_FLAG = ["-cpu-time"] if os.environ.get("VXCAUSAL_CPU") == "1" else []
TOLERANCE = 1.5
UNITS = {"ns": 1e-9, "us": 1e-6, "µs": 1e-6, "ms": 1e-3, "s": 1.0, "m": 60.0, "h": 3600.0}
SHIM = """package %(pkg)s

import (
	"flag"
	"fmt"
	"os"
	"strconv"
	"testing"
	"time"
)

func TestVxCausalShim(t *testing.T) {
	defer func() {
		if r := recover(); r != nil {
			fmt.Fprintf(os.Stderr, "VXSHIM_FAILED=%%v\\n", r)
			t.Skip("shim cannot drive this benchmark")
		}
	}()
	n, _ := strconv.Atoi(os.Getenv("VXN"))
	if n == 0 {
		k := 100
		for {
			flag.Set("test.benchtime", strconv.Itoa(k)+"x")
			t0 := time.Now()
			testing.Benchmark(%(bench)s)
			e := time.Since(t0)
			if e >= 100*time.Millisecond || k >= 100000000 {
				n = int(float64(k) * float64(time.Second) / float64(e))
				break
			}
			k *= 10
		}
		if n < 1 {
			n = 1
		}
		fmt.Fprintf(os.Stderr, "VXN=%%d\\n", n)
		return
	}
	flag.Set("test.benchtime", strconv.Itoa(n)+"x")
	testing.Benchmark(%(bench)s)
}
"""


def parse_duration(s):
    m = re.fullmatch(r"([0-9.]+)(ns|us|µs|ms|s|m|h)", s.strip())
    if not m:
        raise ValueError(s)
    return float(m.group(1)) * UNITS[m.group(2)]


def parse_top(text):
    total = None
    rows = []
    for line in text.splitlines():
        m = re.search(r"Total:\s*([0-9.]+\w+)", line)
        if m:
            total = parse_duration(m.group(1))
            continue
        f = line.split(None, 5)
        if len(f) == 6 and f[1].endswith("%") and f[2].endswith("%") and f[4].endswith("%"):
            try:
                rows.append((f[5], parse_duration(f[3])))
            except ValueError:
                pass
    return total, rows


def cum_of(rows, only):
    hits = [c for name, c in rows if re.search(only, name)]
    return max(hits) if hits else None


def function_speedup(pre, post):
    if not pre or post is None:
        return None
    return 1.0 - post / pre


def predict_linear(gain_at_probe, s_f):
    if gain_at_probe is None or s_f is None:
        return None
    return max(0.0, gain_at_probe * s_f / SPEEDUP)


def direct_speedup(s_f):
    return min(0.95, max(0.02, s_f))


HOG = []


def start_hog():
    if os.environ.get("VXCAUSAL_HOG") != "1":
        return []
    return [subprocess.Popen(["sh", "-c", "while :; do :; done"]) for _ in range(os.cpu_count() or 2)]


def stop_hog(procs):
    for p in procs:
        p.kill()
    for p in procs:
        p.wait()


def judge(pred, real):
    if pred is None or real is None:
        return "no-data"
    if real <= 0:
        return "no-real-gain"
    r = pred / real
    return "pass" if 1 / TOLERANCE <= r <= TOLERANCE else "fail"


def sh(cmd, cwd=None, env=None, timeout=1800):
    e = dict(os.environ)
    if env:
        e.update(env)
    p = subprocess.run(cmd, cwd=cwd, env=e, capture_output=True, text=True, timeout=timeout)
    return p.returncode, p.stdout, p.stderr


def git(cwd, *a):
    rc, out, err = sh(["git", "-c", "user.email=bench@example.invalid", "-c", "user.name=bench"] + list(a), cwd)
    if rc:
        raise RuntimeError("git %s: %s" % (" ".join(a), err[-300:]))
    return out.strip()


def package_clause(path):
    for line in open(path):
        m = re.match(r"package\s+(\w+)", line)
        if m:
            return m.group(1)
    raise RuntimeError("no package clause in " + path)


def find_bench_file(pkgdir, bench):
    for f in sorted(os.listdir(pkgdir)):
        if f.endswith("_test.go") and re.search(r"^func %s\(" % re.escape(bench), open(os.path.join(pkgdir, f)).read(), re.M):
            return os.path.join(pkgdir, f)
    return None


def write_shim(root, case):
    pkgdir = os.path.join(root, case["pkg"])
    f = find_bench_file(pkgdir, case["bench"])
    if not f:
        raise RuntimeError("benchmark %s not found" % case["bench"])
    shim = os.path.join(pkgdir, "zz_vxcausal_test.go")
    open(shim, "w").write(SHIM % {"pkg": package_clause(f), "bench": case["bench"]})
    return pkgdir


def run_cum(binary, pkgdir, n, focus, i, tag):
    p = os.path.join(pkgdir, ".vx%s%d.cpu" % (tag, i))
    rc, _, err = sh([binary, "-test.run", "^TestVxCausalShim$", "-test.cpuprofile", p], pkgdir, {"VXN": str(n)})
    if rc or not os.path.exists(p):
        return None
    rc, out, _ = sh(["go", "tool", "pprof", "-top", "-cum", "-focus=" + focus, "-nodecount=3000", "-nodefraction=0", "-edgefraction=0", binary, p], pkgdir)
    total, rows = parse_top(out)
    return max(c for _, c in rows) if rows else None


def mem_bytes(binary, pkgdir, n, focus, i, tag):
    p = os.path.join(pkgdir, ".vx%s%d.mem" % (tag, i))
    rc, _, _ = sh([binary, "-test.run", "^TestVxCausalShim$", "-test.memprofile", p], pkgdir, {"VXN": str(n)})
    if rc or not os.path.exists(p):
        return None
    rc, out, _ = sh(["go", "tool", "pprof", "-sample_index=alloc_space", "-unit=B", "-top", "-nodecount=5000", "-nodefraction=0", "-edgefraction=0", "-focus=" + focus, binary, p], pkgdir)
    m = re.search(r"accounting for ([0-9.]+)B, [0-9.]+% of ([0-9.]+)B total", out)
    if m:
        return float(m.group(1)), float(m.group(2))
    t = re.search(r"of ([0-9.]+)B total", out)
    return (0.0, float(t.group(1))) if t else None


def bench_pair(pre, post, n, bench, runs=5):
    vals = {"pre": [], "post": []}
    for i in range(runs):
        for side, (binary, d) in (("pre", pre), ("post", post)):
            rc, out, _ = sh([binary, "-test.run", "^$", "-test.bench", "^%s$" % bench, "-test.benchtime", "%dx" % n], d)
            ns = [float(m.group(1)) for m in re.finditer(r"([0-9.]+)\s+ns/op", out)]
            if ns:
                vals[side].append(sum(ns))
    a, b = vals["pre"], vals["post"]
    if not a or not b:
        return None, a, b
    return 1.0 - statistics.median(b) / statistics.median(a), a, b


def spread_ratio(xs):
    if len(xs) < 2:
        return 0.0
    m = statistics.median(xs)
    return (max(xs) - min(xs)) / 2 / abs(m) if m else 0.0


def paired_profiles(pre, post, n, focus, base=5, top=9):
    cpu = {"pre": [], "post": []}
    mem = {"pre": [], "post": []}
    sides = (("pre", pre), ("post", post))
    for i in range(top):
        for side, (binary, d) in sides:
            v = run_cum(binary, d, n, focus, i, side[0])
            if v is not None:
                cpu[side].append(v)
        for side, (binary, d) in sides:
            v = mem_bytes(binary, d, n, focus, i, side[0])
            if v:
                mem[side].append(v)
        if i + 1 >= base:
            n_c = min(len(cpu["pre"]), len(cpu["post"]))
            sf = [1.0 - cpu["post"][j] / cpu["pre"][j] for j in range(n_c) if cpu["pre"][j]]
            fr = [(mem["pre"][j][0] - mem["post"][j][0]) / mem["pre"][j][1] for j in range(min(len(mem["pre"]), len(mem["post"]))) if mem["pre"][j][1]]
            if spread_ratio(sf) <= 0.3 and (not fr or spread_ratio(fr) <= 0.3):
                break
    med = statistics.median
    c_pre = med(cpu["pre"]) if cpu["pre"] else None
    c_post = med(cpu["post"]) if cpu["post"] else None
    frac = None
    if mem["pre"] and mem["post"]:
        t_pre = med([x[1] for x in mem["pre"]])
        frac = max(0.0, (med([x[0] for x in mem["pre"]]) - med([x[0] for x in mem["post"]])) / t_pre) if t_pre else 0.0
        total = (med([x[1] for x in mem["pre"]]) - med([x[1] for x in mem["post"]])) / t_pre if t_pre else 0.0
    else:
        total = None
    return c_pre, c_post, frac, total, cpu, mem


def func_ranges(src):
    lines = src.splitlines()
    out = []
    i = 0
    while i < len(lines):
        m = re.match(r"func\s+(?:\([^)]*\)\s*)?(\w+)", lines[i])
        if m:
            j = i
            if not lines[i].rstrip().endswith("}"):
                j = i + 1
                while j < len(lines) and lines[j] != "}":
                    j += 1
            out.append((m.group(1), i + 1, j + 1))
            i = j
        i += 1
    return out


def touched_functions(root, pre, post):
    names = set()
    files = [f for f in git(root, "diff", "--name-only", pre, post).splitlines() if f.endswith(".go") and not f.endswith("_test.go")]
    for f in files:
        rc, d, _ = sh(["git", "diff", "-U0", pre, post, "--", f], root)
        old = func_ranges(sh(["git", "show", pre + ":" + f], root)[1])
        new = func_ranges(sh(["git", "show", post + ":" + f], root)[1])
        for m in re.finditer(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", d, re.M):
            a, b = int(m.group(1)), int(m.group(2) or 1)
            c, e = int(m.group(3)), int(m.group(4) or 1)
            for ranges, lo, n in ((old, a, b), (new, c, e)):
                for name, s0, s1 in ranges:
                    if s0 <= lo + max(n, 1) - 1 and lo <= s1:
                        names.add(name)
    return sorted(names)


def focus_regex(names):
    return r"\.(" + "|".join(re.escape(n) for n in names) + r")(\.func[0-9]+(\.[0-9]+)*)?$"


def evaluate(case, vx, work):
    res = {"case": case["name"], "repo": case["repo"], "post": case["post"], "bench": case["bench"], "function": case["only"]}
    root = os.path.join(work, case["name"])
    os.makedirs(root)
    git(root, "init", "-q")
    git(root, "fetch", "-q", "--depth", "2", "https://github.com/" + case["repo"], case["post"])
    git(root, "checkout", "-q", "FETCH_HEAD")
    post = git(root, "rev-parse", "HEAD")
    pre = git(root, "rev-parse", "HEAD~1")
    res["pre"] = pre
    names = touched_functions(root, pre, post)
    if not names:
        names = [re.sub(r"\\|\$", "", case["only"]).lstrip(".")]
    res["touched"] = names
    focus = focus_regex(names)
    changed = [f for f in git(root, "diff", "--name-only", pre, post).splitlines() if f.endswith("_test.go")]
    git(root, "branch", "vxbase", pre)
    wt = os.path.join(work, case["name"] + "-base")
    git(root, "worktree", "add", "-q", wt, "vxbase")
    for f in changed:
        sh(["git", "checkout", post, "--", f], wt)
    for d in (root, wt):
        if not os.path.exists(os.path.join(d, "go.mod")):
            sh(["go", "mod", "init", "github.com/" + case["repo"]], d)
            sh(["go", "mod", "tidy"], d)
    git(wt, "add", "-A")
    rc, _, _ = sh(["git", "-c", "user.email=bench@example.invalid", "-c", "user.name=bench", "commit", "-qm", "base with benchmarks"], wt)
    base_ref = git(wt, "rev-parse", "HEAD")
    sh(["go", "mod", "download"], root)
    def bench_gain(target, name):
        o = os.path.join(root, name)
        rc, so, err = sh([vx, "bench", "-C", target, "-keep-going", "-format", "json", "-o", o, "-against", base_ref, "-bench", "^%s$" % case["bench"], "-count", "7", "-processes", "3", "-benchtime", "200ms", case["pkg"]], target, timeout=1500)
        rows = []
        try:
            for v in json.load(open(o)).get("verdicts") or []:
                if "ns" in v.get("metric", "") and case["bench"] in v.get("test", "") and v.get("base") and v.get("now"):
                    rows.append(v)
        except Exception as e:
            res["real_error_" + name] = str(e)[:200] + err[-200:]
        if not rows:
            return rc, None, None
        base = sum(v["base"] for v in rows)
        now = sum(v["now"] for v in rows)
        return rc, 100.0 * (1.0 - now / base), {"gain_pct": 100.0 * (1.0 - now / base), "base": base, "now": now, "subs": len(rows), "p": [v.get("p") for v in rows], "improvement": [v.get("improvement") for v in rows]}

    res["bench_rc"], real, info = bench_gain(root, "real.json")
    if info:
        res["real"] = info
    rc, noise, _ = bench_gain(wt, "noise.json")
    res["noise_pct"] = abs(noise) if noise is not None else None
    floor = max(MIN_GAIN, NOISE_MULT * (res["noise_pct"] or 0.0))
    res["valid"] = real is not None and real >= floor
    res["noise_floor_pct"] = floor
    HOG.extend(start_hog())
    pkgdir_post = write_shim(root, case)
    pkgdir_pre = write_shim(wt, case)
    bins = {}
    for side, d in (("pre", pkgdir_pre), ("post", pkgdir_post)):
        b = os.path.join(d, ".vx_%s.test" % side)
        rc, _, err = sh(["go", "test", "-c", "-o", b, "."], d)
        if rc:
            res["build_error_" + side] = err[-300:]
            res["reason"] = "test binary does not build on the %s side" % side
            return res
        bins[side] = (b, d)
    rc, _, err = sh([bins["pre"][0], "-test.run", "^TestVxCausalShim$"], pkgdir_pre)
    m = re.search(r"VXN=(\d+)", err)
    if not m:
        res["shim_failed"] = err[-300:]
        res["reason"] = "benchmark shim failed to run the benchmark"
        return res
    n = int(m.group(1))
    res["iterations"] = n
    c_pre, c_post, frac, total_removed, cpu_runs, mem_runs = paired_profiles(bins["pre"], bins["post"], n, focus)
    res["profile"] = {"func_pre_s": c_pre, "func_post_s": c_post, "runs_pre": cpu_runs["pre"], "runs_post": cpu_runs["post"], "mem_runs": len(mem_runs["pre"])}
    res["removed_alloc_frac"] = frac
    res["removed_alloc_total_frac"] = total_removed
    bsp, bpre, bpost = bench_pair(bins["pre"], bins["post"], n, case["bench"])
    res["bench_speedup"] = bsp
    res["bench_ns_pre"] = bpre
    res["bench_ns_post"] = bpost
    s_f = function_speedup(c_pre, c_post)
    res["function_speedup"] = s_f
    if c_pre is None or c_post is None:
        res["reason"] = "touched functions %s absent from the %s profile" % (names, "pre" if c_pre is None else "post")
    def product_prediction(speedup, frac):
        cout = os.path.join(root, "causal.expect.json")
        pattern = r"\.(" + "|".join(re.escape(x) for x in names) + r")$"
        expect = "%s=%.6f:%.6f" % (pattern, max(s_f, 0.0), frac or 0.0)
        rc, _, err = sh([vx, "causal", "-C", wt, "-run", "^TestVxCausalShim$", "-targets", "8", "-profiles", "5"] + CPU_FLAG + ["-speedup", "%.4f" % speedup, "-expect", expect, "-format", "json", "-o", cout, case["pkg"]], wt, {"VXN": str(n)}, 2400)
        try:
            for r in json.load(open(cout)).get("causal") or []:
                for e in r.get("effects") or []:
                    if e.get("method") == "expect":
                        res["causal_effects"] = {"expect": e}
                        res["expect_arg"] = expect
                        return e
                res["unmatched"] = r.get("unmatched_expectations")
            res["reason"] = "no touched function is among the causal targets"
        except Exception as e:
            res["causal_error"] = str(e)[:200] + err[-300:]
        return None

    direct = None
    if s_f is not None:
        e = product_prediction(direct_speedup(max(s_f, 0.0)), frac)
        if e is not None:
            direct = min(100.0, e["predicted_gain_pct"])
            res["spread_pct"] = e.get("spread_pct")
            res["unstable"] = e.get("unstable")
    linear = None
    res["predicted_gain_pct"] = direct
    res["predicted_linear_pct"] = linear
    res["real_gain_pct"] = real
    res["ratio"] = (direct / real) if direct is not None and real else None
    res["ratio_linear"] = (linear / real) if linear is not None and real else None
    res["method"] = "expect" if direct is not None else None
    if real is None and "reason" not in res:
        res["reason"] = "real gain unavailable: the benchmark comparison had too few pairs"
    res["verdict"] = "invalid" if not res["valid"] else ("refused" if res.get("unstable") else judge(direct, real))
    res["verdict_linear"] = judge(linear, real) if res["valid"] else "invalid"
    if not res["valid"]:
        res["reason"] = "real gain %s%% is not above the noise floor %.1f%%" % ("n/a" if real is None else "%.1f" % real, floor)
    return res


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    cases = json.load(open(os.path.join(here, "causal_cases.json")))
    case = next(c for c in cases if c["name"] == sys.argv[1])
    out = os.environ["OUT"]
    os.makedirs(out, exist_ok=True)
    work = os.environ.get("RUNNER_TEMP", "/tmp") + "/causal-work"
    os.makedirs(work, exist_ok=True)
    try:
        if case.get("skip"):
            res = {"case": case["name"], "repo": case["repo"], "reason": case["skip"], "verdict": "skipped"}
        else:
            res = evaluate(case, os.environ["VX"], work)
    except Exception as e:
        res = {"case": case["name"], "error": str(e)[:500]}
    finally:
        stop_hog(HOG)
    json.dump(res, open(os.path.join(out, "causal.result.json"), "w"), indent=1)
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
