"""Marked-up copy of the plan set.

* a summary sheet in front: quantities, where the restraint table came from, double counts removed
* on the details sheet: the restrained joint table boxed and labeled with the lines it was used for
* on the utility sheets: every fitting callout boxed and labeled with its restraint count;
  duplicates and other callouts that weren't counted are boxed in gray with the reason

Markups are real PDF annotations (rectangle + text box) with author "Joint Restraint Counter",
so they show in Bluebeam's Markups List and can be moved, edited, hidden or deleted.
Positions from pdfplumber are page-as-displayed (top-left origin, rotation applied); they're
converted back to PDF space here.
"""
import collections
import datetime
import io

from pypdf import PdfReader, PdfWriter
from pypdf.generic import (ArrayObject, DecodedStreamObject, DictionaryObject, FloatObject, NameObject,
                           NumberObject, TextStringObject)
from reportlab.lib.pagesizes import landscape
from reportlab.pdfgen import canvas

from . import vocab

AUTHOR = 'Joint Restraint Counter'
BLUE = (0.10, 0.36, 0.72)
ORANGE = (0.90, 0.45, 0.0)
GRAY = (0.55, 0.57, 0.60)
GREEN = (0.05, 0.55, 0.30)


# ------------------------------------------------------------ coordinates

class PageGeom:
    def __init__(self, page):
        mb = page.mediabox
        self.x0, self.y0, self.x1, self.y1 = float(mb.left), float(mb.bottom), float(mb.right), float(mb.top)
        self.rot = (page.get('/Rotate') or 0) % 360
        W, H = self.x1 - self.x0, self.y1 - self.y0
        self.dw, self.dh = (H, W) if self.rot in (90, 270) else (W, H)

    def to_pdf(self, u, v):
        """displayed (u right, v down from top-left) -> PDF user space"""
        r = self.rot
        if r == 0:
            return self.x0 + u, self.y1 - v
        if r == 90:
            return self.x0 + v, self.y0 + u
        if r == 180:
            return self.x1 - u, self.y0 + v
        return self.x1 - v, self.y1 - u

    def rect(self, u0, v0, u1, v1):
        a = self.to_pdf(u0, v0)
        b = self.to_pdf(u1, v1)
        return [min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])]

    def matrix(self):
        """maps display-upright form space onto the page so text reads upright on screen"""
        return {0: [1, 0, 0, 1], 90: [0, 1, -1, 0], 180: [-1, 0, 0, -1], 270: [0, -1, 1, 0]}[self.rot] + [0, 0]


# ------------------------------------------------------------ annotations

def _esc(t):
    return t.replace('\\', '\\\\').replace('(', '\\(').replace(')', '\\)')


def _latin(t):
    return t.encode('latin-1', 'replace').decode('latin-1')


def _font_res(writer):
    if not hasattr(writer, '_rc_font'):
        f = DictionaryObject({NameObject('/Type'): NameObject('/Font'), NameObject('/Subtype'): NameObject('/Type1'),
                              NameObject('/BaseFont'): NameObject('/Helvetica'),
                              NameObject('/Encoding'): NameObject('/WinAnsiEncoding')})
        writer._rc_font = writer._add_object(f)
    return DictionaryObject({NameObject('/Font'): DictionaryObject({NameObject('/Helv'): writer._rc_font})})


def _form(writer, w, h, content, geom, fonts=False):
    s = DecodedStreamObject()
    s.set_data(content.encode('latin-1', 'replace'))
    s.update({NameObject('/Type'): NameObject('/XObject'), NameObject('/Subtype'): NameObject('/Form'),
              NameObject('/BBox'): ArrayObject([FloatObject(0), FloatObject(0), FloatObject(w), FloatObject(h)]),
              NameObject('/Matrix'): ArrayObject([FloatObject(v) for v in geom.matrix()])})
    if fonts:
        s[NameObject('/Resources')] = _font_res(writer)
    return writer._add_object(s)


def _rgb(c):
    return ArrayObject([FloatObject(v) for v in c])


def add_ink(writer, page, segs, color, width, opacity, subject, contents):
    """Wide translucent strokes along the pipe (segments in PDF user space), one markup."""
    if not segs:
        return
    xs = [v for s in segs for v in (s[0], s[2])]
    ys = [v for s in segs for v in (s[1], s[3])]
    pad = width
    x0, y0, x1, y1 = min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad
    ops = [f"q {color[0]:.3f} {color[1]:.3f} {color[2]:.3f} RG {width:.2f} w 1 J 1 j /GS0 gs"]
    for a, b, c, d in segs:
        ops.append(f"{a - x0:.2f} {b - y0:.2f} m {c - x0:.2f} {d - y0:.2f} l S")
    ops.append("Q")
    s = DecodedStreamObject()
    s.set_data(' '.join(ops).encode('latin-1'))
    gs = DictionaryObject({NameObject('/Type'): NameObject('/ExtGState'), NameObject('/CA'): FloatObject(opacity),
                           NameObject('/ca'): FloatObject(opacity)})
    s.update({NameObject('/Type'): NameObject('/XObject'), NameObject('/Subtype'): NameObject('/Form'),
              NameObject('/BBox'): ArrayObject([FloatObject(0), FloatObject(0), FloatObject(x1 - x0), FloatObject(y1 - y0)]),
              NameObject('/Resources'): DictionaryObject({NameObject('/ExtGState'): DictionaryObject(
                  {NameObject('/GS0'): writer._add_object(gs)})})})
    ap = writer._add_object(s)
    ink = ArrayObject([ArrayObject([FloatObject(a), FloatObject(b), FloatObject(c), FloatObject(d)]) for a, b, c, d in segs])
    a = DictionaryObject({
        NameObject('/Type'): NameObject('/Annot'), NameObject('/Subtype'): NameObject('/Ink'),
        NameObject('/Rect'): ArrayObject([FloatObject(x0), FloatObject(y0), FloatObject(x1), FloatObject(y1)]),
        NameObject('/InkList'): ink, NameObject('/C'): _rgb(color), NameObject('/CA'): FloatObject(opacity),
        NameObject('/BS'): DictionaryObject({NameObject('/W'): FloatObject(width)}), NameObject('/F'): NumberObject(4),
        NameObject('/T'): TextStringObject(AUTHOR), NameObject('/Subj'): TextStringObject(subject),
        NameObject('/Contents'): TextStringObject(contents),
        NameObject('/M'): TextStringObject(datetime.datetime.now().strftime("D:%Y%m%d%H%M%S")),
        NameObject('/AP'): DictionaryObject({NameObject('/N'): ap})})
    _attach(writer, page, a)


