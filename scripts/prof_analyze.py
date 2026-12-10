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


def accuracy(sampled, exact):
    ex = {f["name"]: f["total_ns"] for f in exact["funcs"] if f["total_ns"] >= 1e6}
    ratios = []
    for f in sampled["funcs"]:
        e = ex.get(f["name"])
        if e and f["total_ns"] > 0:
            ratios.append(f["total_ns"] / e)
    if not ratios:
        return None
    errs = sorted(abs(r - 1) for r in ratios)
    return {"n": len(ratios), "median_abs_err": statistics.median(errs), "p90_abs_err": errs[int(0.9 * (len(errs) - 1))]}


def few_samples(probe, samples, scale, cum):
    by = {}
    for k, v in samples.items():
        n = norm(k)
        by[n] = by.get(n, 0) + v
    under = []
    for p in probe["funcs"]:
        s = by.get(p["name"], 0)
        if s < 5:
            under.append({"func": p["name"], "calls": int(p["calls"] * scale), "total_ns": int(p["total_ns"] * scale), "samples": s})
    bc = {}
    for k, v in cum.items():
        bc[norm(k)] = bc.get(norm(k), 0) + v
    under_cum = sum(1 for p in probe["funcs"] if bc.get(p["name"], 0) < 5)
    return {"probed_called": len(probe["funcs"]), "under5": len(under), "zero": sum(1 for u in under if u["samples"] == 0), "under5_cum": under_cum, "examples": sorted(under, key=lambda u: -u["calls"])[:5]}


def cosine(a, b):
    ks = set(a) | set(b)
    dot = sum(a.get(k, 0) * b.get(k, 0) for k in ks)
    na = math.sqrt(sum(v * v for v in a.values()))
    nb = math.sqrt(sum(v * v for v in b.values()))
    return dot / (na * nb) if na and nb else None


def vec(t):
    out = {}
    for f in t.get("top_cpu") or []:
        out[norm(f["name"])] = out.get(norm(f["name"]), 0) + f["flat"]
    return out


def attribution_match(iso, lab, lab2=None, min_ns=(2e7, 3e8)):
    if not iso or not lab:
        return None
    it = {t["package"] + "." + t["name"]: t for t in iso.get("tests") or []}
    lt = {t["package"] + "." + t["name"]: t for t in lab.get("tests") or []}
    out = {"tests_iso": len(it), "tests_lab": len(lt), "lost": [k for k in it if k not in lt],
           "cpu_iso_ns": sum(t["cpu_ns"] for t in it.values()), "cpu_lab_ns": sum(t["cpu_ns"] for t in lt.values()),
           "shared_ns": sum(t["cpu_ns"] for t in lab.get("shared") or [])}
    common = [k for k in it if k in lt]
    out["cpu_rank_spearman"] = spearman({k: float(it[k]["cpu_ns"]) for k in common}, {k: float(lt[k]["cpu_ns"]) for k in common}, len(common)) if len(common) >= 3 else None
    for thr in min_ns:
        js, top1, top3in10, big, zero, ratios, cs, cs2 = [], 0, [], 0, 0, [], [], []
        l2 = {t["package"] + "." + t["name"]: t for t in (lab2 or {}).get("tests") or []}
        for k, a in it.items():
            b = lt.get(k)
            if not b or a["cpu_ns"] < thr:
                continue
            big += 1
            if b["cpu_ns"] == 0:
                zero += 1
                continue
            ratios.append(b["cpu_ns"] / a["cpu_ns"])
            c = cosine(vec(a), vec(b))
            if c is not None:
                cs.append(c)
            if k in l2:
                c2 = cosine(vec(b), vec(l2[k]))
                if c2 is not None:
                    cs2.append(c2)
            ta = [norm(f["name"]) for f in (a.get("top_cpu") or []) if is_own(norm(f["name"]))]
            tb = [norm(f["name"]) for f in (b.get("top_cpu") or []) if is_own(norm(f["name"]))]
            j = jaccard(ta[:5], tb[:5])
            if j is not None:
                js.append(j)
            if ta and tb:
                top1 += ta[0] == tb[0]
                top3in10.append(len(set(ta[:3]) & set(tb[:10])) / len(ta[:3]))
        out[f"t{int(thr/1e6)}"] = {"tests": big, "zero_in_lab": zero, "own_top5_jaccard_median": statistics.median(js) if js else None,
                                 "own_top1_match": top1, "own_top3_in_lab_top10_median": statistics.median(top3in10) if top3in10 else None,
                                 "cpu_ratio_median": statistics.median(ratios) if ratios else None,
                                 "cos_iso_lab_median": statistics.median(cs) if cs else None, "cos_lab_lab2_median": statistics.median(cs2) if cs2 else None}
    return out


