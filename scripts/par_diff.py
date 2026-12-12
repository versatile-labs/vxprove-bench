import json
import os
import re

OUT = os.environ['OUT']
CORPUS = os.environ.get('CORPUS', '')


def load(path):
    with open(path, encoding='utf-8') as f:
        m = json.load(f).get('mutation') or {}
    return {x['key']: x['status'] for x in m.get('mutants', [])}


def price(path):
    with open(path, encoding='utf-8') as f:
        pk = (json.load(f).get('mutation') or {}).get('packages') or []
    return (sum(p.get('revoted', 0) for p in pk), sum(p.get('revotes', 0) for p in pk), sum(p.get('revote_ms', 0) for p in pk))


def wall(name):
    try:
        with open(os.path.join(OUT, name + '.time'), encoding='utf-8') as f:
            text = f.read()
    except OSError:
        return None
    m = re.search(r'Elapsed \(wall clock\) time \(h:mm:ss or m:ss\): (?:(\d+):)?(\d+):([\d.]+)', text)
    if not m:
        return None
    return int(m.group(1) or 0) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


def side(set_, tag):
    p = os.path.join(OUT, '%s-%s.json' % (set_, tag))
    return load(p) if os.path.exists(p) else None


def pairs(a, b, keys):
    out = {}
    for k in keys:
        x, y = a.get(k), b.get(k)
        if x != y:
            out[(x, y)] = out.get((x, y), 0) + 1
    return out


lines = ['## Parallel proof: %s' % CORPUS, '']
bad = 0
detail = {}
for set_ in ('default', 'gorgon'):
    j1, j1b, j1c = side(set_, 'j1'), side(set_, 'j1b'), side(set_, 'j1c')
    if j1 is None or j1b is None or j1c is None:
        lines.append('%s: missing -j 1 sides' % set_)
        continue
    keys_all = set(j1) | set(j1b) | set(j1c)
    stable = {k for k in keys_all if j1.get(k) == j1b.get(k) == j1c.get(k)}
    lines += ['### %s operators' % set_, '', '| side | mutants | diffs vs -j 1 (stable keys) | diffs on keys unstable at -j 1 | wall s | re-voted mutants | re-vote runs | re-vote ms |', '|---|---|---|---|---|---|---|---|',
              '| j1 | %d | 0 | 0 | %s | %d | %d | %d |' % ((len(j1), wall(set_ + '-j1')) + price(os.path.join(OUT, set_ + '-j1.json'))),
              '| j1b | %d | %d (unstable across 3 -j 1 runs) | | %s | %d | %d | %d |' % ((len(j1b), len(keys_all - stable), wall(set_ + '-j1b')) + price(os.path.join(OUT, set_ + '-j1b.json'))),
              '| j1c | %d | | | %s | %d | %d | %d |' % ((len(j1c), wall(set_ + '-j1c')) + price(os.path.join(OUT, set_ + '-j1c.json')))]
    for tag in ('jn', 'jauto', 'jover', 'jall'):
        s = side(set_, tag)
        if s is None:
            lines.append('| %s | missing | | | | | | |' % tag)
            continue
        keys = set(s) | keys_all
        hard = sorted(k for k in keys & stable if j1.get(k) != s.get(k)) + sorted(k for k in (keys - keys_all) if k not in j1)
        soft = sorted(k for k in keys - stable if k in keys_all and s.get(k) not in (j1.get(k), j1b.get(k), j1c.get(k)))
        bad += len(hard)
        lines.append('| %s | %d | %d | %d | %s | %d | %d | %d |' % ((tag, len(s), len(hard), len(soft), wall(set_ + '-' + tag)) + price(os.path.join(OUT, '%s-%s.json' % (set_, tag)))))
        detail['%s-%s' % (set_, tag)] = {'hard': [(k, j1.get(k), s.get(k)) for k in hard], 'soft': [(k, j1.get(k), j1b.get(k), j1c.get(k), s.get(k)) for k in soft], 'flippers_at_j1': {k: [j1.get(k), j1b.get(k), j1c.get(k)] for k in sorted(keys_all - stable)},
                                         'pairs': {'%s->%s' % kk: v for kk, v in pairs(j1, s, keys & stable).items()}}
    lines.append('')
lines.append('hard diffs (both -j 1 runs agree, the parallel run differs): %d' % bad)
text = '\n'.join(lines) + '\n'
with open(os.path.join(OUT, 'par-diff.json'), 'w', encoding='utf-8') as f:
    json.dump(detail, f)
with open(os.path.join(OUT, 'par-diff.md'), 'w', encoding='utf-8') as f:
    f.write(text)
if os.environ.get('GITHUB_STEP_SUMMARY'):
    with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as f:
        f.write(text)
