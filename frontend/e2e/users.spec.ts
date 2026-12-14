import { test, expect, type Page } from '@playwright/test';
import { mockMarkets } from './fixtures';

const signedOut = { cookies: [], origins: [] };

async function signIn(page: Page, username: string, password: string) {
  await page.getByLabel('Username').fill(username);
  await page.getByLabel('Password').fill(password);
  await page.getByRole('button', { name: 'Sign in', exact: true }).last().click();
}

test.describe('signed out', () => {
  test.use({ storageState: signedOut });

  test('only the market home page is open; other pages ask to sign in and come back', async ({ page }) => {
    await mockMarkets(page);
    await page.goto('/');
    await expect(page.getByRole('link', { name: 'Sign in' })).toBeVisible();
    await expect(page.getByRole('button', { name: /^Account:/ })).toHaveCount(0);
    await page.goto('/research?symbols=AAPL');
    await expect(page).toHaveURL(/\/login\?next=%2Fresearch%3Fsymbols%3DAAPL/);
    await signIn(page, 'e2e-admin', 'wrong-password-9');
    await expect(page.getByText('wrong username or password')).toBeVisible();
    await signIn(page, 'e2e-admin', 'e2e-admin-pass-1');
    await expect(page).toHaveURL(/\/research\?symbols=AAPL$/);
    await expect(page.getByRole('button', { name: /^Account:/ })).toBeVisible();
  });

  test('people create their own account with a non-admin role from the sign-in page', async ({ page }) => {
    const name = `ana${Date.now() % 1_000_000}`;
    await page.goto('/data/historical');
    await expect(page).toHaveURL(/\/login\?next=%2Fdata%2Fhistorical/);
    await page.getByRole('group', { name: 'Account' }).getByRole('button', { name: 'Create account' }).click();
    const roles = page.getByRole('group', { name: 'Role' });
    await expect(roles.getByRole('radio')).toHaveCount(3);
    await expect(roles.getByRole('radio', { name: /Admin/ })).toHaveCount(0);
    await page.getByLabel('Username').fill(name);
    await page.getByLabel('Display name').fill('Andy Analyst');
    await roles.getByRole('radio', { name: /Analyst/ }).check();
    await page.getByLabel('Password', { exact: true }).fill('analyst-pass-4');
    await page.getByLabel('Repeat password').fill('analyst-pass-5');
    await page.getByRole('button', { name: 'Create account' }).last().click();
    await expect(page.getByText('the passwords do not match')).toBeVisible();
    await page.getByLabel('Repeat password').fill('analyst-pass-4');
    await page.getByRole('button', { name: 'Create account' }).last().click();
    await expect(page).toHaveURL(/\/data\/historical$/);
    await expect(page.getByRole('button', { name: 'Account: Andy Analyst' })).toContainText('AA');
    const me = await (await page.request.get('/api/auth/me')).json();
    expect(me.user.role).toBe('analyst');
    expect((await page.request.get('/api/v1/notebooks')).status()).toBe(403);
  });

  test('forgotten passwords: the same reply for any account, and reset links are checked', async ({ page }) => {
    await page.goto('/login');
    await expect(page.getByText(/administrator|admin console|create-user/i)).toHaveCount(0);
    await page.getByRole('button', { name: 'Forgot password?' }).click();
    await page.getByLabel('Username or email').fill('nobody-here');
    await page.getByRole('button', { name: 'Send reset link' }).click();
    await expect(page.getByRole('status')).toContainText('If an account matches, a password reset link is on its way');
    await page.goto('/reset-password?token=not-a-real-token');
    await page.getByLabel('New password', { exact: true }).fill('brand-new-pass-1');
    await page.getByLabel('Repeat new password').fill('brand-new-pass-1');
    await page.getByRole('button', { name: 'Save new password' }).click();
    await expect(page.getByText('this reset link is invalid or has expired')).toBeVisible();
  });

  test('the API refuses saved work without a session', async ({ request }) => {
    expect((await request.get('/api/v1/research/sessions')).status()).toBe(401);
    expect((await request.get('/api/v1/strategies')).status()).toBe(401);
    expect((await request.get('/api/auth/status')).ok()).toBeTruthy();
    expect((await request.post('/api/auth/setup', { data: {} })).status()).toBe(404);
  });
});

test('admins add users; each user sees only their own work; avatar menu and sign-out', async ({ page, browser, request }) => {
  const name = `res${Date.now() % 1_000_000}`;
  const mine = `Admin only ${Date.now()}`;
  expect((await request.post('/api/v1/research/sessions', { data: { name: mine, mode: 'rules', state: {} } })).status()).toBe(201);

  await page.goto('/settings/users');
  await page.getByRole('button', { name: /^Account:/ }).click();
  await expect(page.getByRole('menu')).toContainText('@e2e-admin · Administrator');
  await expect(page.getByRole('menuitem', { name: 'Users & roles' })).toBeVisible();
  await page.keyboard.press('Escape');
  const form = page.locator('form.users-form');
  await form.getByLabel('Username').fill(name);
  await form.getByLabel('Display name').fill('Rita Researcher');
  await form.getByLabel('Role').selectOption('researcher');
  await form.getByLabel('Temporary password').fill('research-pass-7');
  await form.getByRole('button', { name: 'Add user' }).click();
  await expect(page.getByRole('status')).toContainText(`Created ${name}.`);
  const row = page.locator('tr', { hasText: `@${name}` });
  await expect(row).toContainText('Rita Researcher');
  await expect(page.getByRole('table').last()).toContainText('users.manage');

  const context = await browser.newContext({ storageState: signedOut });
  const other = await context.newPage();
  await other.goto('/research');
  await signIn(other, name, 'research-pass-7');
  await expect(other).toHaveURL(/\/research$/);
  const avatar = other.getByRole('button', { name: 'Account: Rita Researcher' });
  await expect(avatar).toContainText('RR');
  await avatar.click();
  await expect(other.getByRole('menuitem', { name: 'Users & roles' })).toHaveCount(0);
  const sessions = await (await other.request.get('/api/v1/research/sessions')).json();
  expect(sessions.sessions.map((item: { name: string }) => item.name)).not.toContain(mine);
  expect((await other.request.get('/api/v1/auth/users')).status()).toBe(403);
  await other.getByRole('menuitem', { name: 'Sign out' }).click();
  await expect(other).toHaveURL(/\/$/);
  await expect(other.getByRole('link', { name: 'Sign in' })).toBeVisible();
  await context.close();

  page.once('dialog', dialog => dialog.accept());
  await row.getByRole('button', { name: 'Delete user' }).click();
  await expect(page.locator('tr', { hasText: `@${name}` })).toHaveCount(0);
});
