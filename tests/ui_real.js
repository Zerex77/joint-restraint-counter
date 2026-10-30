const { chromium } = require('playwright');
(async () => {
  const b = await chromium.launch(); const p = await b.newPage({viewport:{width:1500,height:1000}});
  const errs=[]; p.on('pageerror', e=>errs.push(e.message));
  await p.goto('http://127.0.0.1:8775/');
  await p.setInputFiles('#file', process.argv[2]);
  await p.waitForFunction(()=>document.querySelectorAll('#fits tr').length>3 && document.querySelector('#busy').classList.contains('hide'),{timeout:600000});
  await p.waitForTimeout(1500);
  console.log('banner:', (await p.locator('#tsource').innerText()).slice(0,300));
  console.log('total', await p.locator('#kpis .big').first().innerText(), 'tabs', (await p.locator('#ftabs').innerText()).replace(/\n/g,' '));
  await p.locator('section').first().screenshot({path:'tests/r1.png'});
  await p.locator('#fits tr').nth(8).click(); await p.waitForTimeout(1500);
  await p.locator('section').nth(1).screenshot({path:'tests/r2.png'});
  console.log('errors', JSON.stringify(errs)); await b.close();
})();
