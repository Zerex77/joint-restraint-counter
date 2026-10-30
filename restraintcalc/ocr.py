"""Reading tables whose text is drawn as CAD linework (AutoCAD SHX fonts plotted to PDF).

1. find table grids in a 150 dpi image of the sheet (long horizontal + vertical strokes)
2. sort them by their top rows, read with one OCR call per sheet:
   restrained joint tables and structure / fitting schedules are kept, the rest skipped
3. read the kept tables cell by cell at 300 dpi: each cell is cropped inside its borders,
   cells are stacked into one image (one per line) and read in a single OCR call;
   number columns get a second, digits-only pass; tall / multi-line headers are read on
   their own, turned if the text is vertical; cross-hatched (not applicable) cells are blank.
Uses Tesseract (bundled with the Windows exe).
"""
import csv
import io
import os
import re
import shutil
import subprocess
import sys

import cv2
import numpy as np

from .pdftext import PDFIUM_LOCK

FIND_DPI = 150
READ_DPI = 300


# ------------------------------------------------------------ tesseract

def _tess_paths():
    base = getattr(sys, '_MEIPASS', None)
    cands = []
    if base:
        cands.append(os.path.join(base, 'tesseract', 'tesseract.exe'))
    here = os.path.dirname(os.path.abspath(__file__))
    cands += [os.path.join(here, 'tesseract', 'tesseract.exe'),
              r'C:\Program Files\Tesseract-OCR\tesseract.exe', r'C:\Program Files (x86)\Tesseract-OCR\tesseract.exe']
    for c in cands:
        if os.path.exists(c):
            return c
    return shutil.which('tesseract')


TESS = _tess_paths()
LOG = []           # problems worth showing on the page


def available():
    return bool(TESS)


def self_test():
    """Run the OCR engine once on a tiny image. Returns '' if it works, else what went wrong."""
    if not TESS:
        return 'The OCR engine (Tesseract) was not found.'
    img = np.full((60, 220), 255, np.uint8)
    cv2.putText(img, '45 BEND', (8, 44), cv2.FONT_HERSHEY_SIMPLEX, 1.1, 0, 2)
    try:
        out = ' '.join(r['text'] for r in tsv(img, 7))
    except Exception as e:
        return f'The OCR engine could not start ({e}). Antivirus or IT policy may be blocking it.'
    if 'BEND' not in out.upper() and '45' not in out:
        return 'The OCR engine ran but returned nothing. ' + (LOG[-1] if LOG else '')
    return ''


def _env():
    env = dict(os.environ)
    if TESS and TESS.lower().endswith('.exe'):
        td = os.path.join(os.path.dirname(TESS), 'tessdata')
        if os.path.isdir(td):
            env['TESSDATA_PREFIX'] = td
    env['OMP_THREAD_LIMIT'] = '1'
    return env


def tsv(img, psm, wl=None):
    ok, buf = cv2.imencode('.png', img)
    args = [TESS, 'stdin', 'stdout', '--psm', str(psm)]
    if wl:
        args += ['-c', 'tessedit_char_whitelist=' + wl]
    flags = 0x08000000 if os.name == 'nt' else 0          # CREATE_NO_WINDOW
    try:
        p = subprocess.run(args + ['tsv'], input=buf.tobytes(), capture_output=True, env=_env(),
                           creationflags=flags, timeout=90)
    except subprocess.TimeoutExpired:
        LOG.append('OCR timed out on one table (skipped)')
        return []
    except OSError as e:
        LOG.append(f'OCR engine could not run: {e}')
        raise
    if p.returncode != 0 and not p.stdout:
        LOG.append('OCR engine error: ' + p.stderr.decode('utf-8', 'replace')[-300:])
    rows = csv.DictReader(io.StringIO(p.stdout.decode('utf-8', 'replace')), delimiter='\t', quoting=csv.QUOTE_NONE)
    return [r for r in rows if (r.get('text') or '').strip()]


# ------------------------------------------------------------ images

