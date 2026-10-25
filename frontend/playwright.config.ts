import { defineConfig } from '@playwright/test';

export default defineConfig({
  testDir: './e2e', workers: 1,
  use: { baseURL: 'http://127.0.0.1:3300', browserName: 'chromium' },
  // Sign in once as the admin the API command below creates; every spec then runs signed in (users.spec.ts also tests signed out).
  projects: [
    { name: 'setup', testMatch: /auth\.setup\.ts/ },
    { name: 'app', dependencies: ['setup'], testIgnore: /auth\.setup\.ts/, use: { storageState: 'e2e/.auth/admin.json' } },
  ],
  webServer: [
    { command: "sh -c \"printf 'e2e-admin-pass-1\\n' | .venv/bin/python -m quanterm.auth create-user e2e-admin --role admin --password-stdin --if-missing && exec .venv/bin/python -m flask --app services.api run --host 127.0.0.1 --port 5301 --no-reload\"", cwd: '..', env: { QUANTERM_AUTH: 'on', QUANTERM_DB_PATH: '/private/tmp/quanterm-browser-tests.sqlite3', QUANTERM_MODEL_DIR: '/private/tmp/quanterm-browser-models', QUANTERM_HISTORY_CACHE: 'off', QUANTERM_SEC_USER_AGENT: '', QUANTERM_GRAPH_PATH: '/private/tmp/quanterm-browser-graph.kuzu', QUANTERM_BULK_DIR: '/private/tmp/quanterm-browser-bulk', QUANTERM_NOTEBOOK_DIR: '/private/tmp/quanterm-browser-notebooks', QUANTERM_SECRET_KEY_FILE: '/private/tmp/quanterm-browser-secret-key' }, url: 'http://127.0.0.1:5301/health', reuseExistingServer: false },
    { command: '.venv/bin/python -m services.ledger', cwd: '..', env: { QUANTERM_LEDGER_PORT: '5304', QUANTERM_API_URL: 'http://127.0.0.1:5301', QUANTERM_LEDGER_DB_PATH: '/private/tmp/quanterm-browser-ledger.sqlite3' }, url: 'http://127.0.0.1:5304/health', reuseExistingServer: false },
    { command: 'npm run start -- --port 3300', url: 'http://127.0.0.1:3300', env: { QUANTERM_API_URL: 'http://127.0.0.1:5301', QUANTERM_LEDGER_URL: 'http://127.0.0.1:5304' }, reuseExistingServer: false },
  ],
});
