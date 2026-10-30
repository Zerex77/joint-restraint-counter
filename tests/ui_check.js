const { chromium } = require('playwright');
(async () => {
  const b = await chromium.launch(); const p = await b.newPage({viewport:{width:1500,height:1000}, acceptDownloads:true});
  const errs=[]; p.on('pageerror', e=>errs.push(e.message));
  await p.goto('http://127.0.0.1:8775/');
  await p.setInputFiles('#file','tests/sample_plans.pdf');
  await p.waitForFunction(()=>document.querySelectorAll('#fits tr').length>3,{timeout:30000});
  await p.waitForTimeout(800);
  console.log('banner:', await p.locator('#tsource').innerText());
  const inp = p.locator('.setbox[data-si="0"] input[data-k="bend45"][data-key="8"]');
  await inp.fill('20'); await inp.press('Tab'); await p.waitForTimeout(800);
  console.log('banner after edit:', await p.locator('#tsource').innerText());
  console.log('edited cells:', await p.locator('input.edited').count(), 'total', await p.locator('#kpis .big').first().innerText());
  await p.locator('section').first().screenshot({path:'tests/s1.png'});
  const [dl] = await Promise.all([p.waitForEvent('download'), p.click('text=Download marked-up plans')]);
  await dl.saveAs('tests/markup.pdf'); console.log('markup', dl.suggestedFilename());
  console.log('errors', JSON.stringify(errs)); await b.close();
})();
