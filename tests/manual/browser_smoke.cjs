const { chromium } = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const assert = require('node:assert/strict');
const out = process.cwd() + '/docs/test-evidence';
const base = 'http://localhost:3001';
const api = process.env.TEST_API_URL || 'http://localhost:8001';
(async () => {
  const browser = await chromium.launch({ channel: 'chrome', headless: true });
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  try {
    const page = await context.newPage();
    page.on('pageerror', e => console.log('JS_ERROR', e.message.slice(0,300)));
    page.on('console', m => { if (m.type() === 'error') console.log('CONSOLE', m.text().slice(0,200)); });
    page.on('requestfailed', r => { if (r.failure()?.errorText !== 'net::ERR_ABORTED') console.log('NETWORK', new URL(r.url()).origin + new URL(r.url()).pathname, r.failure()?.errorText); });
    page.on('response', r => {
      if (r.url().startsWith(api) && r.request().method() !== 'OPTIONS') console.log('API', r.request().method(), new URL(r.url()).pathname, r.status());
      else if (r.status() >= 400) console.log('HTTP', new URL(r.url()).origin + new URL(r.url()).pathname, r.status());
    });
    await page.goto(base, {waitUntil:'domcontentloaded', timeout:90000});
    await page.getByRole('heading', {level:1}).waitFor();
    await page.getByRole('button',{name:'Toggle Dark/Light Mode'}).waitFor();
    for (const [width, height] of [[1440,900], [768,1024], [390,844], [320,568]]) {
      await page.setViewportSize({width,height});
      await page.screenshot({path:out+'/final-landing-'+width+'.png'});
      if (width < 1024) {
        const menu = page.getByRole('button',{name:'Toggle Navigation Menu'});
        const bounds = await menu.boundingBox();
        assert.ok(bounds && bounds.x + bounds.width <= width, 'Menu fits inside the viewport');
        await menu.click();
        await page.getByRole('link',{name:'Marketplace',exact:true}).waitFor();
        await menu.click();
        console.log('MENU',width,'opened and closed');
      }
      const metrics = await page.evaluate(() => ({width: innerWidth, height: innerHeight, scrollWidth: document.documentElement.scrollWidth}));
      assert.equal(metrics.scrollWidth, width);
      console.log('VIEWPORT', JSON.stringify(metrics));
    }
    await page.setViewportSize({width:1440,height:900});
    await page.goto(api+'/docs', {waitUntil:'domcontentloaded'});
    await page.locator('#swagger-ui .info').waitFor({timeout:20000});
    await page.screenshot({path:out+'/api-docs.png'});
    console.log('DOCS', await page.title(), 'HEALTH', await (await context.request.get(api+'/health')).json());
    await page.goto(base+'/register', {waitUntil:'domcontentloaded',timeout:90000});
    console.log('REGISTER', (await page.locator('main').innerText().catch(()=>page.locator('body').innerText())).slice(0,1300));
    console.log('FIELDS', await page.locator('input').evaluateAll(els=>els.map(x=>({id:x.id,type:x.type,placeholder:x.placeholder}))));
    await page.goto(base+'/login', {waitUntil:'domcontentloaded',timeout:90000});
    console.log('LOGIN', (await page.locator('body').innerText()).slice(0,1100));
    console.log('BROWSER', browser.version());
  } finally { await browser.close(); }
})().catch(e=>{console.error(e);process.exitCode=1});
