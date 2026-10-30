"""Finding fittings on the drawn utility pipes, so restrained lengths can be drawn along them.

On colour-coded utility plans each line (water, reuse, force main) is drawn in its own colour:
  * the pipe itself is the heaviest stroke of that colour
  * each fitting has a tag box ([FM-11], [W-129]) with a leader running to the fitting on the pipe
Tags are read with OCR and matched to the structure schedule numbers. A pipe is kept as a
network of segments (gaps for the dashed linetype's letters are bridged), and distances are
measured along that network, so a restrained length follows the pipe around curves and into
branches. The drawing scale comes from pairs of located fittings: distance along the pipe
against the difference in their stations.
"""
import collections
import ctypes
import heapq
import math

import numpy as np

from .pdftext import PDFIUM_LOCK

GAP = 30.0          # bridge pipe linetype gaps (where the 'W' / 'FM' letters sit) up to this many points
MIN_PIECE = 18.0    # heavier strokes shorter than this are the linetype's letters, not pipe


# ------------------------------------------------------------ vector paths

def page_paths(doc, pgi):
    """[(rgb, width, [(x, y), ...])] stroked paths in PDF user space (forms included)."""
    import pypdfium2.raw as R
    out = []
    with PDFIUM_LOCK:
        page = doc[pgi]
        try:
            def walk(n, get):
                for k in range(n):
                    o = get(k)
                    t = R.FPDFPageObj_GetType(o)
                    if t == R.FPDF_PAGEOBJ_FORM:
                        walk(R.FPDFFormObj_CountObjects(o), lambda j, o=o: R.FPDFFormObj_GetObject(o, j))
                        continue
                    if t != R.FPDF_PAGEOBJ_PATH:
                        continue
                    r, g, b, a = ctypes.c_uint(), ctypes.c_uint(), ctypes.c_uint(), ctypes.c_uint()
                    if not R.FPDFPageObj_GetStrokeColor(o, r, g, b, a):
                        continue
                    rgb = (r.value, g.value, b.value)
                    if max(rgb) - min(rgb) < 40:            # black / greys: not a colour-coded line
                        continue
                    m = R.FS_MATRIX()
                    R.FPDFPageObj_GetMatrix(o, m)
                    pts = []
                    x, y = ctypes.c_float(), ctypes.c_float()
                    for i in range(R.FPDFPath_CountSegments(o)):
                        seg = R.FPDFPath_GetPathSegment(o, i)
                        R.FPDFPathSegment_GetPoint(seg, x, y)
                        pts.append((m.a * x.value + m.c * y.value + m.e, m.b * x.value + m.d * y.value + m.f))
                    w = ctypes.c_float()
                    R.FPDFPageObj_GetStrokeWidth(o, w)
                    scale = math.sqrt(abs(m.a * m.d - m.b * m.c)) or 1.0
                    out.append((rgb, round(w.value * scale, 3), pts))
            walk(R.FPDFPage_CountObjects(page.raw), lambda k: R.FPDFPage_GetObject(page.raw, k))
        finally:
            page.close()
    return out


def _plen(p):
    return sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(p, p[1:]))


def _is_letter(pts):
    """strokes of the linetype's letters (W, RW, FM) drawn at pipe weight: short and bent, or tiny"""
    L = _plen(pts)
    if L >= MIN_PIECE:
        return False
    chord = math.hypot(pts[-1][0] - pts[0][0], pts[-1][1] - pts[0][1])
    return L < 3.0 or (len(pts) >= 3 and L > 1.15 * chord)


def split_paths(paths):
    """Per colour: pipe polylines (the heaviest stroke weight carrying real length) and thin ones."""
    by = collections.defaultdict(lambda: collections.defaultdict(float))
    for rgb, w, pts in paths:
        by[rgb][w] += _plen(pts)
    pipes, thin = collections.defaultdict(list), collections.defaultdict(list)
    for rgb, wl in by.items():
        total = sum(wl.values())
        if total < 300:
            continue
        heavy = max((w for w, L in wl.items() if L > 0.15 * total), default=None)
        thinw = min(wl)
        for prgb, w, pts in paths:
            if prgb != rgb or len(pts) < 2:
                continue
            if w == heavy and heavy > thinw * 1.5:
                if not _is_letter(pts):
                    pipes[rgb].append(pts)
            elif w < (heavy or 0):
                thin[rgb].append(pts)
    return pipes, thin


# ------------------------------------------------------------ pipe network

