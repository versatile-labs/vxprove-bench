import json
import os
import sys

OUT = os.environ['OUT']
rows = []
total = 0
for tag in ('gremlins', 'all'):
    a, b = os.path.join(OUT, 'vxprove-%s-j1.json' % tag), os.path.join(OUT, 'vxprove-%s-jn.json' % tag)
    if not (os.path.exists(a) and os.path.exists(b)):
        rows.append((tag, 'missing side', 0, 0, 0))
        continue
    def load(path):
        with open(path, encoding='utf-8') as f:
            m = (json.load(f).get('mutation') or {})
        return {x['key']: x['status'] for x in m.get('mutants', [])}, m
    ma, _ = load(a)
    mb, _ = load(b)
    diff = [(k, ma.get(k), mb.get(k)) for k in sorted(set(ma) | set(mb)) if ma.get(k) != mb.get(k)]
    total += len(diff)
    rows.append((tag, 'ok', len(ma), len(mb), len(diff)))
    with open(os.path.join(OUT, 'jdiff-%s.json' % tag), 'w', encoding='utf-8') as f:
        json.dump(diff, f)
lines = ['## Parallel proof (-j 1 against -j N, verdict by mutant key)', '', '| set | state | mutants j1 | mutants jN | diffs |', '|---|---|---|---|---|']
for r in rows:
    lines.append('| %s | %s | %s | %s | %s |' % r)
lines.append('')
lines.append('total diffs: %d' % total)
text = '\n'.join(lines) + '\n'
for p in (os.environ.get('GITHUB_STEP_SUMMARY'), os.path.join(OUT, 'jdiff.md')):
    if p:
        with open(p, 'a', encoding='utf-8') as f:
            f.write(text)
