import { test, expect } from '@playwright/test';

test('paper order replay and pair backtests save reports without changing working orders',async({page,request})=>{
  const name=`Backtest book ${Date.now()}`;
  const post=async(path:string,data:object)=>{const r=await request.post(`/api/v1/${path}`,{data});expect(r.ok()).toBeTruthy();return r.json();};
  let book=await post('portfolio-books',{name,cash:10000});
  for(const symbol of ['PAIR-A','PAIR-B'])book=await post(`portfolio-books/${book.id}/instruments`,{kind:'stock',symbol});
  book=await post(`portfolio-books/${book.id}/orders`,{instrument_id:book.instruments[0].id,side:'buy',type:'market',quantity:2});
  const datasetIds:string[]=[];
  for(const [index,symbol] of ['PAIR-A','PAIR-B'].entries()){
    const rows=[100,101,99,102,98,104,101,99,100,103,97,100].map((p,n)=>{const price=index===0?p:100;return {timestamp:`2026-01-${String(n+1).padStart(2,'0')}`,symbol,open:price,high:price+2,low:price-2,close:price,volume:1000};});
    datasetIds.push((await post('datasets',{symbol,interval:'1d',rows})).id);
  }
  await page.goto('/portfolio');
  await page.getByRole('button',{name,exact:true}).click();
  await page.getByRole('button',{name:'Backtest',exact:true}).click();
  await page.getByLabel('Dataset for PAIR-A').selectOption(datasetIds[0]);
  await page.getByRole('button',{name:'Run paper backtest',exact:true}).click();
  await expect(page.getByRole('heading',{name:'Paper backtest report',exact:true})).toBeVisible();
  await expect(page.getByRole('figure',{name:'Paper portfolio equity'}).locator('svg').first()).toBeVisible();
  expect((await (await request.get(`/api/v1/portfolio-books/${book.id}`)).json()).orders[0].status).toBe('pending');
  await page.getByLabel('Paper strategy').selectOption('pair_ratio');
  await page.getByLabel('Pair leg A').selectOption(book.instruments[0].id);
  await page.getByLabel('Pair leg B').selectOption(book.instruments[1].id);
  await page.getByLabel('Dataset for PAIR-B').selectOption(datasetIds[1]);
  await page.getByLabel('Lookback bars').fill('3');
  await page.getByLabel('Entry z-score').fill('1');
  await page.getByLabel('Stop z-score').fill('20');
  await page.getByRole('button',{name:'Run paper backtest',exact:true}).click();
  await expect(page.getByRole('heading',{name:'Paper backtest report',exact:true})).toBeVisible();
  await expect(page.getByRole('cell',{name:'open_pair',exact:true}).first()).toBeVisible();
  await page.reload();await page.getByRole('button',{name,exact:true}).click();
  await page.getByRole('button',{name:'Backtest',exact:true}).click();
  await expect(page.getByLabel('Saved paper backtest').locator('option')).toHaveCount(3);
  await page.getByLabel('Saved paper backtest').selectOption({index:1});
  await expect(page.getByRole('heading',{name:'Paper backtest report',exact:true})).toBeVisible();
  await page.setViewportSize({width:390,height:844});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  await page.goto('/strategies/pair_ols');
  await expect(page.getByRole('heading',{name:'Pair OLS spread mean reversion',exact:true})).toBeVisible();
});
