import { test, expect } from '@playwright/test';
import { mockMarkets } from './fixtures';

const JOB = 'f'.repeat(32);
const CANDIDATE = 'c'.repeat(32);
const STAGES = ['data_pull', 'qc_gate', 'stat_gate', 'feature_build', 'hypothesis', 'optimize', 'backtest_gate', 'signal_gen'];
const GATES = new Set(['qc_gate', 'stat_gate', 'feature_build', 'backtest_gate']);
const CATALOG = { stages: STAGES.map(name => ({ name, gate: GATES.has(name) })), backend: 'local', mode_cap: 'paper', runs_today: 1, daily_cap: 25,
  config: { feature_universes: ['technical'], model: 'auto', history_days: 1825, mode: 'shadow' },
  features: [{ name: 'zscore_20', universe: 'technical', label: 'z-score' }, { name: 'pe', universe: 'fundamental', label: 'P/E' }] };
const RECORD = { request: 'mean reversion in megacap tech', universe: ['AAPL', 'MSFT'], as_of: '2026-12-15T00:00:00+00:00', config: {}, run_id: 'r1',
  status: 'passed', summary: 'all 8 stages completed', started_at: '2026-12-15T00:00:00Z', ended_at: '2026-12-15T00:00:09Z',
  stages: STAGES.map(name => ({ name, gate: GATES.has(name), status: 'passed', summary: name === 'backtest_gate' ? 'all 5 checks passed: out-of-sample Sharpe 1.41' : `${name} ok`, started_at: null, ended_at: null })),
  agents: [{ agent: 'feature_scout', used_model: true, model: 'qwen', note: 'stretch measures fit the request', references: ['rule:fresh_data', 'mapping:mean_reversion'] }], budget: { model_calls: 1, max_model_calls: 6 },
  knowledge: { mapping: 'mean_reversion', suggested_families: ['technical', 'options'], missing_families: ['options'], mode: 'vector', reason: '18 documents indexed', documents: 18, fingerprint: 'abc' },
  candidate: { id: CANDIDATE, mode: 'shadow', feature: 'breakout_55', direction: 'contrarian', weights: { AAPL: 0.6, MSFT: 0.4 }, oos_sharpe: 1.41, deflated_sharpe: 0.967 } };
const JOB_ROW = { id: JOB, status: 'succeeded', symbol: 'AAPL,MSFT', strategy: 'autoquant:mean reversion in megacap tech', stage: 'succeeded', progress: 1, created_at: '2026-12-15T00:00:00Z', error: null };
const candidate = (status: string) => ({ id: CANDIDATE, run_id: 'r1', request: RECORD.request, status, created_at: '2026-12-15T00:00:09Z', feature: 'breakout_55', direction: 'contrarian',
  weights: { AAPL: 0.6, MSFT: 0.4 }, params: {}, signals: [], approvals: [],
  metrics: { oos_sharpe: 1.41, is_sharpe: 2.09, oos_trades: 12, cost_2x_oos_sharpe: 1.1, deflated_sharpe: 0.967, trials: 34 } });

const SWEEP: { id: string; name: string; every_hours: number; enabled: boolean; created_at: string; runs: number; last_run_at: string | null; last_job_id: string | null; last_error: string | null; request: object } = { id: 'b'.repeat(32), name: 'Nightly megacap MR', every_hours: 24, enabled: true, created_at: '2026-12-15T00:00:00Z', runs: 0, last_run_at: null, last_job_id: null, last_error: null,
  request: { request: RECORD.request, universe: RECORD.universe, config: {} } };
const STATUS = { provider: 'ollama', reachable: true, chat_ready: true, embed_ready: false, chat_model: 'm', embed_model: 'e', embed_dim: 0, vectors: 0, base_url: 'x', models: [], authenticated: false };