def add_dot(writer, page, pt, color, label, contents):
    """small numbered dot at a fitting on the pipe (PDF user space)"""
    x, y = pt
    r = 3.2
    txt = _latin(label)
    w = r * 2 + len(txt) * 4.0 + 3
    ap = DecodedStreamObject()
    ap.set_data((f"q {color[0]:.3f} {color[1]:.3f} {color[2]:.3f} rg 0 0 0 RG 0.8 w "
                 f"{0.6:.2f} {0.6:.2f} {2 * r:.2f} {2 * r:.2f} re B "
                 f"BT /Helv 6.5 Tf {2 * r + 2:.2f} {r - 2.2:.2f} Td ({_esc(txt)}) Tj ET Q").encode('latin-1'))
    ap.update({NameObject('/Type'): NameObject('/XObject'), NameObject('/Subtype'): NameObject('/Form'),
               NameObject('/BBox'): ArrayObject([FloatObject(0), FloatObject(0), FloatObject(w), FloatObject(2 * r + 1.2)]),
               NameObject('/Resources'): _font_res(writer)})
    a = DictionaryObject({
        NameObject('/Type'): NameObject('/Annot'), NameObject('/Subtype'): NameObject('/Square'),
        NameObject('/Rect'): ArrayObject([FloatObject(x - r), FloatObject(y - r), FloatObject(x - r + w), FloatObject(y + r + 1.2)]),
        NameObject('/C'): _rgb((0, 0, 0)), NameObject('/IC'): _rgb(color), NameObject('/F'): NumberObject(4),
        NameObject('/T'): TextStringObject(AUTHOR), NameObject('/Subj'): TextStringObject('Joint restraint - fitting on pipe'),
        NameObject('/Contents'): TextStringObject(contents),
        NameObject('/AP'): DictionaryObject({NameObject('/N'): writer._add_object(ap)})})
    _attach(writer, page, a)


HILITE = (1.0, 0.86, 0.0)      # restrained pipe: yellow highlighter
TICK = (0.80, 0.0, 0.0)        # where restraint ends
CELL_ON = (1.0, 0.97, 0.78)
CELL_CHECK = (1.0, 0.86, 0.66)
CELL_OFF = (1.0, 1.0, 1.0)


def add_fitting_dot(writer, page, pt, color, contents):
    """small dot with a dark rim at a fitting on the pipe (PDF user space)"""
    x, y = pt
    r = 2.6
    ap = DecodedStreamObject()
    k = 0.5523 * r
    c = r + 0.6
    circle = (f"{c + r:.2f} {c:.2f} m {c + r:.2f} {c + k:.2f} {c + k:.2f} {c + r:.2f} {c:.2f} {c + r:.2f} c "
              f"{c - k:.2f} {c + r:.2f} {c - r:.2f} {c + k:.2f} {c - r:.2f} {c:.2f} c "
              f"{c - r:.2f} {c - k:.2f} {c - k:.2f} {c - r:.2f} {c:.2f} {c - r:.2f} c "
              f"{c + k:.2f} {c - r:.2f} {c + r:.2f} {c - k:.2f} {c + r:.2f} {c:.2f} c")
    ap.set_data(f"q {color[0]:.3f} {color[1]:.3f} {color[2]:.3f} rg 0.15 0.15 0.15 RG 0.9 w {circle} b Q".encode('latin-1'))
    ap.update({NameObject('/Type'): NameObject('/XObject'), NameObject('/Subtype'): NameObject('/Form'),
               NameObject('/BBox'): ArrayObject([FloatObject(0), FloatObject(0), FloatObject(2 * c), FloatObject(2 * c)])})
    a = DictionaryObject({
        NameObject('/Type'): NameObject('/Annot'), NameObject('/Subtype'): NameObject('/Circle'),
        NameObject('/Rect'): ArrayObject([FloatObject(x - c), FloatObject(y - c), FloatObject(x + c), FloatObject(y + c)]),
        NameObject('/C'): _rgb((0.15, 0.15, 0.15)), NameObject('/IC'): _rgb(color), NameObject('/F'): NumberObject(4),
        NameObject('/T'): TextStringObject(AUTHOR), NameObject('/Subj'): TextStringObject('Joint restraint - fitting'),
        NameObject('/Contents'): TextStringObject(contents),
        NameObject('/AP'): DictionaryObject({NameObject('/N'): writer._add_object(ap)})})
    _attach(writer, page, a)


