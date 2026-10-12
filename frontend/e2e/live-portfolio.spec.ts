import { test, expect } from '@playwright/test';

test('multi-stream candles update and the live toggle stops and resumes subscriptions', async ({page}) => {
  await page.clock.install();
  let subscriptions = [{symbol:'AMZN',source:'yahoo_stream'},{symbol:'AAPL',source:'yahoo_stream'},{symbol:'MSFT',source:'yahoo_stream'}];
  let polls=0, stops=0, starts=0;
  const response=()=>({id:'a'.repeat(32),active:true,interval:60,streams:subscriptions.map(item=>({...item,kind:'stream',status:'receiving',stale:false,latest:{price:101+polls,timestamp:'2026-09-16T14:00:00Z',currency:'USD'},rows:[{timestamp:'2026-09-16T14:00:00Z',open:100,high:105+polls,low:99,close:101+polls,volume:null,tick_count:3+polls}]}))});
  await page.route('**/api/v1/live-sessions**',route=>{
    const request=route.request();
    if(request.url().endsWith('/stop')){stops++;return route.fulfill({json:{active:false}});}
    if(request.method()==='POST'){starts++;subscriptions=request.postDataJSON().subscriptions;}
    else polls++;
    return route.fulfill({json:response()});
  });
  await page.goto('/data/stream');
  await expect(page.getByRole('figure',{name:'AMZN OHLCV candlesticks'}).locator('.highcharts-candlestick-series.highcharts-series .highcharts-point')).toHaveCount(1);
  const amznChart = page.getByRole('figure',{name:'AMZN OHLCV candlesticks'});
  const aaplChart = page.getByRole('figure',{name:'AAPL OHLCV candlesticks'});
  await expect(aaplChart).toBeVisible();
  await expect(amznChart.locator('.highcharts-range-selector-buttons')).toContainText('15m');
  const candle = await amznChart.locator('.highcharts-candlestick-series.highcharts-series .highcharts-point').boundingBox();
  expect(candle!.width).toBeLessThanOrEqual(20);
  expect((await aaplChart.boundingBox())!.y).toBeGreaterThan((await amznChart.boundingBox())!.y + 400);
  await page.screenshot({path:'/private/tmp/quanterm-live-wide.png',fullPage:true});
  await expect(page.locator('.live-quote').first()).toContainText('102');
  await page.clock.runFor(2200);
  await expect.poll(()=>polls).toBeGreaterThan(1);
  await page.getByRole('switch',{name:'Live ticks'}).uncheck();
  await expect.poll(()=>stops).toBe(1);
  const paused=polls;
  await page.clock.runFor(5000);
  expect(polls).toBe(paused);
  await expect(page.getByRole('figure',{name:'AMZN OHLCV candlesticks'})).toBeVisible();
  await page.getByLabel('Symbol',{exact:true}).fill('SPY');
  await page.getByRole('button',{name:'Add stream',exact:true}).click();
  await page.getByRole('switch',{name:'Live ticks'}).check();
  await expect.poll(()=>starts).toBe(2);
  await expect(page.getByRole('figure',{name:'SPY OHLCV candlesticks'})).toBeVisible();
  await page.setViewportSize({width:390,height:844});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  await page.getByRole('switch',{name:'Live ticks'}).uncheck();
});

