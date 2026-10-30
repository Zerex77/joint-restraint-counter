"""Everything the app knows about the plan set being worked on."""
import collections
import json
import os
import re
import threading
import traceback

from . import callouts, calc, markup, ocr, pipes, report, schedules, tables, vocab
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
        self.ocr_hits = {}            # page -> tables found in drawn (linework) text
        self.ocr_read = {}            # (page, grid bbox) -> read grid
        self.ocr_missing = ''
        self.pipe_pages = {}          # page -> pipe networks + tags (for drawing restrained lengths)
        self.pipe_scale = None        # (pt per ft, ft per inch, measurements)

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
        self._ocr_scan(range(P.npages))
        ocr_tbl = [i for i, h in self.ocr_hits.items() if any(x['kind'] == 'restraint' for x in h)]
        self.table_pages = sorted(set(self.table_pages) | set(ocr_tbl))
        self._read_tables(self.table_pages)
        sched = [i for i, h in self.ocr_hits.items() if any(x['kind'] == 'schedule' for x in h)]
        self.scan_pages = sorted((set(self._default_scan_pages()) | set(sched)) - set(self.table_pages))
        self._scan(self.scan_pages)
        self._cache_save()

    # -------- tables drawn as linework (read with OCR)
    def _cache_path(self):
        import hashlib
        import tempfile
        h = hashlib.sha1()
        with open(self.plan.path, 'rb') as f:
            h.update(f.read(4 << 20))
        h.update(str(os.path.getsize(self.plan.path)).encode())
        d = os.path.join(tempfile.gettempdir(), 'restraint_calc_cache')
        os.makedirs(d, exist_ok=True)
        return os.path.join(d, h.hexdigest()[:20] + '.pkl')

    def _cache_load(self):
        import pickle
        try:
            with open(self._cache_path(), 'rb') as f:
                d = pickle.load(f)
            if d.get('v') == 2:
                self.ocr_hits.update(d['hits'])
                self.ocr_read.update(d['read'])
        except Exception:
            pass

    def _cache_save(self):
        import pickle
        try:
            with open(self._cache_path(), 'wb') as f:
                pickle.dump(dict(v=2, hits=self.ocr_hits, read=self.ocr_read), f)
        except Exception:
            pass

    def _ocr_scan(self, pages):
        """Find restraint tables and structure schedules drawn as linework on these sheets."""
        if not self.ocr_hits:
            self._cache_load()
        pages = [i for i in pages if i not in self.ocr_hits]
        if not pages:
            return
        if not getattr(self, '_ocr_checked', False):
            self._ocr_checked = True
            self.job.msg = 'Checking the OCR engine'
            problem = ocr.self_test()
            if problem:
                self.ocr_missing = problem
                print('OCR:', problem)
        from concurrent.futures import ThreadPoolExecutor
        done = [0]

        def one(i):
            if self.job.cancel:
                return i, []
            try:
                words = self.plan.words(i)
                keep = ocr.scan_page(self.plan.doc, i, words) if (not self.ocr_missing or len(words) > 40) else []
            except Cancelled:
                raise
            except Exception as e:
                traceback.print_exc()
                ocr.LOG.append(f'Sheet {i + 1}: {e}')
                keep = []
            # restraint tables with real text are read by the text table reader
            keep = [h for h in keep if not (h['kind'] == 'restraint' and h.get('text'))]
            done[0] += 1
            self.progress(done[0], len(pages) + 1, f"Looking for tables drawn as linework: {done[0]} of {len(pages)} sheets")
            return i, keep
        workers = max(2, min(4, (os.cpu_count() or 4)))
        with ThreadPoolExecutor(workers) as ex:
            for i, keep in ex.map(one, pages):
                self.ocr_hits[i] = keep
        self._cache_save()

    def _ocr_grid(self, i, hit):
        key = (i, hit['grid']['bbox'])
        if key not in self.ocr_read:
            if hit.get('text'):
                self.ocr_read[key] = ocr.grid_from_words(self.plan.doc, i, hit['grid'], self.plan.words(i))
            else:
                self.ocr_read[key] = ocr.read_grid(self.plan.doc, i, hit['grid'])
        return self.ocr_read[key]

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

    def _read_tables_pre(self):
        self.set_notes = []

    def _read_tables(self, pages):
        self.set_notes = []
        self.tables = tables.read_tables(self.plan, pages, self.progress)
        self._ocr_scan(pages)
        for i in pages:
            for h in self.ocr_hits.get(i, []):
                if h['kind'] != 'restraint':
                    continue
                self.job.msg = f"Reading the restrained joint table on page {i + 1}"
                g = self._ocr_grid(i, h)
                raw = dict(rows=g['rows'], alts=g['alts'], bbox=g['bbox'], source='ocr')
                title = ' '.join(c for c in (g['rows'][0] if g['rows'] else []) if c) or h['title']
                t = tables.interpret(raw, title)
                if not t or not any(c['kinds'] for c in t['columns']):
                    continue
                try:
                    t['notes_used'] = tables.apply_notes(t, ocr.read_notes(self.plan.doc, i, g['bbox']))
                except Exception:
                    traceback.print_exc()
                t['page'] = i
                t['id'] = f"T{len(self.tables) + 1}"
                self.tables.append(t)
        for t in self.tables:
            w, h = self.plan.size(t['page'])
            t['sheet'] = callouts._sheet_number(self.plan.words(t['page']), w, h)
            for c in t.get('checks') or []:
                self.set_notes.append(f"Page {t['page'] + 1} table (read from linework): {c}")
        sets, notes = tables.build_sets(self.tables)
        self.set_notes = notes + [n for n in self.set_notes if n.startswith('Page ')]
        self.sets = {s['id']: s for s in sets}

    def _scan(self, pages):
        raw, self.sheets = callouts.scan_raw(self.plan, pages, self.progress)
        self._ocr_scan(pages)
        for i in pages:
            for h in self.ocr_hits.get(i, []):
                if h['kind'] != 'schedule':
                    continue
                self.job.msg = f"Reading the structure schedules on page {i + 1}"
                g = self._ocr_grid(i, h)
                tbl = dict(title=h['title'].split(' NO')[0].strip(), rows=g['rows'], alts=g['alts'],
                           row_boxes=g['row_boxes'])
                found = schedules.to_fits(tbl, i, self.sheets.get(i, ''))
                # callouts read from the same table's text are the same fittings
                bx0, by0, bx1, by1 = g['bbox']
                raw = [f for f in raw if not (f['page'] == i and f.get('source') != 'schedule' and f.get('bbox') and
                                              bx0 <= (f['bbox'][0] + f['bbox'][2]) / 2 <= bx1 and
                                              by0 <= (f['bbox'][1] + f['bbox'][3]) / 2 <= by1)]
                raw += found
        raw.sort(key=lambda f: (f['page'], f['bbox'][1] if f.get('bbox') else 0))
        self.fits = callouts.finalize(raw)
        self._find_pipes()

    def _find_pipes(self):
        """Locate the schedule fittings on the colour-coded pipes (for the marked-up plans)."""
        pages = sorted({f['page'] for f in self.fits if f.get('source') == 'schedule'})
        for n, i in enumerate(pages):
            if i in self.pipe_pages:
                continue
            self.progress(n, len(pages), f"Finding the fittings on the drawn pipes: page {i + 1}")
            try:
                known = {f['ref'].split('|')[1] for f in self.fits if f.get('ref')}
                self.pipe_pages[i] = pipes.analyze_page(self.plan.doc, i, known)
            except Cancelled:
                raise
            except Exception:
                traceback.print_exc()
                self.pipe_pages[i] = None
        for f in self.fits:
            f.pop('onpipe', None)
        pipes.place(self.fits, self.pipe_pages, None)
        self.pipe_scale = pipes.plan_scale(self.pipe_pages, self.fits)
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
            if 'plan_ft_per_in' in d:
                v = d['plan_ft_per_in']
                self.settings['plan_ft_per_in'] = float(v) if v not in (None, '', 'auto') else None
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
                where = ', '.join(dict.fromkeys(f"sheet {x['sheet']} (PDF page {x['page']})" if x['sheet']
                                                else f"PDF page {x['page']}" for x in from_plans))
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

    def pipe_info(self):
        manual = self.settings.get('plan_ft_per_in')
        if manual:
            ppf, fpi, auto = 72.0 / manual, manual, False
        elif self.pipe_scale:
            ppf, fpi, auto = self.pipe_scale[0], self.pipe_scale[1], True
        else:
            return dict(pages=self.pipe_pages, pt_per_ft=None, placed=0, counted=0)
        counted = [f for f in self.fits if f.get('include') and f.get('source') == 'schedule']
        return dict(pages=self.pipe_pages, pt_per_ft=ppf, ft_per_in=round(fpi), auto=auto,
                    placed=sum(1 for f in counted if f.get('onpipe')), counted=len(counted))

    def markup_pdf(self):
        with self.lock:
            return markup.build(self.plan.path, self.name, self.result, self.sets, self.settings, self.tables,
                                self.fits, self.sheets, self.table_info(), self.pipe_info())

    # ------------------------------------------------------------ output
    def state(self):
        with self.lock:
            P = self.plan
            return dict(
                file=self.name, npages=P.npages if P else 0,
                table_pages=fmt_pages(self.table_pages), scan_pages=fmt_pages(self.scan_pages),
                linework_pages=fmt_pages(self.linework_pages), ocr_missing=self.ocr_missing,
                ocr_log=list(dict.fromkeys(ocr.LOG))[-5:],
                pipe=dict((k, v) for k, v in self.pipe_info().items() if k != 'pages') if P else None,
                ocr_pages=fmt_pages([i for i, h in self.ocr_hits.items() if h]),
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
