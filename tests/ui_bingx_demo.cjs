// Run with Playwright, lightweight-charts@4.2.2 and a local Mini App server. All exchange/account data
// and Telegram credentials below are synthetic; no production requests are made.
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const {dirname,join}=require('node:path');
const origin=process.env.UI_TEST_URL||'http://127.0.0.1:8765';
const chartBundle=join(dirname(require.resolve('lightweight-charts')),'dist','lightweight-charts.standalone.production.js');
assert.ok(['127.0.0.1','localhost'].includes(new URL(origin).hostname),'Local server only');

(async()=>{
  const browser=await chromium.launch({headless:true,channel:'chrome'});
  try{
    const page=await browser.newPage({viewport:{width:390,height:844}});
    await page.clock.install();
    const errors=[],calls=[];
    page.on('pageerror',error=>errors.push(error.message));
    const credentials={api_key:'SYNTHETIC-DEMO-KEY',api_secret:'SYNTHETIC-DEMO-SECRET'};
    const stamp='2026-12-02T10:00:00+00:00';
    const disconnected={connected:false,balance:null,unit:'VST',checked_at:null,stale:false};
    let demo=disconnected;
    const profile={first_name:'Tester',language:'en',deposit:120,risk_pct:1,leverage:10,margin:'cross',
      bingx_account:{connected:true,key_hint:'LIVE',checked_at:stamp}};
    await page.route('**/*',async route=>{
      const request=route.request(),url=new URL(request.url());
      if(url.href==='https://unpkg.com/lightweight-charts@4.2.2/dist/lightweight-charts.standalone.production.js'){
        return route.fulfill({path:chartBundle,headers:{'access-control-allow-origin':'*'}});
      }
      if(url.origin!==new URL(origin).origin)return route.abort();
      if(url.pathname==='/static/telegram-web-app.js')return route.fulfill({contentType:'application/javascript',
        body:"window.Telegram={WebApp:{ready(){},expand(){},initData:'SYNTHETIC-SESSION'}};"});
      if(!url.pathname.startsWith('/api/'))return route.continue();
      const method=request.method();calls.push([method,url.pathname]);
      if(url.pathname==='/api/me')return route.fulfill({json:profile});
      if(url.pathname==='/api/signals'||url.pathname.startsWith('/api/market/'))return route.fulfill({json:[]});
      if(url.pathname.startsWith('/api/asset-icon/'))return route.fulfill({status:404});
      if(url.pathname!=='/api/bingx-demo-account')return route.fulfill({status:404,body:'Unexpected API'});
      assert.equal(request.headers()['x-telegram-init-data'],'SYNTHETIC-SESSION');
      if(method==='POST'){
        assert.deepEqual(request.postDataJSON(),credentials);
        demo={connected:true,balance:100000,unit:'VST',checked_at:stamp,stale:false};
      }
      if(method==='DELETE')demo=disconnected;
      return route.fulfill({json:demo});
    });
    await page.goto(origin);
    const local=page.locator('#bingx-demo-account');
    assert.equal(calls.some(([,path])=>path==='/api/bingx-demo-account'),false);
    await page.click('[data-target=settings]');
    await page.waitForFunction(()=>document.querySelector('#demo-connection-badge').dataset.state==='disconnected');
    assert.equal(await local.isVisible(),true);
    assert.equal(await page.locator('#account-balance').textContent(),'120.00');
    assert.equal(await page.locator('#demo-balance').textContent(),'—');
    await page.click('#demo-connection-title');
    await page.fill('#demo-key',credentials.api_key);
    await page.fill('#demo-secret',credentials.api_secret);
    await page.click('#demo-connect');
    await page.waitForFunction(()=>document.querySelector('#demo-balance').textContent==='100,000.00');
    assert.equal(await page.inputValue('#demo-key'),'');
    assert.equal(await page.inputValue('#demo-secret'),'');
    assert.equal(await page.locator('#demo-balance + span').textContent(),'VST');

    // The timer fetches a real zero in the fixture without a refresh click.
    demo={...demo,balance:0};
    await page.clock.fastForward(61_000);
    await page.waitForFunction(()=>document.querySelector('#demo-balance').textContent==='0.00');
    demo={...demo,stale:true};
    await page.click('#demo-refresh');
    await page.waitForFunction(()=>document.querySelector('#demo-connection-badge').dataset.state==='unavailable');
    assert.equal(await page.locator('#demo-balance').textContent(),'0.00');
    for(const [width,height] of [[320,680],[390,844],[844,390],[1280,844]]){
      await page.setViewportSize({width,height});
      for(const lang of ['ru','en','de','fr','es']){
        await page.evaluate(value=>{language=value;applyLanguage();renderDemoAccount();},lang);
        const bounds=await local.boundingBox();
        assert.ok(bounds.x>=0&&bounds.x+bounds.width<=width+1,`${width} / ${lang}`);
        assert.equal(await local.evaluate(el=>el.scrollWidth>el.clientWidth),false,`${width} / ${lang}`);
      }
    }
    await page.click('#demo-connection-title');
    await page.click('#demo-disconnect');
    await page.waitForFunction(()=>document.querySelector('#demo-balance').textContent==='—');
    assert.equal(await page.locator('#account-balance').textContent(),'120,00');
    assert.equal(await page.inputValue('#deposit-input'),'120');
    assert.ok(calls.filter(([method])=>method!=='GET').every(([,path])=>path==='/api/bingx-demo-account'));
    assert.equal(calls.some(([,path])=>path==='/api/bingx-account'),false);
    assert.deepEqual(errors,[]);
    console.log('BingX Demo: connect, auto-sync, stale balance, isolation, disconnect and layout passed.');
  }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
