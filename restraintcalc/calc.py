"""Restraint quantities from fittings + a restrained length table.

For every fitting:
  * fitting (MJ) joint restraints: one per fitting joint (bend 2, tee 3, valve 2, plug 1, ...)
  * pipe joint (bell) restraints: on each restrained leg, the pipe joints that fall inside the
    table's restrained length L. With pipe in J-foot lengths that is
        conservative: ceil(L / J)          (also covers cut pieces next to the fitting)
        strict:       ceil(L / J) - 1      (only bells closer than L to the fitting)
Overlaps: fittings on the same alignment closer together than their restrained lengths share
pipe joints. With stations, each fitting's restrained zones are laid out along its alignment and
the pipe joints in each span between fittings are counted once:
    span of length D between fittings, restrained F ft from one end and B ft from the other:
        joints = min(joints(F) + joints(B), joints(D))
Fittings at the same station (tee + valve) share one point; the longest zone each way governs.
Tee branches run off the alignment and are always counted on their own.
"""
import collections
import math

from . import vocab
from .tables import lookup
from .callouts import station_ft


def _legs(f):
    """[(leg size, table kind, size key, number of legs)], {size: fitting joints}, notes"""
    k, s, s2 = f['kind'], f['size'], f.get('size2')
    notes = []
    if k.startswith('bend') or k.startswith('vbend'):
        return [(s, k, s, 2)], {s: 2}, notes
    if k in ('tee', 'cross'):
        run, br = s, (s2 or s)
        key = f"{run}x{br}" if s2 else s
        legs = [(br, 'tee', key, 2 if k == 'cross' else 1), (run, 'tee_run', key, 2)]
        mj = collections.Counter({run: 2})
        mj[br] += 2 if k == 'cross' else 1
        return legs, dict(mj), notes
    if k == 'deadend':
        return [(s, 'deadend', s, 1)], {s: 1}, notes
    if k == 'valve':
        return [(s, 'valve', s, 2)], {s: 2}, notes
    if k == 'tsv':
        br = s2 or s
        return [(br, 'valve', br, 1)], {br: 1}, ['tapping valve: restrained on the new (branch) side only']
    if k == 'reducer':
        if not s2:
            notes.append('reducer with one size: enter both sizes (e.g. 8 x 6)')
            return [(s, 'reducer', s, 1)], {s: 2}, notes
        big, small = (s, s2) if float(s) >= float(s2) else (s2, s)
        mj = collections.Counter({big: 1})
        mj[small] += 1
        return [(big, 'reducer', f"{big}x{small}", 1), (small, 'reducer_small', f"{big}x{small}", 1)], dict(mj), notes
    if k == 'hydrant':
        return [(s, 'deadend', s, 1)], {s: 1}, ['hydrant counted as a dead end on its lead']
    return [], {}, [f'unknown fitting type {k}']


def pipe_joints(L, J, method):
    if not L or L <= 0:
        return 0
    n = math.ceil(L / J - 1e-9)
    return max(0, n - 1) if method == 'strict' else n


