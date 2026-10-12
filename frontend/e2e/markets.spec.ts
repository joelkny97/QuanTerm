import { test, expect } from '@playwright/test';
import { mockMarkets } from './fixtures';

test.beforeEach(async ({ page }) => {
  await page.route('**/api/v1/data/quotes', route => route.fulfill({ json: { quotes: [] } }));
});

test('markets home shows world indices by region and cross-asset tabs', async ({ page }) => {
  await mockMarkets(page);
  await page.goto('/');
  const indices = page.getByRole('table', { name: 'World indices' });
  await expect(indices).toContainText('S&P 500');
  await expect(indices).not.toContainText('Nikkei 225');
  await page.getByRole('button', { name: 'Asia-Pacific', exact: true }).click();
  await expect(indices).toContainText('Nikkei 225');
  const cross = page.getByRole('table', { name: 'Cross-asset' });
  await expect(cross).toContainText('EUR/USD');
  await expect(cross).toContainText('1.1000');
  const crypto = page.waitForRequest(request => request.url().includes('group=crypto'));
  await page.getByRole('button', { name: 'Crypto', exact: true }).click();
  await crypto;
  await expect(cross).toContainText('Bitcoin');
  await expect(page.getByRole('region', { name: 'Headline markets' })).toContainText('EUR/USD');
  await expect(page.getByText('Leaders')).toBeVisible();
});

test('selecting an instrument drives the chart and the URL', async ({ page }) => {
  await mockMarkets(page);
  await page.goto('/');
  await expect(page.getByRole('heading', { name: 'S&P 500 · ^GSPC' })).toBeVisible();
  await page.getByRole('table', { name: 'World indices' }).getByRole('button', { name: /Dow Jones/ }).click();
  await expect(page).toHaveURL(/symbol=%5EDJI/);
  await expect(page.getByRole('heading', { name: 'Dow Jones Industrial · ^DJI' })).toBeVisible();
  await expect(page.getByRole('figure', { name: '^DJI OHLCV candlesticks' })).toBeVisible();
  await expect(page.getByRole('link', { name: 'Backtest', exact: true }).last()).toHaveAttribute('href', '/backtest?symbol=%5EDJI');
  const command = page.getByRole('combobox', { name: 'Command' });
  await command.fill('^n225 <go>');
  await command.press('Enter');
  await expect(page.getByRole('heading', { name: 'Nikkei 225 · ^N225' })).toBeVisible();
});

test('live stream ticks update prices and the status bar', async ({ page }) => {
  let subscribed: string[] = [];
  let send: ((message: object) => void) | null = null;
  await mockMarkets(page, socket => {
    send = message => socket.send(JSON.stringify(message));
    socket.onMessage(raw => {
      const message = JSON.parse(String(raw));
      if (message.op === 'sub') subscribed = [...new Set([...subscribed, ...message.symbols])];
    });
  });
  await page.goto('/');
  await expect(page.getByText('Stream live')).toBeVisible();
  await expect.poll(() => subscribed).toContain('^GSPC');
  send!({ type: 'ticks', ticks: [{ s: '^GSPC', p: 5123.45, src: 'stream', t: '2026-10-12T15:01:00Z' }] });
  const row = page.getByRole('table', { name: 'World indices' }).getByRole('row').filter({ hasText: 'S&P 500' });
  await expect(row).toContainText('5,123.45');
  await expect(page.getByRole('region', { name: 'Headline markets' })).toContainText('5,123.45');
  await page.getByRole('link', { name: 'Settings', exact: true }).click();
  await expect.poll(() => subscribed.length).toBeGreaterThan(0);
});

test('the API proxy forwards market routes and query strings to Flask', async ({ request }) => {
  const sessions = await request.get('/api/v1/markets/sessions');
  expect(sessions.ok()).toBeTruthy();
  expect((await sessions.json()).sessions.map((s: { code: string }) => s.code)).toContain('TSE');
  const invalid = await request.get('/api/v1/markets/overview?group=bonds');
  expect(invalid.status()).toBe(400);
  expect((await invalid.json()).error).toContain('unknown market group');
  expect((await request.get('/api/v1/instruments/bad;symbol')).status()).toBe(404);
});
