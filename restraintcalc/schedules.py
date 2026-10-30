"""Structure / fitting schedules on utility plan sheets -> fittings.

    FORCEMAIN STRUCTURE SCHEDULE
    NO. | TYPE            | STATION | OFFSET | SIDE
    10  | 8" 11.25° BEND  | 81+69.8 | 38.8   | L
"""
import collections
import re

from . import vocab
from .callouts import parse_block

STA_OK = re.compile(r'^(\d{1,4})\+(\d{2}(?:\.\d{1,2})?)$')


def schedule_line(title):
    T = vocab.norm(title)
    if re.search(r'FORCE\s*MAIN|FORCEMAIN|\bFM\b|SEWER', T):
        return 'Force main'
    if re.search(r'REUSE|RECLAIM|\bRW\b|\bRCW\b|IRRIGATION', T):
        return 'Reclaimed water'
    if re.search(r'FIRE', T):
        return 'Fire line'
    if re.search(r'WATER|\bWM\b|POTABLE', T):
        return 'Water main'
    return 'Unassigned'


def fix_station(cands, int_len=None):
    """Pick or repair a station from OCR readings: '84449.2' / '844492' -> '84+49.2',
    '794+25.2' -> '79+25.2' (a '+' read as an extra 4)."""
    seen = []
    for c in cands:
        if not c:
            continue
        t = vocab.norm(c).replace(' ', '').replace('O', '0').replace(',', '.').replace('T', '+').strip('.')
        seen.append(t)
        m = STA_OK.match(t)
        if m and (int_len is None or len(m.group(1)) == int_len):
            return t, False
    for t in seen:
        m = STA_OK.match(t)
        if m and int_len and len(m.group(1)) == int_len + 1 and m.group(1).endswith('4'):
            return f"{m.group(1)[:-1]}+{m.group(2)}", True            # '+' read as '4+'
        digits = t.replace('+', '')
        m = re.match(r'^(\d+?)4?(\d{2}\.\d{1,2})$', digits)
        if m and int_len and '+' not in t:
            head = digits[:-len(m.group(2))]
            if len(head) == int_len + 1 and head.endswith('4'):
                head = head[:-1]
            if len(head) == int_len:
                return f"{head}+{m.group(2)}", True
        m = re.match(r'^(\d+)(\d{2})(\d)$', digits)                     # '844492' -> 84+49.2
        if m and '+' not in t and int_len and len(m.group(1)) in (int_len, int_len + 1):
            head = m.group(1)
            if len(head) == int_len + 1 and head.endswith('4'):
                head = head[:-1]
            return f"{head}+{m.group(2)}.{m.group(3)}", True
    for t in seen:
        if STA_OK.match(t):
            return t, False
    return (seen[0] if seen else ''), True


ANGLES = {'11.25', '22.5', '45', '90', '11', '22'}


def clean_type(t):
    """OCR slips in a schedule's TYPE cell: an inch mark read as a degree sign ('4° GATE VALVE')."""
    t = vocab.norm(t)
    t = re.sub(r"(?<![\d.])(\d{1,2})\s*'(?=\s*X\s*\d)", r'\1"', t)
    t = re.sub(r'(?<![\d.])(11\.25|22\.5|45|90)\s*["\'*`^]\s*(?=(?:VERT\w*\.?\s+)?(?:BEND|ELBOW|V\.?B))', r'\1°', t)        # 16'x 12" -> 16"x 12"
    t = re.sub(r'(?<![\d.])(\d{1,2}(?:\.\d+)?)\s*°(?=\s*(?:X\s*\d|[A-WYZ]))',
               lambda m: m.group(0) if m.group(1) in ANGLES and not re.match(r'\s*X', t[m.end():])
               else m.group(1) + '"', t)
    return t


