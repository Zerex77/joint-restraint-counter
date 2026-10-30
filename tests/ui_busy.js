const { chromium } = require('playwright');
(async () => {
  const b = await chromium.launch(); const p = await b.newPage({viewport:{width:1500,height:900}});
  const errs=[]; p.on('pageerror', e=>errs.push(e.message));
  await p.goto('http://127.0.0.1:8775/');
  await p.setInputFiles('#file', process.argv[2]);
  await p.waitForSelector('#busy:not(.hide)', {timeout:20000});
  await p.waitForTimeout(300);
  await p.screenshot({path:'tests/busy.png'});
  await p.fill('#tpages','17'); await p.click('text=Re-read table');   // click while it's still reading
  await p.waitForFunction(()=>document.querySelectorAll('#fits tr').length>3 && document.querySelector('#busy').classList.contains('hide'),{timeout:120000});
  console.log('error box:', JSON.stringify(await p.locator('#err').innerText()));
  console.log('banner:', (await p.locator('#tsource').innerText()).split('\n')[0]);
  console.log('total', await p.locator('#kpis .big').first().innerText());
  console.log('errors', JSON.stringify(errs)); await b.close();
})();
