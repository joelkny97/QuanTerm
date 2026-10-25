import { test as setup, expect } from '@playwright/test';

/** Signs in as the e2e admin (created by the API server command in playwright.config.ts) and saves the session cookie. */
setup('sign in as the e2e admin', async ({ request }) => {
  const response = await request.post('/api/auth/login', { data: { username: 'e2e-admin', password: 'e2e-admin-pass-1' } });
  expect(response.ok(), await response.text()).toBeTruthy();
  await request.storageState({ path: 'e2e/.auth/admin.json' });
});
