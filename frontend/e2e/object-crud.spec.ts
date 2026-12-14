import { test, expect } from '@playwright/test';

test('manage objects is one table per kind with rename, edit and delete per row and bulk delete', async ({ page, request }) => {
  const post = async (path: string, data: object) => { const r = await request.post(`/api/v1/${path}`, { data }); expect(r.ok()).toBeTruthy(); return r.json(); };
  const stamp = Date.now();
  const strategy = await post('strategies', { name: `CRUD ${stamp}`, definition: { kind: 'buy_and_hold' } });
  const extra = await post('strategies', { name: `Spare ${stamp}`, definition: { kind: 'buy_and_hold' } });
  const dataset = await post('datasets', { symbol: 'CRUD', rows: [{ timestamp: '2026-01-01', open: 10, high: 11, low: 9, close: 10, volume: 100 }] });
  const book = await post('portfolio-books', { name: `Book ${stamp}`, cash: 1000 });
  page.on('dialog', dialog => dialog.accept());
  await page.goto('/objects');
  await expect(page).toHaveURL('/library/objects');

  const table = page.getByRole('table', { name: 'Strategies' });
  const row = table.getByRole('row').filter({ hasText: strategy.id.slice(0, 8) });
  await row.getByRole('button', { name: 'Rename' }).click();
  await row.getByLabel(/New name for/).fill(`Edited ${stamp}`);
  await row.getByRole('button', { name: 'Save' }).click();
  await expect(page.getByRole('status')).toHaveText(`Renamed to Edited ${stamp}.`);
  await expect(row).toContainText(`Edited ${stamp}`);
  await row.getByRole('button', { name: 'Edit' }).click();
  await page.getByLabel('Strategy definition (JSON)').fill(JSON.stringify({ kind: 'moving_average', parameters: { fast: 2, slow: 5 } }));
  await page.getByRole('button', { name: 'Save definition' }).click();
  await expect(page.getByRole('status')).toContainText('revision 3');
  expect((await (await request.get(`/api/v1/strategies/${strategy.id}`)).json()).definition.kind).toBe('moving_average');

  await page.getByLabel('Search strategies').fill(String(stamp));
  await page.getByLabel('Select all strategies').check();
  await page.getByRole('button', { name: 'Delete selected (2)' }).click();
  await expect(page.getByRole('status')).toHaveText('Deleted 2 strategies.');
  for (const id of [strategy.id, extra.id]) expect((await request.get(`/api/v1/strategies/${id}`)).status()).toBe(404);

  await page.getByRole('tab', { name: /^Datasets/ }).click();
  await expect(page).toHaveURL(/type=datasets/);
  const data = page.getByRole('table', { name: 'Datasets' }).getByRole('row').filter({ hasText: dataset.id.slice(0, 8) });
  await data.getByRole('button', { name: 'Rename' }).click();
  await data.getByLabel(/New name for/).fill('Renamed dataset');
  await data.getByLabel(/New name for/).press('Enter');
  await expect(page.getByRole('status')).toHaveText('Renamed to Renamed dataset.');
  expect((await (await request.get(`/api/v1/datasets/${dataset.id}`)).json()).name).toBe('Renamed dataset');
  await data.getByRole('button', { name: 'Delete' }).click();
  await expect(page.getByRole('status')).toHaveText('Deleted Renamed dataset.');

  await page.getByRole('tab', { name: /^Paper books/ }).click();
  const paper = page.getByRole('table', { name: 'Paper books' }).getByRole('row').filter({ hasText: book.id.slice(0, 8) });
  await paper.getByRole('button', { name: 'Edit' }).click();
  await page.getByLabel('Starting cash').fill('2000');
  await page.getByRole('button', { name: 'Save cash' }).click();
  await expect(page.getByRole('status')).toHaveText('Starting cash set to 2000.');
  expect((await (await request.get(`/api/v1/portfolio-books/${book.id}`)).json()).cash).toBe('2000');
  for (const symbol of ['AAPL', 'MSFT']) await post(`portfolio-books/${book.id}/instruments`, { symbol, kind: 'stock' });
  await paper.getByRole('button', { name: 'Close' }).click();
  await paper.getByRole('button', { name: 'Edit' }).click();
  const instruments = page.getByRole('region', { name: 'Instruments' });
  await instruments.getByLabel('Select all instruments').check();
  await instruments.getByRole('button', { name: 'Delete selected (2)' }).click();
  await expect(page.getByRole('status')).toHaveText('Deleted 2 instruments.');
  expect((await (await request.get(`/api/v1/portfolio-books/${book.id}`)).json()).instruments).toHaveLength(0);
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await paper.getByRole('button', { name: 'Delete' }).click();
  await expect(page.getByRole('status')).toHaveText(`Deleted Book ${stamp}.`);
});
