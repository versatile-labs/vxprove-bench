import json, os, sys, collections
out = sys.argv[1]

def load(p):
    try:
        return json.load(open(p))
    except Exception:
        return None

def gorgon(d):
    return [(m["operator"], os.path.basename(m["file"]), m["line"], m["column"]) for m in d.get("mutants", [])]

def mutesting(d):
    r = []
    for k in ("escaped", "killed", "timeouted", "errored"):
        for m in d.get(k) or []:
            mu = m["mutator"]
            r.append((mu["mutatorName"], os.path.basename(mu["originalFilePath"]), mu["originalStartLine"], k))
    return r

def cmp(name, a, b):
    if a is None or b is None:
        print(f"{name}: MISSING peer={a is not None} vx={b is not None}")
        return
    ca, cb = collections.Counter(a), collections.Counter(b)
    print(f"{name}: peer={len(a)} vx={len(b)} peer-only={sum((ca-cb).values())} vx-only={sum((cb-ca).values())}")
    by = lambda c: collections.Counter(k[0] for k in c.elements())
    for op in sorted(set(by(ca)) | set(by(cb))):
        pa, pb = by(ca)[op], by(cb)[op]
        if pa != pb or sum(1 for k in (ca - cb).elements() if k[0] == op):
            print(f"  {op}: peer={pa} vx={pb}")
    for tag, c in (("peer-only", ca - cb), ("vx-only", cb - ca)):
        for k in sorted(c.elements())[:12]:
            print(f"    {tag} {k}")

for f in sorted(os.listdir(out)):
    pass
g = lambda n: load(f"{out}/{n}")
for pre, fn in (("uuid.gorgon", gorgon), ("uuid.gm", mutesting)):
    a, b = g(pre + ".peer.json"), g(pre + ".vx.json")
    cmp(pre, fn(a) if a else None, fn(b) if b else None)
    if a and b and pre == "uuid.gm":
        print("  stats peer", a.get("stats"), "\n  stats vx  ", b.get("stats"))
    if a and b and pre == "uuid.gorgon":
        print("  summary peer", a.get("summary"), "\n  summary vx  ", b.get("summary"))