def add_cell(writer, page, geom, box, text, fill, ink, size, subject, contents, bold=False):
    """one cell of the RESTRAINT column (displayed coordinates)"""
    u0, v0, u1, v1 = box
    w, h = u1 - u0, v1 - v0
    t = _latin(text)
    y = (h - size * 0.72) / 2
    tw = len(t) * size * 0.55
    x = max(2.0, (w - tw) / 2)
    txt = f"BT /Helv {size:.2f} Tf {x:.2f} {y:.2f} Td ({_esc(t)}) Tj ET"
    if bold:
        txt += f" BT /Helv {size:.2f} Tf {x + 0.25:.2f} {y:.2f} Td ({_esc(t)}) Tj ET"
    content = (f"q {fill[0]} {fill[1]} {fill[2]} rg 0.35 0.35 0.35 RG 0.6 w 0.3 0.3 {w - 0.6:.2f} {h - 0.6:.2f} re B Q "
               f"q {ink[0]:.3f} {ink[1]:.3f} {ink[2]:.3f} rg {txt} Q")
    ap = _form(writer, w, h, content, geom, fonts=True)
    a = DictionaryObject({
        NameObject('/Type'): NameObject('/Annot'), NameObject('/Subtype'): NameObject('/FreeText'),
        NameObject('/Rect'): ArrayObject([FloatObject(v) for v in geom.rect(u0, v0, u1, v1)]),
        NameObject('/Contents'): TextStringObject(contents),
        NameObject('/DA'): TextStringObject(f"{ink[0]:.3f} {ink[1]:.3f} {ink[2]:.3f} rg /Helv {size:.1f} Tf"),
        NameObject('/C'): _rgb(fill), NameObject('/F'): NumberObject(4), NameObject('/Rotate'): NumberObject(geom.rot),
        NameObject('/T'): TextStringObject(AUTHOR), NameObject('/Subj'): TextStringObject(subject),
        NameObject('/AP'): DictionaryObject({NameObject('/N'): ap})})
    a[NameObject('/DR')] = DictionaryObject({NameObject('/Font'): _font_res(writer)['/Font']})
    _attach(writer, page, a)


def add_sheet_box(writer, page, geom, u, v, rows, size=9.0):
    """'JOINT RESTRAINT - THIS SHEET' box: rows = [(rgb or None, text)], plus a key"""
    lh = size * 1.55
    title = 'JOINT RESTRAINT - THIS SHEET'
    keyh = lh * 1.2
    w = max([len(title) * size * 0.62] + [len(_latin(t)) * size * 0.55 + 22 for _, t in rows] + [300]) + 12
    h = lh * (len(rows) + 1) + keyh + 10
    ops = [f"q 1 1 1 rg 0.15 0.15 0.15 RG 1.2 w 0.6 0.6 {w - 1.2:.2f} {h - 1.2:.2f} re B Q"]
    y = h - 6 - size
    ops.append(f"q 0 0 0 rg BT /Helv {size + 1:.2f} Tf 8 {y:.2f} Td ({_esc(title)}) Tj ET "
               f"BT /Helv {size + 1:.2f} Tf 8.3 {y:.2f} Td ({_esc(title)}) Tj ET Q")
    for rgb, t in rows:
        y -= lh
        if rgb:
            c = [v / 255 for v in rgb]
            ops.append(f"q {c[0]:.3f} {c[1]:.3f} {c[2]:.3f} rg 8 {y - 1:.2f} 9 {size:.2f} re f Q")
        ops.append(f"q 0 0 0 rg BT /Helv {size:.2f} Tf 22 {y:.2f} Td ({_esc(_latin(t))}) Tj ET Q")
    y -= keyh
    hl = HILITE
    ops.append(f"q {hl[0]} {hl[1]} {hl[2]} RG 6 w 1 J 12 {y + 3:.2f} m 40 {y + 3:.2f} l S Q")
    ops.append(f"q 0 0 0 rg BT /Helv {size - 1:.2f} Tf 46 {y:.2f} Td (restrained pipe) Tj ET Q")
    ops.append(f"q {TICK[0]} {TICK[1]} {TICK[2]} RG 2 w 126 {y - 3:.2f} m 126 {y + 9:.2f} l S Q")
    ops.append(f"q 0 0 0 rg BT /Helv {size - 1:.2f} Tf 132 {y:.2f} Td (restraint ends) Tj ET Q")
    ops.append(f"q 0.5 0.5 0.5 rg 0.15 0.15 0.15 RG 0.9 w 218 {y:.2f} 6 6 re b Q")
    ops.append(f"q 0 0 0 rg BT /Helv {size - 1:.2f} Tf 230 {y:.2f} Td (fitting) Tj ET Q")
    ap = _form(writer, w, h, ' '.join(ops), geom, fonts=True)
    contents = title + '\n' + '\n'.join(t for _, t in rows)
    a = DictionaryObject({
        NameObject('/Type'): NameObject('/Annot'), NameObject('/Subtype'): NameObject('/FreeText'),
        NameObject('/Rect'): ArrayObject([FloatObject(x) for x in geom.rect(u, v, u + w, v + h)]),
        NameObject('/Contents'): TextStringObject(contents),
        NameObject('/DA'): TextStringObject(f"0 0 0 rg /Helv {size:.1f} Tf"), NameObject('/F'): NumberObject(4),
        NameObject('/Rotate'): NumberObject(geom.rot),
        NameObject('/T'): TextStringObject(AUTHOR), NameObject('/Subj'): TextStringObject('Joint restraint - sheet totals'),
        NameObject('/AP'): DictionaryObject({NameObject('/N'): ap})})
    a[NameObject('/DR')] = DictionaryObject({NameObject('/Font'): _font_res(writer)['/Font']})
    _attach(writer, page, a)
    return (u, v, u + w, v + h)


def empty_spot(doc, pgi, w, h, avoid):
    """top-left corner (displayed points) of the emptiest w x h area inside the drawing"""
    import numpy as np
    from .ocr import render
    dpi = 12
    img = render(doc, pgi, dpi)
    ink = (img < 200).astype(np.float32)
    s = dpi / 72
    for a in avoid:
        x0, y0, x1, y1 = [int(v * s) for v in a]
        ink[max(0, y0):y1 + 1, max(0, x0):x1 + 1] += 1
    H, W = ink.shape
    bw, bh = max(1, int(w * s) + 1), max(1, int(h * s) + 1)
    ii = np.pad(ink.cumsum(0).cumsum(1), ((1, 0), (1, 0)))
    best = None
    x_lo, x_hi = int(W * 0.04), int(W * 0.86) - bw
    y_lo, y_hi = int(H * 0.05), int(H * 0.95) - bh
    for y in range(y_lo, max(y_lo + 1, y_hi), 2):
        for x in range(x_lo, max(x_lo + 1, x_hi), 2):
            v = ii[y + bh, x + bw] - ii[y, x + bw] - ii[y + bh, x] + ii[y, x]
            if best is None or v < best[0] - 1e-6:
                best = (v, x, y)
    return best[1] / s, best[2] / s


