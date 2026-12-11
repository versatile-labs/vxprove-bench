import difflib
import json
import os
import re
import sys
from collections import Counter, defaultdict

OUT = os.environ['OUT']
ROOT = os.path.realpath(os.getcwd())
REPO = os.environ.get('BENCH_REPO', '')
SINKS = [p for p in (os.environ.get('GITHUB_STEP_SUMMARY'), os.path.join(OUT, 'summary.md')) if p]
lines = []


def say(s=''):
    lines.append(s)


def norm(p):
    p = (p or '').strip()
    if not p:
        return ''
    for root in (ROOT, os.environ.get('RUNNER_TEMP', '') + '/corpus'):
        if root and p.startswith(root + os.sep):
            p = p[len(root) + 1:]
            break
    return os.path.normpath(p).replace(os.sep, '/')


def canon(s):
    s = re.sub(r'[\s\-]+', '_', str(s or '').strip().lower())
    if s == 'killed':
        return 'killed'
    if s in ('lived', 'live', 'survived'):
        return 'survived'
    if s in ('not_covered', 'notcovered', 'untested'):
        return 'not_covered'
    if s in ('timed_out', 'timedout', 'timeout', 'run_timed_out'):
        return 'timed_out'
    if s in ('skipped', 'runnable'):
        return 'skipped'
    if s in ('not_viable', 'compile_error', 'errored', 'invalid', 'flaky'):
        return 'not_viable'
    if s in ('nondeterministic', 'non_deterministic'):
        return 'nondeterministic'
    return 'other'


def cls_of(name):
    s = str(name or '').lower().replace('-', '_')
    if s in ('numbers_incrementer', 'numbers_decrementer', 'const_replacement', 'constant_replacement'):
        return 'other:diff'
    if s in ('if_true', 'if_false'):
        return 'cond'
    if s.startswith('branch_') or s in ('loop_break', 'loop_condition', 'loop_break_removal', 'invert_loopctrl'):
        return 'removal' if s.startswith('branch_') else 'loop_control'
    if s in ('return_zero', 'zero_value_return') or s.startswith('zero_value_return_') or s.endswith('_returns'):
        return 'return_zero'
    if s in ('case_swap', 'swap_case_bodies'):
        return 'case_swap'
    if s in ('sign_toggle', 'invert_negatives'):
        return 'invert_negatives'
    exact = {'extreme': 'extreme', 'cond': 'cond', 'boundary': 'boundary', 'arith': 'arith', 'logic': 'logic', 'incdec': 'incdec'}
    if s in exact:
        return exact[s]
    if 'boundary' in s:
        return 'boundary'
    if 'increment' in s or 'incdec' in s or 'inc_dec' in s:
        return 'incdec'
    if 'invert_negatives' in s:
        return 'invert_negatives'
    if 'invert_logical' in s or s in ('logical', 'logical_operator', 'logic_operator') or 'logical' in s:
        return 'logic'
    if 'loop' in s:
        return 'loop_control'
    if 'bitwise' in s or 'bwassign' in s:
        return 'bitwise'
    if 'assign' in s:
        return 'assignment'
    if 'removal' in s or 'remove' in s:
        return 'removal'
    if 'arith' in s or 'binary_math' in s or 'math' in s:
        return 'arith'
    if 'negat' in s or 'condition' in s or 'if_' in s:
        return 'cond'
    if 'relational' in s or 'comparison' in s:
        return 'boundary'
    return 'other:' + (s or '?')