def render(doc, pg, dpi, box=None):
    """grayscale image of a page (or a box x0,y0,x1,y1 in displayed points).
    PDFium isn't thread-safe: the page and bitmap are opened, copied out and closed
    while holding the lock, so no PDFium cleanup ever runs on another thread."""
    with PDFIUM_LOCK:
        page = doc[pg]
        bm = None
        try:
            W, H = page.get_size()
            rot = page.get_rotation() % 360
            if box is None or rot:
                bm = page.render(scale=dpi / 72, grayscale=True)
                img = np.array(bm.to_pil().convert('L'), copy=True)
                if box is not None:
                    s = dpi / 72
                    x0, y0, x1, y1 = box
                    img = img[max(0, int(y0 * s)):int(y1 * s), max(0, int(x0 * s)):int(x1 * s)].copy()
                return img
            x0, y0, x1, y1 = box
            x0, y0, x1, y1 = max(0, x0), max(0, y0), min(W, x1), min(H, y1)
            bm = page.render(scale=dpi / 72, grayscale=True, crop=(x0, H - y1, W - x1, y0))
            return np.array(bm.to_pil().convert('L'), copy=True)
        finally:
            if bm is not None:
                bm.close()
            page.close()


def _cluster(idx, gap=3):
    if len(idx) == 0:
        return []
    g = [[idx[0]]]
    for i in idx[1:]:
        if i - g[-1][-1] > gap:
            g.append([])
        g[-1].append(i)
    return [int(np.mean(a)) for a in g]


def find_grids(gray, dpi=FIND_DPI):
    """Table grids -> [dict(bbox=(x0,y0,x1,y1) px, xs=[...], ys=[...])]"""
    bw = (gray < 160).astype(np.uint8) * 255
    k = max(8, int(dpi * 0.25))
    h = cv2.morphologyEx(bw, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (k, 1)))
    v = cv2.morphologyEx(bw, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, k)))
    grid = cv2.dilate(cv2.bitwise_or(h, v), np.ones((3, 3), np.uint8))
    n, lab, stats, _ = cv2.connectedComponentsWithStats(grid, 8)
    out = []
    for i in range(1, n):
        x, y, w, hh, a = stats[i]
        if w < dpi * 0.8 or hh < dpi * 0.4:
            continue
        hs = h[y:y + hh, x:x + w]
        vs = v[y:y + hh, x:x + w]
        ys = _cluster(np.where(hs.sum(1) / 255 > 0.25 * w)[0])
        xs = _cluster(np.where(vs.sum(0) / 255 > 0.25 * hh)[0])
        if len(ys) < 4 or len(xs) < 2:
            continue
        if np.median(np.diff(ys)) > dpi * 0.6:
            continue
        out.append(dict(bbox=(int(x), int(y), int(x + w), int(y + hh)),
                        xs=[int(x + c) for c in xs], ys=[int(y + r) for r in ys]))
    # drop frames: a grid holding another grid (panel borders, double-line table frames),
    # and anything over a third of the sheet (title blocks, sheet borders, note columns)
    H, W = gray.shape
    keep = []
    for g in out:
        x0, y0, x1, y1 = g['bbox']
        if (x1 - x0) * (y1 - y0) > 0.33 * W * H or (x1 - x0) > 0.6 * W:
            continue
        inside = [o for o in out if o is not g and o['bbox'][0] >= x0 - 2 and o['bbox'][2] <= x1 + 2
                  and o['bbox'][1] >= y0 - 2 and o['bbox'][3] <= y1 + 2]
        if inside:
            continue
        keep.append(g)
    return keep


# ------------------------------------------------------------ OCR helpers

