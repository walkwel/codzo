import { defineConfig } from '@playwright/test';

export default defineConfig({
  testDir: './e2e',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 180_000,
  expect: { timeout: 15_000 },
  reporter: [['list'], ['html', { open: 'never' }]],
  use: {
    baseURL: process.env.WALKWEL_E2E_BASE_URL || 'http://127.0.0.1:8090',
    viewport: { width: 1440, height: 1000 },
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
    video: 'off',
    actionTimeout: 20_000,
    launchOptions: {
      // Prefer a supplied Chrome/Edge on developer workstations. With neither
      // variable set, use the Playwright-managed Chromium installation.
      ...(process.env.WALKWEL_E2E_CHROME ? { executablePath: process.env.WALKWEL_E2E_CHROME } : {}),
    },
  },
});
