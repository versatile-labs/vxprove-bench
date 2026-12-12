#!/usr/bin/env python3
import json, os, re, statistics, subprocess, sys, time

os.environ["GOFLAGS"] = (os.environ.get("GOFLAGS", "") + " -vet=off").strip()
SPEEDUP = 0.5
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
		r := testing.Benchmark(%(bench)s)
		fmt.Fprintf(os.Stderr, "VXN=%%d\\n", r.N)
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


def profile_cum(binary, pkgdir, n, focus, runs=5):
    files = []
    for i in range(runs):
        p = os.path.join(pkgdir, ".vx%d.cpu" % i)
        rc, _, err = sh([binary, "-test.run", "^TestVxCausalShim$", "-test.cpuprofile", p], pkgdir, {"VXN": str(n)})
        if rc == 0 and os.path.exists(p):
            files.append(p)
    if not files:
        return None, None
    rc, out, _ = sh(["go", "tool", "pprof", "-top", "-cum", "-focus=" + focus, "-nodecount=3000", "-nodefraction=0", "-edgefraction=0", binary] + files, pkgdir)
    total, rows = parse_top(out)
    return total, (max(c for _, c in rows) if rows else None)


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
    git(wt, "add", "-A")
    rc, _, _ = sh(["git", "-c", "user.email=bench@example.invalid", "-c", "user.name=bench", "commit", "-qm", "base with benchmarks"], wt)
    base_ref = git(wt, "rev-parse", "HEAD")
    sh(["go", "mod", "download"], root)
    out = os.path.join(root, "real.json")
    rc, so, err = sh([vx, "bench", "-C", root, "-keep-going", "-format", "json", "-o", out, "-against", base_ref, "-bench", "^%s$" % case["bench"], "-count", "7", "-processes", "3", "-benchtime", "200ms", case["pkg"]], root, timeout=1500)
    res["bench_rc"] = rc
    real = None
    try:
        d = json.load(open(out))
        for v in d.get("verdicts") or []:
            if "ns" in v.get("metric", "") and case["bench"] in v.get("test", ""):
                real = -v["delta_pct"]
                res["real"] = {"gain_pct": real, "base": v.get("base"), "now": v.get("now"), "p": v.get("p"), "improvement": v.get("improvement"), "regression": v.get("regression")}
    except Exception as e:
        res["real_error"] = str(e)[:200] + err[-200:]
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
    t_pre, c_pre = profile_cum(bins["pre"][0], bins["pre"][1], n, focus)
    t_post, c_post = profile_cum(bins["post"][0], bins["post"][1], n, focus)
    res["profile"] = {"total_pre_s": t_pre, "func_pre_s": c_pre, "total_post_s": t_post, "func_post_s": c_post}
    s_f = function_speedup(c_pre, c_post)
    res["function_speedup"] = s_f
    if c_pre is None or c_post is None:
        res["reason"] = "touched functions %s absent from the %s profile" % (names, "pre" if c_pre is None else "post")
    def causal_gain(speedup, name):
        cout = os.path.join(root, name)
        rc, _, err = sh([vx, "causal", "-C", wt, "-run", "^TestVxCausalShim$", "-targets", "8"] + CPU_FLAG + ["-speedup", "%.4f" % speedup, "-format", "json", "-o", cout, case["pkg"]], wt, {"VXN": str(n)}, 1500)
        gain = None
        best = None
        try:
            for r in json.load(open(cout)).get("causal") or []:
                for e in r.get("effects") or []:
                    if re.search(focus, e.get("func", "")) and (best is None or e["cpu_share_pct"] > best["cpu_share_pct"]):
                        best = e
            if best is not None:
                gain = best["predicted_gain_pct"]
                res.setdefault("causal_effects", {})[name] = best
            else:
                res.setdefault("reason", "no touched function is among the causal targets")
        except Exception as e:
            res["causal_error_" + name] = str(e)[:200] + err[-200:]
        return gain

    direct = None
    if s_f is not None and s_f > 0:
        direct = causal_gain(direct_speedup(s_f), "causal.direct.json")
    linear = predict_linear(causal_gain(SPEEDUP, "causal.half.json"), s_f)
    if s_f is not None and s_f <= 0:
        direct = 0.0
    res["predicted_gain_pct"] = direct
    res["predicted_linear_pct"] = linear
    res["real_gain_pct"] = real
    res["ratio"] = (direct / real) if direct is not None and real else None
    res["ratio_linear"] = (linear / real) if linear is not None and real else None
    res["method"] = ((res.get("causal_effects") or {}).get("causal.direct.json") or {}).get("method")
    if real is None and "reason" not in res:
        res["reason"] = "real gain unavailable: the benchmark comparison had too few pairs"
    res["verdict"] = judge(direct, real)
    res["verdict_linear"] = judge(linear, real)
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
    json.dump(res, open(os.path.join(out, "causal.result.json"), "w"), indent=1)
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
