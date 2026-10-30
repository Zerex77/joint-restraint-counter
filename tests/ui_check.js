const { chromium } = require('playwright');
(async () => {
  const b = await chromium.launch(); const p = await b.newPage({viewport:{width:1500,height:900}});
  const errs=[]; p.on('pageerror', e=>errs.push(e.message));
  await p.goto('http://127.0.0.1:8775/');
  await p.setInputFiles('#file','tests/sample_plans.pdf');
  await p.waitForFunction(()=>document.querySelectorAll('#fits tr').length>3,{timeout:30000});
  await p.waitForTimeout(1000);
  await p.locator('#fits tr', {hasText:'10+45.20'}).first().click(); await p.waitForTimeout(1500);
  await p.locator('#fits').scrollIntoViewIfNeeded();
  await p.screenshot({path:'tests/ui3.png'});
  console.log('lw', JSON.stringify(await p.locator('#lwnote').innerText()), 'tabs', await p.locator('#ftabs').innerText());
  const [dl] = await Promise.all([p.waitForEvent('download'), p.click('text=Download Excel')]);
  await dl.saveAs('tests/out.xlsx'); console.log('xlsx', dl.suggestedFilename());
  console.log('errors', JSON.stringify(errs)); await b.close();
})();
