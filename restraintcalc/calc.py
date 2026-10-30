"""Restraint quantities from fittings + a restrained length table.

For every fitting:
  * fitting (MJ) joint restraints: one per fitting joint (bend 2, tee 3, valve 2, plug 1, ...)
  * pipe joint (bell) restraints: on each restrained leg, the pipe joints that fall inside the
    table's restrained length L. With pipe in J-foot lengths that is
        conservative: ceil(L / J)          (also covers cut pieces next to the fitting)
        strict:       ceil(L / J) - 1      (only bells closer than L to the fitting)
Restrained lengths of fittings close together overlap; this count does not net them out,
so it errs high where fittings are within L of each other.
"""
import collections
import math

from . import vocab
from .tables import lookup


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
        return [(big, 'reducer', f"{big}x{small}", 1)], dict(mj), notes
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
            if kind == 'tee_run' and not (tset and tset['data'].get('tee_run')):
                continue      # table gives branch lengths only
            L, note = lookup(tset, kind, key)
            if note:
                notes.append(note)
            if L is None:
                if kind != 'tee_run':
                    missing.append(f"#{f['id']} {vocab.FIT_LABEL.get(f['kind'], f['kind'])} {key}\"")
                continue
            pj = pipe_joints(L, J, method)
            bell[size] += pj * n * qty
            lf[size] += L * n * qty
            side = {'tee': 'branch', 'tee_run': 'run, each side', 'reducer': 'large side'}.get(kind, '')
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
    return dict(summary=rows, detail=detail, totals=totals, missing=missing, method=method)
