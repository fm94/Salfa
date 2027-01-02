import { defineConfig } from '@playwright/test';

/**
 * E2E suite: starts an isolated Salfa backend (own SALFA_HOME + git fixture repo,
 * mock provider) on port 8792 and drives the real web UI in Chromium.
 */
export default defineConfig({
  testDir: './tests',
  timeout: 60_000,
  expect: { timeout: 15_000 },
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [['list']],
  use: {
    baseURL: 'http://127.0.0.1:8792',
    viewport: { width: 1440, height: 900 },
    headless: true,
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
    launchOptions: {
      // Deterministic microphone for dictation tests (the worker is mocked there; no audio is
      // interpreted by the fake device, it only lets getUserMedia succeed without prompting).
      args: ['--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream'],
    },
  },
  webServer: {
    command: 'bash start-server.sh',
    cwd: __dirname,
    url: 'http://127.0.0.1:8792/api/health',
    reuseExistingServer: false,
    timeout: 60_000,
    stdout: 'pipe',
    stderr: 'pipe',
  },
});
