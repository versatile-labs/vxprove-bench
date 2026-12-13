import csv, sys

memo = {}
bad = 0
for path in sys.argv[1:]:
    for r in csv.DictReader(open(path), delimiter="\t"):
        if r["truth"] in ("no-source", ""):
            continue
        if not r.get("src"):
            print("%s: %s has no source hash" % (path, r["id"]))
            bad += 1
            continue
        k = (r["id"][0], r["file"], r["type"], r["line"], r["col"], r["src"])
        if k in memo and memo[k] != r["truth"] and "flaky" not in (memo[k], r["truth"]):
            print("%s: %s repeats a key with another truth (%s vs %s)" % (path, r["id"], memo[k], r["truth"]))
            bad += 1
        memo[k] = r["truth"]
sys.exit(1 if bad else 0)