class Network:
    def __init__(self, polys):
        self.nodes = []                    # (x, y)
        self.adj = collections.defaultdict(list)     # node -> [(node, length, seg index or -1)]
        self.segs = []                     # (node a, node b)
        self.blocks = []                   # fitting symbols drawn at pipe weight: (cx, cy)
        grid = {}

        def node(p):
            key = (round(p[0] / 0.6), round(p[1] / 0.6))
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    n = grid.get((key[0] + dx, key[1] + dy))
                    if n is not None:
                        return n
            self.nodes.append(p)
            grid[key] = len(self.nodes) - 1
            return grid[key]
        raw = []
        for p in polys:
            for a, b in zip(p, p[1:]):
                L = math.hypot(b[0] - a[0], b[1] - a[1])
                if L < 0.3:
                    continue
                na, nb = node(a), node(b)
                if na != nb:
                    raw.append((na, nb, L))
        drop = self._find_blocks(raw)
        for idx, (na, nb, L) in enumerate(raw):
            if idx in drop:
                continue
            k = len(self.segs)
            self.segs.append((na, nb))
            self.adj[na].append((nb, L, k))
            self.adj[nb].append((na, L, k))
        self._join_blocks()
        self._tee_in()
        # bridge linetype gaps: a loose end joins the next piece of pipe straight ahead of it.
        # The piece has to run the same way and sit on the same line, so the gap's letters
        # (an F's upright, an M's legs) are never mistaken for the pipe carrying on.
        ends = [n for n, v in self.adj.items() if len(v) == 1]
        P = np.array(self.nodes) if self.nodes else np.zeros((0, 2))
        for n in ends:
            if not len(P):
                break
            real = [x for x in self.adj[n] if x[2] >= 0]
            if not real:
                continue
            nb = real[0][0]
            vx, vy = P[n, 0] - P[nb, 0], P[n, 1] - P[nb, 1]
            vl = math.hypot(vx, vy) or 1
            vx, vy = vx / vl, vy / vl
            dd = np.hypot(P[:, 0] - P[n, 0], P[:, 1] - P[n, 1])
            best = None
            for m in (int(i) for i in np.nonzero(dd <= GAP)[0]):
                if m == n or any(x[0] == m for x in self.adj[n]):
                    continue
                wx, wy = P[m, 0] - P[n, 0], P[m, 1] - P[n, 1]
                along = wx * vx + wy * vy
                side = abs(-wx * vy + wy * vx)
                if along <= 0.3 or side > 2.5 + 0.08 * along:
                    continue
                mreal = [x for x in self.adj[m] if x[2] >= 0]
                if len(mreal) != 1:
                    continue          # join loose end to loose end only
                ox, oy = P[mreal[0][0], 0] - P[m, 0], P[mreal[0][0], 1] - P[m, 1]
                ol = math.hypot(ox, oy) or 1
                if (ox * vx + oy * vy) / ol < 0.85:
                    continue          # the next piece must carry on the same way
                if best is None or dd[m] < best[0]:
                    best = (dd[m], m)
            if best:
                self.adj[n].append((best[1], best[0], -1))
                self.adj[best[1]].append((n, best[0], -1))

    def _find_blocks(self, raw, short=16.0, size=28.0):
        """Fitting symbols (valve, reducer, tee blocks) drawn at pipe weight: small closed shapes
        made of short segments. Returns the raw segment indexes to leave out of the pipe."""
        par = {}

        def f(x):
            while par.setdefault(x, x) != x:
                par[x] = par[par[x]]
                x = par[x]
            return x
        shorts = [i for i, (a, b, L) in enumerate(raw) if L < short]
        for i in shorts:
            a, b, _ = raw[i]
            par[f(a)] = f(b)
        comp = collections.defaultdict(list)
        for i in shorts:
            comp[f(raw[i][0])].append(i)
        drop = set()
        for c, idx in comp.items():
            nodes = {raw[i][0] for i in idx} | {raw[i][1] for i in idx}
            if len(idx) < len(nodes) or len(idx) < 3:
                continue                      # no loop: a curve or a short straight piece of pipe
            xs = [self.nodes[n][0] for n in nodes]
            ys = [self.nodes[n][1] for n in nodes]
            if math.hypot(max(xs) - min(xs), max(ys) - min(ys)) > size:
                continue
            drop.update(idx)
            self.blocks.append(((max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2))
        return drop

    def _join_blocks(self, reach=16.0):
        """pipe ends that stopped at a fitting symbol (now removed) meet at a node in its centre,
        whatever the angle (a bend), and three or four ends meet there for a tee or cross"""
        if not self.blocks:
            return
        ends = [n for n, v in self.adj.items() if len(v) == 1]
        E = np.array([self.nodes[n] for n in ends]) if ends else np.zeros((0, 2))
        for cx, cy in self.blocks:
            if not len(E):
                break
            dd = np.hypot(E[:, 0] - cx, E[:, 1] - cy)
            near = [ends[int(i)] for i in np.nonzero(dd <= reach)[0] if len(self.adj[ends[int(i)]]) == 1]
            if len(near) < 2:
                continue
            self.nodes.append((cx, cy))
            c = len(self.nodes) - 1
            for n in near:
                w = math.hypot(self.nodes[n][0] - cx, self.nodes[n][1] - cy)
                self.adj[n].append((c, w, -1))
                self.adj[c].append((n, w, -1))

    def _split(self, k, t):
        """put a node partway along segment k; returns the node"""
        a, b = self.segs[k]
        A, B = self.nodes[a], self.nodes[b]
        L = math.hypot(B[0] - A[0], B[1] - A[1])
        p = (A[0] + t * (B[0] - A[0]), A[1] + t * (B[1] - A[1]))
        self.nodes.append(p)
        n = len(self.nodes) - 1
        self.adj[a] = [x for x in self.adj[a] if x[2] != k]
        self.adj[b] = [x for x in self.adj[b] if x[2] != k]
        self.segs[k] = (a, n)
        self.adj[a].append((n, t * L, k))
        self.adj[n].append((a, t * L, k))
        k2 = len(self.segs)
        self.segs.append((n, b))
        self.adj[n].append((b, (1 - t) * L, k2))
        self.adj[b].append((n, (1 - t) * L, k2))
        return n

    def _tee_in(self, reach=3.5):
        """a branch drawn up to the side of the main ends partway along a main segment:
        join it there so the network continues into the branch"""
        ends = [n for n, v in self.adj.items() if len(v) == 1]
        if not ends or not self.segs:
            return
        S = np.array([(self.nodes[a][0], self.nodes[a][1], self.nodes[b][0], self.nodes[b][1]) for a, b in self.segs])
        for n in ends:
            if len(self.adj[n]) != 1:
                continue
            px, py = self.nodes[n]
            dx, dy = S[:, 2] - S[:, 0], S[:, 3] - S[:, 1]
            L2 = dx * dx + dy * dy
            L2[L2 == 0] = 1e-9
            t = np.clip(((px - S[:, 0]) * dx + (py - S[:, 1]) * dy) / L2, 0, 1)
            qx, qy = S[:, 0] + t * dx, S[:, 1] + t * dy
            dd = np.hypot(px - qx, py - qy)
            own = {x[2] for x in self.adj[n]}
            order = np.argsort(dd)
            for k in order[:6]:
                k = int(k)
                if dd[k] > reach:
                    break
                if k in own or not (0.02 < t[k] < 0.98):
                    continue
                m = self._split(k, float(t[k]))
                self.adj[n].append((m, float(dd[k]), -1))
                self.adj[m].append((n, float(dd[k]), -1))
                S = np.vstack([S, [[self.nodes[self.segs[-1][0]][0], self.nodes[self.segs[-1][0]][1],
                                    self.nodes[self.segs[-1][1]][0], self.nodes[self.segs[-1][1]][1]]]])
                a, b = self.segs[k]
                S[k] = (self.nodes[a][0], self.nodes[a][1], self.nodes[b][0], self.nodes[b][1])
                break

    def _components(self):
        """length of the connected piece each node belongs to"""
        if getattr(self, '_comp', None) is not None:
            return self._comp
        comp, size = {}, collections.Counter()
        cid = 0
        for n in list(self.adj):
            if n in comp:
                continue
            st = [n]
            while st:
                x = st.pop()
                if x in comp:
                    continue
                comp[x] = cid
                st += [m for m, w, k in self.adj[x] if m not in comp]
            cid += 1
        for k, (a, b) in enumerate(self.segs):
            size[comp.get(a)] += self.seg_len(k)
        self._comp = (comp, size)
        return self._comp

    def snap(self, p, reach, min_piece=60.0):
        """closest point on real pipe (pieces of the network at least min_piece long):
        (distance, seg index, t, point)"""
        comp, size = self._components()
        best = None
        for k, (a, b) in enumerate(self.segs):
            if size[comp.get(a)] < min_piece:
                continue
            A, B = self.nodes[a], self.nodes[b]
            dx, dy = B[0] - A[0], B[1] - A[1]
            L2 = dx * dx + dy * dy
            t = max(0.0, min(1.0, ((p[0] - A[0]) * dx + (p[1] - A[1]) * dy) / L2))
            q = (A[0] + t * dx, A[1] + t * dy)
            d = math.hypot(p[0] - q[0], p[1] - q[1])
            if d <= reach and (best is None or d < best[0]):
                best = (d, k, t, q)
        return best

    def seg_len(self, k):
        a, b = self.segs[k]
        A, B = self.nodes[a], self.nodes[b]
        return math.hypot(B[0] - A[0], B[1] - A[1])

    def dist_from(self, k, t, limit, side=None, max_turn=65, branch=False):
        """shortest distance along the pipe from a point on segment k to every node, following the
        pipe through junctions (no turns sharper than max_turn degrees, so a zone on the main
        doesn't run up a hydrant or service lateral). side 'a' / 'b': start toward that end only."""
        a, b = self.segs[k]
        L = self.seg_len(k)
        cos_lim = math.cos(math.radians(max_turn))
        best = {}
        h = []
        if side in (None, 'a'):
            heapq.heappush(h, (t * L, a, b))
        if side in (None, 'b'):
            heapq.heappush(h, ((1 - t) * L, b, a))
        seen = set()
        turned = {}
        used = {k}
        N = self.nodes
        while h:
            d, n, prev = heapq.heappop(h)
            if d > limit or (n, prev) in seen:
                continue
            seen.add((n, prev))
            if d < best.get(n, math.inf):
                best[n] = d
            vx, vy = N[n][0] - N[prev][0], N[n][1] - N[prev][1]
            vl = math.hypot(vx, vy) or 1.0
            on_branch = turned.get((n, prev))
            if branch and not on_branch and d >= 14:
                continue                      # never found the branch near the tee
            start = branch and not on_branch
            for m, w, kk in self.adj[n]:
                if m == prev:
                    continue
                wx, wy = N[m][0] - N[n][0], N[m][1] - N[n][1]
                wl = math.hypot(wx, wy) or 1.0
                cos = (vx * wx + vy * wy) / (vl * wl)
                if start:
                    # a tee's branch length: near the tee, carry on along the main only to reach
                    # the junction; the first real turn goes into the branch
                    if cos < 0.5:
                        turned[(m, n)] = True
                    elif d + w > 14:
                        continue
                elif cos < cos_lim and len(self.adj[n]) > 2:
                    continue          # at a junction keep to the pipe we're on
                if branch and turned.get((n, prev)):
                    turned[(m, n)] = True
                if kk >= 0 and d < limit:
                    used.add(kk)
                if (m, n) not in seen:
                    heapq.heappush(h, (d + w, m, n))
        self.last_used = used
        return best

    def covered(self, k0, t0, dist, R, side=None, src_r=None):
        """pieces of segments within R of the source: [(seg, from t, to t)]"""
        out = []
        used = getattr(self, 'last_used', None)
        for k, (a, b) in enumerate(self.segs):
            if used is not None and k not in used:
                continue
            L = self.seg_len(k)
            if k == k0:
                r = R if src_r is None else min(R, src_r)
                lo = t0 - r / L if side in (None, 'a') else t0
                hi = t0 + r / L if side in (None, 'b') else t0
                out.append((k, max(0.0, lo), min(1.0, hi)))
                continue
            da, db = dist.get(a, math.inf), dist.get(b, math.inf)
            if da > R and db > R:
                continue
            if da + L <= R or db + L <= R:
                out.append((k, 0.0, 1.0))
                continue
            if da <= R:
                out.append((k, 0.0, min(1.0, (R - da) / L)))
            if db <= R:
                out.append((k, max(0.0, 1 - (R - db) / L), 1.0))
        return out


# ------------------------------------------------------------ tags and leaders

def find_tags(thin):
    tags = []
    for rgb, polys in thin.items():
        for xy in polys:
            if not 4 <= len(xy) <= 6:
                continue
            xs = [p[0] for p in xy]
            ys = [p[1] for p in xy]
            w, h = max(xs) - min(xs), max(ys) - min(ys)
            if 15 < w < 90 and 5 < h < 20:
                tags.append(dict(rgb=rgb, box=(min(xs), min(ys), max(xs), max(ys))))
    return tags


TAG_WL = '0123456789-WFMRXSC'


def _tag_no(text):
    import re
    m = re.search(r'(\d{1,4})\s*$', (text or '').replace(' ', ''))
    return m.group(1) if m else ''


def read_tags(doc, pgi, H, tags, known=None):
    """Read each tag's number ([FM-11] -> '11'). The whole tag is read (prefix and all), which
    is far more reliable than the digits alone; tags whose number isn't a known schedule number
    are read again one at a time, larger."""
    from . import ocr
    import cv2
    if not tags or not ocr.available():
        return

    def crop(t, dpi):
        x0, y0, x1, y1 = t['box']
        im = ocr.render(doc, pgi, dpi, (x0 + 1.2, H - y1 + 1.2, x1 - 1.2, H - y0 - 1.2))
        _, bw = cv2.threshold(im, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        return bw
    texts = ocr.stitch_ocr([crop(t, 500) for t in tags], wl=TAG_WL)
    for t, s in zip(tags, texts):
        t['no'] = _tag_no(s)
    if known:
        for t in tags:
            if t['no'] in known:
                continue
            bw = cv2.copyMakeBorder(crop(t, 700), 20, 20, 20, 20, cv2.BORDER_CONSTANT, value=255)
            alt = _tag_no(' '.join(r['text'] for r in ocr.tsv(bw, 7, TAG_WL)))
            if alt in known or not t['no']:
                t['no'] = alt


def follow_leaders(thin, tags, nets, reach=25):
    for t in tags:
        net = nets.get(t['rgb'])
        if net is None:
            continue
        x0, y0, x1, y1 = t['box']
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        best = None
        for xy in thin[t['rgb']]:
            if all(x0 - 1 <= p[0] <= x1 + 1 and y0 - 1 <= p[1] <= y1 + 1 for p in xy):
                continue
            for end, other in ((xy[0], xy[-1]), (xy[-1], xy[0])):
                ex = max(x0 - end[0], 0, end[0] - x1)
                ey = max(y0 - end[1], 0, end[1] - y1)
                if math.hypot(ex, ey) > 3 or math.hypot(other[0] - cx, other[1] - cy) < 20:
                    continue
                s = net.snap(other, reach)
                if s and (best is None or s[0] < best[0]):
                    best = s
        if best:
            t['at'] = dict(seg=best[1], t=best[2], pt=best[3])
    # stacked callouts ("16x6 TEE [W-130] / 6\" 90 BEND [W-131] / ...") share one leader
    for t in tags:
        if t.get('at'):
            continue
        x0, y0, x1, y1 = t['box']
        best = None
        for o in tags:
            if o is t or o['rgb'] != t['rgb'] or not o.get('at') or o.get('shared'):
                continue
            ox0, oy0, ox1, oy1 = o['box']
            dx = max(0, max(ox0, x0) - min(ox1, x1))
            dy = max(oy0 - y1, y0 - oy1, 0)
            if dx < 120 and dy < 40 and abs((y0 + y1) / 2 - (oy0 + oy1) / 2) < 60:
                score = dy + dx * 0.2
                if best is None or score < best[0]:
                    best = (score, o)
        if best:
            t['at'] = dict(best[1]['at'])
            t['shared'] = True
            t['stack'] = id(best[1])
            best[1]['stack'] = id(best[1])


def analyze_page(doc, pgi, known=None):
    """-> dict(nets={rgb: Network}, tags=[...]) for one utility sheet, or None"""
    with PDFIUM_LOCK:
        pg = doc[pgi]
        H = pg.get_size()[1] if (pg.get_rotation() % 180 == 0) else pg.get_size()[0]
        mb = pg.get_mediabox()
        pg.close()
    H = mb[3]
    paths = page_paths(doc, pgi)
    pipes, thin = split_paths(paths)
    if not pipes:
        return None
    nets = {rgb: Network(p) for rgb, p in pipes.items()}
    tags = find_tags(thin)
    read_tags(doc, pgi, H, tags, known)
    follow_leaders(thin, tags, nets)
    return dict(nets=nets, tags=[t for t in tags if t.get('at') and t.get('no')])


# ------------------------------------------------------------ placing fittings

def _near(a, b):
    """one character inserted, dropped or changed"""
    if a == b:
        return True
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) == 1
    if len(a) > len(b):
        a, b = b, a
    return any(b[:i] + b[i + 1:] == a for i in range(len(b)))


def place(fits, pages, sheets_info=None):
    """Match tags to schedule fittings by line and structure number (numbers are unique per line
    across the plan set, so a tag near a match line can point at the next sheet's schedule).
    The colour of each line is learned from exact matches. Sets f['onpipe']."""
    by_ref = collections.defaultdict(list)
    for f in fits:
        if f.get('ref'):
            line, no = f['ref'].split('|')
            by_ref[(line, no)].append(f)
    for v in by_ref.values():
        v.sort(key=lambda f: (not f.get('include'), f['page']))
    # colour -> line, voted by exact number matches on every sheet
    votes = collections.defaultdict(collections.Counter)
    for i, info in pages.items():
        if not info:
            continue
        for t in info['tags']:
            for (line, no) in by_ref:
                if no == t['no']:
                    votes[t['rgb']][line] += 1
    line_of = {rgb: v.most_common(1)[0][0] for rgb, v in votes.items() if v}
    taken = set()
    for i, info in pages.items():
        if info:
            info['line_of'] = {rgb: l for rgb, l in line_of.items() if rgb in info['nets']}
    for pass_ in ('exact', 'near'):
        for i, info in sorted(pages.items()):
            if not info:
                continue
            for t in info['tags']:
                if t.get('used'):
                    continue
                line = line_of.get(t['rgb'])
                if not line or not t.get('no'):
                    continue
                if pass_ == 'exact':
                    keys = [(line, t['no'])] if (line, t['no']) in by_ref else []
                else:
                    free = {k for k in by_ref if k[0] == line and k not in taken}
                    keys = [k for k in free if _near(k[1], t['no'])]
                    # the same number may sit on this sheet's schedule: prefer those
                    here = [k for k in keys if any(f['page'] == i for f in by_ref[k])]
                    keys = here if len(here) == 1 else keys
                    if len(keys) != 1:
                        continue
                for k in keys:
                    if k in taken:
                        continue
                    for f in by_ref[k]:
                        if 'onpipe' not in f:
                            f['onpipe'] = dict(page=i, rgb=t['rgb'], seg=t['at']['seg'], t=t['at']['t'],
                                               pt=t['at']['pt'], stack=t.get('stack'))
                    taken.add(k)
                    t['used'] = True
    stacks = collections.defaultdict(list)
    for f in fits:
        if f.get('onpipe') and f['onpipe'].get('stack'):
            stacks[(f['onpipe']['page'], f['onpipe']['stack'])].append(f)
    for grp in stacks.values():
        branch_sizes = {f.get('size2') for f in grp if f['kind'] in ('tee', 'cross') and f.get('size2')
                        and f['size2'] != f['size']}
        for f in grp:
            if f['kind'] not in ('tee', 'cross') and f['size'] in branch_sizes:
                f['onpipe']['branch'] = True
    return fits


STANDARD_FT_PER_IN = [10, 20, 30, 40, 50, 60, 80, 100, 200]


def snap_scale(pt_per_ft):
    """nearest standard engineering scale (1" = 40' -> 1.8 pt/ft)"""
    return min((72.0 / s for s in STANDARD_FT_PER_IN), key=lambda v: abs(math.log(v / pt_per_ft)))


def plan_scale(pages, fits):
    """points per foot for the plan sheets: every sheet's measurements pooled, snapped to a
    standard scale. Returns (pt per ft, ft per inch, number of measurements) or None."""
    ratios = []
    for i, info in pages.items():
        if info:
            ratios += sheet_ratios(info, fits, i)
    if len(ratios) < 3:
        return None
    v = snap_scale(float(np.median(ratios)))
    return v, round(72.0 / v), len(ratios)


def sheet_scale(info, fits, page):
    r = sheet_ratios(info, fits, page)
    return float(np.median(r)) if len(r) >= 3 else None


def sheet_ratios(info, fits, page):
    """straight-line distance (pt) / station difference (ft) for pairs of located fittings on the
    same pipe 60-400 ft apart. (Distance along the drawn network runs long where a pipe has a
    break and the path detours, so it isn't used for the scale.)"""
    from .callouts import station_ft
    ratios = []
    on = [f for f in fits if f.get('onpipe') and f['onpipe']['page'] == page and f.get('station')]
    for f in on:
        for g in on:
            if g is f or tuple(g['onpipe']['rgb']) != tuple(f['onpipe']['rgb']):
                continue
            ds = abs(station_ft(g['station']) - station_ft(f['station']))
            if 60 <= ds <= 400:
                p, q = f['onpipe']['pt'], g['onpipe']['pt']
                ratios.append(math.hypot(p[0] - q[0], p[1] - q[1]) / ds)
    return ratios


def _old_ratios(info, fits, page):
    ratios = []
    on = [f for f in fits if f.get('onpipe') and f['onpipe']['page'] == page and f.get('station')]
    from .callouts import station_ft
    for rgb in {f['onpipe']['rgb'] for f in on}:
        net = info['nets'][rgb]
        grp = [f for f in on if f['onpipe']['rgb'] == rgb]
        for f in grp[:25]:
            p = f['onpipe']
            dist = net.dist_from(p['seg'], p['t'], 4000)
            for g in grp:
                if g is f:
                    continue
                ds = abs(station_ft(g['station']) - station_ft(f['station']))
                if ds < 40:
                    continue
                q = g['onpipe']
                a, b = net.segs[q['seg']]
                L = net.seg_len(q['seg'])
                d = min(dist.get(a, math.inf) + q['t'] * L, dist.get(b, math.inf) + (1 - q['t']) * L)
                if d < math.inf:
                    ratios.append(d / ds)
    return ratios


# ------------------------------------------------------------ restrained zones

def _side_of_large(net, f, fits_on_net, big):
    """which way along the pipe a reducer's large side lies: toward fittings of the large size"""
    p = f['onpipe']
    for side in ('a', 'b'):
        dist = net.dist_from(p['seg'], p['t'], 1500, side=side)
        near = []
        for g in fits_on_net:
            if g is f:
                continue
            q = g['onpipe']
            a, b = net.segs[q['seg']]
            d = min(dist.get(a, math.inf), dist.get(b, math.inf))
            if d < math.inf:
                near.append((d, g))
        if near:
            g = min(near, key=lambda x: x[0])[1]
            if big in (g['size'], g.get('size2')):
                return side
            return 'b' if side == 'a' else 'a'
    return None


def _both_length(f, sets, settings):
    """restrained length each way along the main for a fitting (bends, valves, plugs, tee run)"""
    from .calc import _legs
    from .tables import lookup
    cfg = settings.get('lines', {}).get(f['line']) or {}
    tset = sets.get(cfg.get('set'))
    best = 0.0
    for size, kind, key, n in _legs(f)[0]:
        if kind in ('tee_run', 'reducer_small') and not (tset and tset['data'].get(kind)):
            continue
        if kind == 'tee' and f['kind'] in ('tee', 'cross'):
            continue
        L, _ = lookup(tset, kind, key)
        if L:
            best = max(best, L)
    return best


def _station_dir(net, g, anchors):
    """which end of g's segment ('a' or 'b') leads to higher stations, from another placed fitting"""
    from .callouts import station_ft
    sg = station_ft(g['station'])
    p = g['onpipe']
    for side in ('a', 'b'):
        dist = net.dist_from(p['seg'], p['t'], 3000, side=side)
        best = None
        for h in anchors:
            if h is g:
                continue
            sh = station_ft(h['station'])
            if abs(sh - sg) < 25:
                continue
            q = h['onpipe']
            a, b = net.segs[q['seg']]
            d = min(dist.get(a, math.inf), dist.get(b, math.inf))
            if d < math.inf and (best is None or d < best[0]):
                best = (d, sh)
        if best:
            up = best[1] > sg
            return side if up else ('b' if side == 'a' else 'a')
    return None


def _seg_dir(net, k, side):
    a, b = net.segs[k]
    A, B = net.nodes[a], net.nodes[b]
    vx, vy = (B[0] - A[0], B[1] - A[1]) if side == 'b' else (A[0] - B[0], A[1] - B[1])
    L = math.hypot(vx, vy) or 1.0
    return vx / L, vy / L


def station_directions(info, fits, page):
    """For each placed fitting on the sheet's mains, which way stations increase (as a unit vector).
    Fittings with no second fitting on their own line borrow it from a parallel line nearby."""
    from .callouts import station_ft
    ref = []                      # (point, up vector)
    out = {}
    per_line = collections.defaultdict(list)
    for g in fits:
        p = g.get('onpipe')
        if p and p['page'] == page and not p.get('branch') and station_ft(g.get('station')) is not None:
            per_line[tuple(p['rgb'])].append(g)
    for rgb, anchors in per_line.items():
        net = info['nets'].get(rgb)
        if net is None:
            continue
        for g in anchors:
            side = _station_dir(net, g, anchors)
            if side:
                out[id(g)] = side
                ref.append((g['onpipe']['pt'], _seg_dir(net, g['onpipe']['seg'], side)))
    for rgb, anchors in per_line.items():
        net = info['nets'].get(rgb)
        if net is None:
            continue
        for g in anchors:
            if id(g) in out or not ref:
                continue
            pt = g['onpipe']['pt']
            near = min(ref, key=lambda r: math.hypot(r[0][0] - pt[0], r[0][1] - pt[1]))
            if math.hypot(near[0][0] - pt[0], near[0][1] - pt[1]) > 400:
                continue
            da = _seg_dir(net, g['onpipe']['seg'], 'b')
            dot = da[0] * near[1][0] + da[1] * near[1][1]
            if abs(dot) > 0.5:
                out[id(g)] = 'b' if dot > 0 else 'a'
    return out


def by_station(info, fits, page, pt_per_ft, sets, settings):
    """Restrained lengths placed by station: for every counted fitting not placed on this sheet
    whose stations [s - L, s + L] reach this sheet's pipe, walk from the nearest placed fitting on
    the same line (stations known) and shade the pipe between those stations."""
    from .callouts import station_ft
    out = collections.defaultdict(list)
    dirs_all = None
    for rgb, net in info['nets'].items():
        line = info.get('line_of', {}).get(rgb)
        if not line:
            continue
        anchors = [g for g in fits if g.get('onpipe') and g['onpipe']['page'] == page
                   and tuple(g['onpipe']['rgb']) == rgb and not g['onpipe'].get('branch')
                   and station_ft(g.get('station')) is not None]
        if len(anchors) < 1:
            continue
        sts = [station_ft(g['station']) for g in anchors]
        lo_sheet, hi_sheet = min(sts) - 400, max(sts) + 400
        if dirs_all is None:
            dirs_all = station_directions(info, fits, page)
        dirs = dirs_all
        for f in fits:
            if not f.get('include') or f['line'] != line or not f.get('size'):
                continue
            if f.get('onpipe') and f['onpipe']['page'] == page:
                continue
            if f.get('onpipe', {}).get('branch'):
                continue
            s = station_ft(f.get('station'))
            if s is None:
                continue
            L = _both_length(f, sets, settings)
            if not L or s + L < lo_sheet or s - L > hi_sheet:
                continue
            g = min(anchors, key=lambda a: abs(station_ft(a['station']) - s))
            sg = station_ft(g['station'])
            if abs(sg - s) > 1500:
                continue
            up = dirs.get(id(g))
            if up is None:
                continue
            dn = 'b' if up == 'a' else 'a'
            p = g['onpipe']
            lo, hi = s - L, s + L
            for side, sign in ((up, 1), (dn, -1)):
                if (sign > 0 and hi <= sg) or (sign < 0 and lo >= sg):
                    continue
                reach = (max(abs(hi - sg), abs(lo - sg)) + 5) * pt_per_ft
                dist = net.dist_from(p['seg'], p['t'], reach, side=side)
                used = net.last_used
                for k in used:
                    a, b = net.segs[k]
                    if k == p['seg']:
                        continue
                    da, db = dist.get(a), dist.get(b)
                    if da is None or db is None:
                        continue
                    xa, xb = sg + sign * da / pt_per_ft, sg + sign * db / pt_per_ft
                    lo_x, hi_x = max(lo, min(xa, xb)), min(hi, max(xa, xb))
                    if hi_x <= lo_x or xa == xb:
                        continue
                    ta, tb = (lo_x - xa) / (xb - xa), (hi_x - xa) / (xb - xa)
                    out[rgb].append((k, max(0.0, min(ta, tb)), min(1.0, max(ta, tb))))
    return out


def zones(info, fits, page, pt_per_ft, sets, settings):
    """Covered pipe pieces per colour: {rgb: [(x0, y0, x1, y1), ...]} in PDF space, plus the
    located fittings [(id, rgb, point, label)]."""
    from .calc import _legs
    from .tables import lookup
    cover = collections.defaultdict(list)
    marks = []
    on = [f for f in fits if f.get('include') and f.get('onpipe') and f['onpipe']['page'] == page]
    for f in on:
        p = f['onpipe']
        net = info['nets'].get(tuple(p['rgb']))
        if net is None:
            continue
        cfg = settings.get('lines', {}).get(f['line']) or {}
        tset = sets.get(cfg.get('set'))
        legs, _, _ = _legs(f)
        both, sided, branch_L = 0.0, {}, 0.0
        for size, kind, key, n in legs:
            if kind in ('tee_run', 'reducer_small') and not (tset and tset['data'].get(kind)):
                continue
            L, _ = lookup(tset, kind, key)
            if not L:
                continue
            if f['kind'] == 'reducer' and kind in ('reducer', 'reducer_small'):
                sided[kind] = L
            elif kind == 'tee' and f['kind'] in ('tee', 'cross'):
                branch_L = max(branch_L, L)
            else:
                both = max(both, L)
        if branch_L:
            R = branch_L * pt_per_ft
            dist = net.dist_from(p['seg'], p['t'], R, branch=True)
            cover[tuple(p['rgb'])] += net.covered(p['seg'], p['t'], dist, R, src_r=0.5)
            if not both and not dist:
                both = branch_L          # branch not found on the drawing: shade around the tee instead
        net_fits = [g for g in on if tuple(g['onpipe']['rgb']) == tuple(p['rgb'])]
        if sided:
            big = max(f['size'], f.get('size2') or f['size'], key=float)
            side = _side_of_large(net, f, net_fits, big)
            if side:
                other = 'b' if side == 'a' else 'a'
                for sd, kind in ((side, 'reducer'), (other, 'reducer_small')):
                    if sided.get(kind):
                        R = sided[kind] * pt_per_ft
                        dist = net.dist_from(p['seg'], p['t'], R, side=sd)
                        cover[tuple(p['rgb'])] += net.covered(p['seg'], p['t'], dist, R, side=sd)
            else:
                both = max(both, *sided.values())
        if both and p.get('branch'):
            # on the tee's branch (hydrant lateral): shade into the branch only
            R = both * pt_per_ft
            dist = net.dist_from(p['seg'], p['t'], R, branch=True)
            cover[tuple(p['rgb'])] += net.covered(p['seg'], p['t'], dist, R, src_r=0.5)
        elif both:
            R = both * pt_per_ft
            dist = net.dist_from(p['seg'], p['t'], R)
            cover[tuple(p['rgb'])] += net.covered(p['seg'], p['t'], dist, R)
        marks.append((f['id'], tuple(p['rgb']), p['pt']))
    # fittings whose restrained length reaches this sheet from elsewhere (across a match line), or
    # that couldn't be placed from their tag: walk along the pipe by station from a placed fitting
    for rgb, segs in by_station(info, fits, page, pt_per_ft, sets, settings).items():
        cover[rgb] += segs
    out, ends, runs = {}, {}, {}
    for rgb, pieces in cover.items():
        net = info['nets'][rgb]
        merged = collections.defaultdict(list)
        for k, a, b in pieces:
            merged[k].append((a, b))
        lines = []
        spans_by_k = {}
        for k, iv in merged.items():
            iv.sort()
            cur = list(iv[0])
            spans = []
            for a, b in iv[1:]:
                if a <= cur[1] + 1e-6:
                    cur[1] = max(cur[1], b)
                else:
                    spans.append(cur)
                    cur = [a, b]
            spans.append(cur)
            spans_by_k[k] = spans
            A, B = net.nodes[net.segs[k][0]], net.nodes[net.segs[k][1]]
            for a, b in spans:
                if b - a <= 1e-6:
                    continue
                lines.append((A[0] + a * (B[0] - A[0]), A[1] + a * (B[1] - A[1]),
                              A[0] + b * (B[0] - A[0]), A[1] + b * (B[1] - A[1])))
                # where restraint stops partway along a segment: an end tick, square to the pipe
                for tt in (a, b):
                    if 1e-4 < tt < 1 - 1e-4:
                        ends.setdefault(rgb, []).append(((A[0] + tt * (B[0] - A[0]), A[1] + tt * (B[1] - A[1])),
                                                         (B[0] - A[0], B[1] - A[1])))
        out[rgb] = lines
        # shaded runs (connected pieces) and their lengths, for the sheet's pipe-joint count
        par = {}

        def fnd(x):
            while par.setdefault(x, x) != x:
                par[x] = par[par[x]]
                x = par[x]
            return x
        lens = collections.defaultdict(float)
        for k, iv in spans_by_k.items():
            a_n, b_n = net.segs[k]
            L = net.seg_len(k)
            for a, b in iv:
                piece = ('p', k, a)
                fnd(piece)
                if a <= 1e-6:
                    par[fnd(piece)] = fnd(('n', a_n))
                if b >= 1 - 1e-6:
                    par[fnd(piece)] = fnd(('n', b_n))
                lens[piece] = (b - a) * L
        # linetype gaps (bridged in the network) don't split a run of pipe
        for n, nbrs in net.adj.items():
            if ('n', n) in par:
                for m, w, kk in nbrs:
                    if kk == -1 and ('n', m) in par:
                        par[fnd(('n', n))] = fnd(('n', m))
        totals = collections.defaultdict(float)
        for piece, L in lens.items():
            totals[fnd(piece)] += L
        runs[rgb] = [v / pt_per_ft for v in totals.values() if v > 0]
    return out, marks, ends, runs