def add_box(writer, page, geom, box, color, subject, contents, dashed=False, width=2.0):
    u0, v0, u1, v1 = box
    w, h = u1 - u0, v1 - v0
    dash = '[6 4] 0 d ' if dashed else ''
    ap = _form(writer, w, h, f"q {color[0]:.3f} {color[1]:.3f} {color[2]:.3f} RG {width} w {dash}"
                             f"{width / 2} {width / 2} {w - width} {h - width} re S Q", geom)
    bs = DictionaryObject({NameObject('/W'): FloatObject(width), NameObject('/S'): NameObject('/D' if dashed else '/S')})
    if dashed:
        bs[NameObject('/D')] = ArrayObject([NumberObject(6), NumberObject(4)])
    a = DictionaryObject({
        NameObject('/Type'): NameObject('/Annot'), NameObject('/Subtype'): NameObject('/Square'),
        NameObject('/Rect'): ArrayObject([FloatObject(v) for v in geom.rect(u0, v0, u1, v1)]),
        NameObject('/C'): _rgb(color), NameObject('/BS'): bs, NameObject('/F'): NumberObject(4),
        NameObject('/T'): TextStringObject(AUTHOR), NameObject('/Subj'): TextStringObject(subject),
        NameObject('/Contents'): TextStringObject(contents),
        NameObject('/M'): TextStringObject(datetime.datetime.now().strftime("D:%Y%m%d%H%M%S")),
        NameObject('/AP'): DictionaryObject({NameObject('/N'): ap})})
    _attach(writer, page, a)


def add_label(writer, page, geom, u, v, lines, color, size, subject, contents, fill=(1, 1, 0.92)):
    """Text box whose top-left corner is at displayed (u, v)."""
    lines = [_latin(l) for l in lines]
    pad = size * 0.35
    lh = size * 1.18
    w = max(len(l) for l in lines) * size * 0.56 + 2 * pad
    h = len(lines) * lh + 2 * pad - (lh - size)
    u = min(max(2, u), geom.dw - w - 2)
    v = min(max(2, v), geom.dh - h - 2)
    txt = []
    for i, l in enumerate(lines):
        y = h - pad - size * 0.82 - i * lh
        bold = l.startswith("#") or i == 0
        txt.append(f"BT /Helv {size:.2f} Tf {pad:.2f} {y:.2f} Td ({_esc(l)}) Tj ET" +
                   (f" BT /Helv {size:.2f} Tf {pad + 0.25:.2f} {y:.2f} Td ({_esc(l)}) Tj ET" if bold else ''))
    content = (f"q {fill[0]} {fill[1]} {fill[2]} rg {color[0]:.3f} {color[1]:.3f} {color[2]:.3f} RG 1 w "
               f"0.5 0.5 {w - 1:.2f} {h - 1:.2f} re B Q q {color[0]:.3f} {color[1]:.3f} {color[2]:.3f} rg "
               + ' '.join(txt) + " Q")
    ap = _form(writer, w, h, content, geom, fonts=True)
    a = DictionaryObject({
        NameObject('/Type'): NameObject('/Annot'), NameObject('/Subtype'): NameObject('/FreeText'),
        NameObject('/Rect'): ArrayObject([FloatObject(x) for x in geom.rect(u, v, u + w, v + h)]),
        NameObject('/Contents'): TextStringObject('\n'.join(lines)),
        NameObject('/DA'): TextStringObject(f"{color[0]:.3f} {color[1]:.3f} {color[2]:.3f} rg /Helv {size:.1f} Tf"),
        NameObject('/C'): _rgb(fill), NameObject('/F'): NumberObject(4),
        NameObject('/Rotate'): NumberObject(geom.rot),
        NameObject('/T'): TextStringObject(AUTHOR), NameObject('/Subj'): TextStringObject(subject),
        NameObject('/RC'): TextStringObject(contents),
        NameObject('/M'): TextStringObject(datetime.datetime.now().strftime("D:%Y%m%d%H%M%S")),
        NameObject('/AP'): DictionaryObject({NameObject('/N'): ap})})
    dr = DictionaryObject({NameObject('/Font'): _font_res(writer)['/Font']})
    a[NameObject('/DR')] = dr
    _attach(writer, page, a)
    return (u, v, u + w, v + h)


def _attach(writer, page, annot):
    ref = writer._add_object(annot)
    annot[NameObject('/P')] = page.indirect_reference
    if '/Annots' not in page:
        page[NameObject('/Annots')] = ArrayObject()
    annots = page['/Annots']
    if hasattr(annots, 'get_object'):
        annots = annots.get_object()
    annots.append(ref)


# ------------------------------------------------------------ fitting labels

def _size_txt(f):
    return f"{f['size']}\"x{f['size2']}\"" if f.get('size2') else (f"{f['size']}\"" if f.get('size') else '?"')


def fitting_label(f, d, shared):
    """(label lines, counted?, needs a check?)"""
    name = vocab.FIT_LABEL.get(f['kind'], f['kind']).upper()
    qty = f"({f['qty']}) " if int(f.get('qty') or 1) > 1 else ''
    head = f"#{f['id']} {qty}{_size_txt(f)} {name}"
    if d is None:
        why = _why_not(f)
        if why.startswith(('duplicate of', 'possible duplicate')):
            why = why.split(':')[0]
        return [head + '  -  NOT COUNTED: ' + why[:60]], False, False
    rl = d['legs'].split('; ')[0].split(' = ')[0] if d['legs'] != 'no restrained length' else 'no table value'
    lines = [head, f"   MJ {d['mj']}  |  PIPE JT {d['bell']}{'*' if shared else ''}  |  RL {rl}"]
    hard = [x for x in f['flags'] if not x.startswith(('line type', 'tapping valve'))]
    if hard:
        lines.append('   CHECK: ' + hard[0][:60])
    return lines, True, bool(hard)


