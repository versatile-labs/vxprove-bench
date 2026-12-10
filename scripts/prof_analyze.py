#!/usr/bin/env python3
import glob
import json
import math
import os
import re
import statistics
import subprocess
import sys

ROW = re.compile(r"^\s*([\d.]+)([a-zA-Zµ]*)\s+([\d.]+)%\s+([\d.]+)%\s+([\d.]+)([a-zA-Zµ]*)\s+([\d.]+)%\s+(.*\S)\s*$")
TAG = re.compile(r"^\s*([\d.]+)([a-zA-Zµ]*)\s+\(\s*([\d.]+)%\):\s+(.*\S)\s*$")
UNIT = {"": 1.0, "ns": 1.0, "us": 1e3, "µs": 1e3, "ms": 1e6, "s": 1e9}
GENERIC = re.compile(r"\[[^\[\]]*\]")
CLOSURE = re.compile(r"(\.func\d+|\.gowrap\d+|\.\d+)+$")


def norm(name):
    return CLOSURE.sub("", GENERIC.sub("", name))


def val(num, unit):
    return float(num) * UNIT.get(unit, 1.0)


def pprof(args):
    r = subprocess.run(["go", "tool", "pprof"] + args, capture_output=True, text=True)
    return r.stdout


def top(path, index, extra=()):
    if not os.path.exists(path) or os.path.getsize(path) == 0:
        return {}
    out = pprof(["-top", "-nodecount=1000000", "-nodefraction=0", "-edgefraction=0", "-unit=ns", "-sample_index=" + index, *extra, path])
    res = {}
    for line in out.splitlines():
        m = ROW.match(line)
        if m:
            res[re.sub(r" \(inline\)$", "", m.group(8))] = (val(m.group(1), m.group(2)), val(m.group(5), m.group(6)))
    return res


def flat_only(t):
    return {k: v[0] for k, v in t.items()}


def ranked(flat, n):
    return [k for k, _ in sorted(flat.items(), key=lambda kv: (-kv[1], kv[0])) if flat[k] > 0][:n]


def jaccard(a, b):
    a, b = set(a), set(b)
    if not a and not b:
        return None
    return len(a & b) / len(a | b)


