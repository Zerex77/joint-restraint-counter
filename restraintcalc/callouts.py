"""Finding fitting callouts on utility sheets: '(2) 8" 45° BENDS', '8"x6" TEE W/ 6" GATE VALVE'..."""
import math
import re

from . import vocab
from .pdftext import build_lines, build_blocks

A = vocab.ANGLE_RE
# order matters: earlier patterns claim their text first
FITTING_PATTERNS = [
    ('ignore', r'AIR\W*(?:RELEASE|/\s*VACUUM)[A-Z .]*VALVE|\bA\.?R\.?V\.?\b|VALVE\s+BOX(?:ES)?|CURB\s+STOP|'
               r'BACKFLOW[A-Z ]*|CHECK\s+VALVE\s+VAULT|METER|CROSS[\s-]*SECTIONS?|CROSS\s+SLOPES?|CROSSING'),
    ('hydrant', r'FIRE\s+HYDRANT(?:\s+ASSEMBLY|\s+ASSY\.?)?|\bF\.?H\.?\s*(?:ASSY\.?|ASSEMBLY)|\bFHA\b'),
    ('tsv', r'TAPPING\s+SLEEVE(?:\s*(?:&|AND|W/|WITH)\s*(?:TAPPING\s+)?(?:GATE\s+)?VALVE)?|\bT\.?S\.?\s*&\s*V\.?\b|\bTSV\b'),
    ('bend', A + r'\s*(?:°|DEG(?:REES?)?\.?)?\s*(?:MJ\s+|M\.J\.\s+|DIP\s+|D\.I\.\s+|PVC\s+)?'
             r'(?P<vb>V\.\s*B\.?|VB\b|VERT(?:ICAL)?\.?\s*BENDS?|(?:BENDS?|ELBOWS?|ELLS?|BNDS?)\b)'),
    ('valve', r'(?:GATE|BUTTERFLY|PLUG|INSERTION|ECCENTRIC\s+PLUG|RESILIENT\s+SEAT(?:ED)?(?:\s+GATE)?|CHECK)\s+VALVES?'
              r'|\bG\.\s?V\.?|\bGV\b|\bB\.?F\.?V\.?\b|\bVALVES?\b'),
    ('tee', r'\bTEES?\b|\bWYES?\b'),
    ('cross', r'\bCROSS(?:ES)?\b'),
    ('reducer', r'\bRED(?:UCERS?|\.)|\bREDUCING\b'),
    ('deadend', r'\bPLUGS?\b|\bCAPS?\b|DEAD\s*-?\s*ENDS?|\bD\.E\.'),
]
FIT_RE = [(k, re.compile(p)) for k, p in FITTING_PATTERNS]
SIZE_RE = re.compile(r'(?<![\d./+])(\d{1,2}(?:\.\d+)?)\s*(?:"|IN\.?(?![A-Z])|INCH(?:ES)?|-INCH)'
                     r'(?:\s*X\s*(\d{1,2}(?:\.\d+)?)\s*(?:"|IN\.?(?![A-Z]))?)?')
BARE_PAIR_RE = re.compile(r'(?<![\d./+-])(\d{1,2})\s*X\s*(\d{1,2})(?![\d.])')
STA_RE = re.compile(r'\bSTA\.?\s*(\d{1,4}\s*\+\s*\d{2}(?:\.\d+)?)')
QTY_BEFORE = re.compile(r'(?:\((\d{1,2})\)|(?<![\d.])(\d{1,2})\s*-\s*|\b(\d{1,2})\s*EA\.?)\s*$')
QTY_AFTER = re.compile(r'^[^&\n]{0,40}?\(?TYP\.?\s*(?:OF\s*)?\(?(\d{1,2})\)?|^[^&\n]{0,25}?\((\d{1,2})\s*(?:REQ|EA|TOTAL)')
EXISTING = re.compile(r'\bEX(?:IST(?:ING)?)?\.?\s|\bREMOVE|\bABANDON|\bEXIST\b|\bEXISTING\b|\bREMOVED\b')
NOTE_RE = re.compile(r'\bSHALL\b|\bNOTES?:|CONTRACTOR|\bPER\s+SPEC|\bSEE\s+(?:SHEET|DETAIL)\b.*\bFOR\b')


