import json
import os
import subprocess
import sys

N = int(os.environ.get('MAX_PKGS', '5'))
CAND = int(os.environ.get('CANDIDATES', '24'))
BUDGET = int(os.environ.get('SAMPLE_BUDGET', '780'))


def lines_of(path):
    try:
        with open(path, encoding='utf-8', errors='replace') as f:
            rows = f.read().splitlines()
    except OSError:
        return 0
    if any('Code generated' in r and 'DO NOT EDIT' in r for r in rows[:30]):
        return 0
    return sum(1 for r in rows if r.strip() and not r.strip().startswith('//'))


out = subprocess.run(['go', 'list', '-e', '-json=Dir,ImportPath,GoFiles,CgoFiles,TestGoFiles,XTestGoFiles', './...'], capture_output=True, text=True).stdout
dec = json.JSONDecoder()
i, pk = 0, []
while i < len(out):
    while i < len(out) and out[i].isspace():
        i += 1
    if i >= len(out):
        break
    try:
        o, i = dec.raw_decode(out, i)
    except ValueError:
        break
    if not (o.get('TestGoFiles') or o.get('XTestGoFiles')):
        continue
    n = sum(lines_of(os.path.join(o['Dir'], f)) for f in (o.get('GoFiles') or []) + (o.get('CgoFiles') or []))
    if n > 0:
        pk.append((n, o['ImportPath'], os.path.relpath(o['Dir'], os.getcwd())))
pk.sort(reverse=True)
top = pk[:CAND]
print('packages with tests: %d, candidates: %d' % (len(pk), len(top)), file=sys.stderr)
status = {}
if top:
    try:
        p = subprocess.run(['go', 'test', '-count=1', '-timeout', '150s', '-p', '2', '-json'] + [t[1] for t in top], capture_output=True, text=True, timeout=BUDGET)
        raw = p.stdout
    except subprocess.TimeoutExpired as e:
        raw = e.stdout.decode() if isinstance(e.stdout, bytes) else (e.stdout or '')
    for ln in raw.splitlines():
        try:
            ev = json.loads(ln)
        except ValueError:
            continue
        if ev.get('Test') is None and ev.get('Action') in ('pass', 'fail'):
            status[ev['Package']] = ev['Action']
chosen = [t for t in top if status.get(t[1]) == 'pass'][:N]
with open('pkgs.txt', 'w') as f:
    for n, imp, d in chosen:
        f.write('./%s\n' % ('' if d == '.' else d) if d != '.' else '.\n')
with open(os.environ.get('OUT', '.') + '/sample.json', 'w') as f:
    json.dump({'with_tests': len(pk), 'candidates': [{'pkg': t[1], 'lines': t[0], 'dir': t[2], 'tests': status.get(t[1], 'no result')} for t in top], 'chosen': [t[1] for t in chosen]}, f, indent=1)
print('chosen: %s' % [t[1] for t in chosen], file=sys.stderr)
