import json, re, sys, os
out = sys.argv[1]

def read(p):
    try:
        return open(p, errors="replace").read()
    except OSError:
        return None

def norm_ast(t):
    return re.sub(r"\(0x[0-9a-f]+\)", "(ADDR)", t or "")

def skeleton(t):
    t = re.sub(r"<style>.*?</style>", "<style/>", t or "", flags=re.S)
    t = re.sub(r"<script>.*?</script>", "<script/>", t, flags=re.S)
    return [l.strip() for l in re.split(r">\s*", t) if l.strip()]

def classes(t):
    return sorted(set(re.findall(r'class="([^"]+)"', t or "")))

def css_classes(t):
    m = re.search(r"<style>(.*?)</style>", t or "", flags=re.S)
    return sorted(set(re.findall(r"\.([A-Za-z][\w-]*)", m.group(1)))) if m else []

def report(name, a, b):
    if a is None or b is None:
        print(f"{name}: MISSING peer={a is not None} vx={b is not None}")
        return
    if a == b:
        print(f"{name}: IDENTICAL ({len(a)} bytes)")
        return
    al, bl = a.splitlines(), b.splitlines()
    print(f"{name}: DIFFERENT peer={len(a)}B/{len(al)}L vx={len(b)}B/{len(bl)}L")
    n = 0
    for i, (x, y) in enumerate(zip(al, bl)):
        if x != y:
            print(f"  line {i+1}\n    peer: {x[:160]}\n    vx:   {y[:160]}")
            n += 1
            if n >= 5:
                break

report("print-ast (addresses normalized)", norm_ast(read(f"{out}/gm_ast.out")), norm_ast(read(f"{out}/vx/gm_ast.out")))

pa, va = read(f"{out}/gm_report.html"), read(f"{out}/vx/gm_report.html")
print("go-mutesting html: class names peer-only:", sorted(set(classes(pa)) - set(classes(va))), "vx-only:", sorted(set(classes(va)) - set(classes(pa))))
print("go-mutesting html: css selectors peer-only:", sorted(set(css_classes(pa)) - set(css_classes(va))), "vx-only:", sorted(set(css_classes(va)) - set(css_classes(pa))))
report("go-mutesting html skeleton", "\n".join(skeleton(pa)) if pa else None, "\n".join(skeleton(va)) if va else None)

pg, vg = read(f"{out}/gorgon-report/index.html"), read(f"{out}/vx/gorgon-report/index.html")
print("gorgon html: class names peer-only:", sorted(set(classes(pg)) - set(classes(vg))), "vx-only:", sorted(set(classes(vg)) - set(classes(pg))))
print("gorgon html: css selectors peer-only:", sorted(set(css_classes(pg)) - set(css_classes(vg))), "vx-only:", sorted(set(css_classes(vg)) - set(css_classes(pg))))
stat = lambda t: re.findall(r'<span class="stat-label">([^<]+)</span>\s*<span class="stat-value[^"]*">([^<]+)</span>', t or "")
report("gorgon html stat block", "\n".join(map(str, stat(pg))), "\n".join(map(str, stat(vg))))
report("gorgon html skeleton", "\n".join(skeleton(pg)) if pg else None, "\n".join(skeleton(vg)) if vg else None)

def mutants(p):
    t = read(p)
    if not t:
        return None
    d = json.loads(t)
    return sorted((m["operator"], os.path.basename(m["file"]), m["line"], m["column"]) for m in d.get("mutants", []))

for op in ("binary_math", "sign_toggle", "arithmetic_flip"):
    a, b = mutants(f"{out}/set_{op}.peer.json"), mutants(f"{out}/vx/set_{op}.json")
    if a is None or b is None:
        print(f"set {op}: MISSING peer={a is not None} vx={b is not None}")
    elif a == b:
        print(f"set {op}: IDENTICAL {len(a)} mutants")
    else:
        print(f"set {op}: DIFFERENT peer={len(a)} vx={len(b)}; peer-only={sorted(set(a)-set(b))}; vx-only={sorted(set(b)-set(a))}")

print("sigint peer:", read(f"{out}/sig.peer.exit"), "vx:", read(f"{out}/vx/sig.exit"))
print("sigint peer stderr:", (read(f"{out}/sig.peer.err") or "")[-300:].strip())
print("sigint vx stderr:", (read(f"{out}/vx/sig.err") or "")[-300:].strip())
print("sigint peer stdout tail:", (read(f"{out}/sig.peer.out") or "")[-200:].strip())
print("sigint vx stdout tail:", (read(f"{out}/vx/sig.out") or "")[-200:].strip())