VOCAB = {'TABLE', 'RESTRAINT', 'RESTRAINED', 'JOINT', 'MINIMUM', 'LENGTH', 'EACH', 'SIDE', 'FITTINGS', 'FITTING',
         'FEET', 'ELBOWS', 'BENDS', 'BEND', 'VERTICAL', 'HORIZONTAL', 'PLUG', 'CAP', 'VALVE', 'VALVES', 'DEAD', 'END',
         'TEE', 'TEES', 'BRANCH', 'RUN', 'REDUCER', 'REDUCERS', 'REDUCED', 'PIPE', 'SIZE', 'NOM', 'DEG', 'ONLY',
         'STATION', 'TYPE', 'OFFSET', 'SCHEDULE', 'STRUCTURE', 'WATER', 'FORCEMAIN', 'FORCE', 'MAIN', 'REUSE', 'IN',
         'DESCRIPTION', 'NO', 'SIDE', 'RECLAIMED', 'SEWER'}


def word_score(t):
    ws = re.findall(r'[A-Za-z]{2,}', t or '')
    return sum(len(w) + (6 if w.upper() in VOCAB else 0) for w in ws) - \
        0.5 * len(re.findall(r'[^\w\s().,*/"\'°+-]', t or ''))


def text_lines(c):
    prof = (c < 128).sum(1) > 0
    bands, inb = 0, False
    for v in prof:
        if v and not inb:
            bands += 1
        inb = v
    return max(1, bands)


def stitch_ocr(crops, wl=None, h=44):
    """OCR many small crops in one call, one per line; returns the text of each."""
    if not crops:
        return []
    gap = 36
    norm = []
    for c in crops:
        n = text_lines(c)
        sc = (h * n * 1.25 if n > 1 else h) / max(c.shape[0], 1)
        sc = min(sc, 6.0)
        norm.append(cv2.resize(c, (max(1, int(c.shape[1] * sc)), max(1, int(c.shape[0] * sc))),
                               interpolation=cv2.INTER_CUBIC))
    W = max(c.shape[1] for c in norm) + 2 * gap
    H = sum(c.shape[0] + gap for c in norm) + gap
    canvas = np.full((H, W), 255, np.uint8)
    ys, y = [], gap
    for c in norm:
        canvas[y:y + c.shape[0], gap:gap + c.shape[1]] = c
        ys.append((y, y + c.shape[0]))
        y += c.shape[0] + gap
    out = [[] for _ in crops]
    for r in tsv(canvas, 6, wl):
        cy = int(r['top']) + int(r['height']) / 2
        k = next((i for i, (a, b) in enumerate(ys) if a - gap / 2 <= cy <= b + gap / 2), None)
        if k is not None:
            out[k].append((int(r['left']), r['text'].strip()))
    return [' '.join(t for _, t in sorted(o)) for o in out]


def _block_ocr(crop):
    n = text_lines(crop)
    sc = min(6.0, 40 * n * 1.3 / max(crop.shape[0], 1))
    big = cv2.resize(crop, (int(crop.shape[1] * sc), int(crop.shape[0] * sc)), interpolation=cv2.INTER_CUBIC)
    big = cv2.copyMakeBorder(big, 20, 20, 20, 20, cv2.BORDER_CONSTANT, value=255)
    return ' '.join(r['text'].strip() for r in tsv(big, 6))


# ------------------------------------------------------------ reading one grid

def _grid_px(g, box_pt, dpi):
    s = 72 / FIND_DPI
    f = lambda v, o: int(round((v * s - o) * dpi / 72))
    return [f(x, box_pt[0]) for x in g['xs']], [f(y, box_pt[1]) for y in g['ys']]


def grid_box_pt(g, pad=4):
    s = 72 / FIND_DPI
    x0, y0, x1, y1 = g['bbox']
    return ((x0 - pad) * s, (y0 - pad) * s, (x1 + pad) * s, (y1 + pad) * s)


