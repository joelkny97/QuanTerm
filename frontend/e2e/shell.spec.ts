import { test, expect } from '@playwright/test';
import { mockMarkets } from './fixtures';

test.beforeEach(async ({ page }) => {
  await mockMarkets(page);
  await page.route('**/api/v1/data/quotes', route => route.fulfill({ json: { quotes: [] } }));
});

test('theme and rail preferences persist across reloads', async ({ page }) => {
  await page.goto('/');
  const root = page.locator('html');
  await expect(root).toHaveAttribute('data-theme', 'dark');
  await page.getByRole('button', { name: 'Toggle light and dark theme' }).click();
  await expect(root).toHaveAttribute('data-theme', 'light');
  await page.getByRole('button', { name: 'Collapse or expand navigation' }).click();
  await expect(root).toHaveAttribute('data-rail', 'collapsed');
  await page.reload();
  await expect(root).toHaveAttribute('data-theme', 'light');
  await expect(root).toHaveAttribute('data-rail', 'collapsed');
  await page.getByRole('link', { name: 'Portfolio', exact: true }).click();
  await expect(page.getByRole('link', { name: 'Portfolio', exact: true })).toHaveAttribute('aria-current', 'page');
  await page.getByRole('button', { name: 'Toggle light and dark theme' }).click();
  await page.getByRole('button', { name: 'Collapse or expand navigation' }).click();
  await expect(root).toHaveAttribute('data-theme', 'dark');
});

test('command bar opens with a shortcut and routes symbol commands', async ({ page }) => {
  await page.goto('/');
  await page.locator('body').press('/');
  const command = page.getByRole('combobox', { name: 'Command' });
  await expect(command).toBeFocused();
  await command.fill('bt aapl');
  await expect(page.getByRole('option').first()).toContainText('Backtest AAPL');
  await command.press('Enter');
  await expect(page).toHaveURL('/backtest?symbol=AAPL');
  await expect(page.getByLabel('Symbol', { exact: true })).toHaveValue('AAPL');
  await command.fill('opt');
  await command.press('Enter');
  await expect(page).toHaveURL('/data/options');
  await expect(page.getByRole('link', { name: 'Options', exact: true })).toHaveAttribute('aria-current', 'page');
});

test('every workspace fits a phone viewport without horizontal scrolling', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  for (const path of ['/', '/backtest', '/portfolio', '/data/historical', '/strategies', '/library', '/library/objects', '/settings']) {
    await page.goto(path);
    await expect(page.getByRole('navigation', { name: 'Main navigation' })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), path).toBe(true);
  }
});

test('jobs tray lists completed runs and settings report the worker backend', async ({ page }) => {
  await page.goto('/backtest');
  await page.getByRole('button', { name: 'Run backtest' }).click();
  await expect(page.getByRole('status')).toHaveText('Run complete');
  await page.getByRole('button', { name: /Jobs idle|job running/ }).click();
  const panel = page.getByRole('dialog', { name: 'Background jobs' });
  await expect(panel).toContainText('Local API queue');
  await expect(panel.getByText('succeeded').first()).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(panel).toHaveCount(0);
  await page.goto('/settings');
  await expect(page.getByRole('heading', { name: 'Background workers' })).toBeVisible();
  await expect(page.getByText('Local thread pool inside the API process')).toBeVisible();
});