test('assistant agent mode: pick the AutoQuant workflow, run it, promote, schedule a sweep, and switch back to chat', async ({ page }) => {
  await mockMarkets(page);
  await page.route('**/api/v1/llm/status', route => route.fulfill({ json: STATUS }));
  await page.route('**/api/v1/llm/threads', route => route.fulfill({ json: { threads: [] } }));
  const submitted: Record<string, unknown>[] = [];
  const promoted: Record<string, unknown>[] = [];
  const sweepCalls: [string, string, unknown][] = [];
  let runs: object[] = [];
  let sweeps: (typeof SWEEP)[] = [];
  let status = 'shadow';
  await page.route('**/api/v1/autoquant/**', async route => {
    const path = new URL(route.request().url()).pathname.replace(/^.*\/v1\/autoquant/, '');
    const method = route.request().method();
    const body = method === 'GET' || method === 'DELETE' ? null : route.request().postDataJSON();
    if (path === '/catalog') return route.fulfill({ json: CATALOG });
    if (path === '/runs' && method === 'POST') { submitted.push(body); runs = [JOB_ROW]; return route.fulfill({ status: 202, json: { ...JOB_ROW, status: 'queued', stage: 'queued' } }); }
    if (path === '/runs') return route.fulfill({ json: { runs } });
    if (path === `/runs/${JOB}`) return route.fulfill({ json: { ...JOB_ROW, result: RECORD } });
    if (path === '/candidates') return route.fulfill({ json: { candidates: runs.length ? [candidate(status)] : [] } });
    if (path === `/candidates/${CANDIDATE}/promote`) { promoted.push(body); status = body.to; return route.fulfill({ json: candidate(status) }); }
    if (path === '/sweeps' && method === 'POST') { sweepCalls.push(['create', method, body]); sweeps = [{ ...SWEEP, ...body }]; return route.fulfill({ status: 201, json: sweeps[0] }); }
    if (path === '/sweeps') return route.fulfill({ json: { sweeps } });
    if (path === `/sweeps/${SWEEP.id}/run`) { sweepCalls.push(['run', method, body]); sweeps = [{ ...sweeps[0], runs: 1, last_run_at: '2026-12-15T01:00:00Z', last_job_id: JOB }]; return route.fulfill({ status: 202, json: sweeps[0] }); }
    if (path === `/sweeps/${SWEEP.id}`) { sweepCalls.push(['edit', method, body]); sweeps = method === 'DELETE' ? [] : [{ ...sweeps[0], ...body }]; return route.fulfill({ json: method === 'DELETE' ? { deleted: SWEEP.id } : sweeps[0] }); }
    return route.fulfill({ status: 404, json: { error: 'not mocked' } });
  });

  await page.goto('/assistant');
  const picker = page.getByRole('button', { name: /^Agent mode:/ });
  await expect(picker).toHaveAccessibleName('Agent mode: Assistant (Single agent)');
  await picker.click();
  const menu = page.getByRole('listbox', { name: 'Agent mode' });
  await expect(menu.getByRole('option')).toHaveCount(2);
  await expect(menu.getByRole('option', { name: /Assistant/ })).toHaveAttribute('aria-selected', 'true');
  await page.keyboard.press('ArrowDown');
  await expect(menu.getByRole('option', { name: /AutoQuant/ })).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(menu).toBeHidden();
  await expect(picker).toHaveAccessibleName('Agent mode: AutoQuant (Workflow)');
  await expect(page.getByRole('heading', { name: 'AutoQuant', exact: true })).toBeAttached();
  await expect(page).toHaveURL(/\?mode=workflow$/);

  const strip = page.getByLabel('AutoQuant status');
  await expect(strip).toContainText('Mode cap');
  await expect(strip).toContainText('1 of 25');
  await expect(page.getByRole('region', { name: 'New AutoQuant run' }).getByLabel('Pipeline').locator('li')).toHaveCount(8);

  await page.getByRole('button', { name: 'mean reversion in megacap tech' }).click();
  await page.getByLabel('Universe').fill('aapl, msft msft');
  await page.getByRole('checkbox', { name: /fundamental/ }).check();
  await page.getByRole('button', { name: 'Start run' }).click();
  await expect.poll(() => submitted.length).toBe(1);
  expect(submitted[0]).toEqual({ request: 'mean reversion in megacap tech', universe: ['AAPL', 'MSFT'], config: { feature_universes: ['technical', 'fundamental'], model: 'off', mode: 'shadow' } });

  const run = page.getByRole('region', { name: 'AutoQuant run' });
  await expect(run.getByText('all 5 checks passed: out-of-sample Sharpe 1.41')).toBeVisible();
  await expect(run.locator('.autoquant-stages li')).toHaveCount(8);
  await expect(run.getByLabel('Pipeline').locator('li.passed')).toHaveCount(8);
  await expect(run.getByText('AAPL 60% · MSFT 40%')).toBeVisible();
  await expect(run.getByText('Style', { exact: false }).filter({ hasText: 'mean reversion' })).toContainText('rules retrieved by vector search');
  await expect(run.getByText('suggested options features were not enabled for this run')).toBeVisible();
  await run.getByText(/^Agents ·/).click();
  await expect(run.getByText('context: fresh data, mean reversion')).toBeVisible();
  await expect(page.getByRole('complementary', { name: 'AutoQuant runs' }).getByRole('button', { name: /mean reversion in megacap tech/ })).toHaveAttribute('aria-current', 'true');

  await page.getByRole('button', { name: 'Candidates (1)' }).click();
  const candidates = page.getByRole('region', { name: 'AutoQuant candidates' });
  page.once('dialog', dialog => dialog.accept());
  await candidates.getByRole('button', { name: '→ paper' }).click();
  await expect(candidates.getByRole('button', { name: '→ candidate' })).toBeVisible();
  page.once('dialog', dialog => dialog.accept('three months of paper signals matched'));
  await candidates.getByRole('button', { name: '→ candidate' }).click();
  await expect(candidates.getByRole('button', { name: '→ live eligible' })).toBeVisible();
  expect(promoted).toEqual([{ to: 'paper', confirm: true, note: '' }, { to: 'candidate', confirm: true, note: 'three months of paper signals matched' }]);

  // Sweeps: save one, pause it, run it now (which opens the run it started), then delete it.
  await page.getByRole('button', { name: 'Sweeps', exact: true }).click();
  const form = page.getByRole('region', { name: 'New AutoQuant sweep' });
  await form.getByLabel('Name').fill('Nightly megacap MR');
  await form.getByLabel('Idea').fill('mean reversion in megacap tech');
  await form.getByLabel('Universe').fill('AAPL MSFT');
  await form.getByRole('button', { name: 'Save sweep' }).click();
  const table = page.getByRole('region', { name: 'AutoQuant sweeps' });
  await expect(table.getByRole('cell', { name: 'Nightly megacap MR', exact: true })).toBeVisible();
  expect(sweepCalls[0]).toEqual(['create', 'POST', { name: 'Nightly megacap MR', every_hours: 24, request: { request: 'mean reversion in megacap tech', universe: ['AAPL', 'MSFT'], config: { feature_universes: ['technical'], model: 'off', mode: 'shadow' } } }]);
  await table.getByRole('switch', { name: 'Nightly megacap MR enabled' }).uncheck();
  await expect.poll(() => sweepCalls.at(-1)).toEqual(['edit', 'PATCH', { enabled: false }]);
  await table.getByRole('button', { name: 'Run now' }).click();
  await expect(page.getByRole('region', { name: 'AutoQuant run' })).toBeVisible();
  await page.getByRole('button', { name: 'Sweeps (1)' }).click();
  page.once('dialog', dialog => dialog.accept());
  await table.getByRole('button', { name: 'Delete' }).click();
  await expect(table).toBeHidden();

  // The mode is remembered for this browser; picking Assistant returns to the conversations.
  await page.reload();
  await expect(picker).toHaveAccessibleName('Agent mode: AutoQuant (Workflow)');
  await picker.click();
  await page.getByRole('option', { name: /Assistant/ }).click();
  await expect(page.getByLabel('Message')).toBeVisible();
  await expect(page).not.toHaveURL(/mode=workflow/);
});

