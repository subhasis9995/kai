import { defineConfig } from '@playwright/test';

// End-to-end tests run against the production build (vite preview) with the API mocked per test, using the
// Microsoft Edge that ships with Windows (no browser download). Real-backend smoke: `E2E_BASE=http://localhost:8787 pnpm e2e`.
const external = process.env['E2E_BASE'];
export default defineConfig({
  testDir: 'e2e',
  timeout: 30_000,
  fullyParallel: true,
  reporter: [['list']],
  use: {
    baseURL: external ?? 'http://127.0.0.1:4173',
    channel: 'msedge',
    launchOptions: { args: ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream'] },
    permissions: ['microphone'],
    trace: 'retain-on-failure',
  },
  webServer: external ? undefined : { command: 'pnpm preview --host 127.0.0.1 --port 4173 --strictPort', url: 'http://127.0.0.1:4173/app/', reuseExistingServer: true, timeout: 60_000, env: { KAI_ALLOW_BROWSER: '1' } },
});