def to_fits(tbl, page, sheet):
    """tbl: dict(title, rows, alts, row_boxes) from ocr.read_grid."""
    rows, alts = tbl['rows'], tbl.get('alts')
    line = schedule_line(tbl['title'])
    # header row: the one naming TYPE / STATION
    hdr_i, cols = None, {}
    for i, r in enumerate(rows[:4]):
        names = [vocab.norm(c or '') for c in r]
        if any(re.search(r'TYPE|DESCRIPTION|FITTING|ITEM', n) for n in names) and \
                any(re.search(r'STA', n) for n in names):
            hdr_i = i
            for j, n in enumerate(names):
                if re.search(r'^\W*NO\b|NUMBER|^#|STR', n) and 'no' not in cols:
                    cols['no'] = j
                elif re.search(r'TYPE|DESCRIPTION|FITTING|ITEM', n) and 'type' not in cols:
                    cols['type'] = j
                elif re.search(r'STA', n) and 'sta' not in cols:
                    cols['sta'] = j
                elif re.search(r'OFF', n):
                    cols['off'] = j
                elif re.search(r'SIDE', n):
                    cols['side'] = j
            break
    if hdr_i is None or 'type' not in cols:
        return []
    body = list(range(hdr_i + 1, len(rows)))
    # usual number of digits before the '+' in this schedule's stations
    lens = collections.Counter()
    for i in body:
        for c in (rows[i][cols['sta']] if 'sta' in cols else None, (alts[i][cols['sta']] if alts and 'sta' in cols else None)):
            m = STA_OK.match((c or '').replace(' ', ''))
            if m:
                lens[len(m.group(1))] += 1
    int_len = lens.most_common(1)[0][0] if lens else None
    # structure numbers mostly count up by one: repair one that breaks the run (1352 between 131 and 133)
    nos = {}
    for i in body:
        n = (rows[i][cols['no']] or '').strip() if 'no' in cols else ''
        nos[i] = int(n) if n.isdigit() else None
    for k, i in enumerate(body):
        prv = nos.get(body[k - 1]) if k > 0 else None
        nxt = nos.get(body[k + 1]) if k + 1 < len(body) else None
        cur = nos[i]
        want = prv + 1 if prv is not None else (nxt - 1 if nxt is not None else None)
        if want is None or cur == want:
            continue
        ok_seq = prv is not None and nxt is not None and nxt - prv == 2
        s_cur = str(cur) if cur is not None else ''
        drop_one = any(s_cur[:j] + s_cur[j + 1:] == str(want) for j in range(len(s_cur)))
        if ok_seq or (drop_one and (prv is None or nxt is None or nxt > prv)):
            rows[i][cols['no']] = str(want)
            nos[i] = want
    out = []
    rb = tbl['row_boxes']
    sched = dict(key=f"{page}:{round(rb[0][0])}:{round(rb[0][1])}", hdr=list(rb[hdr_i]),
                 rows=[list(rb[i]) for i in body], line=line)
    for i in body:
        r = rows[i]
        typ = (r[cols['type']] or '').strip()
        if not typ:
            continue
        no = (r[cols['no']] or '').strip() if 'no' in cols else ''
        if not re.fullmatch(r'[A-Z]{0,3}-?\d{1,4}[A-Z]?', vocab.norm(no)):
            no = ''                                    # unreadable number: don't use it to match entries
        sta, fixed = ('', False)
        if 'sta' in cols:
            sta, fixed = fix_station([r[cols['sta']], alts[i][cols['sta']] if alts else None], int_len)
        fits = parse_block(clean_type(typ))
        x0, y0, x1, y1 = tbl['row_boxes'][i]
        for f in fits:
            f.update(page=page, sheet=sheet, station=sta if STA_OK.match(sta or '') else '', line=line,
                     material=vocab.material(typ) or '', text=f"{tbl['title'].title()[:40]} #{no}: {typ}",
                     bbox=[x0, y0, x1, y1], tsize=max(6.0, (y1 - y0) * 0.45), ref=f"{line}|{no}" if no else '',
                     source='schedule', sched=sched)
            if fixed and f['station']:
                f['flags'].append(f"station read as '{r[cols['sta']]}', using {f['station']}")
            if 'sta' in cols and not f['station']:
                f['flags'].append(f"couldn't read the station ('{r[cols['sta']]}'): type it in")
            out.append(f)
    return out