def _cells(img, xs, ys, dpi, rows=None):
    bw = (img < 150).astype(np.uint8) * 255
    L = int(dpi * 0.1)
    hm = cv2.morphologyEx(bw, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (L, 1)))
    vm = cv2.morphologyEx(bw, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, L)))
    nr, nc = len(ys) - 1, len(xs) - 1
    par = list(range(nr * nc))

    def fnd(a):
        while par[a] != a:
            par[a] = par[par[a]]
            a = par[a]
        return a

    def present(mask, x0, y0, x1, y1, axis):
        seg = mask[max(0, y0):max(0, y1) + 1, max(0, x0):max(0, x1) + 1]
        if seg.size == 0:
            return False
        return (seg.max(axis=axis) > 0).mean() >= 0.5
    for i in range(nr):
        for j in range(nc - 1):
            x = xs[j + 1]
            if not present(vm, x - 3, ys[i] + 3, x + 3, ys[i + 1] - 3, 1):
                par[fnd(i * nc + j + 1)] = fnd(i * nc + j)
    for i in range(nr - 1):
        for j in range(nc):
            y = ys[i + 1]
            if not present(hm, xs[j] + 3, y - 3, xs[j + 1] - 3, y + 3, 0):
                par[fnd((i + 1) * nc + j)] = fnd(i * nc + j)
    groups = {}
    for i in range(nr):
        for j in range(nc):
            groups.setdefault(fnd(i * nc + j), []).append((i, j))
    cells = []
    for mem in groups.values():
        i0, j0 = min(m[0] for m in mem), min(m[1] for m in mem)
        i1, j1 = max(m[0] for m in mem), max(m[1] for m in mem)
        if rows is not None and i0 not in rows:
            continue
        x0, x1, y0, y1 = xs[j0], xs[j1 + 1], ys[i0], ys[i1 + 1]
        sub = bw[y0 + 2:y1 - 2, x0 + 2:x1 - 2]
        for _ in range(int(dpi * 0.04)):
            if sub.shape[0] < 6 or sub.shape[1] < 6:
                break
            ch = False
            if (sub[0] > 0).mean() > 0.45:
                sub, ch = sub[1:], True
            if (sub[-1] > 0).mean() > 0.45:
                sub, ch = sub[:-1], True
            if (sub[:, 0] > 0).mean() > 0.45:
                sub, ch = sub[:, 1:], True
            if (sub[:, -1] > 0).mean() > 0.45:
                sub, ch = sub[:, :-1], True
            if not ch:
                break
        if sub.shape[0] > 8 and sub.shape[1] > 8:
            sub = sub[2:-2, 2:-2]
        cell = dict(r=i0, c=j0, r1=i1, c1=j1, box=(x0, y0, x1, y1), crop=None, hatch=False, rot=False, text='')
        pts = cv2.findNonZero(sub) if sub.size else None
        if pts is not None and len(pts) > 6:
            cx, cy, cw, chh = cv2.boundingRect(pts)
            dens = len(pts) / max(sub.size, 1)
            if cw > 0.85 * sub.shape[1] and chh > 0.8 * sub.shape[0] and dens > 0.05 and i0 == i1 and j0 == j1:
                cell['hatch'] = True                         # cross-hatched: not applicable
            else:
                crop = 255 - sub[cy:cy + chh, cx:cx + cw]
                cell['crop'] = cv2.copyMakeBorder(crop, 6, 6, 6, 6, cv2.BORDER_CONSTANT, value=255)
        cells.append(cell)
    return cells, nr, nc


