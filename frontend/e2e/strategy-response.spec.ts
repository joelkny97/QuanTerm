import { test, expect } from '@playwright/test';

for (const [name,response] of [
  ['legacy',{strategies:['buy_and_hold']}],
  ['malformed',{saved:[null],catalog:null}],
] as const) {
  test(`strategy screens tolerate ${name} API responses`,async({page})=>{
    const errors:string[]=[];page.on('pageerror',error=>errors.push(error.message));
    await page.route('**/api/v1/strategies',route=>route.fulfill({json:response}));
    await page.route('**/api/v1/data/quotes',route=>route.fulfill({json:{quotes:[]}}));
    await page.goto('/backtest');
    await expect(page.getByRole('combobox',{name:'Saved strategy',exact:true})).toBeVisible();
    await expect(page.getByRole('alert').filter({hasText:'strategies'})).toBeVisible();
    await expect(page.getByRole('button',{name:'Run backtest',exact:true})).toBeEnabled();
    await page.goto('/strategies');
    await expect(page.getByRole('heading',{name:'Strategy builder',exact:true})).toBeVisible();
    await expect(page.getByRole('status')).toContainText('catalog is unavailable');
    expect(errors).toEqual([]);
  });
}