def _why_not(f):
    reasons = ('duplicate of', 'possible duplicate', 'existing', 'smaller than', 'hydrant', 'no pipe size')
    for x in f['flags']:
        if x.startswith(reasons):
            return x
    return 'unchecked in the tool'


def _rl(d):
    """restrained length per leg as short text: 23' / 99'/25' (reducer large/small)"""
    import re as _re
    vals = _re.findall(r'x ([\d.]+) ft', d['legs'])
    vals = list(dict.fromkeys(vals))
    return '/'.join(f"{float(v):g}'" for v in vals[:2]) if vals else 'no length'


def cell_text(f, d):
    """(text, state) for one fitting: state on / check / off"""
    if d is None:
        why = _why_not(f)
        short = ('dup' if why.startswith(('duplicate', 'possible duplicate')) else 'hydrant' if 'hydrant' in why
                 else 'service' if why.startswith('smaller') else 'existing' if why.startswith('existing')
                 else 'no size' if why.startswith('no pipe') else 'off')
        return f"\u2013 {short}".replace('\u2013', '-'), 'off'
    hard = [x for x in f['flags'] if not x.startswith(('line type', 'tapping valve'))]
    return (f"{'! ' if hard else ''}{d['mj']} MJ \u00b7 {_rl(d)}"), ('check' if hard else 'on')


def _schedule_column(writer, page, geom, sch, row_fits, detail, taken):
    """RESTRAINT column beside a structure schedule"""
    rows = sch['rows']
    x1 = max(r[2] for r in rows + [sch['hdr']])
    x0 = min(r[0] for r in rows + [sch['hdr']])
    h = rows[0][3] - rows[0][1]
    size = max(5.5, min(9.0, h * 0.5))
    texts = []
    for r in rows:
        fs = row_fits.get(tuple(round(v, 1) for v in r), [])
        if not fs:
            texts.append(('-', 'off', 'not a fitting that gets restrained (air release valve, meter, ...)'))
            continue
        parts, states, notes = [], [], []
        for f in fs:
            d = detail.get(f['id']) if f.get('include') else None
            t, st = cell_text(f, d)
            parts.append(t)
            states.append(st)
            notes.append(f"#{f['id']} {_size_txt(f)} {vocab.FIT_LABEL.get(f['kind'], f['kind'])}: " +
                         (d['legs'] + f" ({d['mj']} fitting joint restraints)" if d else _why_not(f)) +
                         ''.join('; ' + x for x in f['flags'] if not x.startswith('line type')))
        st = 'check' if 'check' in states else 'on' if 'on' in states else 'off'
        texts.append((' + '.join(parts), st, '\n'.join(notes)))
    w = max([len(t) * size * 0.55 + 10 for t, _, _ in texts] + [len('RESTRAINT') * size * 0.62 + 12])
    u = x1 + 2
    col = lambda uu: (uu, sch['hdr'][1], uu + w, rows[-1][3])
    mine = (x0 - 3, sch['hdr'][1] - 25, x1 + 3, rows[-1][3] + 3)
    others = [t for t in taken if not (t[0] >= mine[0] and t[2] <= mine[2] and t[1] >= mine[1] and t[3] <= mine[3])]
    if u + w > geom.dw - 4 or any(_hit(col(u), t) for t in others):
        u = x0 - w - 2
        if u < 4 or any(_hit(col(u), t) for t in others):
            u = x1 + 2                               # both sides crowded: right side, over the drawing
    hb = sch['hdr']
    add_cell(writer, page, geom, (u, hb[1], u + w, hb[3]), 'RESTRAINT', (0.16, 0.16, 0.16), (1, 1, 1),
             size, 'Joint restraint - schedule column',
             'MJ = fitting joint restraints; length = restrained pipe each way from the fitting (from the table)',
             bold=True)
    for r, (t, st, note) in zip(rows, texts):
        fill = CELL_ON if st == 'on' else CELL_CHECK if st == 'check' else CELL_OFF
        inkc = (0, 0, 0) if st != 'off' else (0.55, 0.55, 0.55)
        add_cell(writer, page, geom, (u, r[1], u + w, r[3]), t, fill, inkc, size,
                 'Joint restraint' if st != 'off' else 'Joint restraint - not counted', note)
    taken.append((u, hb[1], u + w, rows[-1][3]))


def _schedule_row(writer, page, geom, bb, group, detail, shared_ids, taken):
    parts, any_on, any_check = [], False, False
    for f in group:
        d = detail.get(f['id']) if f.get('include') else None
        if d is None:
            why = _why_not(f)
            why = why.split(':')[0] if why.startswith(('duplicate of', 'possible duplicate')) else why[:45]
            parts.append(f"#{f['id']} NOT COUNTED: {why}")
            continue
        any_on = True
        hard = [x for x in f['flags'] if not x.startswith(('line type', 'tapping valve'))]
        any_check |= bool(hard)
        rl = d['legs'].split('; ')[0].split(' = ')[0] if d['legs'] != 'no restrained length' else 'no table value'
        sh = '*' if f['id'] in shared_ids else ''
        parts.append(f"#{f['id']} MJ {d['mj']} | PIPE JT {d['bell']}{sh} | RL {rl}" + (' | CHECK: ' + hard[0][:40] if hard else ''))
    color = (ORANGE if any_check else BLUE) if any_on else GRAY
    line = '  /  '.join(parts)
    x0, y0, x1, y1 = bb
    h = y1 - y0
    size = max(5.0, min(9.0, h * 0.5))
    add_box(writer, page, geom, (x0, y0, x1, y1), color, 'Joint restraint' if any_on else 'Joint restraint - not counted',
            line, dashed=not any_on, width=1.2)
    w, hh = _label_size([line], size)
    u, v = x1 + 3, y0 + (h - hh) / 2
    r = (u, v, u + w, v + hh)
    if u + w > geom.dw - 2 or any(_hit(r, t) for t in taken if not (t[0] <= x0 + 1 and t[2] >= x1 - 1)):
        u = x0 - w - 3                                   # no room on the right: put it on the left
    rr = add_label(writer, page, geom, u, v, [line], color, size,
                   'Joint restraint' if any_on else 'Joint restraint - not counted', line,
                   fill=(1, 1, 0.92) if any_on else (0.96, 0.96, 0.96))
    taken.append(rr)


