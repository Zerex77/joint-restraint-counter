"""Finding and reading restrained joint tables on plan sheets.

Two readers feed one interpreter:
  * gridded tables (drawn cell lines) via pdfplumber's table finder
  * gridless tables, rebuilt from where the words sit on the page
Both produce a raw grid (header rows + data rows); the interpreter works out which
column is which fitting from the headers, and which rows are pipe sizes.
"""
import re
import statistics

from . import vocab
from .pdftext import build_lines

PAGE_WORDS = [(r'RESTRAIN', 4), (r'JOINT', 1), (r'LENGTH', 1), (r'BEND', 1), (r'\bTEES?\b', 1),
              (r'DEAD\s*END|PLUG', 1), (r'VALVE', 1), (r'REDUC', 1), (r'THRUST', 1)]


def score_page(text_upper):
    if 'RESTRAIN' not in text_upper:
        return 0
    s = 0
    for pat, w in PAGE_WORDS:
        if re.search(pat, text_upper):
            s += w
    return s if s >= 6 else 0


def find_table_pages(plan, progress=None):
    out = []
    for i in range(plan.npages):
        if progress:
            progress(i, plan.npages, f"Looking for the table: page {i + 1} of {plan.npages}")
        s = score_page(plan.page_text_upper(i))
        if s:
            out.append((s, i))
    out.sort(key=lambda t: -t[0])
    return [i for s, i in out]


# ---------------------------------------------------------------- raw grids

def _cell(t):
    return ' '.join((t or '').split())


def gridded_tables(plan, i):
    page = plan.page(i)
    out = []
    try:
        found = page.find_tables()
    except Exception:
        found = []
    for t in found:
        try:
            rows = t.extract()
        except Exception:
            continue
        if not rows or len(rows) < 2 or max(len(r) for r in rows) < 2:
            continue
        ncol = max(len(r) for r in rows)
        rows = [[(_cell(c) if c is not None else None) for c in r] + [None] * (ncol - len(r)) for r in rows]
        x0, top, x1, bottom = (float(v) for v in t.bbox)
        dx = float(page.bbox[0]) if not (page.rotation or 0) % 360 else 0.0
        out.append(dict(bbox=(x0 - dx, top, x1 - dx, bottom), rows=rows, source='grid'))
    return out


def _inside(w, boxes, pad=2):
    for x0, y0, x1, y1 in boxes:
        if x0 - pad <= w.cx <= x1 + pad and y0 - pad <= w.cy <= y1 + pad:
            return True
    return False


def gridless_tables(plan, i, skip_boxes):
    words = [w for w in plan.words(i) if not _inside(w, skip_boxes)]
    up = [w for w in words if w.ang == 0]
    if not up:
        return []
    # rows of upright words
    up.sort(key=lambda w: w.cy)
    rows, cur = [], []
    for w in up:
        if cur and abs(w.cy - statistics.mean(c.cy for c in cur)) > 0.45 * w.size:
            rows.append(cur)
            cur = []
        cur.append(w)
    if cur:
        rows.append(cur)
    # numeric segments that start with a pipe size
    segs = []
    for r in rows:
        r.sort(key=lambda w: w.x0)
        cur = []

        def flush():
            if len(cur) >= 2 and vocab.size_key(cur[0].t):
                segs.append(list(cur))
        gaps = [b.x0 - a.x1 for a, b in zip(r, r[1:])]
        g = statistics.median(gaps) if gaps else 0
        for k, w in enumerate(r):
            numeric = vocab.is_value_token(w.t) or vocab.size_key(w.t)
            if not numeric:
                flush()
                cur = []
                continue
            if cur and vocab.size_key(w.t) and (w.x0 - cur[-1].x1) > max(3.0 * g, 6 * w.size):
                flush()
                cur = []
            cur.append(w)
        flush()
    # stack segments into tables
    segs.sort(key=lambda s: s[0].cy)
    tables = []
    for s in segs:
        size = s[0].size
        best = None
        for t in tables:
            last = t['segs'][-1]
            dy = s[0].cy - last[0].cy
            step = t.get('step') or 4.5 * size
            if 0 < dy <= max(1.8 * step, 2.2 * size) and abs(s[0].x0 - last[0].x0) < 3 * size and \
                    abs(len(s) - len(last)) <= 2 and dy <= 6 * size:
                best = t
                break
        if best:
            best['step'] = s[0].cy - best['segs'][-1][0].cy
            best['segs'].append(s)
        else:
            tables.append(dict(segs=[s]))
    out = []
    for t in tables:
        if len(t['segs']) < 2:
            continue
        g = _grid_from_segments(t['segs'], words)
        if g:
            out.append(g)
    return out


def _cluster(xs, tol):
    xs = sorted(xs)
    groups = [[xs[0]]]
    for x in xs[1:]:
        if x - groups[-1][-1] > tol:
            groups.append([])
        groups[-1].append(x)
    return [statistics.mean(g) for g in groups]


