// Headless smoke test for a packaged Salfa desktop app (Linux AppImage).
//
// Run from e2e/ so Playwright resolves (npm ci in e2e/ installs the playwright package; no
// browser download is needed for Electron):
//   xvfb-run -a node ../scripts/smoke-desktop.mjs ../desktop/dist/Salfa-0.1.0-x86_64.AppImage
//
// Verifies: the app starts its bundled backend, the window loads the Salfa UI from it with
// the local token injected, /api/health answers, and closing the app stops the backend.
import http from 'node:http';
import path from 'node:path';
import process from 'node:process';
import { createRequire } from 'node:module';

const require = createRequire(path.join(process.cwd(), 'package.json'));
const { _electron: electron } = require('playwright');

const target = process.argv[2];
if (!target) {
  console.error('usage: node smoke-desktop.mjs <path-to-AppImage>');
  process.exit(2);
}
const appPath = path.resolve(target);
const env = { ...process.env, SALFA_NO_OPEN: '1', APPIMAGE_EXTRACT_AND_RUN: '1' };

function healthy(url) {
  return new Promise((resolve) => {
    const req = http.get(`${url}/api/health`, { timeout: 1000 }, (res) => {
      res.resume();
      resolve(res.statusCode === 200);
    });
    req.on('timeout', () => { req.destroy(); resolve(false); });
    req.on('error', () => resolve(false));
  });
}

function fail(message) {
  console.error(`desktop smoke: FAIL — ${message}`);
  process.exit(1);
}

const app = await electron.launch({ executablePath: appPath, args: ['--no-sandbox'], env, timeout: 90000 });
const win = await app.firstWindow({ timeout: 90000 });
await win.waitForLoadState('domcontentloaded');
const url = new URL(win.url());
if (url.hostname !== '127.0.0.1') fail(`window URL is not the local backend: ${win.url()}`);
const base = `${url.protocol}//${url.host}`;
await win.waitForSelector('#root > *', { timeout: 30000 });
const health = await win.evaluate(async () => (await fetch('/api/health')).json());
if (!health.ok || health.name !== 'salfa') fail(`unexpected /api/health: ${JSON.stringify(health)}`);
const token = await win.evaluate(() => typeof window.__SALFA_TOKEN__ === 'string' && window.__SALFA_TOKEN__.length > 10);
if (!token) fail('local token was not injected into the page');
const text = (await win.locator('body').innerText()).trim();
if (!text.includes('Salfa')) fail('UI content missing');
const chrome = await win.locator('[data-testid="window-close"]').count();
if (!chrome) fail('custom window controls are missing');
const bridge = await win.evaluate(() => ({
  desktop: !!(window.salfaDesktop && window.salfaDesktop.isDesktop),
  updater: typeof window.salfaDesktop?.installUpdate === 'function',
  progress: typeof window.salfaDesktop?.onUpdateProgress === 'function',
}));
if (!bridge.desktop || !bridge.updater || !bridge.progress) fail(`desktop preload bridge incomplete: ${JSON.stringify(bridge)}`);
console.log(`desktop smoke: window=${win.url()} version=${health.version} title=${await win.title()}`);
if (!(await healthy(base))) fail('backend was not healthy before closing');
await app.close();
await new Promise((r) => setTimeout(r, 2500));
if (await healthy(base)) fail('backend still running after closing the app');
console.log('desktop smoke: OK — app closed and backend stopped');