def read_grid(doc, pg, g, dpi=READ_DPI):
    """Read every cell. Returns rows of text; a merged cell's text is in its top-left cell,
    None to its right (horizontal merge) and '' below it (vertical merge)."""
    box = grid_box_pt(g)
    img = render(doc, pg, dpi, box)
    xs, ys = _grid_px(g, box, dpi)
    cells, nr, nc = _cells(img, xs, ys, dpi)
    todo = [c for c in cells if c['crop'] is not None]
    for c, t in zip(todo, stitch_ocr([c['crop'] for c in todo])):
        c['text'] = t
    for c in todo:
        cr = c['crop']
        tall = cr.shape[0] > 2.2 * cr.shape[1] and cr.shape[0] > 60
        if tall:                                               # vertical text: try it turned both ways
            opts = [c['text'], _block_ocr(cv2.rotate(cr, cv2.ROTATE_90_CLOCKWISE)),
                    _block_ocr(cv2.rotate(cr, cv2.ROTATE_90_COUNTERCLOCKWISE))]
            c['text'] = max(opts, key=word_score)
        elif text_lines(cr) > 1:                               # titles, 2-line headers
            t = _block_ocr(cr)
            if word_score(t) >= word_score(c['text']):
                c['text'] = t
    # number columns: second pass with digits only
    alpha = lambda t: sum(ch.isalpha() for ch in re.sub(r'[OolI]', '0', t or ''))
    bycol = {}
    for c in todo:
        if c['r'] == c['r1'] and c['c'] == c['c1']:
            bycol.setdefault(c['c'], []).append(c)
    num = []
    for col, cs in bycol.items():
        numeric = [c for c in cs if alpha(c['text']) == 0]
        if len(numeric) >= 0.7 * len(cs):
            num += numeric
    for c, t in zip(num, stitch_ocr([c['crop'] for c in num], wl='0123456789.+')):
        c['alt'] = c['text']
        c['text'] = t or c['text']
    grid = [[None] * nc for _ in range(nr)]
    alts = [[None] * nc for _ in range(nr)]
    for c in cells:
        for i in range(c['r'], c['r1'] + 1):
            for j in range(c['c'], c['c1'] + 1):
                grid[i][j] = None if i == c['r'] else ''
        grid[c['r']][c['c']] = '' if c['hatch'] else (c['text'] or '')
        alts[c['r']][c['c']] = c.get('alt')
    s = 72 / dpi
    row_boxes = [(box[0] + xs[0] * s, box[1] + ys[i] * s, box[0] + xs[-1] * s, box[1] + ys[i + 1] * s)
                 for i in range(nr)]
    return dict(rows=grid, alts=alts, row_boxes=row_boxes, bbox=box)


def classify_titles(doc, pg, grids):
    """Text of the top rows of each grid (title + column headings), one OCR call per sheet."""
    crops = []
    for g in grids:
        box = grid_box_pt(g)
        ys = g['ys']
        top = ys[min(len(ys) - 1, 3)]
        s = 72 / FIND_DPI
        sub = (box[0], box[1], box[2], min(box[3], top * s + 2, box[1] + 90))
        img = render(doc, pg, 200, sub)
        bw = (img < 150).astype(np.uint8) * 255
        # wipe the grid lines so the crop reads as plain text lines
        L = int(200 * 0.25)
        lines = cv2.bitwise_or(
            cv2.morphologyEx(bw, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (L, 1))),
            cv2.morphologyEx(bw, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, L))))
        img = img.copy()
        img[cv2.dilate(lines, np.ones((3, 3), np.uint8)) > 0] = 255
        crops.append(img)
    out = []
    gap = 40
    if not crops:
        return out
    W = max(c.shape[1] for c in crops) + 2 * gap
    H = sum(c.shape[0] + gap for c in crops) + gap
    canvas = np.full((H, W), 255, np.uint8)
    ys, y = [], gap
    for c in crops:
        canvas[y:y + c.shape[0], gap:gap + c.shape[1]] = c
        ys.append((y, y + c.shape[0]))
        y += c.shape[0] + gap
    texts = [[] for _ in crops]
    for r in tsv(canvas, 11):
        cy = int(r['top']) + int(r['height']) / 2
        k = next((i for i, (a, b) in enumerate(ys) if a - gap / 2 <= cy <= b + gap / 2), None)
        if k is not None:
            texts[k].append(r['text'].strip())
    return [' '.join(t).upper() for t in texts]