def _sizes(T):
    """(start, end, size, size2) for every pipe size written in the text."""
    out = []
    taken = []
    for m in SIZE_RE.finditer(T):
        a = float(m.group(1))
        b = float(m.group(2)) if m.group(2) else None
        ok = vocab.SIZES | vocab.SMALL
        if a in ok and (b is None or b in ok):
            out.append((m.start(), m.end(), vocab.fmt_size(a), vocab.fmt_size(b) if b else None))
            taken.append((m.start(), m.end()))
    for m in BARE_PAIR_RE.finditer(T):
        if any(s <= m.start() < e for s, e in taken):
            continue
        a, b = float(m.group(1)), float(m.group(2))
        if a in vocab.SIZES and b in vocab.SIZES:
            # '8x 12"': the pair replaces the lone 12" it overlaps
            out = [z for z in out if not (m.start() <= z[0] < m.end())]
            out.append((m.start(), m.end(), vocab.fmt_size(a), vocab.fmt_size(b)))
    return sorted(out)


def _matches(T):
    spans = []
    for kind, rx in FIT_RE:
        for m in rx.finditer(T):
            if any(not (m.end() <= s or m.start() >= e) for s, e, _, _ in spans):
                continue
            spans.append((m.start(), m.end(), kind, m))
    return sorted(spans)


def parse_block(text):
    """Fittings in one callout block -> list of dicts (kind, size, size2, qty, flags...)."""
    T = vocab.norm(text)
    if NOTE_RE.search(T) or T.count('\n') > 7:
        return []
    sizes = _sizes(T)
    fits = []
    matches = _matches(T)
    prev_end = 0
    prev_size = None
    for k, (s, e, kind, m) in enumerate(matches):
        if kind == 'ignore':
            prev_end = e
            continue
        nxt = matches[k + 1][0] if k + 1 < len(matches) else len(T)
        flags = []
        # size: closest size written before the fitting (since the last fitting), else just after it
        before = [z for z in sizes if prev_end <= z[0] and z[1] <= s + 1]
        after = [z for z in sizes if e <= z[0] < nxt and z[0] - e < 25]
        if kind == 'bend':
            # "45" of '8" 45° BEND' is part of the match; sizes inside the match are not sizes
            before = [z for z in before if z[1] <= s]
        z = before[-1] if before else (after[0] if after else None)
        if z:
            size, size2 = z[2], z[3]
        elif prev_size:
            size, size2 = prev_size
            flags.append('size taken from the fitting before it')
        else:
            size, size2 = None, None
        # quantity
        lead = T[prev_end:(z[0] if z and z in before else s)]
        qm = QTY_BEFORE.search(lead.rstrip())
        qty = 1
        if qm:
            qty = int(next(g for g in qm.groups() if g))
        else:
            qa = QTY_AFTER.search(T[e:nxt])
            if qa:
                qty = int(next(g for g in qa.groups() if g))
        word = T[s:e]
        if qty == 1 and re.search(r'(BENDS|TEES|VALVES|PLUGS|CAPS|REDUCERS|CROSSES)\b', word) and not qm:
            flags.append('plural with no count: check quantity')
        fk = kind
        if kind == 'bend':
            ang = vocab.angle_code(m.group(1))
            vert = m.group('vb') and re.match(r'V|VERT', m.group('vb'))
            if not vert and re.search(r'\(VERT|VERTICAL|\bV\.B\.', T[s:nxt]):
                vert = True
            fk = ('vbend' if vert else 'bend') + ang
        clause = T[max(prev_end, (z[0] if z and z in before else s) - 12):e]
        existing = bool(EXISTING.search(T[prev_end:s])) and not re.search(r'CONNECT', T[prev_end:s])
        fits.append(dict(kind=fk, size=size, size2=size2, qty=qty, flags=flags, existing=existing,
                         clause=' '.join(T[prev_end:e].split())))
        prev_end = e
        prev_size = (size, size2) if size else prev_size
    return fits


def _sheet_number(words, w, h):
    """Best guess at the sheet number (e.g. C-5.0) from the title block corner."""
    best = None
    for wd in words:
        if wd.cx < 0.7 * w or wd.cy < 0.75 * h:
            continue
        if re.match(r'^[A-Z]{1,3}-?\d{1,3}(?:\.\d{1,2})?[A-Z]?$', wd.t) and not re.match(r'^STA', wd.t):
            if best is None or wd.size > best.size:
                best = wd
    return best.t if best else ''


