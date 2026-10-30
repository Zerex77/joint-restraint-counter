const { chromium } = require('playwright');
(async () => {
  const b = await chromium.launch(); const p = await b.newPage({viewport:{width:1500,height:1000}});
  const errs=[]; p.on('pageerror', e=>errs.push(e.message));
  await p.goto('http://127.0.0.1:8775/');
  await p.setInputFiles('#file','tests/sample_plans.pdf');
  await p.waitForFunction(()=>document.querySelectorAll('#fits tr').length>3,{timeout:30000});
  await p.waitForTimeout(1000);
  await p.locator('#summary').scrollIntoViewIfNeeded();
  await p.locator('#overlaps').screenshot({path:'tests/ov.png'});
  await p.locator('section').nth(2).screenshot({path:'tests/s3.png'});
  await p.click('text=Not counted'); await p.waitForTimeout(400);
  await p.locator('.fits').screenshot({path:'tests/nc.png'});
  // edit a station: move the 11-1/4 bend far away; total should change
  const before = await p.locator('#kpis .big').first().innerText();
  await p.uncheck('#net'); await p.waitForTimeout(600);
  const off = await p.locator('#kpis .big').first().innerText();
  await p.check('#net'); await p.waitForTimeout(600);
  console.log('total', before, 'netting off', off);
  const [dl] = await Promise.all([p.waitForEvent('download'), p.click('text=Download Excel')]);
  await dl.saveAs('tests/out.xlsx');
  console.log('errors', JSON.stringify(errs)); await b.close();
})();
