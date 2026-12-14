import { test, expect } from '@playwright/test';

test('the Flask-Admin console opens on the app origin with the same admin sign-in', async ({ page, browser }) => {
  await page.goto('/settings/users');
  await expect(page.getByRole('link', { name: 'Open admin console ↗' })).toHaveAttribute('href', '/admin/');
  await page.goto('/admin/');
  await expect(page.getByRole('heading', { name: 'QuanTerm admin console' })).toBeVisible();
  await expect(page.getByText('Signed in as')).toContainText('e2e-admin');
  await page.getByRole('link', { name: 'Manage users' }).click();
  await expect(page).toHaveURL(/\/admin\/admin_users\/$/);
  await expect(page.locator('table')).toContainText('e2e-admin');
  await expect(page.getByRole('link', { name: 'Users & roles in QuanTerm' })).toHaveAttribute('href', '/settings/users');

  const anonymous = await browser.newPage({ storageState: { cookies: [], origins: [] } });
  await anonymous.goto('/admin/admin_users/');
  await expect(anonymous).toHaveURL(/\/login\?next=%2Fadmin%2Fadmin_users%2F/);
  await anonymous.close();
});
