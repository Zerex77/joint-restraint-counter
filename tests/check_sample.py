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
assert r['totals'] == dict(mj=31, bell=55, lf=809.0, total=86), r['totals']
S.set_settings({'method': 'strict'})
assert S.result['totals']['total'] == 60, S.result['totals']
print('sample plan set OK')
