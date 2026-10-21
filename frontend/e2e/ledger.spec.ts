import { test, expect } from '@playwright/test';
import { mockMarkets } from './fixtures';

const CHASE = `Account: Chase Total Checking ...1234
Details,Posting Date,Description,Amount,Type,Balance
DEBIT,09/29/2026,"WHOLE FOODS MARKET #123",-84.12,DEBIT_CARD,8412.55
CREDIT,09/15/2026,"ACME CORP PAYROLL PPD",4200.00,ACH_CREDIT,8496.67
DEBIT,09/02/2026,"ROCKET MORTGAGE PMT",-2650.00,ACH_DEBIT,4296.67
CREDIT,08/31/2026,"ACME CORP PAYROLL PPD",4200.00,ACH_CREDIT,6946.67
DEBIT,08/20/2026,"CHASE CREDIT CRD AUTOPAY",-1200.00,ACH_DEBIT,2746.67
DEBIT,08/12/2026,"TRADER JOE S #55",-120.00,DEBIT_CARD,3946.67
DEBIT,08/02/2026,"ROCKET MORTGAGE PMT",-2650.00,ACH_DEBIT,4066.67
CREDIT,08/01/2026,"ACME CORP PAYROLL PPD",4200.00,ACH_CREDIT,6716.67
`;
const AMEX = `Date,Description,Amount
09/25/2026,UBER *TRIP,23.10
09/24/2026,NETFLIX.COM,15.49
09/20/2026,ONLINE PAYMENT - THANK YOU,-1200.00
`;

test('balance sheet import: statements become suggestions, applied ones fill the sheet', async ({ page, request }) => {
  await mockMarkets(page);
  await page.route('**/api/v1/data/quotes', route => route.fulfill({ json: { quotes: [] } }));
  const sheet = await (await request.post('/api/v1/balance-sheets', { data: { name: `Import ${Date.now()}` } })).json();
  await page.goto('/portfolio/balance-sheet');
  await page.getByLabel('Balance sheet', { exact: true }).selectOption(sheet.id);
  await page.getByRole('group', { name: 'Balance sheet views' }).getByRole('button', { name: 'Import & transactions' }).click();
  await expect(page.getByText(/never by an AI model/)).toBeVisible();

  await page.getByLabel('Statement files').setInputFiles([
    { name: 'Chase1234_Activity.csv', mimeType: 'text/csv', buffer: Buffer.from(CHASE) },
    { name: 'amex_activity.csv', mimeType: 'text/csv', buffer: Buffer.from(AMEX) },
    { name: 'statement.pdf', mimeType: 'application/pdf', buffer: Buffer.from('%PDF-1.7') },
  ]);
  const results = page.locator('.upload-results');
  await expect(results.locator('li').filter({ hasText: 'Chase1234_Activity.csv' })).toContainText('Chase Checking …1234: 8 new transactions');
  await expect(results.locator('li.bad')).toContainText('PDF statements are not supported');

  const suggestions = page.locator('.proposal');
  const checking = suggestions.filter({ hasText: 'Chase Checking …1234: $8,412.55' });
  await expect(checking.getByRole('checkbox')).toBeChecked();
  const card = suggestions.filter({ hasText: 'American Express' });
  await card.getByRole('checkbox').check();
  await expect(page.getByRole('button', { name: /Apply 2 selected/ })).toBeDisabled();
  await card.getByLabel(/value for/).fill('980.25');
  await page.getByRole('button', { name: /Apply 2 selected/ }).click();
  await expect(checking).toHaveCount(0);

  await page.getByRole('group', { name: 'Balance sheet views' }).getByRole('button', { name: 'Balance sheet', exact: true }).click();
  await expect(page.locator('.kpi').filter({ has: page.getByText('Net worth', { exact: true }) })).toContainText('$7,432');
  await expect(page.locator('.balance-item').filter({ hasText: 'Chase Checking …1234' })).toContainText('$8,413');

  await page.getByRole('group', { name: 'Balance sheet views' }).getByRole('button', { name: 'Import & transactions' }).click();
  await expect(page.locator('.kpi').filter({ hasText: 'Income / month' })).toContainText('$6,300'); // two paydays in August
  const netflix = page.locator('.ledger-table tr').filter({ hasText: 'NETFLIX.COM' });
  await netflix.getByRole('checkbox', { name: 'always' }).check();
  await netflix.getByLabel(/Category for NETFLIX/).selectOption('subscriptions');
  await expect(page.locator('.ledger-rule ~ ul')).toContainText('NETFLIX.COM');
  await expect(netflix).toContainText('you');

  await page.getByRole('button', { name: 'Remove amex_activity.csv' }).click();
  await expect(page.locator('.ledger-table tr').filter({ hasText: 'NETFLIX.COM' })).toHaveCount(0);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await request.delete(`/api/ledger/v1/ledger/sheets/${sheet.id}`);
  await request.delete(`/api/v1/balance-sheets/${sheet.id}`);
});

test('ledger routes pass through their own proxy and nothing else does', async ({ request }) => {
  expect((await (await request.get('/api/ledger/health')).json()).llm).toBe(false);
  expect((await request.get('/api/ledger/v1/ledger/catalog')).ok()).toBeTruthy();
  expect((await request.get('/api/ledger/v1/ledger/sheets/not-an-id/documents')).status()).toBe(404);
  expect((await request.post(`/api/ledger/v1/ledger/sheets/${'f'.repeat(32)}/documents`, { multipart: { files: { name: 'x.csv', mimeType: 'text/csv', buffer: Buffer.from(AMEX) } } })).status()).toBe(404);
});