def _hit(a, b, gap=2):
    return not (a[2] + gap <= b[0] or b[2] + gap <= a[0] or a[3] + gap <= b[1] or b[3] + gap <= a[1])


def _label_size(lines, size):
    pad = size * 0.35
    lh = size * 1.18
    return max(len(_latin(l)) for l in lines) * size * 0.56 + 2 * pad, len(lines) * lh + 2 * pad - (lh - size)


def place_label(box, w, h, taken, geom):
    """Top-left corner for a w x h label near box, clear of labels/boxes already placed."""
    u0, v0, u1, v1 = box
    cands = [(u0, v0 - h - 3), (u0, v1 + 3), (u1 + 4, v0), (u0 - w - 4, v0)]
    for k in range(1, 8):
        cands += [(u0, v0 - h - 3 - k * (h + 3)), (u0, v1 + 3 + k * (h + 3))]
    for u, v in cands:
        u = min(max(2, u), geom.dw - w - 2)
        v = min(max(2, v), geom.dh - h - 2)
        r = (u, v, u + w, v + h)
        if not any(_hit(r, t) for t in taken):
            return u, v
    return min(max(2, u0), geom.dw - w - 2), max(2, v0 - h - 3)


# ------------------------------------------------------------ summary sheet

def summary_pdf(project, result, sets, settings, table_info, fits, pipe_info=None):
    buf = io.BytesIO()
    W, H = landscape((11 * 72, 17 * 72))
    c = canvas.Canvas(buf, pagesize=(W, H))
    y = [H - 60]

    def newpage():
        c.showPage()
        y[0] = H - 60

    def text(t, size=10, bold=False, color=(0, 0, 0), x=50, gap=1.45):
        if y[0] < 60:
            newpage()
        c.setFillColorRGB(*color)
        c.setFont('Helvetica-Bold' if bold else 'Helvetica', size)
        c.drawString(x, y[0], _latin(t))
        y[0] -= size * gap

    text('JOINT RESTRAINT QUANTITIES', 22, True, (0.09, 0.2, 0.31))
    text(f"{project}   |   {datetime.date.today():%m/%d/%Y}   |   generated by {AUTHOR}", 11, color=(0.35, 0.4, 0.45))
    y[0] -= 8
    text('RESTRAINED JOINT TABLE', 13, True)
    for line in table_info['lines']:
        text(line, 10.5, color=table_info['color'])
    y[0] -= 6
    # summary table
    text('QUANTITIES', 13, True)
    cols = [50, 230, 300, 470, 640, 760]
    hdr = ['Utility line', 'Size', 'Fitting joint restraints (MJ)', 'Pipe joint restraints', 'Total EA', 'Restrained LF']
    c.setFillColorRGB(0.12, 0.23, 0.37)
    c.rect(45, y[0] - 6, 800, 20, fill=1, stroke=0)
    c.setFillColorRGB(1, 1, 1)
    c.setFont('Helvetica-Bold', 10)
    for x, h in zip(cols, hdr):
        c.drawString(x, y[0], h)
    y[0] -= 20
    rows = [[r['line'], f"{r['size']}\"", r['mj'], r['bell'], r['total'], r['lf']] for r in result['summary']]
    t = result['totals']
    rows.append(['TOTAL', '', t['mj'], t['bell'], t['total'], t['lf']])
    for k, r in enumerate(rows):
        last = k == len(rows) - 1
        if last:
            c.setFillColorRGB(0.9, 0.93, 0.97)
            c.rect(45, y[0] - 6, 800, 18, fill=1, stroke=0)
        c.setFillColorRGB(0, 0, 0)
        c.setFont('Helvetica-Bold' if last else 'Helvetica', 10.5)
        for x, v in zip(cols, r):
            c.drawString(x, y[0], str(v))
        y[0] -= 18
    y[0] -= 10
    text('DOUBLE COUNTS REMOVED', 13, True)
    dups = [f for f in fits if f.get('dup_of') and not f['include']]
    text(f"{len(dups)} duplicate callout(s) left out (same fitting at the same station on plan, profile or another sheet; "
         f"or the same callout repeated with no station).", 10.5)
    if result.get('net_overlaps', True):
        text(f"{result.get('overlap_removed', 0)} pipe joint(s) shared by neighboring fittings counted once "
             f"(restrained lengths laid out by station).", 10.5)
        ovs = result.get('overlaps', [])
        for g in ovs[:14]:
            text(f"{g['line']}{' / ' + g['alignment'] if g['alignment'] != g['line'] else ''} {g.get('size', '')}\", "
                 f"{g['start']} to {g['end']}: {g['alone']} pipe joints counted separately -> {g['netted']} counted once "
                 f"({len(g['spans'])} overlap{'s' if len(g['spans']) != 1 else ''})", 10, x=70)
        if len(ovs) > 14:
            text(f"... and {len(ovs) - 14} more runs. Every overlap is listed on the Overlaps sheet of the Excel file.",
                 10, x=70, color=(0.3, 0.3, 0.3))
        if result.get('no_station'):
            text(f"{result['no_station']} counted fitting(s) have no station and are counted on their own.", 10.5,
                 color=ORANGE)
    else:
        text('Overlapping restrained lengths were NOT netted out.', 10.5, color=ORANGE)
    y[0] -= 6
    text('SETTINGS', 13, True)
    text('Pipe joints per leg: ' + ('conservative, ceil(L / pipe length)' if result['method'] != 'strict'
                                    else 'strict, bells closer than L to the fitting'), 10.5)
    for line, cfg in settings.get('lines', {}).items():
        s = sets.get(cfg.get('set'))
        text(f"{line}: {s['name'] if s else '(no table)'}, {cfg.get('joint_len', 20):g} ft pipe lengths", 10.5, x=70)
    if result['missing']:
        text('No table value (fitting joints counted, pipe joints not): ' + ', '.join(result['missing'])[:180], 10.5,
             color=ORANGE)
    y[0] -= 6
    text('MARKUP KEY', 13, True)
    for col, t2 in ((BLUE, 'Blue box: counted fitting. MJ = fitting joint restraints, PIPE JT = pipe joint restraints '
                           '(* = shares restrained pipe with nearby fittings, counted once on this summary), RL = restrained length.'),
                    (ORANGE, 'Orange box: counted, but check the note on the label.'),
                    (GRAY, 'Gray dashed box: found but NOT counted (duplicate, existing, service line, no size...).'),
                    (GREEN, 'Green box: the restrained joint table the counts came from.')):
        c.setStrokeColorRGB(*col)
        c.setLineWidth(2)
        c.rect(50, y[0] - 2, 22, 11)
        text(t2, 10, x=80)
    if pipe_info and pipe_info.get('pt_per_ft'):
        c.setStrokeColorRGB(0.3, 0.5, 0.9)
        c.setLineWidth(7)
        c.line(50, y[0] + 3, 72, y[0] + 3)
        text(f"Shaded pipe: restrained length along the utility line, drawn at 1\" = {pipe_info['ft_per_in']}' "
             f"({'measured from fitting stations' if pipe_info.get('auto') else 'scale entered in the tool'}). "
             f"{pipe_info['placed']} of {pipe_info['counted']} counted fittings were found on the drawing.", 10, x=80)
    text('Every markup is a PDF annotation (author "Joint Restraint Counter") and appears in the Bluebeam Markups List.',
         9.5, color=(0.35, 0.4, 0.45))
    c.showPage()
    c.save()
    return buf.getvalue()


