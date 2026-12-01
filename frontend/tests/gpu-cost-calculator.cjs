/* Run with: node tests/gpu-cost-calculator.cjs [optional deployed URL]
 * With no URL, serves the actual Vite artifact and checks byte-for-byte inclusion.
 */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const http = require('node:http');
const { chromium } = require('playwright');
(async () => {
  const artifact = path.join(__dirname, '../dist/gpu-cost-calculator.html');
  let server;
  let url = process.argv[2];
  if (!url) {
    assert.equal(fs.readFileSync(artifact, 'utf8'), fs.readFileSync(path.join(__dirname, '../public/gpu-cost-calculator.html'), 'utf8'), 'Vite artifact must contain the complete current calculator');
    server = http.createServer((req, res) => { res.setHeader('Content-Type', 'text/html'); res.end(fs.readFileSync(artifact)); });
    await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
    url = `http://127.0.0.1:${server.address().port}/gpu-cost-calculator.html`;
  }
  const browser = await chromium.launch({headless:true, ...(process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH ? {executablePath:process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH} : {})}).catch(error => { if (server) server.close(); throw error; });
  const page = await browser.newPage({acceptDownloads:true});
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  const fill = async (id, value) => page.locator('#'+id).fill(String(value));
  const text = id => page.locator('#'+id).innerText();
  const reset = () => page.locator('#reset').click();
  let checks = 0;
  const equal = (actual, expected, message) => {assert.equal(actual,expected,message);checks++;};
  try {
    const response = await page.goto(url);
    equal(response.status(),200,'HTTP 200');
    equal(await text('monthly'),'$8.40','default monthly compute');
    equal(await text('total-hours'),'120','default GPU hours');
    equal(await text('annual'),'$100.80','default annual budget');
    equal(await page.locator('#chart button').count(),14,'all configured non-custom, non-university rows');
    await fill('storage',10); await fill('network',5); await fill('subscription',2); await fill('credits',20); await fill('tax',19);
    equal(await text('subtotal'),'$25.40','extra costs included');
    equal(await text('used'),'$8.40','credits capped at eligible compute');
    equal(await text('net'),'$17.00','credits cannot pay extra costs');
    equal(await text('monthly'),'$20.23','tax after credits');
    equal(await text('remaining'),'$11.60','remaining applicable credits');
    equal(await text('annual'),'$338.91','one-time annual credit consumption');
    await page.locator('#recurring').check();
    equal(await text('annual'),'$242.76','monthly recurring credit renewal');
    await page.locator('#provider').selectOption('RunPod');
    equal(await text('used'),'$0.00','provider-specific credits do not transfer');
    equal(await text('remaining'),'$0.00','no applicable balance for a different provider');
    await page.locator('#credit-provider').selectOption('RunPod');
    equal(await text('used'),'$20.00','credits apply to their owner');
    await reset();
    await page.locator('#currency').selectOption('EUR'); await fill('fx',0.9);
    equal(await text('monthly'),'€7.56','USD to EUR conversion');
    equal(await page.locator('#rate').inputValue(),'0.07','currency changes never rewrite USD rates');
    await fill('fx',0); await page.locator('#fx').blur();
    equal(await page.locator('#fx').inputValue(),'0.000001','exchange rate must stay positive');
    await reset();
    // Every provider/model option resolves to a functioning calculation.
    const providers = await page.locator('#provider option').evaluateAll(nodes=>nodes.map(n=>n.value));
    for (const provider of providers) {
      await page.locator('#provider').selectOption(provider);
      const models = await page.locator('#model option').evaluateAll(nodes=>nodes.map(n=>n.value));
      for (const model of models) {
        await page.locator('#model').selectOption(model);
        assert.match(await text('monthly'),/^\$[\d,.]+$/);checks++;
      }
    }
    await reset();
    await fill('rate',0.123456);
    equal(await text('monthly'),'$14.81','fractional rates retained');
    await page.locator('#model').selectOption('vast3090');
    await page.locator('#model').selectOption('vast4090');
    equal(await page.locator('#rate').inputValue(),'0.123456','per-model overrides retained');
    await page.locator('#hours').focus(); await page.locator('#hours').press('End');
    equal(await page.locator('#hours-number').inputValue(),'24','slider updates numeric input');
    await fill('days-number',31); await fill('gpus-number',8);
    equal(await text('total-hours'),'5952','maximum usage boundary');
    await fill('hours-number',-5); await page.locator('#hours-number').blur();
    equal(await page.locator('#hours').inputValue(),'1','negative usage clamped');
    equal(await page.locator('#hours-number').inputValue(),'1','numeric control normalized');
    await fill('days-number',90); await page.locator('#days-number').blur();
    equal(await page.locator('#days-number').inputValue(),'31','days upper bound');
    await fill('gpus-number',1.5); await page.locator('#gpus-number').blur();
    equal(await page.locator('#gpus-number').inputValue(),'2','fractional GPU count normalized');
    await fill('rate',-2); await page.locator('#rate').blur();
    equal(await text('monthly'),'$0.00','negative rates cannot produce negative bills');
    await fill('rate','');
    equal(await text('monthly'),'$0.00','empty rates handled without NaN');
    await reset();
    await page.locator('#provider').selectOption('Custom Provider');
    await fill('custom-model','=HYPERLINK("https://example.com")'); await fill('rate',0.2); await fill('vram',48);
    assert.match(await text('selection'),/=HYPERLINK/);checks++;
    await page.locator('#min-vram').selectOption('48');
    equal(await page.locator('#chart button').count(),2,'VRAM filter includes custom override and A6000');
    await page.locator('#verified-only').check();
    equal(await page.locator('#chart button').count(),1,'verified filter excludes custom rates');
    await reset();
    await page.locator('#university').check();
    equal(await page.locator('#chart button').count(),15,'university opt-in');
    assert.match(await text('cheapest'),/University Server/);checks++;
    await page.locator('#chart button').filter({hasText:'Lightning AI · NVIDIA L4'}).click();
    equal(await page.locator('#provider').inputValue(),'Lightning AI','interactive chart selects provider');
    equal(await text('monthly'),'$94.80','chart selection recalculates');
    const dark = await page.locator('#theme').getAttribute('aria-pressed'); await page.locator('#theme').click();
    equal(await page.locator('#theme').getAttribute('aria-pressed'),dark==='true'?'false':'true','theme toggle');
    await reset();
    await page.locator('#provider').selectOption('Custom Provider'); await fill('rate',.2); await fill('custom-model','=SUM(1,2)');
    await page.locator('#currency').selectOption('EUR');await fill('fx',.9);
    const downloading=page.waitForEvent('download');await page.locator('#export').click();const download=await downloading;
    equal(download.suggestedFilename(),'gpu-cost-comparison.csv','CSV filename');
    const csv=fs.readFileSync(await download.path(),'utf8');
    assert.ok(csv.includes("\"'=SUM(1,2)\""),'CSV escapes formula injection');checks++;
    assert.ok(csv.includes('EUR per USD')&&csv.includes('Monthly USD')&&csv.includes('Display currency'),'CSV includes reproducible currency assumptions');checks++;
    equal(csv.trim().split('\r\n').length,16,'CSV includes all currently compared configurations');
    await reset();
    for (const width of [320,375,768,1280]) {
      await page.setViewportSize({width,height:900});
      equal(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth),true,`no page overflow at ${width}px`);
      equal(await page.locator('#monthly').isVisible(),true,`result visible at ${width}px`);
      equal(await page.locator('#export').isVisible(),true,`CSV control visible at ${width}px`);
    }
    await fill('storage',1000000);await fill('rate',1000000);await fill('hours-number',24);await fill('days-number',31);await fill('gpus-number',8);await fill('tax',100);
    equal(await text('monthly'),'$11,906,000,000.00','large valid amounts remain finite');
    equal(errors.length,0,'no browser JavaScript errors');
    console.log(`PASS: ${checks} checks; calculation, credits, currencies, all dropdowns, sliders, chart, themes, CSV, responsive layouts and boundaries. URL: ${url}`);
  } finally {await browser.close();if(server)await new Promise(resolve=>server.close(resolve));}
})().catch(error=>{console.error(error);process.exitCode=1;});
