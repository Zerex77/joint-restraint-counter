"""Reading text from plan PDFs: words (with rotation), lines and callout blocks.

Coordinates are PDF points with the origin at the top-left of the page as displayed,
y increasing downward (pdfplumber's convention).
"""
import collections
import math
import threading

import pdfplumber
import pypdfium2 as pdfium

PDFIUM_LOCK = threading.RLock()


class Word:
    __slots__ = ('t', 'x0', 'x1', 'y0', 'y1', 'ang', 'size', 's0', 's1', 'p', 'u')

    def __init__(self, **k):
        for a in self.__slots__:
            setattr(self, a, k.get(a))

    @property
    def cx(self):
        return (self.x0 + self.x1) / 2

    @property
    def cy(self):
        return (self.y0 + self.y1) / 2

    def __repr__(self):
        return f"Word({self.t!r} {self.cx:.0f},{self.cy:.0f} a{self.ang})"


def build_words(chars):
    """Group characters into words, handling rotated text."""
    items = []
    for c in chars:
        txt = c.get('text', '')
        if not txt or (not txt.strip() and txt != ' '):
            continue
        a, b = c['matrix'][0], c['matrix'][1]
        n = math.hypot(a, b)
        if n == 0:
            continue
        u = (a / n, -b / n)
        ang = int(round(math.degrees(math.atan2(u[1], u[0])))) % 360
        corners = [(c['x0'], c['top']), (c['x1'], c['top']), (c['x0'], c['bottom']), (c['x1'], c['bottom'])]
        ss = [x * u[0] + y * u[1] for x, y in corners]
        v = (-u[1], u[0])
        ps = [x * v[0] + y * v[1] for x, y in corners]
        size = max(ps) - min(ps) if abs(u[0]) < 0.99 and abs(u[1]) < 0.99 else (
            (c['bottom'] - c['top']) if abs(u[0]) > 0.5 else (c['x1'] - c['x0']))
        items.append(dict(t=txt, c=c, u=u, ang=ang, s0=min(ss), s1=max(ss),
                          p=(min(ps) + max(ps)) / 2, size=max(size, 1.0)))
    groups = collections.defaultdict(list)
    for it in items:
        groups[it['ang']].append(it)
    out = []
    for ang, its in groups.items():
        its.sort(key=lambda i: i['p'])
        lines, cur = [], []
        for it in its:
            if cur and it['p'] - cur[-1]['p'] > 0.3 * it['size']:
                lines.append(cur)
                cur = []
            cur.append(it)
        if cur:
            lines.append(cur)
        for ln in lines:
            ln.sort(key=lambda i: i['s0'])
            w = []
            for it in ln:
                if it['t'] == ' ':
                    if w:
                        out.append(_mkword(w))
                    w = []
                    continue
                if w and it['s0'] - w[-1]['s1'] > 0.25 * it['size']:
                    out.append(_mkword(w))
                    w = []
                w.append(it)
            if w:
                out.append(_mkword(w))
    return [w for w in out if w.t.strip()]