def avg_ranks(xs):
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    ranks = [0.0] * len(xs)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and xs[order[j + 1]] == xs[order[i]]:
            j += 1
        for k in range(i, j + 1):
            ranks[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return ranks


def spearman(fa, fb, n):
    union = sorted(set(ranked(fa, n)) | set(ranked(fb, n)))
    if len(union) < 3:
        return None
    xs = [fa.get(k, 0.0) for k in union]
    ys = [fb.get(k, 0.0) for k in union]
    rx, ry = avg_ranks(xs), avg_ranks(ys)
    mx, my = statistics.fmean(rx), statistics.fmean(ry)
    sx = math.sqrt(sum((a - mx) ** 2 for a in rx))
    sy = math.sqrt(sum((b - my) ** 2 for b in ry))
    if sx == 0 or sy == 0:
        return None
    return sum((a - mx) * (b - my) for a, b in zip(rx, ry)) / (sx * sy)


def capture(base, other, n):
    tb = ranked(base, n)
    den = sum(base[k] for k in tb)
    if den == 0:
        return None
    return sum(base[k] for k in ranked(other, n) if k in base) / den


def compare(fa, fb, n=10):
    return {"jaccard": jaccard(ranked(fa, n), ranked(fb, n)), "spearman": spearman(fa, fb, n), "capture": capture(fa, fb, n)}


def is_own(name):
    if name.startswith("main."):
        return True
    return "/" in name and "." in name.split("/")[0]


def own_only(flat):
    return {k: v for k, v in flat.items() if is_own(k)}


def re2(s):
    return re.escape(s)


def cmd_hot(cpu, pkg):
    t = flat_only(top(cpu, "cpu"))
    own = {}
    for k, v in t.items():
        n = norm(k)
        if n.startswith(pkg + ".") or n.startswith("main."):
            own[n] = own.get(n, 0) + v
    names = ranked(own, 5)
    if names:
        print("^(" + "|".join(re2(n) for n in names) + ")$")


def read_json(path):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return None


def read_time(path):
    try:
        last = open(path).read().strip().splitlines()[-1].split()
        return {"wall": float(last[0]), "user": float(last[1]), "sys": float(last[2]), "rss_kb": int(last[3])}
    except Exception:
        return None


def read_text(path, default=""):
    try:
        return open(path).read().strip()
    except Exception:
        return default


def attribution(vx_path, flat):
    out = []
    names = [n for n in ranked(flat, 40) if not n.startswith(("runtime.", "internal/", "syscall.", "sync", "reflect.", "unicode"))][:3]
    for n in names:
        text = pprof(["-tags", "-sample_index=cpu", "-focus=^" + re2(n) + "$", vx_path])
        rows = []
        in_test = False
        for line in text.splitlines():
            if re.match(r"^\s*test:", line):
                in_test = True
                continue
            if in_test:
                m = TAG.match(line)
                if m:
                    rows.append({"test": m.group(4), "ns": val(m.group(1), m.group(2)), "pct": float(m.group(3))})
                elif re.match(r"^\s*\S+:\s", line):
                    in_test = False
        out.append({"func": n, "top_tests": rows[:3], "ntests": len(rows)})
    return out


def few_samples(probe, samples):
    by = {}
    for k, v in samples.items():
        n = norm(k)
        by[n] = by.get(n, 0) + v
    under = []
    for p in probe["funcs"]:
        s = by.get(p["name"], 0)
        if s < 5:
            under.append({"func": p["name"], "calls": p["calls"], "total_ns": p["total_ns"], "samples": s})
    return {"probed_called": len(probe["funcs"]), "under5": len(under), "zero": sum(1 for u in under if u["samples"] == 0), "examples": sorted(under, key=lambda u: -u["calls"])[:5]}


def cmd_report(out):
    pkgs = []
    for line in read_text(os.path.join(out, "pkgs.txt")).splitlines():
        parts = line.split(" ", 2)
        if len(parts) >= 2:
            pkgs.append((parts[0], parts[1]))
    skips = read_text(os.path.join(out, "skips.txt")).splitlines()
    skipped = {s.split()[0] for s in skips}
    rows = []
    agg = {"A": {}, "B": {}, "vx": {}}
    for pid, pkg in pkgs:
        ag = os.path.join(out, "agree")
        if pid in skipped and not os.path.exists(os.path.join(ag, pid + ".A.cpu")):
            continue
        w1 = float(read_text(os.path.join(ag, pid + ".w1"), "0") or 0)
        R = int(read_text(os.path.join(ag, pid + ".R"), "1") or 1)
        A = top(os.path.join(ag, pid + ".A.cpu"), "cpu")
        B = top(os.path.join(ag, pid + ".B.cpu"), "cpu")
        V = top(os.path.join(ag, pid + ".vx.pb.gz"), "cpu")
        fa, fb, fv = flat_only(A), flat_only(B), flat_only(V)
        row = {"id": pid, "pkg": pkg, "w1_s": w1, "repeat": R, "cpu_ns": {"A": sum(fa.values()), "B": sum(fb.values()), "vx": sum(fv.values())}}
        row["ab"] = compare(fa, fb)
        row["avx"] = compare(fa, fv)
        row["bvx"] = compare(fb, fv)
        row["own_ab"] = compare(own_only(fa), own_only(fb), 5)
        row["own_avx"] = compare(own_only(fa), own_only(fv), 5)
        row["top_a"] = ranked(fa, 10)
        row["top_vx"] = ranked(fv, 10)
        if R > 1:
            fa0 = flat_only(top(os.path.join(ag, pid + ".A0.cpu"), "cpu"))
            fv1 = flat_only(top(os.path.join(ag, pid + ".vx1.pb.gz"), "cpu"))
            row["r1_avx"] = compare(fa0, fv1)
            row["r1_cpu_ns"] = {"A0": sum(fa0.values()), "vx1": sum(fv1.values())}
        for key, f in (("A", fa), ("B", fb), ("vx", fv)):
            for k, v in f.items():
                agg[key][k] = agg[key].get(k, 0) + v
        row["time"] = {t: read_time(os.path.join(ag, f"{pid}.{t}.time")) for t in ("A", "B", "vx")}
        row["vx_tests"] = len((read_json(os.path.join(ag, pid + ".vx.json")) or {}).get("tests") or [])
        row["vx_failed_tests"] = sum(1 for t in ((read_json(os.path.join(ag, pid + ".vx.json")) or {}).get("tests") or []) if not t.get("passed"))
        if sum(fv.values()) >= 2e8:
            row["attribution"] = attribution(os.path.join(ag, pid + ".vx.pb.gz"), fv)
        pr = os.path.join(out, "probe")
        for kind in ("all", "hot", "all-exact", "hot-exact"):
            j = read_json(os.path.join(pr, f"{pid}.{kind}.json"))
            if j and j.get("probes"):
                p = j["probes"][0]
                row["probe_" + kind.replace("-", "_")] = {"base_ms": p["base_ms"], "probed_ms": p["probed_ms"], "overhead_pct": p["overhead_pct"], "funcs": len(p["funcs"])}
                if kind == "all":
                    samples = {}
                    for k, v in top(os.path.join(ag, pid + ".A.cpu"), "samples").items():
                        samples[k] = v[0]
                    row["few_samples"] = few_samples(p, samples)
                    row["probe_top"] = [{"func": f["name"], "calls": f["calls"], "total_ns": f["total_ns"]} for f in p["funcs"][:5]]
            elif os.path.exists(os.path.join(pr, f"{pid}.{kind}.log")):
                row["probe_" + kind.replace("-", "_") + "_error"] = read_text(os.path.join(pr, f"{pid}.{kind}.log"))[-300:]
        cj = read_json(os.path.join(out, "causal", pid + ".json"))
        if cj and cj.get("causal"):
            row["causal"] = cj["causal"][0]
        elif os.path.exists(os.path.join(out, "causal", pid + ".log")):
            row["causal_error"] = read_text(os.path.join(out, "causal", pid + ".log"))[-300:]
        rows.append(row)
    fa, fb, fv = (flat_only_agg(agg[k]) for k in ("A", "B", "vx"))
    repo = {"ab": compare(fa, fb), "avx": compare(fa, fv), "top_a": ranked(fa, 10), "top_vx": ranked(fv, 10), "cpu_ns": {"A": sum(fa.values()), "B": sum(fb.values()), "vx": sum(fv.values())}}
    cost = {}
    for n in (1, 2, 3):
        cost.setdefault("gotest", []).append(read_time(os.path.join(out, "cost", f"gotest.{n}.time")))
        cost.setdefault("vxprof", []).append(read_time(os.path.join(out, "cost", f"vxprof.{n}.time")))
    summary = {"repo": repo, "packages": rows, "skips": skips, "cost": cost}
    with open(os.path.join(out, "summary.json"), "w") as f:
        json.dump(summary, f, indent=1)
    print("packages", len(rows), "skips", len(skips))


def flat_only_agg(d):
    return d


if __name__ == "__main__":
    if sys.argv[1] == "hot":
        cmd_hot(sys.argv[2], sys.argv[3])
    elif sys.argv[1] == "report":
        cmd_report(sys.argv[2])