def kind_of(title):
    T = title.upper()
    if re.search(r'RESTRAIN\w*\s+(?:JOINT|PIPE\s+LENGTH|LENGTH)|LENGTH\s+(?:OF\s+PIPE\s+)?TO\s+BE\s+RESTRAIN|'
                 r'RESTRAIN\w*\s+(?:TABLE|SCHEDULE)|THRUST\s+RESTRAINT\s+TABLE', T) and not re.search(r'GENERAL\s+NOTES', T):
        return 'restraint'
    if re.search(r'ELBOW|BEND', T) and re.search(r'PLUG|VALVE|TEE|DEAD', T) and re.search(r'SIZE|NOM|PIPE', T):
        return 'restraint'
    if re.search(r'SCHEDULE|TABLE', T) and re.search(r'STRUCTURE|FITTING|VALVE', T) and \
            re.search(r'STATION|STA\b|TYPE|DESCRIPTION', T) and not re.search(r'DRAINAGE|STORM|INLET', T):
        return 'schedule'
    if re.search(r'\bTYPE\b|DESCRIPTION', T) and re.search(r'STATION', T) and \
            re.search(r'WATER|FORCE|REUSE|RECLAIM|\bFM\b|\bWM\b|\bRW\b', T) and not re.search(r'DRAINAGE|STORM', T):
        return 'schedule'
    return None


def read_notes(doc, pg, bbox_pt):
    """Text just under a table (its notes)."""
    x0, y0, x1, y1 = bbox_pt
    img = render(doc, pg, READ_DPI, (x0 - 30, y1, x1 + 120, y1 + 230))
    return ' '.join(r['text'].strip() for r in tsv(img, 6)).upper()


def _words_in(words, box):
    x0, y0, x1, y1 = box
    return [w for w in words if x0 <= w.cx <= x1 and y0 <= w.cy <= y1]


def _text_of(words):
    ws = sorted(words, key=lambda w: (round(w.cy / max(w.size, 1)), w.cx))
    return ' '.join(w.t for w in ws)


def scan_page(doc, pg, words=()):
    """-> list of dict(kind, title, grid, text) for tables worth reading on a sheet. Tables with
    real PDF text are classified from that text; ones drawn as linework with OCR."""
    gray = render(doc, pg, FIND_DPI)
    grids = find_grids(gray)
    if not grids:
        return []
    s = 72 / FIND_DPI
    texty, drawn = [], []
    for g in grids:
        inside = _words_in(words, grid_box_pt(g))
        (texty if len(inside) >= 8 else drawn).append((g, inside))
    out = []
    for g, inside in texty:
        top = g['ys'][min(len(g['ys']) - 1, 3)] * s + 2
        t = _text_of([w for w in inside if w.cy <= top]).upper()
        k = kind_of(t)
        if k:
            out.append(dict(kind=k, title=t, grid=g, text=True))
    if drawn and available():
        titles = classify_titles(doc, pg, [g for g, _ in drawn])
        for (g, _), t in zip(drawn, titles):
            k = kind_of(t)
            if k:
                out.append(dict(kind=k, title=t, grid=g, text=False))
    return out


def grid_from_words(doc, pg, g, words):
    """Same as read_grid, but the cell text comes from the PDF's own text."""
    box = grid_box_pt(g)
    dpi = 150
    img = render(doc, pg, dpi, box)
    xs, ys = _grid_px(g, box, dpi)
    cells, nr, nc = _cells(img, xs, ys, dpi)
    s = 72 / dpi
    grid = [[None] * nc for _ in range(nr)]
    for c in cells:
        x0, y0, x1, y1 = c['box']
        cb = (box[0] + x0 * s, box[1] + y0 * s, box[0] + x1 * s, box[1] + y1 * s)
        for i in range(c['r'], c['r1'] + 1):
            for j in range(c['c'], c['c1'] + 1):
                grid[i][j] = None if i == c['r'] else ''
        grid[c['r']][c['c']] = '' if c['hatch'] else _text_of(_words_in(words, cb))
    row_boxes = [(box[0] + xs[0] * s, box[1] + ys[i] * s, box[0] + xs[-1] * s, box[1] + ys[i + 1] * s)
                 for i in range(nr)]
    return dict(rows=grid, alts=None, row_boxes=row_boxes, bbox=box)
