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
    # restrained lengths along the drawn pipes
    zone_note = None
    if pipe_info and pipe_info.get('pages') and pipe_info.get('pt_per_ft'):
        from . import pipes as P
        lines_lbl = {}
        for i, info in pipe_info['pages'].items():
            if not info:
                continue
            cover, marks = P.zones(info, fits, i, pipe_info['pt_per_ft'], sets, settings)
            page = writer.pages[nsum + i]
            for rgb, segs in cover.items():
                col = tuple(v / 255 for v in rgb)
                line = info.get('line_of', {}).get(rgb, 'utility line')
                add_ink(writer, page, segs, col, 9.0, 0.38, f'Joint restraint - restrained pipe ({line})',
                        f'Restrained pipe on the {line}: every pipe joint inside the shaded length is restrained '
                        f'(restrained length from the table, drawn at 1" = {pipe_info["ft_per_in"]}\').')
            for fid, rgb, pt in marks:
                f = next(x for x in fits if x['id'] == fid)
                d = detail.get(fid)
                add_dot(writer, page, pt, tuple(v / 255 for v in rgb), f"#{fid}",
                        f"#{fid} {_size_txt(f)} {vocab.FIT_LABEL.get(f['kind'], f['kind'])}" +
                        (f": {d['legs']}" if d else ''))
            if cover:
                marked_pages.add(i)
        zone_note = pipe_info
    # one box + one label per callout block (a block can hold several fittings: TEE W/ GATE VALVE)
    blocks = {}
    for f in fits:
        if f.get('bbox'):
            blocks.setdefault((f['page'], tuple(round(v, 1) for v in f['bbox'])), []).append(f)
    taken = {}
    for (pg, bb), group in blocks.items():
        taken.setdefault(pg, []).append((bb[0] - 3, bb[1] - 3, bb[2] + 3, bb[3] + 3))
    note_shared = False
    for (pg, bb), group in sorted(blocks.items(), key=lambda kv: (kv[0][0], kv[0][1][1], kv[0][1][0])):
        page = writer.pages[nsum + pg]
        geom = PageGeom(page)
        if all(f.get('source') == 'schedule' for f in group):
            _schedule_row(writer, page, geom, bb, group, detail, shared_ids, taken[pg])
            marked_pages.add(pg)
            continue
        lines, any_on, any_check = [], False, False
        for f in group:
            d = detail.get(f['id']) if f.get('include') else None
            sh = f['id'] in shared_ids and d is not None
            note_shared |= sh
            l, on, chk = fitting_label(f, d, sh)
            lines += l
            any_on |= on
            any_check |= chk and on
        color = (ORANGE if any_check else BLUE) if any_on else GRAY
        subject = 'Joint restraint' if any_on else 'Joint restraint - not counted'
        pad = 3
        box = (bb[0] - pad, bb[1] - pad, bb[2] + pad, bb[3] + pad)
        add_box(writer, page, geom, box, color, subject, '\n'.join(lines), dashed=not any_on,
                width=2.0 if any_on else 1.5)
        size = max(6.0, min(14.0, float(group[0].get('tsize') or 9) * 0.9))
        w, h = _label_size(lines, size)
        u, v = place_label(box, w, h, taken[pg], geom)
        r = add_label(writer, page, geom, u, v, lines, color, size, subject, '\n'.join(lines),
                      fill=(1, 1, 0.92) if any_on else (0.96, 0.96, 0.96))
        taken[pg].append(r)
        marked_pages.add(pg)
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