def load(name):
    try:
        with open(os.path.join(OUT, name), encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def text(name):
    try:
        with open(os.path.join(OUT, name), encoding='utf-8', errors='replace') as f:
            return f.read()
    except OSError:
        return None


def timing(name):
    txt = text(name + '.1.time')
    r = {'wall': None, 'cpu': None, 'rss': None, 'rc': None}
    if txt:
        m = re.search(r'Elapsed \(wall clock\)[^\n]*?\):\s*([\d:.]+)', txt)
        if m:
            s = 0.0
            for part in m.group(1).split(':'):
                s = s * 60 + float(part)
            r['wall'] = s
        u = re.search(r'User time \(seconds\): ([\d.]+)', txt)
        k = re.search(r'System time \(seconds\): ([\d.]+)', txt)
        if u and k:
            r['cpu'] = float(u.group(1)) + float(k.group(1))
        m = re.search(r'Maximum resident set size \(kbytes\): (\d+)', txt)
        if m:
            r['rss'] = int(m.group(1)) / 1024
    rc = text(name + '.1.rc')
    if rc and rc.strip().lstrip('-').isdigit():
        r['rc'] = int(rc.strip())
    return r


def mk(file, line, col, cls, op, status, fn='', killed_by=None):
    return {'file': norm(file), 'line': int(line or 0), 'col': int(col or 0), 'cls': cls, 'op': op, 'status': status, 'fn': fn or '', 'killed_by': killed_by or []}


def parse_vxprove(name):
    d = load(name)
    if not isinstance(d, dict):
        return None
    ms = (d.get('mutation') or {}).get('mutants')
    if ms is None:
        return None
    return [mk(m.get('file'), m.get('line'), 0, cls_of(m.get('operator')), m.get('operator') or '', canon(m.get('status')), m.get('function'), m.get('killed_by')) for m in ms]


def parse_dropped(name):
    d = load(name)
    if not isinstance(d, dict):
        return set()
    return {(m.get('file'), m.get('line'), cls_of(m.get('operator'))) for m in (d.get('mutation') or {}).get('dropped_sites') or []}


def parse_gremlins():
    d = load('gremlins.json')
    if not isinstance(d, dict) or 'files' not in d:
        return None, []
    muts = []
    for f in d['files'] or []:
        for m in f.get('mutations') or []:
            muts.append(mk(f.get('file_name'), m.get('line'), m.get('column'), cls_of(m.get('type')), m.get('type') or '', canon(m.get('status'))))
    return muts, {}


def parse_gorgon():
    txt = text('gorgon.1.log')
    if txt is None:
        return None, {}
    muts, extra, section = [], {}, ''
    rows = txt.splitlines()
    for i, ln in enumerate(rows):
        m = re.search(r'quarantining (\d+) mutant', ln)
        if m:
            extra['quarantined'] = extra.get('quarantined', 0) + int(m.group(1))
        m = re.search(r'Remaining: (\d+) \(of (\d+)\)', ln)
        if m:
            extra['generated'] = int(m.group(2))
        if ln.startswith('Mutation Score') and i + 1 < len(rows):
            head = re.split(r'\s{2,}', ln.strip())
            vals = rows[i + 1].split()
            if len(vals) == len(head):
                prev = extra.get('table') or {}
                cur = dict(zip(head, vals))
                for k, v in cur.items():
                    if k != 'Mutation Score' and v.isdigit() and str(prev.get(k, '')).isdigit():
                        cur[k] = str(int(v) + int(prev[k]))
                extra['table'] = cur
        if re.match(r'^[A-Z][A-Za-z ]+:\s*$', ln):
            section = ln.strip().rstrip(':').lower()
            continue
        m = re.search(r'#(\d+)\s+(\S+?):(\d+):(\d+)\s+\(([^)]*)\)', ln)
        sv = re.search(r'survived in (\S+?):(\d+):(\d+) \(Operator: ([^)]*)\)', ln)
        if sv:
            muts.append(mk(sv.group(1), sv.group(2), sv.group(3), cls_of(sv.group(4)), sv.group(4), 'survived'))
            continue
        if m and section in ('killed mutants', 'survived mutants'):
            muts.append(mk(m.group(2), m.group(3), m.group(4), cls_of(m.group(5)), m.group(5), 'killed' if section.startswith('killed') else 'survived'))
    if 'table' not in extra and not muts:
        return None, extra
    return muts, extra


TOK = re.compile(r'[A-Za-z_]\w*|\d+|&&|\|\||==|!=|<=|>=|<<|>>|&\^|\+\+|--|[-+*/%<>&|^!=]')
ARITH = {'+', '-', '*', '/', '%', '<<', '>>', '&', '|', '^', '&^'}


def mutesting_class(removed, added):
    a = [t for ln in removed for t in TOK.findall(ln)]
    b = [t for ln in added for t in TOK.findall(ln)]
    if added and all(x.strip().startswith('_') or not x.strip() for x in added):
        return 'removal'
    if not b or len(b) < len(a) - 1 and not set(a) & set(b):
        return 'removal'
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == 'equal':
            continue
        x, y = a[i1:i2], b[j1:j2]
        if len(x) == 1 and len(y) == 1:
            p, q = x[0], y[0]
            if {p, q} <= {'<', '<=', '>', '>='}:
                return 'boundary'
            if {p, q} <= {'==', '!='}:
                return 'cond'
            if {p, q} <= {'&&', '||'}:
                return 'logic'
            if {p, q} <= {'++', '--'}:
                return 'incdec'
            if p in ARITH and q in ARITH:
                return 'arith'
        if not y:
            return 'removal'
        if x == ['if'] or y == ['if']:
            return 'cond'
        if len(x) == 1 and len(y) == 1 and x[0] in ('true', 'false') and y[0] in ('true', 'false'):
            return 'cond'
        return 'other:diff'
    return 'other:diff'


def parse_mutesting():
    if os.path.exists(os.path.join(OUT, 'go-mutesting.unsupported')):
        return None, {'unsupported': (text('go-mutesting.unsupported') or '').strip()}
    txt = text('go-mutesting.1.log')
    if txt is None:
        return None, {}
    src = txt.splitlines()
    muts, extra = [], {'killed_count': 0, 'survived_count': 0, 'skipped_count': 0}
    path, hunk, old_ln, rem, add, first, nh = '', False, 0, [], [], 0, 0
    for ln in src:
        m = re.match(r'The mutation score is ([\d.]+) \((\d+) passed, (\d+) failed,(?: (\d+) duplicated,)? (\d+) skipped, total is (\d+)\)', ln)
        if m:
            extra['summary'] = {'score': float(m.group(1)), 'passed': int(m.group(2)), 'failed': int(m.group(3)), 'duplicated': int(m.group(4) or 0), 'skipped': int(m.group(5)), 'total': int(m.group(6))}
            continue
        m = re.match(r'(PASS|FAIL|SKIP) "', ln)
        if m:
            if m.group(1) == 'FAIL':
                extra['survived_count'] += 1
                line = first or old_ln
                muts.append(mk(path, line, 0, mutesting_class(rem, add), 'diff', 'survived'))
            elif m.group(1) == 'PASS':
                extra['killed_count'] += 1
            else:
                extra['skipped_count'] += 1
            path, hunk, old_ln, rem, add, first, nh = '', False, 0, [], [], 0, 0
            continue
        if ln.startswith('--- ') and not hunk:
            path = ln[4:].split('\t')[0].strip()
            rem, add, first = [], [], 0
            continue
        if ln.startswith('+++ '):
            continue
        m = re.match(r'@@ -(\d+)', ln)
        if m and path:
            hunk, old_ln = True, int(m.group(1)) - 1
            nh += 1
            continue
        if hunk and nh == 1:
            if ln.startswith('-'):
                old_ln += 1
                rem.append(ln[1:])
                first = first or old_ln
            elif ln.startswith('+'):
                add.append(ln[1:])
                first = first or old_ln + 1
            else:
                old_ln += 1
    if not muts and not extra['killed_count'] and not extra['survived_count'] and 'summary' not in extra:
        return None, extra
    return muts, extra


def totals_of(muts):
    c = Counter(m['status'] for m in muts)
    return {'n': len(muts), 'killed': c['killed'], 'survived': c['survived'], 'not_covered': c['not_covered'], 'timed_out': c['timed_out'], 'skipped': c['skipped'], 'not_viable': c['not_viable'], 'nondeterministic': c['nondeterministic'], 'other': c['other']}


def fs(v, f='%.1f'):
    return '-' if v is None else f % v


files_info = load('funclits.json') or {}
vx_all = parse_vxprove('vxprove-all.json') or parse_vxprove('vxprove.1.json') or []
vx_classes, vx_by_site, vx_by_line, vx_files, vx_surv = set(), {}, {}, set(), set()


def use(vx):
    global vx_classes, vx_by_site, vx_by_line, vx_files, vx_surv
    vx_classes = {m['cls'] for m in vx}
    vx_by_site = defaultdict(list)
    vx_by_line = defaultdict(list)
    vx_files = set()
    for m in vx:
        vx_by_site[(m['file'], m['line'], m['cls'])].append(m)
        vx_by_line[(m['file'], m['line'])].append(m)
        vx_files.add(m['file'])
    vx_surv = {k for k, v in vx_by_site.items() if any(x['status'] == 'survived' for x in v)}


use(vx_all)
vx_dropped = parse_dropped('vxprove-all.json') or parse_dropped('vxprove.1.json')


def in_closure(file, line):
    fi = files_info.get(file) or {}
    return any(a <= line <= b for a, b in fi.get('closures', []))


def explain(key, peer_mut):
    file, line, cls = key
    here = vx_by_site.get(key)
    if here:
        sts = Counter(x['status'] for x in here)
        if sts['killed']:
            by = sorted({t for x in here for t in x['killed_by']})[:2]
            return 'vxprove-killed', 'vxprove killed it%s (peer may have timed out or run weaker tests)' % (' by ' + ','.join(by) if by else '')
        if sts['not_covered']:
            return 'vxprove-not-covered', 'vxprove has the mutant but no covering test selected it (not covered)'
        if sts['nondeterministic']:
            return 'vxprove-nondeterministic', 'vxprove generated it, verdict nondeterministic (excluded from the score, not a generation gap)'
        if sts['timed_out']:
            return 'vxprove-timed-out', 'vxprove mutant timed out'
        return 'vxprove-other', 'vxprove mutant status ' + ','.join(sts)
    if key in vx_dropped:
        return 'peer-noncompiling', 'vxprove generated it and dropped it: the mutated program does not compile, so the peer survivor is not viable'
    if cls not in vx_classes:
        return 'operator-unsupported', 'operator class %s not generated by vxprove (peer op %s)' % (cls, peer_mut['op'])
    other = vx_by_line.get((file, line))
    if other:
        return 'class-not-at-line', 'vxprove generated only %s at this line' % ','.join(sorted({x['cls'] for x in other}))
    if file not in vx_files:
        fi = files_info.get(file)
        if fi and fi.get('generated'):
            return 'skipped-generated', 'skipped site: generated file'
        return 'file-not-mutated', 'file has no vxprove mutants (package not selected, build tags or build failure)'
    if in_closure(file, line):
        return 'skipped-closure', 'skipped site: inside a function literal (closure)'
    return 'not-generated', 'vxprove generated nothing at this line (site shape not handled)'


peers_meta = [
    ('gremlins', 'JSON (unleash --output)', parse_gremlins),
    ('gorgon', 'text log (-show-killed -show-survived)', parse_gorgon),
    ('go-mutesting', 'text log (PASS/FAIL + diffs)', parse_mutesting),
]

vx_t = totals_of(vx_all)
vx_tm = {n: timing(n) for n in ('vxprove', 'vxprove-all')}
result = {'repo': REPO, 'vxprove': {'totals': vx_t, **vx_tm['vxprove-all']}, 'peers': {}}

say('## Peer parity: %s' % (REPO or 'corpus'))
say()
say('Sites are distinct file:line:operator-class. vxprove side = `vxprove-all.json` (operators all). Peer survivors are compared to vxprove survivors by site.')
say()
say('| tool | status | mutants | killed | survived | not covered | timed out | compile errors / quarantined | skipped | wall s | cpu s | peak RSS MiB (largest process) |')
say('|---|---|---|---|---|---|---|---|---|---|---|---|')
tm = vx_tm['vxprove-all']
say('| vxprove-all | ok | %d | %d | %d | %d | %d | - | - | %s | %s | %s |' % (vx_t['n'], vx_t['killed'], vx_t['survived'], vx_t['not_covered'], vx_t['timed_out'], fs(tm['wall'], '%.2f'), fs(tm['cpu']), fs(tm['rss'])))

details = []
for name, how, fn in peers_meta:
    tm = timing(name)
    muts, extra = fn()
    if muts is not None and os.path.exists(os.path.join(OUT, 'pkgs.txt')):
        sel = {os.path.normpath(l.strip()) for l in open(os.path.join(OUT, 'pkgs.txt')) if l.strip()}
        sel = {'' if d == '.' else d for d in sel}
        muts = [m for m in muts if os.path.dirname(m['file']) in sel]
    rec = {'how': how, **tm}
    if text(name + '.variant'):
        rec['variant'] = text(name + '.variant').strip()
    result['peers'][name] = rec
    timedout = tm['rc'] in (124, 137, 143)
    if isinstance(extra, dict) and extra.get('unsupported'):
        rec['status'] = 'unsupported'
        rec['note'] = extra['unsupported']
        say('| %s | unsupported: %s | | | | | | | | - | - | - |' % (name, extra['unsupported'][:120]))
        continue
    if muts is None:
        ran = os.path.exists(os.path.join(OUT, name + '.1.time'))
        lg = text(name + '.1.log') or ''
        rec['status'] = ('timed out, no partial output' if timedout else ('panicked: ' + (re.search(r'panic[^\n]*', lg).group(0)[:80]) if 'panic' in lg else 'no parsable output')) if ran else 'not run'
        say('| %s | %s | | | | | | | | %s | %s | %s |' % (name, rec['status'], fs(tm['wall']), fs(tm['cpu']), fs(tm['rss'])))
        continue
    t = totals_of(muts)
    cerr = ''
    if name == 'gorgon':
        tb = extra.get('table') or {}
        g = lambda k: int(tb.get(k, 0) or 0)
        if tb:
            t.update({'n': g('Total'), 'killed': g('Killed'), 'survived': g('Survived'), 'not_covered': g('Untested'), 'timed_out': g('Timeout'), 'not_viable': g('Compile Errors') + g('Invalid'), 'other': g('Runtime Errors')})
        cerr = '%d compile + %d invalid, quarantined %d of %s generated' % (g('Compile Errors'), g('Invalid'), extra.get('quarantined', 0), extra.get('generated', t['n']))
        rec['compile_errors'] = g('Compile Errors')
        rec['invalid'] = g('Invalid')
        rec['quarantined'] = extra.get('quarantined', 0)
        rec['generated'] = extra.get('generated', t['n'])
        rec['score_reported'] = tb.get('Mutation Score')
        listed = sum(1 for m in muts if m['status'] == 'survived')
        if listed < t['survived']:
            rec['note'] = 'only %d of %d survivors listed in the log' % (listed, t['survived'])
    if name == 'go-mutesting':
        s = extra.get('summary') or {}
        t.update({'n': s.get('total', extra['killed_count'] + extra['survived_count'] + extra['skipped_count']), 'killed': s.get('passed', extra['killed_count']), 'survived': s.get('failed', extra['survived_count']), 'skipped': s.get('skipped', extra['skipped_count'])})
        if not s:
            rec['note'] = 'no summary line: run cut short; counts are partial'
    if name == 'gremlins':
        cerr = '%d not viable' % t['not_viable']
    partial = timedout or (name == 'gremlins' and t['skipped'] > 0) or (name == 'go-mutesting' and not extra.get('summary'))
    rec['status'] = 'partial (timed out)' if partial else 'ok'
    rec['totals'] = t
    say('| %s | %s | %d | %d | %d | %d | %d | %s | %d | %s | %s | %s |' % (name, rec['status'], t['n'], t['killed'], t['survived'], t['not_covered'], t['timed_out'], cerr or '-', t['skipped'], fs(tm['wall']), fs(tm['cpu']), fs(tm['rss'])))
    details.append((name, muts, t, partial))

say()
say('| peer | both survived | only peer | only vxprove | vxprove survivor, peer no verdict | agreement both/(both+only) | loose (file:line only) both |')
say('|---|---|---|---|---|---|---|')
gaps_all = []
blocks = []
for name, muts, t, partial in details:
    rec = result['peers'][name]
    own = parse_vxprove('vxprove-%s.json' % name)
    use(own if own is not None else vx_all)
    own_t = totals_of(own if own is not None else vx_all)
    own_tm = timing('vxprove-' + name)
    pw = rec.get('wall')
    rec['same_operators'] = {'vxprove_mutants': own_t['n'], 'vxprove_wall': own_tm['wall'], 'vxprove_rss': own_tm['rss'], 'vxprove_cpu': own_tm['cpu'], 'peer_mutants': t['n'], 'peer_wall': pw, 'peer_rss': rec.get('rss'), 'peer_cpu': rec.get('cpu'), 'vxprove_per_s': (own_t['n'] / own_tm['wall']) if own_tm['wall'] else None, 'peer_per_s': (t['n'] / pw) if pw else None, 'vxprove_file': own is not None}
    psurv = {}
    for m in muts:
        if m['status'] == 'survived':
            psurv.setdefault((m['file'], m['line'], m['cls']), m)
    pkill = {}
    pstat = defaultdict(set)
    for m in muts:
        pstat[(m['file'], m['line'], m['cls'])].add(m['status'])
    can_see_kills = name != 'go-mutesting'
    P, V = set(psurv), set(vx_surv)
    both = P & V
    only_p = P - V
    only_v, no_verdict = set(), set()
    for k in V - P:
        sts = pstat.get(k)
        if not can_see_kills:
            no_verdict.add(k)
        elif not sts:
            no_verdict.add(k)
        elif 'killed' in sts:
            only_v.add(k)
        else:
            no_verdict.add(k)
    loose_both = len({(k[0], k[1]) for k in P} & {(k[0], k[1]) for k in V})
    denom = len(both) + len(only_p) + (len(only_v) if can_see_kills else 0)
    agree = 100.0 * len(both) / denom if denom else None
    say('| %s | %d | %d | %s | %d | %s%% | %d |' % (name, len(both), len(only_p), len(only_v) if can_see_kills else 'n/a (no location on killed)', len(no_verdict), fs(agree), loose_both))
    reasons = Counter()
    gaps = []
    for k in sorted(only_p):
        code, why = explain(k, psurv[k])
        reasons[code] += 1
        gaps.append({'peer': name, 'file': k[0], 'line': k[1], 'class': k[2], 'peer_operator': psurv[k]['op'], 'reason': code, 'why': why})
    rec['agreement'] = {'both_survived': len(both), 'only_peer': len(only_p), 'only_vxprove': len(only_v) if can_see_kills else None, 'vx_survivor_peer_no_verdict': len(no_verdict), 'loose_both': loose_both, 'agreement_pct': agree, 'partial_peer': partial}
    rec['only_peer_reasons'] = dict(reasons)
    rec['gaps'] = gaps
    gaps_all += gaps
    blocks.append((name, reasons, gaps, partial))

for name, reasons, gaps, partial in blocks:
    say()
    say('### %s: survivors vxprove misses (only-peer)%s' % (name, ' (peer run partial: counts are a lower bound)' if partial else ''))
    if not gaps:
        say('- none')
        continue
    say('breakdown: ' + ', '.join('%s %d' % (k, v) for k, v in reasons.most_common()))
    for g in gaps[:40]:
        say('- `%s:%d` %s (%s): %s' % (g['file'], g['line'], g['class'], g['peer_operator'], g['why']))
    if len(gaps) > 40:
        say('- ... %d more in parity.json' % (len(gaps) - 40))

with open(os.path.join(OUT, 'parity.json'), 'w', encoding='utf-8') as f:
    json.dump(result, f, indent=1)

body = '\n'.join(lines) + '\n'
print(body)
for p in SINKS:
    with open(p, 'a', encoding='utf-8') as f:
        f.write(body)
sys.exit(0)
