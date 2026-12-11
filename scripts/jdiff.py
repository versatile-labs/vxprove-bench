import json
import os

OUT = os.environ['OUT']


def load(path):
    with open(path, encoding='utf-8') as f:
        m = json.load(f).get('mutation') or {}
    return {x['key']: x['status'] for x in m.get('mutants', [])}


rows = []
total = 0
noisy_total = 0
for tag in ('gremlins', 'all'):
    paths = [os.path.join(OUT, 'vxprove-%s-%s.json' % (tag, s)) for s in ('j1', 'j1b', 'jn')]
    if not all(os.path.exists(p) for p in paths):
        rows.append((tag, 'missing side', 0, 0, 0, 0))
        continue
    a, b, n = (load(p) for p in paths)
    keys = set(a) | set(b) | set(n)
    unstable = {k for k in keys if a.get(k) != b.get(k)}
    diff = [(k, a.get(k), n.get(k)) for k in sorted(keys - unstable) if a.get(k) != n.get(k)]
    noisy = [(k, a.get(k), b.get(k), n.get(k)) for k in sorted(unstable)]
    total += len(diff)
    noisy_total += len(noisy)
    rows.append((tag, 'ok', len(a), len(n), len(diff), len(noisy)))
    with open(os.path.join(OUT, 'jdiff-%s.json' % tag), 'w', encoding='utf-8') as f:
        json.dump({'diffs': diff, 'unstable_at_j1': noisy}, f)
lines = ['## Parallel proof (-j 1 twice, then -j N, verdict by mutant key)', '',
         'A diff is a mutant whose two -j 1 runs agree and whose -j N run differs. Mutants whose two -j 1 runs already differ are nondeterministic tests and are listed apart.', '',
         '| set | state | mutants j1 | mutants jN | diffs | unstable at j1 |', '|---|---|---|---|---|---|']
for r in rows:
    lines.append('| %s | %s | %s | %s | %s | %s |' % r)
lines += ['', 'total diffs: %d, unstable at j1: %d' % (total, noisy_total), '']
text = '\n'.join(lines)
for p in (os.environ.get('GITHUB_STEP_SUMMARY'), os.path.join(OUT, 'jdiff.md')):
    if p:
        with open(p, 'a', encoding='utf-8') as f:
            f.write(text)