def compute(fits, sets, settings):
    """fits: fitting dicts (with include/qty); sets: {id: table set}; settings: see below.
    settings = {'method': 'conservative'|'strict',
                'lines': {line type: {'set': set id, 'joint_len': 20}}}"""
    method = settings.get('method', 'conservative')
    lines_cfg = settings.get('lines', {})
    detail = []
    summary = collections.defaultdict(lambda: dict(mj=0, bell=0, lf=0.0, fittings=0))
    missing = []
    for f in fits:
        if not f.get('include') or not f.get('size'):
            continue
        cfg = lines_cfg.get(f['line']) or {}
        tset = sets.get(cfg.get('set'))
        J = float(cfg.get('joint_len') or 20)
        qty = int(f.get('qty') or 1)
        legs, mj, notes = _legs(f)
        bell = collections.Counter()
        lf = collections.Counter()
        leg_txt = []
        for size, kind, key, n in legs:
            if kind in ('tee_run', 'reducer_small') and not (tset and tset['data'].get(kind)):
                continue      # table gives branch / large-side lengths only
            L, note = lookup(tset, kind, key)
            if note:
                notes.append(note)
            if L is None:
                if kind not in ('tee_run', 'reducer_small'):
                    missing.append(f"#{f['id']} {vocab.FIT_LABEL.get(f['kind'], f['kind'])} {key}\"")
                continue
            pj = pipe_joints(L, J, method)
            bell[size] += pj * n * qty
            lf[size] += L * n * qty
            side = {'tee': 'branch', 'tee_run': 'run, each side', 'reducer': 'large side',
                    'reducer_small': 'small side'}.get(kind, '')
            leg_txt.append(f"{n} x {L:g} ft{(' (' + side + ')') if side else ''} = {pj} jt{'s' if pj != 1 else ''}/leg")
        mjq = {s: c * qty for s, c in mj.items()}
        for s in set(mjq) | set(bell):
            row = summary[(f['line'], s)]
            row['mj'] += mjq.get(s, 0)
            row['bell'] += bell.get(s, 0)
            row['lf'] += lf.get(s, 0)
        summary[(f['line'], f['size'])]['fittings'] += qty
        size_txt = f"{f['size']}\"x{f['size2']}\"" if f.get('size2') else f"{f['size']}\""
        detail.append(dict(id=f['id'], page=f['page'] + 1, sheet=f.get('sheet', ''), station=f.get('station', ''),
                           line=f['line'], fitting=f"{size_txt} {vocab.FIT_LABEL.get(f['kind'], f['kind'])}",
                           qty=qty, table=(tset or {}).get('name', '(none)'), joint_len=J,
                           legs='; '.join(leg_txt) or 'no restrained length',
                           mj=sum(mjq.values()), bell=sum(bell.values()), lf=sum(lf.values()),
                           mj_by=dict(mjq), bell_by=dict(bell), notes='; '.join(dict.fromkeys(notes))))
    overlaps = []
    if settings.get('net_overlaps', True):
        overlaps = net_overlaps(fits, sets, settings)
        for g in overlaps:
            for size, d in g['by_size'].items():
                row = summary[(g['line'], size)]
                row['bell'] -= d['bell']
                row['lf'] -= d['lf']
    rows = []
    for (line, size), v in sorted(summary.items(), key=lambda kv: (vocab.LINE_TYPES.index(kv[0][0])
                                                                    if kv[0][0] in vocab.LINE_TYPES else 99,
                                                                    -float(kv[0][1]))):
        if v['mj'] == 0 and v['bell'] == 0:
            continue
        rows.append(dict(line=line, size=size, mj=v['mj'], bell=v['bell'], total=v['mj'] + v['bell'],
                         lf=round(v['lf'], 1)))
    totals = dict(mj=sum(r['mj'] for r in rows), bell=sum(r['bell'] for r in rows),
                  lf=round(sum(r['lf'] for r in rows), 1))
    totals['total'] = totals['mj'] + totals['bell']
    no_sta = sum(1 for f in fits if f.get('include') and f.get('size') and station_ft(f.get('station')) is None)
    return dict(summary=rows, detail=detail, totals=totals, missing=missing, method=method,
                overlaps=[g for g in overlaps if g['removed'] > 0 or g['lf_removed'] > 0],
                overlap_removed=sum(g['removed'] for g in overlaps), no_station=no_sta,
                net_overlaps=settings.get('net_overlaps', True))


ALONG_BOTH = ('valve', 'tee_run')
ALONG_ONE = ('deadend', 'reducer')


