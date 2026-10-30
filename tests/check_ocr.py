"""Schedules and restraint tables, as real text and drawn (OCR), must read the same."""
import os, sys, time
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(here))
from restraintcalc.session import Session
from restraintcalc import ocr

assert ocr.available(), 'Tesseract not found'
res = {}
for name in ('schedule_text.pdf', 'schedule_drawn.pdf'):
    S = Session()
    S.open_pdf(os.path.join(here, name), name)
    while S.job.running:
        time.sleep(0.2)
    assert not S.job.error, S.job.error
    fits = sorted((f['line'], f['kind'], f['size'], f['size2'], f['station'], f['include']) for f in S.fits)
    data = {k: v for s in S.sets.values() for k, v in s['data'].items()}
    res[name] = (fits, data, S.result['totals'])
    print(name, len(fits), 'fittings', S.result['totals'])
    for f in fits:
        print('   ', f)
t, d = res['schedule_text.pdf'], res['schedule_drawn.pdf']
assert t[0] == d[0], 'fittings differ between text and drawn'
assert t[1] == d[1], f'tables differ: {t[1]} vs {d[1]}'
assert t[1]['bend90']['16'] == 99 and t[1]['valve']['12'] == 182, t[1]
kinds = [f[1] for f in t[0] if f[5]]
assert sorted(kinds) == sorted(['tee', 'bend90', 'valve', 'valve', 'reducer', 'bend11', 'bend45', 'deadend']), kinds
print('schedules and drawn tables OK')
