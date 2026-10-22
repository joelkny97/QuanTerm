import { test, expect } from '@playwright/test';

function arBars(symbol: string) {
  let price = 100, previous = 0, seed = 7;
  const random = () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647 - 0.5; };
  return Array.from({ length: 700 }, (_, i) => {
    previous = 0.35 * previous + random() * 0.02;
    price *= Math.exp(previous);
    const date = new Date(Date.now() - (720 - i) * 864e5).toISOString().slice(0, 10);
    return { symbol, timestamp: date, open: price, high: price * 1.002, low: price * 0.998, close: price, volume: 1000 };
  });
}

test('ML notebook: run cells locally, send a training set, train in the kernel and import the model', async ({ page, request }) => {
  test.setTimeout(120_000);
  const symbol = `NB${Date.now() % 100000}`;
  const datasetId = (await (await request.post('/api/v1/datasets', { data: { symbol, interval: '1d', backtest_ready: true, rows: arBars(symbol) } })).json()).id;
  await page.goto(`/research?symbols=${symbol}&datasets=${datasetId}`);
  await page.getByRole('button', { name: 'ML model', exact: true }).click();
  await page.getByLabel('Label horizon').fill('1');
  await page.getByRole('button', { name: 'Notebook · Jupyter' }).click();

  await page.getByRole('button', { name: 'New', exact: true }).click();
  await expect(page.getByLabel('Notebook name')).toHaveValue('Untitled notebook');
  await page.getByRole('button', { name: 'Connect', exact: true }).click();
  await expect(page.getByRole('status').filter({ hasText: /CPUs · no GPU|GPU/ })).toBeVisible({ timeout: 30_000 });

  await page.getByLabel('Cell 2 source').fill('x = 6 * 7\nprint("answer", x)\nx');
  await page.getByRole('button', { name: 'Run cell 2' }).click();
  await expect(page.getByLabel('Cell 2 output')).toContainText('answer 42');
  await page.getByLabel('Cell 3 source').fill('1 / 0');
  await page.getByRole('button', { name: 'Run cell 3' }).click();
  await expect(page.getByLabel('Cell 3 output')).toContainText('ZeroDivisionError');
  await page.getByRole('button', { name: 'Delete cell 3' }).click();
  await page.getByRole('button', { name: 'Delete cell 3' }).click();  // the starter's plot cell needs network data

  await page.getByRole('button', { name: 'Send training set' }).click();
  await expect(page.getByText(/Sent \d{3} rows to quanterm_data\//)).toBeVisible({ timeout: 30_000 });
  const trainingCell = page.getByRole('textbox', { name: /Cell \d+ source/ }).filter({ hasText: 'qt.cross_validate' });
  await expect(trainingCell).toBeVisible();
  const label = await trainingCell.getAttribute('aria-label');
  const number = label!.match(/\d+/)![0];
  await page.getByRole('button', { name: `Run cell ${number}`, exact: true }).click();
  await expect(page.getByLabel(`Cell ${number} output`)).toContainText('use "Import model" in QuanTerm', { timeout: 60_000 });

  await page.getByRole('button', { name: 'Import model' }).click();
  await expect(page.getByText(/trained in a notebook on This computer/)).toBeVisible({ timeout: 30_000 });
  await expect(page.getByText('Mean AUC (CV)')).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Cross-validation folds' })).toBeVisible();

  await page.getByRole('button', { name: 'Notebook · Jupyter' }).click();
  await expect(page.getByLabel(`Cell 2 output`)).toContainText('answer 42');  // outputs were saved with the notebook
  await expect(page.getByRole('link', { name: 'Download .ipynb' })).toHaveAttribute('href', /\/api\/v1\/notebooks\/[a-f0-9]{32}\/ipynb/);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.getByRole('button', { name: 'Disconnect' }).click();
});

test('adding a GPU runtime shows the Colab setup cell and refuses an unreachable server', async ({ page }) => {
  await page.goto('/research');
  await page.getByRole('button', { name: 'ML model', exact: true }).click();
  await page.getByRole('button', { name: 'Notebook · Jupyter' }).click();
  await page.getByRole('button', { name: 'Add GPU runtime' }).click();
  const form = page.getByRole('group', { name: 'Add a GPU runtime' });
  await expect(form.locator('pre')).toContainText('cloudflared-linux-amd64');
  await expect(form).toContainText('paid compute units');
  await form.getByLabel('Server URL').fill('http://127.0.0.1:9/');
  await form.getByLabel('Token').fill('not-a-real-token');
  await form.getByRole('button', { name: 'Test & save runtime' }).click();
  await expect(form.getByRole('alert')).toContainText('cannot reach the Jupyter server');
  await form.getByLabel('Provider').selectOption('jupyterhub');
  await expect(form.getByLabel('User name')).toBeVisible();
});

test('notebook routes pass through the proxy', async ({ request }) => {
  expect((await request.get('/api/v1/notebooks/catalog')).ok()).toBeTruthy();
  expect((await request.get('/api/v1/notebooks/runtimes')).ok()).toBeTruthy();
  expect((await request.get(`/api/v1/notebooks/${'c'.repeat(32)}`)).status()).toBe(404);
  expect((await request.post('/api/v1/notebooks/runtimes/local/format-disk', { data: {} })).status()).toBe(404);
  expect((await request.post('/api/v1/notebooks/runtimes', { data: { kind: 'jupyter', url: 'ftp://x', token: 't' } })).status()).toBe(400);
});
