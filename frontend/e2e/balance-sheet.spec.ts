import { test, expect } from '@playwright/test';
import { mockMarkets } from './fixtures';

test('balance sheet: create a sheet, add assets and liabilities, see net worth, ratios and history', async ({ page, request }) => {
  await mockMarkets(page);
  await page.route('**/api/v1/data/quotes', route => route.fulfill({ json: { quotes: [] } }));
  await page.route('**/api/v1/portfolio-books', route => route.request().method() === 'GET' ? route.fulfill({ json: { books: [] } }) : route.continue());
  const kpi = (label: string) => page.locator('.kpi').filter({ has: page.getByText(label, { exact: true }) });
  // The real API runs behind the proxy (an isolated test database); only market data is mocked.
  await page.goto('/portfolio/balance-sheet');
  await expect(page.getByRole('navigation', { name: 'Portfolio views' }).getByRole('link', { name: 'Balance sheet' })).toHaveAttribute('aria-current', 'page');
  await expect(page.getByRole('link', { name: 'Portfolio' }).first()).toHaveAttribute('aria-current', 'page');

  const name = `Household ${Date.now()}`;
  await page.getByLabel('Name', { exact: true }).first().fill(name);
  await page.getByRole('button', { name: 'Create sheet' }).click();
  await expect(page.getByLabel('Balance sheet', { exact: true })).toContainText(name);

  const form = page.locator('.balance-form');
  await form.getByLabel('Name').fill('Savings');
  await form.getByLabel('Value', { exact: true }).fill('18000');
  await form.getByRole('button', { name: 'Add asset' }).click();
  await expect(kpi('Net worth')).toContainText('$18,000');

  await form.getByLabel('Name').fill('Apple shares');
  await form.getByLabel('Category').selectOption('investments');
  await form.getByLabel('Valued by').selectOption('holding');
  await form.getByLabel('Symbol').fill('aapl');
  await form.getByLabel('Quantity').fill('10');
  await form.getByLabel('Fallback value (optional)').fill('2000');
  await form.getByRole('button', { name: 'Add asset' }).click();
  await expect(page.locator('.balance-item').filter({ hasText: 'Apple shares' })).toContainText('10 AAPL');
  await expect(kpi('Assets')).toContainText('$20,000');
  await expect(page.locator('.balance-notes')).toContainText('no market quote for AAPL');

  await page.getByRole('group', { name: 'Item kind' }).getByRole('button', { name: 'Liability' }).click();
  await form.getByLabel('Name').fill('Car loan');
  await form.getByLabel('Category').selectOption('auto_loan');
  await form.getByLabel('Balance owed').fill('8000');
  await form.getByLabel('Interest rate (APR %)').fill('7');
  await form.getByLabel('Monthly payment').fill('450');
  await form.getByRole('button', { name: 'Add liability' }).click();
  await expect(kpi('Net worth')).toContainText('$12,000');
  await expect(page.locator('.balance-item').filter({ hasText: 'Car loan' })).toContainText('7% APR · $450/mo');

  await page.getByLabel('Monthly take-home income').fill('9000');
  await page.getByLabel('Monthly expenses').fill('4000');
  await page.getByRole('button', { name: 'Save income & expenses' }).click();
  const ratios = page.locator('.ratio-list');
  await expect(ratios.locator('li').filter({ hasText: 'Emergency fund' })).toContainText('5 months');
  await expect(ratios.locator('li').filter({ hasText: 'Debt to income' })).toContainText('5%');
  await expect(ratios.locator('li').filter({ hasText: 'Savings rate' })).toContainText('56%');

  await page.getByRole('button', { name: 'Edit Car loan' }).click();
  await form.getByLabel('Balance owed').fill('6000');
  await form.getByRole('button', { name: 'Save changes' }).click();
  await expect(kpi('Net worth')).toContainText('$14,000');
  await expect(page.getByText(/First snapshot: \$14,000/)).toBeVisible();

  const sheets = (await (await request.get('/api/v1/balance-sheets')).json()).sheets as { id: string; name: string }[];
  const created = sheets.find(sheet => sheet.name === name)!;
  expect((await request.get(`/api/v1/balance-sheets/${created.id}/snapshots`)).ok()).toBeTruthy();
  page.once('dialog', dialog => void dialog.accept());
  await page.getByRole('button', { name: 'Delete sheet' }).click();
  await expect(page.getByRole('option', { name: new RegExp(name) })).toHaveCount(0);  // gone (the picker hides when no sheets remain)
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
});

test('balance sheet routes pass through the API proxy', async ({ request }) => {
  expect((await (await request.get('/api/v1/balance-sheets/catalog')).json()).liabilities.map((c: { key: string }) => c.key)).toContain('mortgage');
  expect((await request.post('/api/v1/balance-sheets', { data: { name: '' } })).status()).toBe(400);
  const sheet = await (await request.post('/api/v1/balance-sheets', { data: { name: 'Proxy check' } })).json();
  expect((await request.post(`/api/v1/balance-sheets/${sheet.id}/items`, { data: { kind: 'asset', category: 'cash', name: 'Cash', value: 5 } })).status()).toBe(201);
  expect((await request.patch(`/api/v1/balance-sheets/${sheet.id}`, { data: { monthly_expenses: 1 } })).ok()).toBeTruthy();
  expect((await request.delete(`/api/v1/balance-sheets/${sheet.id}`)).ok()).toBeTruthy();
});
