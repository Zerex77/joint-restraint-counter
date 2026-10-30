"""Reads the sample plan set and checks the counts (run from the repo folder)."""
import os, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from restraintcalc.session import Session

S = Session()
S.open_pdf(os.path.join(os.path.dirname(__file__), 'sample_plans.pdf'), 'sample_plans.pdf')
while S.job.running:
    time.sleep(0.2)
assert not S.job.error, S.job.error
r = S.result
for row in r['summary']:
    print(row)
# duplicates: plan/profile on one sheet (3), repeat on the enlarged plan (2), no-station repeat (1)
dups = [f['id'] for f in S.fits if f.get('dup_of') and not f['include']]
assert len(dups) == 6, dups
# 11 pipe joints shared by neighboring fittings on the water main are counted once
assert r['overlap_removed'] == 14, r['overlap_removed']
assert r['totals'] == dict(mj=31, bell=41, lf=575.2, total=72), r['totals']
S.set_settings({'net_overlaps': False})
assert S.result['totals']['total'] == 86, S.result['totals']
S.set_settings({'net_overlaps': True, 'method': 'strict'})
assert S.result['totals']['total'] == 53, S.result['totals']
# marked-up plan set: summary sheet in front, every callout and both tables marked
import io
from pypdf import PdfReader
S.set_settings({'method': 'conservative'})
pdf = PdfReader(io.BytesIO(S.markup_pdf()))
assert len(pdf.pages) == S.plan.npages + 1, len(pdf.pages)
ann = [a.get_object() for p in pdf.pages for a in (p.get('/Annots') or [])]
assert all(a['/T'] == 'Joint Restraint Counter' for a in ann)
blocks = {(f['page'], tuple(f['bbox'])) for f in S.fits if f.get('bbox')}
sheets_with_counts = {f['page'] for f in S.fits if f.get('include') and f.get('size')}
assert len(ann) == 2 * (len(blocks) + len(S.tables)) + len(sheets_with_counts), (len(ann), len(blocks))
assert sum(1 for a in ann if a.get('/Subj') == 'Joint restraint - sheet totals') == len(sheets_with_counts)
assert 'RESTRAINED JOINT TABLE' in pdf.pages[0].extract_text().upper()
info = S.table_info()
assert info['ok'] and 'sheet C-9.0' in info['lines'][0], info
print('sample plan set OK')