def _grid_from_segments(segs, words):
    size = statistics.median(w.size for s in segs for w in s)
    cols = _cluster([w.cx for s in segs for w in s], 2.2 * size)
    if len(cols) < 2:
        return None
    spacing = min(b - a for a, b in zip(cols, cols[1:])) if len(cols) > 1 else 50
    tx0, tx1 = cols[0] - spacing / 2, cols[-1] + spacing / 2
    data = []
    for s in segs:
        row = [None] * len(cols)
        for w in s:
            k = min(range(len(cols)), key=lambda j: abs(cols[j] - w.cx))
            row[k] = (row[k] + ' ' + w.t) if row[k] else w.t
        data.append(row)
    top = min(w.y0 for w in segs[0])
    bottom = max(w.y1 for w in segs[-1])
    # header lines: walk upward from the first data row
    cand = [w for w in words if w.y1 <= top + 0.2 * size and tx0 - spacing <= w.cx <= tx1 + spacing
            and w.cy > top - 14 * size]
    hdr_lines = sorted(build_lines(cand, gap=1.2), key=lambda l: -l.y1)
    hdr, last_y = [], top
    for ln in hdr_lines:
        if last_y - ln.y1 > 2.6 * size or len(hdr) >= 60:
            break
        if re.search(r'TABLE|SCHEDULE|RESTRAIN|NOTE', vocab.norm(ln.text)) and ln.x1 - ln.x0 > 2 * spacing:
            break
        hdr.append(ln)
        last_y = min(last_y, ln.y0)
    labels = [[] for _ in cols]
    # group header lines by height so lines on the same row are handled together
    rows = {}
    for ln in hdr:
        key = round(ln.y0 / (0.6 * size))
        rows.setdefault(key, []).append(ln)
    for key in sorted(rows):
        phrases = sorted(rows[key], key=lambda l: l.x0)
        for ph in phrases:
            for w in ph.words if ph.ang != 0 else [ph]:
                cxp = (w.x0 + w.x1) / 2
                width = w.x1 - w.x0
                near = min(range(len(cols)), key=lambda j: abs(cols[j] - cxp))
                aligned = abs(cols[near] - cxp) < 0.35 * spacing and width < 1.3 * spacing
                txt = w.text if hasattr(w, 'text') else w.t
                if aligned:
                    labels[near].append(txt)
                elif len(phrases) == 1:
                    for j in range(len(cols)):
                        labels[j].append(txt)
                else:
                    k = phrases.index(ph)
                    lo = (phrases[k - 1].x1 + ph.x0) / 2 if k > 0 else tx0 - spacing
                    hi = (ph.x1 + phrases[k + 1].x0) / 2 if k + 1 < len(phrases) else tx1 + spacing
                    for j in range(len(cols)):
                        if lo <= cols[j] <= hi:
                            labels[j].append(txt)
    header_rows = [[' '.join(l) for l in labels]]
    y_hdr = min([ln.y0 for ln in hdr], default=top)
    return dict(bbox=(tx0, y_hdr, tx1, bottom), rows=header_rows + data, source='text',
                header_top=y_hdr)


# ---------------------------------------------------------------- interpreting

def _title_above(plan, i, bbox, size_hint=9):
    x0, y0, x1, y1 = bbox
    words = [w for w in plan.words(i) if w.y1 <= y0 + 1 and w.y1 > y0 - 90 and w.x1 > x0 - 20 and w.x0 < x1 + 20]
    lines = sorted(build_lines(words, gap=2.5), key=lambda l: -l.y1)
    out = []
    for ln in lines[:3]:
        out.append(ln.text)
        if re.search(r'TABLE|RESTRAIN|SCHEDULE', vocab.norm(ln.text)):
            break
    return ' '.join(reversed(out))