test('assistant agent mode: an unavailable AutoQuant service says so instead of breaking the page', async ({ page }) => {
  await mockMarkets(page);
  await page.route('**/api/v1/llm/status', route => route.fulfill({ json: STATUS }));
  await page.route('**/api/v1/autoquant/**', route => route.fulfill({ status: 404, json: { error: 'Not found' } }));
  await page.goto('/assistant?autoquant=1');
  await expect(page.getByRole('alert').filter({ hasText: 'AutoQuant unavailable' })).toBeVisible();
});

test('assistant agent mode: the real API catalog, style mapping, sweeps and knowledge load through the proxy', async ({ page }) => {
  await page.goto('/assistant?mode=workflow');
  await expect(page.getByLabel('AutoQuant status')).toContainText('1825 days');
  await expect(page.getByRole('complementary', { name: 'AutoQuant runs' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Start run' })).toBeDisabled();
  // The request wording maps to a style; its missing feature families can be added in one click.
  await page.getByLabel('Idea').fill('avoid market maker momentum with the gamma flip');
  const style = page.getByRole('status').filter({ hasText: 'Style · dealer gamma' });
  await expect(style).toBeVisible();
  await style.getByRole('button', { name: 'Add options features' }).click();
  await expect(page.getByRole('checkbox', { name: /options/ })).toBeChecked();
  await expect(style.getByRole('button')).toHaveCount(0);

  await page.getByRole('button', { name: /^Sweeps/ }).click();
  await expect(page.getByRole('region', { name: 'New AutoQuant sweep' })).toBeVisible();

  await page.getByRole('button', { name: 'Knowledge' }).click();
  const status = page.getByLabel('Knowledge status');
  await expect(status).toContainText('Rules');
  await expect(page.getByRole('region', { name: 'Rules' }).getByText('Never use stale data')).toBeVisible();
  await expect(page.getByRole('region', { name: 'Instruction mappings' }).getByRole('cell', { name: 'dealer gamma' })).toBeVisible();
  await expect(page.getByRole('button', { name: /Sync to vector index|Re-sync/ })).toBeVisible();
  await expect(page.getByRole('alert').filter({ hasText: /AutoQuant|Knowledge/ })).toHaveCount(0);
});