def _fmt_sta(x):
    a = int(x // 100)
    return f"{a}+{x - a * 100:05.2f}"


def net_overlaps(fits, sets, settings):
    """Pipe joints counted twice where restrained zones of neighboring fittings overlap.
    Zones are compared only along the same line, alignment and pipe size, so a 6" hydrant
    lateral's valve isn't merged with the 16" main it tees off. Returns one entry per run."""
    method = settings.get('method', 'conservative')
    groups = collections.defaultdict(dict)       # (line, alignment, size) -> {station: node}
    for f in fits:
        if not f.get('include') or not f.get('size'):
            continue
        st = station_ft(f.get('station'))
        if st is None:
            continue
        cfg = settings.get('lines', {}).get(f['line']) or {}
        tset = sets.get(cfg.get('set'))
        J = float(cfg.get('joint_len') or 20)
        qty = int(f.get('qty') or 1)
        legs, _, _ = _legs(f)
        for size, kind, k, n in legs:
            if kind == 'tee' and f['kind'] in ('tee', 'cross') and (f.get('size2') or f['size']) == f['size']:
                continue                     # same-size branch runs off the main's line
            if kind in ('tee_run', 'reducer_small') and not (tset and tset['data'].get(kind)):
                continue
            L, _ = lookup(tset, kind, k)
            if L is None:
                continue
            key = (f['line'], f.get('alignment') or f['line'], size)
            node = groups[key].setdefault(round(st, 1), dict(s=round(st, 1), both=[], one=[], alone=0, alone_lf=0.0,
                                                             J=J, ids=[], n=0))
            if f['id'] not in node['ids']:
                node['ids'].append(f['id'])
                node['n'] += qty
            node['alone'] += pipe_joints(L, J, method) * n * qty
            node['alone_lf'] += L * n * qty
            if n >= 2 and kind != 'tee':
                node['both'].append(L)
            else:
                for _ in range(n):
                    node['one'].append(L)
    out = []
    for (line, align, size), nodes in groups.items():
        pts = sorted(nodes.values(), key=lambda n: n['s'])
        J = pts[0]['J']
        for nd in pts:
            nd['F'] = nd['B'] = max(nd['both'], default=0.0)
        for i, nd in enumerate(pts):
            for L in sorted(nd['one'], reverse=True):
                # one-sided zones (plugs, branches, reducer sides) point toward the rest of this run;
                # a second one at the same point takes the other side
                if len(pts) == 1 or i == 0:
                    side = 'F'
                elif i == len(pts) - 1:
                    side = 'B'
                else:
                    side = 'F' if (pts[i + 1]['s'] - nd['s']) <= (nd['s'] - pts[i - 1]['s']) else 'B'
                if nd.get('used_' + side):
                    side = 'B' if side == 'F' else 'F'
                nd['used_' + side] = True
                nd[side] = max(nd[side], L)
        net = 0
        net_lf = 0.0
        spans = []
        shared = set()
        first, last = pts[0], pts[-1]
        net += pipe_joints(first['B'], J, method) + pipe_joints(last['F'], J, method)
        net_lf += first['B'] + last['F']
        for a, b in zip(pts, pts[1:]):
            D = b['s'] - a['s']
            F, B = a['F'], b['B']
            if not F and not B:
                continue
            alone = pipe_joints(F, J, method) + pipe_joints(B, J, method)
            j = min(alone, pipe_joints(D, J, method))
            net += j
            net_lf += min(F + B, D)
            if F + B > D:
                shared.update(a['ids'] + b['ids'])
                spans.append(f"{size}\" {_fmt_sta(a['s'])} to {_fmt_sta(b['s'])} ({D:g} ft apart, {F:g} + {B:g} ft "
                             f"restrained): {alone} joints counted once as {j}")
        for nd in pts:
            if len(nd['ids']) > 1 or nd['n'] > 1:
                shared.update(nd['ids'])
                spans.append(f"{size}\" {_fmt_sta(nd['s'])}: fittings #{', #'.join(map(str, nd['ids']))} "
                             f"({nd['n']} total) at the same point share their restrained pipe")
        alone = sum(nd['alone'] for nd in pts)
        alone_lf = sum(nd['alone_lf'] for nd in pts)
        d_b = max(0, alone - net)
        d_l = max(0.0, alone_lf - net_lf)
        out.append(dict(line=line, alignment=align, size=size, start=_fmt_sta(first['s']), end=_fmt_sta(last['s']),
                        fittings=sum(len(n['ids']) for n in pts), alone=alone, netted=alone - d_b, removed=d_b,
                        lf_removed=round(d_l, 1), by_size={size: dict(bell=d_b, lf=round(d_l, 1))} if (d_b or d_l) else {},
                        spans=spans, ids=sorted(shared)))
    return out
