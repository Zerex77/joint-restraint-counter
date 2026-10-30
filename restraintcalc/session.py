"""Everything the app knows about the plan set being worked on."""
import collections
import json
import os
import re
import threading
import traceback

from . import callouts, calc, markup, report, tables, vocab
from .pdftext import PlanPDF

DEFAULT_LEN = {'PVC': 20, 'DIP': 18, 'HDPE': 50}


class Busy(RuntimeError):
    pass


class Cancelled(Exception):
    pass


class Job:
    def __init__(self):
        self.cancel = False
        self.running = False
        self.msg = ''
        self.frac = 0.0
        self.error = ''

    def state(self):
        return dict(running=self.running, msg=self.msg, frac=self.frac, error=self.error)


def parse_pages(text, npages):
    pages = []
    for part in re.split(r'[,\s]+', (text or '').strip()):
        if not part:
            continue
        if '-' in part:
            a, b = part.split('-', 1)
            a, b = int(a), int(b)
            pages += list(range(min(a, b), max(a, b) + 1))
        else:
            pages.append(int(part))
    bad = [p for p in pages if p < 1 or p > npages]
    if bad:
        raise ValueError(f"Page {bad[0]} is outside this PDF (1 to {npages}).")
    return sorted(set(p - 1 for p in pages))


def fmt_pages(pages):
    pages = sorted(p + 1 for p in pages)
    out, i = [], 0
    while i < len(pages):
        j = i
        while j + 1 < len(pages) and pages[j + 1] == pages[j] + 1:
            j += 1
        out.append(str(pages[i]) if i == j else f"{pages[i]}-{pages[j]}")
        i = j + 1
    return ', '.join(out)


