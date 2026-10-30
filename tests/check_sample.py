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
assert r['overlap_removed'] == 11, r['overlap_removed']
assert r['totals'] == dict(mj=31, bell=44, lf=622.2, total=75), r['totals']
S.set_settings({'net_overlaps': False})
assert S.result['totals']['total'] == 86, S.result['totals']
S.set_settings({'net_overlaps': True, 'method': 'strict'})
assert S.result['totals']['total'] == 55, S.result['totals']
print('sample plan set OK')