def _mkword(its):
    cs = [i['c'] for i in its]
    return Word(t=''.join(i['t'] for i in its).strip(),
                x0=min(c['x0'] for c in cs), x1=max(c['x1'] for c in cs),
                y0=min(c['top'] for c in cs), y1=max(c['bottom'] for c in cs),
                ang=its[0]['ang'], size=sorted(i['size'] for i in its)[len(its) // 2],
                s0=its[0]['s0'], s1=its[-1]['s1'], p=sum(i['p'] for i in its) / len(its), u=its[0]['u'])


def pdfium_words(page, nobj=None, idx=None):
    """Words on a page as displayed (top-left origin, page rotation applied)."""
    import pypdfium2.raw as R
    rot = page.get_rotation() % 360
    mx0, my0, mx1, my1 = page.get_mediabox()
    W, H = mx1 - mx0, my1 - my0
    if nobj is not None:
        nobj[idx] = R.FPDFPage_CountObjects(page.raw)

    def pt(X, Y):
        X, Y = X - mx0, Y - my0
        if rot == 0:
            return X, H - Y
        if rot == 90:
            return Y, X
        if rot == 180:
            return W - X, Y
        return H - Y, W - X

    def vec(dx, dy):
        if rot == 0:
            return dx, -dy
        if rot == 90:
            return dy, dx
        if rot == 180:
            return -dx, dy
        return -dy, -dx

    tp = page.get_textpage()
    n = tp.count_chars()
    out, cur = [], []

    def flush():
        if cur:
            w = _mk_word(cur)
            if w.t.strip():
                out.append(w)
        cur.clear()
    for k in range(n):
        code = R.FPDFText_GetUnicode(tp.raw, k)
        ch = chr(code) if code else ''
        if not ch or ch.isspace() or code in (0xFFFE, 0xFFFF):
            flush()
            continue
        l, b, r, t = tp.get_charbox(k, loose=True)
        if r - l <= 0 and t - b <= 0:
            continue
        th = R.FPDFText_GetCharAngle(tp.raw, k)
        if th < 0:
            th = 0.0
        ux, uy = vec(math.cos(th), -math.sin(th))
        ang = int(round(math.degrees(math.atan2(uy, ux)))) % 360
        corners = [pt(l, b), pt(r, b), pt(l, t), pt(r, t)]
        xs, ys = [c[0] for c in corners], [c[1] for c in corners]
        ss = [x * ux + y * uy for x, y in corners]
        ps = [-x * uy + y * ux for x, y in corners]
        it = dict(t=ch, x0=min(xs), x1=max(xs), y0=min(ys), y1=max(ys), u=(ux, uy), ang=ang,
                  s0=min(ss), s1=max(ss), p=(min(ps) + max(ps)) / 2, size=max(max(ps) - min(ps), 1.0))
        if cur:
            pv = cur[-1]
            if abs(((ang - pv['ang']) + 180) % 360 - 180) > 2 or abs(it['p'] - pv['p']) > 0.45 * it['size'] \
                    or it['s0'] - pv['s1'] > 0.6 * it['size'] or it['s1'] < pv['s0'] - 0.2 * it['size']:
                flush()
        cur.append(it)
    flush()
    tp.close()
    try:
        out += annot_words(page, pt, len(out))
    except Exception:
        pass
    return out


def _annot_str(R, annot, key):
    import ctypes
    n = R.FPDFAnnot_GetStringValue(annot, key, None, 0)
    if n <= 2:
        return ''
    buf = ctypes.create_string_buffer(n)
    R.FPDFAnnot_GetStringValue(annot, key, ctypes.cast(buf, ctypes.POINTER(R.FPDF_WCHAR)), n)
    return buf.raw[:n - 2].decode('utf-16-le', 'replace')


def annot_words(page, pt, real_words):
    """Text kept in PDF comments. AutoCAD plots SHX-font text as linework and puts the
    real text in hidden 'AutoCAD SHX Text' comments; Bluebeam/Acrobat OCR does similar.
    Each comment holds one string and its box; words are spaced along the box."""
    import pypdfium2.raw as R
    out = []
    n = R.FPDFPage_GetAnnotCount(page.raw)
    for i in range(n):
        a = R.FPDFPage_GetAnnot(page.raw, i)
        if not a:
            continue
        try:
            txt = _annot_str(R, a, b'Contents').strip()
            if not txt or '\n' in txt and len(txt) > 200:
                continue
            subj = (_annot_str(R, a, b'Subj') + ' ' + _annot_str(R, a, b'T')).upper()
            if 'JOINT RESTRAINT COUNTER' in subj:
                continue                      # our own markups
            if 'SHX' not in subj and real_words >= 40:
                continue                      # ordinary review comments on a page with real text
            rc = R.FS_RECTF()
            if not R.FPDFAnnot_GetRect(a, rc):
                continue
            l, b, r, t = rc.left, rc.bottom, rc.right, rc.top
        finally:
            R.FPDFPage_CloseAnnot(a)
        corners = [pt(l, b), pt(r, b), pt(l, t), pt(r, t)]
        xs, ys = [c[0] for c in corners], [c[1] for c in corners]
        x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
        w, h = x1 - x0, y1 - y0
        txt = ' '.join(txt.split())
        nch = max(len(txt), 1)
        vertical = h > w * 1.15 and nch > 1
        if vertical:       # CAD vertical text reads bottom to top
            ux, uy, ang, size, length = 0.0, -1.0, 270, w, h
        else:
            ux, uy, ang, size, length = 1.0, 0.0, 0, h, w
        pos = 0
        for word in txt.split(' '):
            a0, a1 = pos / nch, (pos + len(word)) / nch
            pos += len(word) + 1
            if not word:
                continue
            if vertical:
                wy1, wy0 = y1 - a0 * length, y1 - a1 * length
                box = (x0, wy0, x1, wy1)
            else:
                box = (x0 + a0 * length, y0, x0 + a1 * length, y1)
            bx0, by0, bx1, by1 = box
            cs = [(bx0, by0), (bx1, by0), (bx0, by1), (bx1, by1)]
            ss = [x * ux + y * uy for x, y in cs]
            ps = [-x * uy + y * ux for x, y in cs]
            out.append(Word(t=word, x0=bx0, x1=bx1, y0=by0, y1=by1, ang=ang, size=max(size * 0.8, 1.0),
                            s0=min(ss), s1=max(ss), p=(min(ps) + max(ps)) / 2, u=(ux, uy)))
    return out


def _mk_word(its):
    return Word(t=''.join(i['t'] for i in its).strip(),
                x0=min(i['x0'] for i in its), x1=max(i['x1'] for i in its),
                y0=min(i['y0'] for i in its), y1=max(i['y1'] for i in its),
                ang=its[0]['ang'], size=sorted(i['size'] for i in its)[len(its) // 2],
                s0=min(i['s0'] for i in its), s1=max(i['s1'] for i in its),
                p=sum(i['p'] for i in its) / len(its), u=its[0]['u'])


class Line:
    def __init__(self, words):
        self.words = sorted(words, key=lambda w: w.s0)
        self.ang = self.words[0].ang
        self.size = sorted(w.size for w in words)[len(words) // 2]
        self.s0 = min(w.s0 for w in words)
        self.s1 = max(w.s1 for w in words)
        self.p = sum(w.p for w in words) / len(words)
        self.text = ' '.join(w.t for w in self.words)
        self.x0 = min(w.x0 for w in words)
        self.x1 = max(w.x1 for w in words)
        self.y0 = min(w.y0 for w in words)
        self.y1 = max(w.y1 for w in words)


def build_lines(words, gap=1.6):
    """Words on the same baseline that are close together along the text direction."""
    groups = collections.defaultdict(list)
    for w in words:
        groups[w.ang].append(w)
    lines = []
    for ang, ws in groups.items():
        ws.sort(key=lambda w: (round(w.p / max(0.5 * w.size, 0.5)), w.s0))
        ws.sort(key=lambda w: w.p)
        rows, cur = [], []
        for w in ws:
            if cur and abs(w.p - cur[-1].p) > 0.35 * w.size:
                rows.append(cur)
                cur = []
            cur.append(w)
        if cur:
            rows.append(cur)
        for r in rows:
            r.sort(key=lambda w: w.s0)
            seg = [r[0]]
            for w in r[1:]:
                if w.s0 - seg[-1].s1 > gap * w.size:
                    lines.append(Line(seg))
                    seg = []
                seg.append(w)
            lines.append(Line(seg))
    return lines


class Block:
    def __init__(self, lines):
        self.lines = sorted(lines, key=lambda l: l.p)
        self.ang = self.lines[0].ang
        self.text = '\n'.join(l.text for l in self.lines)
        self.x0 = min(l.x0 for l in lines)
        self.x1 = max(l.x1 for l in lines)
        self.y0 = min(l.y0 for l in lines)
        self.y1 = max(l.y1 for l in lines)

    @property
    def cx(self):
        return (self.x0 + self.x1) / 2

    @property
    def cy(self):
        return (self.y0 + self.y1) / 2


def build_blocks(lines, vgap=1.0):
    """Stack lines into callout blocks: same rotation, next line within about a line
    spacing, and overlapping along the text direction."""
    n = len(lines)
    parent = list(range(n))

    def f(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    by_ang = collections.defaultdict(list)
    for i, l in enumerate(lines):
        by_ang[l.ang].append(i)
    for ang, idx in by_ang.items():
        idx.sort(key=lambda i: lines[i].p)
        for k, i in enumerate(idx):
            a = lines[i]
            for j in idx[k + 1:]:
                b = lines[j]
                d = b.p - a.p
                if d > (1.0 + vgap) * max(a.size, b.size) + 0.5 * a.size:
                    break
                if d < 0.3 * a.size:
                    continue
                ov = min(a.s1, b.s1) - max(a.s0, b.s0)
                if ov > -0.5 * a.size and abs(a.size - b.size) < 0.35 * max(a.size, b.size):
                    ra, rb = f(i), f(j)
                    if ra != rb:
                        parent[ra] = rb
    groups = collections.defaultdict(list)
    for i in range(n):
        groups[f(i)].append(lines[i])
    return [Block(v) for v in groups.values()]


class PlanPDF:
    """An open plan set. Text is read with PDFium (fast even on sheets with hundreds of
    thousands of CAD lines); pdfplumber is only opened for the gridded-table finder."""

    def __init__(self, path):
        self.path = path
        self._pl = None
        self._words = {}
        self._nobj = {}
        self._lock = threading.RLock()
        with PDFIUM_LOCK:
            self.doc = pdfium.PdfDocument(path)
            self.npages = len(self.doc)

    @property
    def pdf(self):
        with self._lock:
            if self._pl is None:
                self._pl = pdfplumber.open(self.path)
            return self._pl

    def page(self, i):
        return self.pdf.pages[i]

    def size(self, i):
        """displayed (rotated) page size in points"""
        with PDFIUM_LOCK:
            pg = self.doc[i]
            w, h = pg.get_size()
            pg.close()
        return float(w), float(h)

    def words(self, i):
        with self._lock:
            if i not in self._words:
                with PDFIUM_LOCK:
                    pg = self.doc[i]
                    try:
                        self._words[i] = pdfium_words(pg, self._nobj, i)
                    finally:
                        pg.close()
            return self._words[i]

    def page_text_upper(self, i):
        return ' '.join(w.t for w in self.words(i)).upper()

    def has_linework_text(self, i):
        """True when a page has lots of drawing but almost no real text: AutoCAD SHX
        text exported as linework, which this tool can't read."""
        if len(self.words(i)) >= 40:
            return False
        return self._nobj.get(i, 0) > 2000

    def render(self, i, dpi=100, crop=None, box=None):
        """JPEG bytes of a page (optionally a crop box x0,y0,x1,y1 in points)."""
        import io
        with PDFIUM_LOCK:
            pg = self.doc[i]
            scale = dpi / 72.0
            bm = pg.render(scale=scale)
            img = bm.to_pil().copy()
            bm.close()
            pg.close()
        if box:
            from PIL import ImageDraw
            img = img.convert('RGB')
            d = ImageDraw.Draw(img)
            bx = [v * scale for v in box]
            pad = 4 * scale
            d.rectangle([bx[0] - pad, bx[1] - pad, bx[2] + pad, bx[3] + pad], outline=(220, 40, 40), width=max(2, int(scale)))
        if crop:
            x0, y0, x1, y1 = crop
            img = img.crop((max(0, int(x0 * scale)), max(0, int(y0 * scale)),
                            min(img.width, int(x1 * scale)), min(img.height, int(y1 * scale))))
        buf = io.BytesIO()
        img.convert('RGB').save(buf, 'JPEG', quality=85)
        return buf.getvalue()

    def close(self):
        try:
            if self._pl is not None:
                self._pl.close()
        except Exception:
            pass
        with PDFIUM_LOCK:
            try:
                self.doc.close()
            except Exception:
                pass