# ------------------------------------------------------------ whole set

def build(plan_path, project, result, sets, settings, tables, fits, sheets, table_info, pipe_info=None):
    reader = PdfReader(plan_path)
    writer = PdfWriter()
    summ = PdfReader(io.BytesIO(summary_pdf(project, result, sets, settings, table_info, fits, pipe_info)))
    for p in summ.pages:
        writer.add_page(p)
    nsum = len(summ.pages)
    for p in reader.pages:
        writer.add_page(p)
    detail = {d['id']: d for d in result['detail']}
    shared_ids = set()
    for g in result.get('overlaps', []):
        shared_ids.update(g.get('ids', []))
    marked_pages = set()
    import math as _m
    import pypdfium2 as _pdfium
    pdoc = _pdfium.PdfDocument(plan_path)
    sheet_rows = collections.defaultdict(dict)      # page -> line -> totals
    J_of = {l: float(c.get('joint_len') or 20) for l, c in settings.get('lines', {}).items()}
    for f in fits:
        d = detail.get(f['id']) if f.get('include') else None
        if d is not None and f.get('source') == 'schedule':
            t = sheet_rows[f['page']].setdefault(f['line'], dict(mj=0, pj=0, lf=0.0, n=0, rgb=None))
            t['mj'] += d['mj']
            t['n'] += int(f.get('qty') or 1)
    # restrained pipe: one highlighter band, red ticks where restraint ends, a dot at each fitting
    if pipe_info and pipe_info.get('pages') and pipe_info.get('pt_per_ft'):
        from . import pipes as P
        for i, info in pipe_info['pages'].items():
            if not info:
                continue
            cover, marks, ends, runs = P.zones(info, fits, i, pipe_info['pt_per_ft'], sets, settings)
            page = writer.pages[nsum + i]
            band = [sg for segs in cover.values() for sg in segs]
            add_ink(writer, page, band, HILITE, 6.5, 0.6, 'Joint restraint - restrained pipe',
                    f'Restrained pipe: restrain every pipe joint inside the highlighted length '
                    f'(lengths from the restraint table, drawn at 1" = {pipe_info["ft_per_in"]}\').')
            ticks = []
            for rgb, lst in ends.items():
                for (x, y), (dx, dy) in lst:
                    L = _m.hypot(dx, dy) or 1
                    nx, ny = -dy / L * 8, dx / L * 8
                    ticks.append((x - nx, y - ny, x + nx, y + ny))
            add_ink(writer, page, ticks, TICK, 2.4, 1.0, 'Joint restraint - restraint ends',
                    'Restrained length ends here: restrain pipe joints up to this mark.')
            for fid, rgb, pt in marks:
                f = next(x for x in fits if x['id'] == fid)
                d = detail.get(fid)
                add_fitting_dot(writer, page, pt, tuple(v / 255 for v in rgb),
                                f"#{fid} {_size_txt(f)} {vocab.FIT_LABEL.get(f['kind'], f['kind'])}" +
                                (f": {d['legs']}" if d else ''))
            for rgb, lens in runs.items():
                line = info.get('line_of', {}).get(rgb)
                if not line:
                    continue
                t = sheet_rows[i].setdefault(line, dict(mj=0, pj=0, lf=0.0, n=0, rgb=None))
                t['rgb'] = rgb
                J = J_of.get(line, 20.0)
                t['lf'] += sum(lens)
                t['pj'] += sum(_m.ceil(L / J - 1e-9) for L in lens)
            if band:
                marked_pages.add(i)
    # schedules: a RESTRAINT column beside each one
    taken = {}
    for f in fits:
        if f.get('bbox'):
            bb = f['bbox']
            taken.setdefault(f['page'], []).append((bb[0] - 1, bb[1] - 1, bb[2] + 1, bb[3] + 1))
    scheds = {}
    for f in fits:
        if f.get('sched'):
            sc = scheds.setdefault((f['page'], f['sched']['key']), dict(sch=f['sched'], rows={}))
            sc['rows'].setdefault(tuple(round(v, 1) for v in f['bbox']), []).append(f)
    for (pg, key), sc in scheds.items():           # whole schedules (title row to last row) are taken
        r = sc['sch']['rows'] + [sc['sch']['hdr']]
        taken.setdefault(pg, []).append((min(x[0] for x in r) - 2, min(x[1] for x in r) - 24,
                                         max(x[2] for x in r) + 2, max(x[3] for x in r) + 2))
    for (pg, key), sc in sorted(scheds.items()):
        page = writer.pages[nsum + pg]
        _schedule_column(writer, page, PageGeom(page), sc['sch'], sc['rows'], detail, taken.setdefault(pg, []))
        marked_pages.add(pg)
    # callouts read from plan text (plans with real text): one compact label each
    blocks = {}
    for f in fits:
        if f.get('bbox') and not f.get('sched'):
            blocks.setdefault((f['page'], tuple(round(v, 1) for v in f['bbox'])), []).append(f)
    for (pg, bb), group in sorted(blocks.items(), key=lambda kv: (kv[0][0], kv[0][1][1], kv[0][1][0])):
        page = writer.pages[nsum + pg]
        geom = PageGeom(page)
        parts, states = [], []
        for f in group:
            d = detail.get(f['id']) if f.get('include') else None
            t, st = cell_text(f, d)
            parts.append(t)
            states.append(st)
        st = 'check' if 'check' in states else 'on' if 'on' in states else 'off'
        color = {'on': BLUE, 'check': ORANGE, 'off': GRAY}[st]
        box = (bb[0] - 2, bb[1] - 2, bb[2] + 2, bb[3] + 2)
        add_box(writer, page, geom, box, color, 'Joint restraint', ' + '.join(parts), dashed=st == 'off', width=1.2)
        size = max(6.0, min(11.0, float(group[0].get('tsize') or 9) * 0.85))
        text = ' + '.join(parts)
        w, h = _label_size([text], size)
        tk = taken.setdefault(pg, [])
        u, v = place_label(box, w, h, tk, geom)
        tk.append(add_label(writer, page, geom, u, v, [text], color, size, 'Joint restraint', text,
                            fill={'on': CELL_ON, 'check': CELL_CHECK, 'off': CELL_OFF}[st]))
        marked_pages.add(pg)
        for f in group:
            d = detail.get(f['id']) if f.get('include') else None
            if d is not None:
                t = sheet_rows[pg].setdefault(f['line'], dict(mj=0, pj=0, lf=0.0, n=0, rgb=None))
                t['mj'] += d['mj']
                t['pj'] += d['bell']
                t['n'] += int(f.get('qty') or 1)
    # a small totals box on each sheet, in its emptiest spot
    for pg, by_line in sorted(sheet_rows.items()):
        if not by_line:
            continue
        page = writer.pages[nsum + pg]
        geom = PageGeom(page)
        rows = []
        for line in vocab.LINE_TYPES:
            t = by_line.get(line)
            if not t:
                continue
            txt = f"{line}: {t['n']} fittings, {t['mj']} MJ"
            if t['lf']:
                txt += f", {t['pj']} pipe jts, {t['lf']:,.0f} LF restrained"
            elif t['pj']:
                txt += f", {t['pj']} pipe jts"
            rows.append((t['rgb'], txt))
        size = 9.0
        w = max([len('JOINT RESTRAINT - THIS SHEET') * (size + 1) * 0.62] +
                [len(t) * size * 0.55 + 22 for _, t in rows] + [300]) + 12
        h = size * 1.55 * (len(rows) + 1) + size * 1.55 * 1.2 + 10
        try:
            u, v = empty_spot(pdoc, pg, w + 16, h + 16, taken.get(pg, []))
        except Exception:
            u, v = 40, 40
        add_sheet_box(writer, page, geom, u + 8, v + 8, rows, size)
        marked_pages.add(pg)
    pdoc.close()
    # the table(s) on the details sheet
    for t in tables:
        page = writer.pages[nsum + t['page']]
        geom = PageGeom(page)
        x0, y0, x1, y1 = t['bbox']
        sid = t['material'] or 'Unspecified'
        used = [l for l, cfg in settings.get('lines', {}).items() if cfg.get('set') == sid]
        s = sets.get(sid)
        if used:
            lines = [f"RESTRAINT TABLE USED: {s['name'] if s else sid}", 'for ' + ', '.join(used)]
            edits = (s or {}).get('edits') or []
            if edits:
                lines.append(f"EDITED IN THE TOOL ({len(edits)} cell{'s' if len(edits) > 1 else ''}): " + '; '.join(edits)[:90])
            col = ORANGE if edits else GREEN
        else:
            lines = [f"Table read ({s['name'] if s else sid}), not used for any line"]
            col = GRAY
        top = y0 - (4 if t.get('source') == 'ocr' else 34)
        tbox = (x0 - 6, top, x1 + 6, y1 + 6)
        add_box(writer, page, geom, tbox, col, 'Joint restraint - table', '\n'.join(lines), dashed=not used, width=2.5)
        tk = taken.setdefault(t['page'], [])
        tk.append(tbox)
        w, h = _label_size(lines, 11)
        u, v = place_label(tbox, w, h, tk, geom)
        tk.append(add_label(writer, page, geom, u, v, lines, col, 11, 'Joint restraint - table', '\n'.join(lines),
                            fill=(0.93, 0.98, 0.94) if col == GREEN else (1, 1, 0.92)))
        marked_pages.add(t['page'])
    # bookmarks
    writer.add_outline_item('Joint restraint summary', 0)
    for i in sorted(marked_pages):
        sh = sheets.get(i) or sheets.get(str(i + 1)) or ''
        n = sum(1 for f in fits if f['page'] == i)
        tag = 'restraint table' if any(t['page'] == i for t in tables) else f"{n} callout{'s' if n != 1 else ''}"
        writer.add_outline_item(f"{sh or 'Page ' + str(i + 1)} ({tag})", nsum + i)
    writer.page_mode = '/UseOutlines'
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()