def interpret(raw, title=''):
    rows = raw['rows']
    ncol = len(rows[0])
    first_data = None
    for k, r in enumerate(rows):
        if r[0] and vocab.size_key(r[0]) and sum(1 for c in r[1:] if c and vocab.parse_value(c) is not None) >= 1:
            first_data = k
            break
    if first_data is None:
        return None
    header = rows[:first_data]
    data = [r for r in rows[first_data:] if r[0] and vocab.size_key(r[0])]
    if not data:
        return None
    # fill horizontally merged header cells from the left
    labels = [''] * ncol
    for r in header:
        prev = ''
        for j in range(ncol):
            c = r[j]
            if c is None:
                c = prev
            else:
                prev = c
            if c:
                labels[j] = (labels[j] + ' ' + c).strip()
    # leading key columns (pipe size, then maybe branch / small-end size)
    nkey = 1
    if ncol > 2 and vocab.classify_header(labels[1]) == ['key'] and all(
            (r[1] and vocab.size_key(r[1])) for r in data):
        nkey = 2
    tnorm = vocab.norm(title)
    cols = []
    for j in range(nkey, ncol):
        kinds = [k for k in vocab.classify_header(labels[j]) if k != 'key']
        cols.append(dict(label=labels[j] or f'Column {j + 1}', kinds=kinds, index=j))
    unlabeled = [c for c in cols if not c['kinds']]
    if unlabeled:
        tk = [k for k in vocab.classify_header(tnorm) if k != 'key']
        if len(tk) >= 1 and len(cols) == 1:
            cols[0]['kinds'] = tk
        elif tk and len(unlabeled) == len(cols) == 1:
            cols[0]['kinds'] = tk
    out_rows = []
    for r in data:
        key = vocab.size_key(r[0])
        if nkey == 2:
            key = f"{key}x{vocab.size_key(r[1])}"
        out_rows.append(dict(key=key, values=[vocab.parse_value(r[c['index']]) if r[c['index']] else None
                                              for c in cols],
                             raw=[r[c['index']] for c in cols]))
    mat = vocab.material(title + ' ' + ' '.join(labels)) or ''
    return dict(title=title, material=mat, columns=[dict(label=c['label'], kinds=c['kinds']) for c in cols],
                rows=out_rows, bbox=raw['bbox'], source=raw['source'], pair_keys=nkey == 2)


def read_tables(plan, pages, progress=None):
    tables = []
    for n, i in enumerate(pages):
        if progress:
            progress(n, len(pages), f"Reading the table on page {i + 1}")
        grids = gridded_tables(plan, i)
        boxes = [g['bbox'] for g in grids]
        for raw in grids + gridless_tables(plan, i, boxes):
            title = _title_above(plan, i, (raw['bbox'][0], raw.get('header_top', raw['bbox'][1]),
                                           raw['bbox'][2], raw['bbox'][3]))
            t = interpret(raw, title)
            if not t or not any(c['kinds'] for c in t['columns']):
                continue
            t['page'] = i
            t['id'] = f"T{len(tables) + 1}"
            tables.append(t)
    return tables


# ---------------------------------------------------------------- table sets

def build_sets(tables):
    """Merge the tables into one lookup per pipe material: {kind: {size key: feet}}."""
    sets = {}
    notes = []
    for t in tables:
        mat = t['material'] or 'Unspecified'
        s = sets.setdefault(mat, dict(id=mat, name=f"{mat} table" if mat != 'Unspecified' else 'Table',
                                      material=mat, data={}, sources=[]))
        s['sources'].append(t['id'])
        for r in t['rows']:
            for c, v in zip(t['columns'], r['values']):
                if v is None:
                    continue
                for k in c['kinds']:
                    d = s['data'].setdefault(k, {})
                    if r['key'] in d and d[r['key']] != v:
                        notes.append(f"{s['name']}: two values for {vocab.KIND_LABEL.get(k, k)} {r['key']}\" "
                                     f"({d[r['key']]:g} and {v:g} ft); using the larger.")
                        v = max(v, d[r['key']])
                    d[r['key']] = v
    import copy
    for s in sets.values():
        s['orig'] = copy.deepcopy(s['data'])
        s['edits'] = []
    return list(sets.values()), notes


def edits(tset):
    """Cells that differ from what was read off the plans, as short text."""
    out = []
    orig = tset.get('orig') or {}
    for k, label in vocab.KINDS:
        cur, was = tset['data'].get(k, {}), orig.get(k, {})
        for key in sorted(set(cur) | set(was), key=lambda x: [float(v) for v in x.split('x')]):
            a, b = was.get(key), cur.get(key)
            if a != b:
                if a is None:
                    out.append(f"{key}\" {label} {b:g}' added")
                elif b is None:
                    out.append(f"{key}\" {label} removed (plans: {a:g}')")
                else:
                    out.append(f"{key}\" {label} {b:g}' (plans: {a:g}')")
    return out


def lookup(tset, kind, key):
    """Restrained length for a fitting kind and size key ('8' or '8x6'); (feet, note)."""
    if not tset:
        return None, 'no table'
    d = tset['data']
    fallbacks = {
        'vbend11': ['bend11'], 'vbend22': ['bend22'], 'vbend45': ['bend45'], 'vbend90': ['bend90'],
        'valve': ['deadend'], 'deadend': ['valve'],
    }
    for k in [kind] + fallbacks.get(kind, []):
        dk = d.get(k) or {}
        if key in dk:
            return dk[key], ('' if k == kind else f"used {vocab.KIND_LABEL[k]} value")
        if 'x' in key:
            a, b = key.split('x')
            pick = b if k in ('tee',) else a
            if pick in dk:
                return dk[pick], ('' if k == kind else f"used {vocab.KIND_LABEL[k]} value")
    return None, f"no {vocab.KIND_LABEL.get(kind, kind)} value for {key}\""
