import csv, glob, json, os, sys

NAMES = ("pkg", "test", "vx_bytes", "vx_objs", "nat_bytes_min", "nat_bytes_max", "nat_objs_min", "nat_objs_max", "nat_distinct", "agree")


def rows(path):
    with open(path) as f:
        return list(csv.DictReader(f, delimiter="\t"))


def ceiling(root):
    out = []
    for d in sorted(glob.glob(os.path.join(root, "proftop-*"))):
        repo = os.path.basename(d)[len("proftop-"):]
        tsv = os.path.join(d, "agree.tsv")
        if not os.path.exists(tsv):
            out.append({"repo": repo})
            continue
        rs = rows(tsv)
        stable = [r for r in rs if r["nat_distinct"] == "1"]
        unstable = [r["pkg"] + "." + r["test"] for r in rs if r["nat_distinct"] != "1"]
        equal = [r for r in stable if r["vx_bytes"] == r["nat_bytes_min"] and r["vx_objs"] == r["nat_objs_min"]]
        loo = 0.0
        try:
            e = json.load(open(os.path.join(d, "exact.result.json")))
            loo = 100 * e["native_loo_outside"] / e["native_loo_total"]
        except (OSError, KeyError, ValueError):
            pass
        series_stable = series_equal = 0
        try:
            for x in json.load(open(os.path.join(d, "exact0.json")))["tests"]:
                ser = [tuple(v) for v in x.get("alloc_native_series") or []]
                if len(ser) < 3 or not x.get("passed") or len(set(ser)) != 1:
                    continue
                series_stable += 1
                series_equal += (x.get("alloc_bytes", 0), x.get("alloc_objects", 0)) == ser[0]
        except (OSError, KeyError, ValueError):
            pass
        out.append({
            "repo": repo,
            "series_stable": series_stable,
            "vx_vs_series_stable_pct": 100 * series_equal / max(series_stable, 1),
            "tests": len(rs),
            "stable": len(stable),
            "unstable": len(unstable),
            "vx_vs_native_stable_pct": 100 * len(equal) / max(len(stable), 1),
            "vx_vs_native_all_pct": 100 * sum(r["agree"] == "1" for r in rs) / max(len(rs), 1),
            "native_vs_native_pct": 100 - 6 / 7 * loo,
            "unstable_list": unstable,
        })
    return out


if __name__ == "__main__":
    res = ceiling(sys.argv[1])
    if len(sys.argv) > 2 and sys.argv[2] == "--json":
        print(json.dumps(res))
        sys.exit()
    print("repo\ttests\tstable\tunstable\tnat_vs_nat%\tvx_vs_nat_stable%\tvx_vs_nat_all%\tseries_stable\tvx_vs_series_stable%")
    for r in res:
        if "tests" not in r:
            print(r["repo"] + "\tn/a")
            continue
        print("%s\t%d\t%d\t%d\t%.1f\t%.1f\t%.1f\t%d\t%.1f" % (r["repo"], r["tests"], r["stable"], r["unstable"], r["native_vs_native_pct"], r["vx_vs_native_stable_pct"], r["vx_vs_native_all_pct"], r["series_stable"], r["vx_vs_series_stable_pct"]))
