/* Exercises a temporary FastAPI workspace. Started by scripts/study_smoke.py. */
const assert = require('node:assert/strict');
const { chromium } = require('playwright');
const origin = process.env.STUDY_TEST_ORIGIN;
if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin)) throw Error('Expected local test server');

(async () => {
  const browser = await chromium.launch({
    executablePath:process.env.CHROMIUM_EXECUTABLE || undefined,
    args: JSON.parse(process.env.CHROMIUM_ARGS || '[]'),
  });
  async function checkLayout(page) {
    const fits = await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1);
    assert.ok(fits, 'Page spills horizontally');
  }
  try {
    for (const width of [360,1280]) {
      const context = await browser.newContext({ viewport: {width, height: 900} });
      const page = await context.newPage();
      const errors = [];
      page.setDefaultTimeout(10000);
      page.on('pageerror', e => errors.push(e.message));
      await page.goto(origin);
      await page.getByLabel('Access Token').fill(process.env.STUDY_TEST_TOKEN);
      await page.getByRole('button',{name:'Connect Session'}).click();
      await page.getByRole('button',{name:'Research',exact:true}).click();
      await page.getByText('Incomplete · 2 / 135 scored').waitFor();
      await checkLayout(page);
      await page.getByLabel('Stage',{exact:true}).selectOption('2');
      const [file] = await Promise.all([page.waitForEvent('download'),page.getByText('Download report ZIP').click()]);
      assert.equal(file.suggestedFilename(),'sample-acoustic.zip');
      assert.equal(await file.failure(),null);
      await page.getByRole('button',{name:'System',exact:true}).click();
      await page.getByText(/API online/).waitFor();
      await checkLayout(page);
      await context.clearCookies();
      const listener = await context.newPage();
      listener.setDefaultTimeout(10000);
      listener.on('pageerror', e => errors.push(e.message));
      await listener.goto(origin + '/#listen');
      await listener.getByLabel('Invitation code').fill(JSON.parse(process.env.STUDY_TEST_CODES)[width===360 ? 0 : 1]);
      await listener.getByRole('checkbox').check();
      await listener.getByText('Start or resume').click();
      await listener.locator('audio').nth(1).waitFor();
      await checkLayout(listener);
      for (const player of await listener.locator('audio').all()) {
        await player.evaluate(element => {element.muted = true; return element.play();});
      }
      for(const field of await listener.getByRole('group').all()) await field.getByLabel('4').check();
      await listener.getByText('Save and continue').click();
      await listener.getByText('Thank you. Your ratings have been saved.').waitFor();
      assert.deepEqual(errors,[]);
      console.log('PASS ' + width + 'px: login, research, download, system, listening and submission');
      await context.close();
    }
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