test('paper portfolio handles multiple instruments and persists filled order books',async({page})=>{
  const name=`Mixed book ${Date.now()}`;
  await page.goto('/portfolio');
  await page.getByLabel('Book name').fill(name);
  await page.getByLabel('Starting cash').fill('10000');
  await page.getByRole('button',{name:'Create portfolio',exact:true}).click();
  await expect(page.getByRole('heading',{name,exact:true})).toBeVisible();
  await page.getByLabel('Instrument symbol').fill('AAPL');
  await page.getByRole('button',{name:'Add instrument',exact:true}).click();
  await expect(page.getByRole('cell',{name:'AAPL · stock',exact:true})).toBeVisible();
  await page.getByLabel('Instrument type').selectOption('option');
  await page.getByLabel('Instrument symbol').fill('AAPL-C');
  await page.getByLabel('Underlying',{exact:true}).fill('AAPL');
  await page.getByLabel('Expiration',{exact:true}).fill('2027-01-15');
  await page.getByLabel('Strike',{exact:true}).fill('200');
  await page.getByRole('button',{name:'Add instrument',exact:true}).click();
  await expect(page.getByRole('cell',{name:'AAPL-C · AAPL 2027-01-15 200 call',exact:true})).toBeVisible();
  await page.getByRole('button',{name:'Orders',exact:true}).click();
  await page.getByLabel('Order instrument').selectOption({label:'AAPL-C · AAPL 2027-01-15 200 call'});
  await page.getByRole('button',{name:'Add paper order',exact:true}).click();
  await page.getByLabel(/^Fill price /).fill('5');
  await page.getByRole('button',{name:'Record fill',exact:true}).click();
  await expect(page.getByRole('cell',{name:'filled',exact:true})).toBeVisible();
  await expect(page.locator('.book-summary')).toContainText('$9,500.00');
  await page.getByRole('button',{name:'Allocation',exact:true}).click();
  await expect(page.getByRole('figure',{name:`${name} allocation`})).toBeVisible();
  await expect(page.getByRole('cell',{name:'Cash',exact:true})).toBeVisible();
  const summary=await (await page.request.get('/api/v1/portfolio/summary')).json();
  expect(summary.books.some((b:{name:string})=>b.name===name)).toBe(true);
  await page.reload();
  await page.getByRole('button',{name,exact:true}).click();
  await page.getByRole('button',{name:'Orders',exact:true}).click();
  await expect(page.getByRole('cell',{name:'filled',exact:true})).toBeVisible();
  await expect(page.locator('.book-summary')).toContainText('$9,500.00');
  await page.setViewportSize({width:390,height:844});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
});

test('tick charts include history and request matching windows and candle intervals', async ({page}) => {
  const requests: {interval:number; lookback:number}[] = [];
  let selection={interval:60,lookback:86400};
  const rows=[
    {timestamp:'2026-09-16T13:50:00Z',open:98,high:101,low:97,close:100,volume:1200,origin:'historical'},
    {timestamp:'2026-09-16T13:55:00Z',open:100,high:102,low:99,close:101,volume:1500,origin:'historical'},
    {timestamp:'2026-09-16T14:00:00Z',open:101,high:103,low:100,close:102,volume:null,tick_count:4,origin:'observed'},
  ];
  await page.route('**/api/v1/live-sessions**',route=>{
    if(route.request().url().endsWith('/stop'))return route.fulfill({json:{active:false}});
    if(route.request().method()==='POST'){selection=route.request().postDataJSON();requests.push(selection);}
    return route.fulfill({json:{id:'b'.repeat(32),active:true,...selection,streams:[{symbol:'AMZN',source:'yahoo_stream',kind:'stream',status:'receiving',stale:false,latest:{price:102,timestamp:'2026-09-16T14:00:00Z'},history:{state:'saved',message:'Loaded saved history.'},rows}]}});
  });
  await page.goto('/data/stream');
  const chart=page.getByRole('figure',{name:'AMZN OHLCV candlesticks'});
  await expect(chart.locator('.highcharts-candlestick-series.highcharts-series .highcharts-point')).toHaveCount(3);
  await expect(page.getByText('History · Loaded saved history.')).toBeVisible();
  await expect(chart.locator('.highcharts-series-1.highcharts-series .highcharts-point')).toHaveCount(2);
  await expect(chart.locator('.highcharts-series-2.highcharts-series .highcharts-point')).toHaveCount(1);
  await page.getByLabel('History window').selectOption('432000');
  await expect.poll(()=>requests.at(-1)?.lookback).toBe(432000);
  await page.getByLabel('Candle interval').selectOption('300');
  await expect.poll(()=>requests.at(-1)?.interval).toBe(300);
  expect(requests.at(-1)?.lookback).toBe(432000);
  await page.getByRole('switch',{name:'Live ticks'}).uncheck();
  await expect(chart.locator('.highcharts-candlestick-series.highcharts-series .highcharts-point')).toHaveCount(3);
});