def scan_page(plan, i):
    words = plan.words(i)
    if not words:
        return [], ''
    w, h = plan.size(i)
    sheet = _sheet_number(words, w, h)
    lines = build_lines(words)
    blocks = build_blocks(lines)
    infos = []
    for b in blocks:
        T = vocab.norm(b.text)
        infos.append(dict(block=b, T=T, line=vocab.line_type(T), mat=vocab.material(T),
                          sizes=_sizes(T), sta=(STA_RE.search(T).group(1).replace(' ', '') if STA_RE.search(T) else '')))
    labels = [x for x in infos if x['line'] and x['sizes']]
    out = []
    for x in infos:
        fits = parse_block(x['block'].text)
        if not fits:
            continue
        line, mat, how = x['line'], x['mat'], ''
        if not line or not mat:
            fsizes = {f['size'] for f in fits if f['size']}

            def rank(l):
                d = math.hypot(l['block'].cx - x['block'].cx, l['block'].cy - x['block'].cy)
                same = any(z[2] in fsizes for z in l['sizes'])
                return d + (0 if same else 1500)
            near = [n for n in sorted(labels, key=rank) if n is not x and rank(n) < 1500 + 900 and
                    not parse_block(n['block'].text)]
            if near:
                if not line:
                    line, how = near[0]['line'], 'line type taken from the nearest pipe label'
                if not mat:
                    mat = near[0]['mat']
        for f in fits:
            b = x['block']
            f.update(page=i, sheet=sheet, station=x['sta'], line=line or 'Unassigned', material=mat or '',
                     text=b.text, bbox=[b.x0, b.y0, b.x1, b.y1], tsize=b.lines[0].size)
            if how:
                f['flags'].append(how)
            out.append(f)
    return out, sheet


def station_ft(sta):
    """'12+10.00' -> 1210.0 (None if blank)."""
    if not sta:
        return None
    a, b = sta.replace(' ', '').split('+', 1)
    try:
        return int(a) * 100 + float(b)
    except ValueError:
        return None


def _dup_kind(k):
    # a bend called out as horizontal in plan and vertical in profile is still one bend
    return k[1:] if k.startswith('vbend') else k


def finalize(fits):
    """Default include flags, small-pipe filter, and duplicate callouts:
      * same alignment + station + fitting + size anywhere in the set (plan & profile, match lines,
        enlarged plans, overall utility plans)
      * the same callout text with no station repeated on one sheet."""
    seen, seen_text = {}, {}
    for n, f in enumerate(fits):
        f['id'] = n + 1
        f['include'] = True
        f.setdefault('alignment', f['line'])
        if f['kind'] == 'hydrant':
            f['include'] = False
            f['flags'].append('hydrant assembly: count its tee/valve separately if not called out')
        if f['existing']:
            f['include'] = False
            f['flags'].append('existing / removed fitting')
        if f['size'] is None and f['kind'] != 'hydrant':
            f['include'] = False
            f['flags'].append('no pipe size found: enter one to count it')
        elif f['size'] is None:
            pass
        if f['size'] is not None:
            big = max(float(f['size']), float(f['size2'] or 0))
            if big < 3:
                f['include'] = False
                f['flags'].append('smaller than 3": service line, not counted')
        if not f['include']:
            continue
        ref = f.get('ref')
        if ref:
            rkey = ('ref', ref, f['kind'], f['size'], f['size2'])
            if rkey in seen:
                first = seen[rkey]
                f['include'] = False
                f['flags'].append(f"duplicate of #{first['id']}: same schedule entry ({ref.split('|')[0]} #{ref.split('|')[1]}) "
                                  f"on sheet {first.get('sheet') or 'p' + str(first['page'] + 1)}")
                f['dup_of'] = first['id']
                continue
            seen[rkey] = f
        st = station_ft(f['station'])
        if st is not None:
            key = (f['alignment'], round(st, 1), _dup_kind(f['kind']), f['size'], f['size2'])
            if key in seen:
                first = seen[key]
                f['include'] = False
                where = 'on this sheet (plan and profile?)' if first['page'] == f['page'] else \
                    f"on sheet {first.get('sheet') or 'p' + str(first['page'] + 1)} (match line / repeated view?)"
                f['flags'].append(f"duplicate of #{first['id']}: same fitting and station {where}")
                f['dup_of'] = first['id']
            else:
                seen[key] = f
        else:
            key = (f['page'], ' '.join(f['text'].split()).upper(), f['kind'], f['size'], f['size2'], f['clause'])
            if key in seen_text:
                f['include'] = False
                f['flags'].append(f"possible duplicate of #{seen_text[key]['id']}: same callout, no station, "
                                  f"same sheet. Check it back on if it's a second fitting")
                f['dup_of'] = seen_text[key]['id']
            else:
                seen_text[key] = f
    return fits


def scan_raw(plan, pages, progress=None):
    fits = []
    sheets = {}
    for n, i in enumerate(pages):
        if progress:
            progress(n, len(pages), f"Reading callouts: page {i + 1} ({n + 1} of {len(pages)})")
        f, sheet = scan_page(plan, i)
        sheets[i] = sheet
        fits += f
    return fits, sheets


def scan(plan, pages, progress=None):
    fits, sheets = scan_raw(plan, pages, progress)
    return finalize(fits), sheets
