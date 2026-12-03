// Run against the local Mini App in DEMO_MODE. The profile and initial signal
// feed are real local API responses; no third-party requests leave the browser.
const assert = require('node:assert/strict');
const {chromium} = require('playwright');

const origin = new URL(process.env.UI_TEST_URL || 'http://127.0.0.1:8873').origin;
assert.ok(['127.0.0.1', 'localhost'].includes(new URL(origin).hostname));
const pairs = ['BTC', 'ETH', 'SOL', 'DOT', 'SUI'];

(async () => {
  const browser = await chromium.launch({headless: true, channel: 'chrome'});
  try {
    const page = await browser.newPage({viewport: {width: 390, height: 844}});
    const errors = [], marketRequests = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.route('**/*', async route => {
      const url = new URL(route.request().url());
      if (url.origin !== origin) return route.abort();
      if (url.pathname.startsWith('/api/market/')) {
        marketRequests.push(url.pathname);
        return route.fulfill({json: []});
      }
      if (url.pathname.startsWith('/api/asset-icon/')) return route.fulfill({status: 404});
      return route.continue();
    });
    const me = page.waitForResponse(response => response.url() === origin + '/api/me');
    const feed = page.waitForResponse(response => response.url() === origin + '/api/signals');
    await page.goto(origin);
    const [meResponse, feedResponse] = await Promise.all([me, feed]);
    assert.equal(meResponse.status(), 200);
    assert.deepEqual((await meResponse.json()).signal_markets, pairs.map(pair => pair + '_USDT'));
    assert.equal(feedResponse.status(), 200);
    assert.ok((await feedResponse.json()).every(signal => pairs.includes(signal.symbol.split('_')[0])));

    await page.waitForFunction(count => document.querySelectorAll('.major-market-card').length === count, pairs.length);
    assert.deepEqual(await page.locator('.major-market-card strong').allTextContents(), pairs.map(pair => pair + ' / USDT'));
    await page.waitForFunction(() => document.querySelector('#chart-title').textContent === 'BITCOIN MARKET');
    await page.waitForResponse(response => response.url().includes('/api/market/BTC_USDT'), {timeout: 2000}).catch(() => {});
    assert.ok(marketRequests.includes('/api/market/BTC_USDT'));
    for (const width of [320, 390, 768]) {
      await page.setViewportSize({width, height: 844});
      for (const view of ['overview', 'signals']) {
        await page.locator(`[data-target=${view}]`).click();
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false);
      }
    }
    await page.locator('.signal-group-field summary').click();
    assert.deepEqual(await page.locator('#signal-group input').evaluateAll(nodes => nodes.map(n => n.dataset.groupId)),
      ['ALL', 'core_btc', 'core_eth', 'core_sol', 'l1']);
    assert.match(await page.locator('#signal-group label').last().textContent(), /DOT, SUI/);
    assert.deepEqual(errors, []);
    console.log('Mini App: real demo API → five markets, four selectable groups, BTC default; widths 320/390/768.');
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