def cmd_report(out):
    pkgs = []
    for line in read_text(os.path.join(out, "pkgs.txt")).splitlines():
        parts = line.split(" ", 2)
        if len(parts) >= 2:
            pkgs.append((parts[0], parts[1]))
    skips = read_text(os.path.join(out, "skips.txt")).splitlines()
    skipped = {s.split()[0] for s in skips}
    rows = []
    agg = {"A": {}, "B": {}, "vx": {}, "lab": {}}
    for pid, pkg in pkgs:
        ag = os.path.join(out, "agree")
        if pid in skipped and not os.path.exists(os.path.join(ag, pid + ".A.cpu")):
            continue
        w1 = float(read_text(os.path.join(ag, pid + ".w1"), "0") or 0)
        R = int(read_text(os.path.join(ag, pid + ".R"), "1") or 1)
        Rp = int(read_text(os.path.join(ag, pid + ".Rp"), "1") or 1)
        A = top(os.path.join(ag, pid + ".A.cpu"), "cpu")
        B = top(os.path.join(ag, pid + ".B.cpu"), "cpu")
        V = top(os.path.join(ag, pid + ".vx.pb.gz"), "cpu")
        fa, fb, fv = flat_only(A), flat_only(B), flat_only(V)
        fl = flat_only(top(os.path.join(ag, pid + ".lab.pb.gz"), "cpu"))
        fl2 = flat_only(top(os.path.join(ag, pid + ".lab2.pb.gz"), "cpu"))
        row = {"id": pid, "pkg": pkg, "w1_s": w1, "repeat": R, "probe_repeat": Rp, "cpu_ns": {"A": sum(fa.values()), "B": sum(fb.values()), "vx": sum(fv.values())}}
        row["ab"] = compare(fa, fb)
        row["avx"] = compare(fa, fv)
        row["bvx"] = compare(fb, fv)
        row["own_ab"] = compare(own_only(fa), own_only(fb), 5)
        row["own_avx"] = compare(own_only(fa), own_only(fv), 5)
        row["alab"] = compare(fa, fl)
        row["blab"] = compare(fb, fl)
        row["lablab"] = compare(fl, fl2)
        row["vxlab"] = compare(fv, fl)
        row["cpu_ns"]["lab"] = sum(fl.values())
        row["attr_match"] = attribution_match(read_json(os.path.join(ag, pid + ".vx.json")), read_json(os.path.join(ag, pid + ".lab.json")), read_json(os.path.join(ag, pid + ".lab2.json")))
        row["top_a"] = ranked(fa, 10)
        row["top_vx"] = ranked(fv, 10)
        if R > 1:
            fa0 = flat_only(top(os.path.join(ag, pid + ".A0.cpu"), "cpu"))
            fv1 = flat_only(top(os.path.join(ag, pid + ".vx1.pb.gz"), "cpu"))
            row["r1_avx"] = compare(fa0, fv1)
            row["r1_cpu_ns"] = {"A0": sum(fa0.values()), "vx1": sum(fv1.values())}
        for key, f in (("A", fa), ("B", fb), ("vx", fv), ("lab", fl)):
            for k, v in f.items():
                agg[key][k] = agg[key].get(k, 0) + v
        row["time"] = {t: read_time(os.path.join(ag, f"{pid}.{t}.time")) for t in ("A", "B", "vx", "lab", "lab2")}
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
                    samples, cumsamples = {}, {}
                    for k, v in top(os.path.join(ag, pid + ".A.cpu"), "samples").items():
                        samples[k], cumsamples[k] = v
                    row["few_samples"] = few_samples(p, samples, R / max(Rp, 1), cumsamples)
                    ex = read_json(os.path.join(pr, f"{pid}.all-exact.json"))
                    if ex and ex.get("probes"):
                        row["probe_accuracy"] = accuracy(p, ex["probes"][0])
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
    fl = agg["lab"]
    repo = {"ab": compare(fa, fb), "avx": compare(fa, fv), "alab": compare(fa, fl), "top_a": ranked(fa, 10), "top_vx": ranked(fv, 10), "cpu_ns": {"A": sum(fa.values()), "B": sum(fb.values()), "vx": sum(fv.values())}}
    cost = {}
    for n in (1, 2, 3):
        cost.setdefault("gotest", []).append(read_time(os.path.join(out, "cost", f"gotest.{n}.time")))
        for k in ("iso", "lab1", "lab"):
            cost.setdefault(k, []).append(read_time(os.path.join(out, "cost", f"{k}.{n}.time")))
    summary = {"repo": repo, "packages": rows, "skips": skips, "cost": cost}
    with open(os.path.join(out, "summary.json"), "w") as f:
        json.dump(summary, f, indent=1)
    print("packages", len(rows), "skips", len(skips))