class Session:
    def __init__(self):
        self.lock = threading.RLock()
        self.job = Job()
        self.reset()

    def reset(self):
        self.plan = None
        self.name = ''
        self.table_pages = []
        self.scan_pages = []
        self.tables = []
        self.sets = {}
        self.set_notes = []
        self.fits = []
        self.sheets = {}
        self.settings = dict(method='conservative', net_overlaps=True, lines={})
        self.result = None
        self.linework_pages = []

    # ------------------------------------------------------------ jobs
    def run_job(self, fn, *args):
        if self.job.running:
            raise Busy('Still working on the last step. Give it a moment.')
        self.job = Job()
        self.job.running = True

        def go():
            try:
                fn(*args)
            except Cancelled:
                pass
            except Exception as e:
                traceback.print_exc()
                self.job.error = str(e)
            finally:
                self.job.running = False
                self.job.frac = 1.0
        threading.Thread(target=go, daemon=True).start()

    def progress(self, i, n, msg):
        if self.job.cancel:
            raise Cancelled()
        self.job.frac = i / max(n, 1)
        self.job.msg = msg

    # ------------------------------------------------------------ steps
    def open_pdf(self, path, name):
        if self.job.running:                       # a new plan set replaces whatever was being read
            self.job.cancel = True
            import time
            for _ in range(300):
                if not self.job.running:
                    break
                time.sleep(0.1)
        with self.lock:
            if self.plan:
                self.plan.close()
            self.reset()
            self.plan = PlanPDF(path)
            self.name = os.path.splitext(name)[0]
        self.run_job(self.analyze)

    def analyze(self):
        P = self.plan
        self.table_pages = tables.find_table_pages(P, self.progress)
        self.linework_pages = [i for i in range(P.npages) if P.has_linework_text(i)]
        self._read_tables(self.table_pages)
        self.scan_pages = self._default_scan_pages()
        self._scan(self.scan_pages)

    def _default_scan_pages(self):
        P = self.plan
        out = []
        for i in range(P.npages):
            if i in self.table_pages or i in self.linework_pages:
                continue
            T = P.page_text_upper(i)
            stations = len(re.findall(r'\bSTA\.?\s*\d', T))
            if T.count('DETAIL') >= 4 and stations < 3:
                continue
            if stations or any(re.search(p, T) for _, p in vocab.LINE_PATTERNS):
                out.append(i)
        return out

    def _read_tables(self, pages):
        self.tables = tables.read_tables(self.plan, pages, self.progress)
        for t in self.tables:
            w, h = self.plan.size(t['page'])
            t['sheet'] = callouts._sheet_number(self.plan.words(t['page']), w, h)
        sets, self.set_notes = tables.build_sets(self.tables)
        self.sets = {s['id']: s for s in sets}

    def _scan(self, pages):
        self.fits, self.sheets = callouts.scan(self.plan, pages, self.progress)
        self.job.msg = 'Counting restraints'
        self._default_settings()
        self.recompute()

    def _default_settings(self):
        lines = {}
        by_line = collections.defaultdict(collections.Counter)
        for f in self.fits:
            if f['material']:
                by_line[f['line']][f['material']] += 1
        present = sorted({f['line'] for f in self.fits}, key=lambda l: vocab.LINE_TYPES.index(l)
                         if l in vocab.LINE_TYPES else 99)
        for line in present:
            old = self.settings['lines'].get(line)
            if old and old.get('set') in self.sets:
                lines[line] = old
                continue
            mat = by_line[line].most_common(1)[0][0] if by_line[line] else None
            sid = mat if mat in self.sets else ('PVC' if 'PVC' in self.sets else
                                                 (next(iter(self.sets)) if self.sets else None))
            lines[line] = dict(set=sid, joint_len=DEFAULT_LEN.get((self.sets.get(sid) or {}).get('material'), 20))
        self.settings['lines'] = lines

    def recompute(self):
        with self.lock:
            for line in {f['line'] for f in self.fits}:
                if line not in self.settings['lines']:
                    sid = 'PVC' if 'PVC' in self.sets else (next(iter(self.sets)) if self.sets else None)
                    self.settings['lines'][line] = dict(set=sid, joint_len=20)
            self.result = calc.compute(self.fits, self.sets, self.settings)

    # ------------------------------------------------------------ edits
    def reread_tables(self, pages_text):
        pages = parse_pages(pages_text, self.plan.npages)
        self.table_pages = pages

        def go():
            self._read_tables(pages)
            self._default_settings()
            self.recompute()
        self.run_job(go)

    def rescan(self, pages_text):
        pages = parse_pages(pages_text, self.plan.npages)
        self.scan_pages = pages
        self.run_job(self._scan, pages)

    def save_set(self, d):
        with self.lock:
            sid = d.get('id') or d.get('name') or 'Table'
            data = {}
            for k, vals in (d.get('data') or {}).items():
                if k not in vocab.KIND_LABEL:
                    continue
                clean = {}
                for key, v in vals.items():
                    sk = vocab.size_key(key.replace(' ', ''))
                    if sk and v not in (None, ''):
                        clean[sk] = float(v)
                if clean:
                    data[k] = clean
            old = self.sets.get(sid, {})
            self.sets[sid] = dict(id=sid, name=d.get('name') or old.get('name') or sid,
                                  material=d.get('material', old.get('material', '')),
                                  data=data, sources=old.get('sources', []), orig=old.get('orig', {}))
            self.sets[sid]['edits'] = tables.edits(self.sets[sid])
            self.recompute()
            return self.sets[sid]

    def delete_set(self, sid):
        with self.lock:
            self.sets.pop(sid, None)
            for cfg in self.settings['lines'].values():
                if cfg.get('set') == sid:
                    cfg['set'] = next(iter(self.sets), None)
            self.recompute()

    def update_fit(self, d):
        with self.lock:
            ids = d.get('ids') or [d.get('id')]
            for f in self.fits:
                if f['id'] not in ids:
                    continue
                for k in ('include', 'qty', 'line', 'kind', 'size', 'size2', 'station', 'alignment'):
                    if k in d:
                        v = d[k]
                        if k in ('size', 'size2'):
                            v = vocab.size_key(str(v)) if v not in (None, '') else None
                            if v and 'x' in v:
                                v = v.split('x')[0]
                        if k == 'qty':
                            v = max(0, int(v or 0))
                        if k == 'station' and v:
                            from .callouts import station_ft
                            if station_ft(v) is None:
                                raise ValueError(f'"{v}" isn\'t a station. Use the form 12+10.00')
                        if k == 'line' and f.get('alignment') in (None, '', f['line']):
                            f['alignment'] = v
                        if k == 'alignment':
                            v = (v or '').strip() or f['line']
                        f[k] = v
            self.recompute()

    def add_fit(self, d):
        with self.lock:
            nid = max([f['id'] for f in self.fits], default=0) + 1
            f = dict(id=nid, page=max(0, int(d.get('page') or 1) - 1), sheet='', station=d.get('station', ''),
                     line=d.get('line') or 'Water main', alignment=d.get('alignment') or d.get('line') or 'Water main',
                     material='', kind=d.get('kind') or 'bend45',
                     size=vocab.size_key(str(d.get('size') or '')) or None,
                     size2=vocab.size_key(str(d.get('size2') or '')) or None,
                     qty=int(d.get('qty') or 1), include=True, flags=['added by hand'], existing=False,
                     text='(added by hand)', clause='', bbox=None)
            self.fits.append(f)
            self.recompute()
            return f

    def set_settings(self, d):
        with self.lock:
            if d.get('method') in ('conservative', 'strict'):
                self.settings['method'] = d['method']
            if 'net_overlaps' in d:
                self.settings['net_overlaps'] = bool(d['net_overlaps'])
            for line, cfg in (d.get('lines') or {}).items():
                cur = self.settings['lines'].setdefault(line, {})
                if 'set' in cfg:
                    cur['set'] = cfg['set']
                if cfg.get('joint_len') not in (None, ''):
                    cur['joint_len'] = max(1.0, float(cfg['joint_len']))
            self.recompute()

    def table_info(self):
        """Where the restraint lengths came from, in plain lines (for the banner, Excel and markup)."""
        lines, warn = [], False
        if not self.tables and not self.sets:
            return dict(lines=['NO RESTRAINED JOINT TABLE FOUND IN THE PLANS. Nothing could be counted from a table.'],
                        color=markup.ORANGE, ok=False, sources=[])
        srcs = []
        for t in self.tables:
            srcs.append(dict(id=t['id'], page=t['page'] + 1, sheet=t.get('sheet', ''), title=t['title'],
                             set=t['material'] or 'Unspecified'))
        for sid, s in self.sets.items():
            used = [l for l, cfg in self.settings['lines'].items() if cfg.get('set') == sid]
            from_plans = [x for x in srcs if x['set'] == sid]
            if from_plans:
                where = ', '.join(f"sheet {x['sheet']} (PDF page {x['page']})" if x['sheet'] else f"PDF page {x['page']}"
                                  for x in from_plans)
                t = f"{s['name']}: read from the plans, {where}"
            else:
                t = f"{s['name']}: ENTERED BY HAND, not read from the plans"
                warn = True
            t += f". Used for: {', '.join(used) if used else 'nothing'}."
            if s.get('edits'):
                t += f" {len(s['edits'])} cell(s) changed from the plans: " + '; '.join(s['edits'])
                warn = True
            lines.append(t)
        return dict(lines=lines, color=markup.ORANGE if warn else markup.GREEN, ok=not warn, sources=srcs)

    def markup_pdf(self):
        with self.lock:
            return markup.build(self.plan.path, self.name, self.result, self.sets, self.settings, self.tables,
                                self.fits, self.sheets, self.table_info())

    # ------------------------------------------------------------ output
    def state(self):
        with self.lock:
            P = self.plan
            return dict(
                file=self.name, npages=P.npages if P else 0,
                table_pages=fmt_pages(self.table_pages), scan_pages=fmt_pages(self.scan_pages),
                linework_pages=fmt_pages(self.linework_pages),
                tables=[dict(id=t['id'], page=t['page'] + 1, sheet=t.get('sheet', ''), title=t['title'],
                             material=t['material'],
                             bbox=t['bbox'], source=t['source'],
                             columns=t['columns'], rows=[dict(key=r['key'], raw=r['raw']) for r in t['rows']])
                        for t in self.tables],
                sets=list(self.sets.values()), set_notes=self.set_notes,
                kinds=vocab.KINDS, fit_kinds=list(vocab.FIT_LABEL.items()), line_types=vocab.LINE_TYPES,
                fits=self.fits, sheets={str(k + 1): v for k, v in self.sheets.items()},
                settings=self.settings, result=self.result, job=self.job.state(),
                table_info=dict((k, v) for k, v in self.table_info().items() if k != 'color') if P else None)

    def page_image(self, page, dpi=60, crop=None, box=None):
        return self.plan.render(page, dpi, crop, box)

    def excel(self):
        with self.lock:
            return report.workbook(self.name, self.result, self.sets, self.settings, self.fits, self.table_info())

    def save_project(self):
        with self.lock:
            return json.dumps(dict(version=2, file=self.name, sets=self.sets, fits=self.fits, tables=self.tables,
                                   settings=self.settings), indent=1)

    def load_project(self, text):
        d = json.loads(text)
        with self.lock:
            self.sets = d.get('sets') or {}
            self.fits = d.get('fits') or []
            self.tables = d.get('tables') or []
            self.settings = d.get('settings') or self.settings
            self.settings.setdefault('net_overlaps', True)
            for f in self.fits:
                f.setdefault('alignment', f['line'])
            self.name = d.get('file') or self.name
            self.recompute()
