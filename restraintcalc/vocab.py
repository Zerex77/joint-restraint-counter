"""Fitting types, pipe sizes, angles and line types: the words plan sets use for them."""
import re

KINDS = [
    ('bend11', '11-1/4° bend'), ('bend22', '22-1/2° bend'), ('bend45', '45° bend'), ('bend90', '90° bend'),
    ('vbend11', '11-1/4° vert. bend'), ('vbend22', '22-1/2° vert. bend'),
    ('vbend45', '45° vert. bend'), ('vbend90', '90° vert. bend'),
    ('tee', 'Tee (branch)'), ('tee_run', 'Tee (run, each side)'),
    ('deadend', 'Dead end / plug / cap'), ('valve', 'Valve (each side)'), ('reducer', 'Reducer (large side)'),
    ('reducer_small', 'Reducer (small side)'),
]
KIND_LABEL = dict(KINDS)
# fitting types found in callouts (some aren't table columns)
FIT_LABEL = dict(KIND_LABEL, cross='Cross', tsv='Tapping sleeve & valve', hydrant='Fire hydrant assembly')

SMALL = {0.75, 1, 1.25, 1.5}
SIZES = {2, 2.5, 3, 4, 6, 8, 10, 12, 14, 16, 18, 20, 24, 30, 36, 42, 48, 54, 60, 64, 72}

LINE_TYPES = ['Water main', 'Force main', 'Reclaimed water', 'Fire line', 'Unassigned']
LINE_PATTERNS = [
    ('Force main', r'\bF\.?M\.?(?![A-Z])|FORCE\s*MAIN|\bSFM\b'),
    ('Reclaimed water', r'\bR\.?W\.?(?![A-Z/])|\bRCW\b|\bRWM\b|RECLAIM|REUSE'),
    ('Fire line', r'FIRE\s*(?:LINE|MAIN|SERVICE|PROTECTION)'),
    ('Water main', r'\bW\.?M\.?(?![A-Z])|WATER\s*MAIN|\bPW\b|POTABLE|\bWATER\b'),
]
MATERIAL_PATTERNS = [
    ('DIP', r'\bD\.?I\.?P\.?\b|DUCTILE|\bD\.I\.\b'),
    ('HDPE', r'\bHDPE\b'),
    ('PVC', r'\bPVC\b|\bC-?9(?:00|09)\b'),
]


def norm(t):
    """Upper-case and replace the typographic variants CAD text uses."""
    t = (t or '').upper()
    for a, b in (('½', ' 1/2'), ('¼', ' 1/4'), ('”', '"'), ('“', '"'), ('″', '"'), ("''", '"'),
                 ('’', "'"), ('‘', "'"), ('º', '°'), ('˚', '°'), ('×', 'X'), ('–', '-'), ('—', '-'),
                 ('%%D', '°'), (' ', ' ')):
        t = t.replace(a, b)
    return t


ANGLE_RE = r'(90|45|22(?:\.5|\s*-\s*1/2|\s+1/2)?|11(?:\.25|\s*-\s*1/4|\s+1/4)?)'


def angle_code(s):
    s = s.replace(' ', '').replace('-', '')
    if s.startswith('90'):
        return '90'
    if s.startswith('45'):
        return '45'
    if s.startswith('22'):
        return '22'
    if s.startswith('11'):
        return '11'
    return None


def fmt_size(v):
    v = float(v)
    return str(int(v)) if v == int(v) else ('%g' % v)


SIZE_TOKEN = re.compile(r'^(\d{1,2}(?:\.\d+)?)\s*(?:"|IN\.?|INCH)?$')
PAIR_TOKEN = re.compile(r'^(\d{1,2}(?:\.\d+)?)\s*"?\s*X\s*(\d{1,2}(?:\.\d+)?)\s*"?$')


def size_key(t):
    """'8"' -> '8', '8"x6"' -> '8x6'; None if the token isn't a pipe size."""
    t = norm(t).strip().strip('()')
    m = PAIR_TOKEN.match(t)
    if m and float(m.group(1)) in SIZES and float(m.group(2)) in SIZES:
        return f"{fmt_size(m.group(1))}x{fmt_size(m.group(2))}"
    m = SIZE_TOKEN.match(t)
    if m and float(m.group(1)) in SIZES:
        return fmt_size(m.group(1))
    return None


VALUE_RE = re.compile(r"^(\d{1,4}(?:\.\d+)?)\s*(?:'|FT\.?|LF|FEET)?$")
BLANK_VALUES = {'N/A', 'NA', '-', '--', 'NR', 'N.R.', 'X', '*', '—'}


def parse_value(t):
    """Table cell -> feet (float), 0.0 for 'fitting joint only', None for blank/unknown."""
    t = norm(t).strip()
    if not t:
        return None
    m = VALUE_RE.match(t)
    if m:
        return float(m.group(1))
    if t in ('FJO', 'FJ', 'FITTING ONLY', 'FITTING JOINT ONLY'):
        return 0.0
    return None


def is_value_token(t):
    t = norm(t).strip()
    return bool(VALUE_RE.match(t)) or t in BLANK_VALUES or t in ('FJO', 'FJ')


def fix_ocr_header(t):
    """Common OCR slips in table headings: 17.25 / 1l.25 for 11.25, 22,5 for 22.5."""
    t = re.sub(r'(?<![\d.])[1lI7|][1lI7|]\s*[.,]\s*25', '11.25', t)
    t = re.sub(r'(?<![\d.])2[2Z]\s*[.,]\s*5(?!\d)', '22.5', t)
    t = re.sub(r'(?<![\d.])(?:1|l|I)\s*1/4', '11 1/4', t)
    return t


def classify_header(label):
    """Table column header -> list of fitting kinds, ['key'] for a pipe size column, or []."""
    L = fix_ocr_header(norm(label))
    kinds = []
    vert = re.search(r'VERT|UPPER|LOWER|\bV\.?B\b|OFFSET', L)
    if re.search(r'REDUC', L):
        return ['reducer']
    m = re.search(r'(?<![\d./])' + ANGLE_RE + r'\s*(?:°|DEG)', L) or \
        (re.search(r'BEND|ELBOW|\bELL', L) and re.search(r'(?<![\d./])' + ANGLE_RE + r'(?![\d"])', L))
    if m:
        kinds.append(('vbend' if vert else 'bend') + angle_code(m.group(1)))
    if re.search(r'\bTEES?\b|\bWYES?\b|\bCROSS', L):
        kinds.append('tee_run' if re.search(r'\bRUN\b', L) and not re.search(r'BRANCH', L) else 'tee')
    if re.search(r'DEAD\s*-?\s*END|\bPLUGS?\b|\bCAPS?\b', L):
        kinds.append('deadend')
    if re.search(r'VALVE|\bG\.?V\.?\b', L):
        kinds.append('valve')
    if not kinds and re.search(r'SIZE|DIA|NOM|PIPE|BRANCH|\bRUN\b|LARGE|SMALL|\bIN\.?\b|INCH', L):
        return ['key']
    return kinds


def line_type(text):
    T = norm(text)
    for name, pat in LINE_PATTERNS:
        if re.search(pat, T):
            return name
    return None


def material(text):
    T = norm(text)
    for name, pat in MATERIAL_PATTERNS:
        if re.search(pat, T):
            return name
    return None