def flat_only_agg(d):
    return d


def mann_whitney_p(x, y):
    n1, n2 = len(x), len(y)
    allv = sorted([(v, 0) for v in x] + [(v, 1) for v in y])
    ranks = [0.0] * len(allv)
    ties = 0.0
    i = 0
    while i < len(allv):
        j = i
        while j + 1 < len(allv) and allv[j + 1][0] == allv[i][0]:
            j += 1
        for k in range(i, j + 1):
            ranks[k] = (i + j) / 2 + 1
        t = j - i + 1
        ties += t ** 3 - t
        i = j + 1
    r1 = sum(r for r, (_, g) in zip(ranks, allv) if g == 0)
    u1 = r1 - n1 * (n1 + 1) / 2
    mu = n1 * n2 / 2
    n = n1 + n2
    sd = math.sqrt(n1 * n2 / 12 * ((n + 1) - ties / (n * (n - 1))))
    if sd == 0:
        return 1.0
    z = (abs(u1 - mu) - 0.5) / sd
    return math.erfc(max(z, 0) / math.sqrt(2))


def cmd_speedup(orig, patched):
    j = read_json(orig)
    fo = j["probes"][0]["funcs"][0] if j and j.get("probes") and j["probes"][0]["funcs"] else None
    jp = read_json(patched)
    fp = jp["probes"][0]["funcs"][0] if jp and jp.get("probes") and jp["probes"][0]["funcs"] else None
    if not fo or not fp:
        print("0.5")
        return
    s = 1 - (fp["total_ns"] / fp["calls"]) / (fo["total_ns"] / fo["calls"])
    print(f"{min(max(s, 0.05), 0.95):.3f}")


def cmd_real(out, func):
    t = {"orig": [], "patched": []}
    for line in read_text(os.path.join(out, "timing.tsv")).splitlines():
        v, w = line.split()
        t[v].append(float(w))
    mo, mp = statistics.median(t["orig"]), statistics.median(t["patched"])
    real = 100 * (1 - mp / mo)
    res = {"func": func, "orig_median_s": mo, "patched_median_s": mp, "real_gain_pct": real, "p": mann_whitney_p(t["orig"], t["patched"]), "n": len(t["orig"]), "orig": t["orig"], "patched": t["patched"]}
    res["s_real"] = float(read_text(os.path.join(out, "s_real.txt"), "0") or 0)
    cj = read_json(os.path.join(out, "causal.json"))
    if cj and cj.get("causal"):
        for e in cj["causal"][0]["effects"]:
            if norm(e["func"]) == func or e["func"] == func:
                res["predicted"] = e
        res["causal_effects"] = cj["causal"][0]["effects"]
    pj = read_json(os.path.join(out, "probe.orig.json"))
    res["orig_probe"] = pj["probes"][0]["funcs"][:1] if pj and pj.get("probes") else None
    pj = read_json(os.path.join(out, "probe.patched.json"))
    res["patched_probe"] = pj["probes"][0]["funcs"][:1] if pj and pj.get("probes") else None
    res["orig_rc"] = read_text(os.path.join(out, "orig.rc"))
    res["patched_rc"] = read_text(os.path.join(out, "patched.rc"))
    json.dump(res, open(os.path.join(out, "real.json"), "w"), indent=1)
    print(json.dumps({k: v for k, v in res.items() if k not in ("orig", "patched", "causal_effects")}))


if __name__ == "__main__":
    if sys.argv[1] == "hot":
        cmd_hot(sys.argv[2], sys.argv[3])
    elif sys.argv[1] == "speedup":
        cmd_speedup(sys.argv[2], sys.argv[3])
    elif sys.argv[1] == "real":
        cmd_real(sys.argv[2], sys.argv[3])
    elif sys.argv[1] == "report":
        cmd_report(sys.argv[2])
