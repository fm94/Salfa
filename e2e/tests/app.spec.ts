import { test, expect, type Page } from '@playwright/test';
import { spawn } from 'node:child_process';
import * as fs from 'fs';
import * as path from 'path';

/**
 * End-to-end tests against the real backend (mock provider) and the real UI.
 * See start-server.sh for the isolated SALFA_HOME + git fixture repo.
 */

const E2E_DIR = path.resolve(__dirname, '..');
const ROOT = path.resolve(E2E_DIR, '..');
const HOME = path.join(E2E_DIR, '.home');
const REPO = path.join(E2E_DIR, '.repo');
// 1x1 red PNG (valid image for inline rendering assertions)
const PNG_1X1 = Buffer.from(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGP4z8DwHwAFAAH/iZk9HQAAAABJRU5ErkJggg==',
  'base64',
);

test.describe.configure({ mode: 'serial' });

async function boot(page: Page) {
  const tokenPath = path.join(HOME, 'token');
  await expect.poll(() => fs.existsSync(tokenPath), { timeout: 10_000 }).toBe(true);
  const token = fs.readFileSync(tokenPath, 'utf8').trim();
  await page.goto('/#token=' + encodeURIComponent(token));
  await expect(page.locator('.app')).toBeVisible();
  // desktop shows the sidebar; phones land on the home list instead
  if ((page.viewportSize()?.width || 1280) > 860) {
    await expect(page.locator('.sidebar')).toBeVisible();
    await expect(page.getByTestId('task-list')).toBeVisible();
  } else {
    await expect(page.getByTestId('home-list')).toBeVisible();
  }
}

async function openNewTask(page: Page) {
  const menu = page.getByTestId('new-menu');
  if (await menu.isVisible()) await menu.click();
  await page.getByTestId('new-task').click();
}

async function openQuickChat(page: Page) {
  const menu = page.getByTestId('new-menu');
  if (await menu.isVisible()) await menu.click();
  await page.getByTestId('new-quick-chat').click();
}

async function createTask(page: Page, title: string) {
  await openNewTask(page);
  await expect(page.getByTestId('new-task-workdir')).toBeVisible();
  await page.getByTestId('new-task-workdir').fill(REPO);
  await page.locator('.modal input[placeholder="Auto"]').fill(title);
  await page.getByTestId('create-task').click();
  await expect(page.getByTestId('task-view')).toBeVisible();
  await expect(page.getByTestId('task-title')).toHaveText(title);
}

async function send(page: Page, text: string) {
  const input = page.getByTestId('composer-input');
  await input.fill(text);
  await input.press('Enter');
}

async function allowWrite(page: Page) {
  await expect(page.getByTestId('approval-card')).toBeVisible();
  await expect(page.getByTestId('approval-card')).toContainText('Write a file');
  await page.getByTestId('approval-allow').click();
}

test('connects and shows the landing screen on a fresh install', async ({ page }) => {
  await boot(page);
  await expect(page.getByTestId('landing')).toBeVisible();
  await expect(page.getByTestId('landing')).toContainText('Welcome to');
  await createTask(page, 'E2E first task');
  await expect(page.getByTestId('tab-chat')).toHaveAttribute('aria-selected', 'true');
  await expect(page.locator('.task-item.is-active')).toContainText('E2E first task');
  await expect(page.getByTestId('statusbar')).toContainText('Idle');
  await expect(page.getByTestId('statusbar')).toContainText('mock');
  await expect(page.getByTestId('landing')).toHaveCount(0);
  // bottom-right shows the software version, not "prompt epoch"
  await expect(page.getByTestId('statusbar')).not.toContainText('prompt epoch');
  await expect(page.getByTestId('app-version')).toHaveText(/^v\d+\.\d+\.\d+/);
});

test('task terminal: bottom tabbed collapsible shell opens in the task directory', async ({ page }) => {
  await boot(page);
  await createTask(page, 'E2E terminal');
  // collapsed by default: a small rail at the bottom, the terminal pane is hidden
  await expect(page.getByTestId('terminal-rail')).toBeVisible();
  await expect(page.getByTestId('terminal-pane')).toBeHidden();
  await page.getByTestId('terminal-open').click();
  await expect(page.getByTestId('terminal-pane')).toBeVisible();
  // the terminal sits at the bottom and spans the full task workspace width
  const geometry = await page.evaluate(() => {
    const pane = document.querySelector('[data-testid="terminal-pane"]')!.getBoundingClientRect();
    const content = document.querySelector('.tv__content')!.getBoundingClientRect();
    const workspace = document.querySelector('.tv__workspace')!.getBoundingClientRect();
    return { paneTop: pane.top, contentBottom: content.bottom, paneWidth: pane.width, workspaceWidth: workspace.width };
  });
  expect(geometry.paneTop).toBeGreaterThanOrEqual(geometry.contentBottom - 2);
  expect(geometry.paneWidth).toBeGreaterThan(geometry.workspaceWidth * 0.9);
  const host = page.locator('[data-testid="terminal-session"][data-active="1"] [data-testid="terminal-host"]');
  const screen = host.locator('.xterm-rows');
  await expect(screen).toBeVisible({ timeout: 10_000 });
  // the cursor lives inside the terminal (xterm's hidden textarea takes focus)
  await expect(host.locator('textarea')).toBeFocused({ timeout: 10_000 });

  // the shell starts in the task's main workspace directory
  await page.keyboard.type('echo "PWD:$PWD"');
  await page.keyboard.press('Enter');
  await expect(screen).toContainText(`PWD:${REPO}`, { timeout: 10_000 });

  // Tab completion is handled by the shell itself (PTY + readline), not a text field
  await page.keyboard.type('cat not');
  await page.keyboard.press('Tab');
  await expect(host.locator('textarea')).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(screen).toContainText('line 20', { timeout: 10_000 });
  await page.keyboard.type('echo TERM_E2E_OK');
  await page.keyboard.press('Enter');
  await expect(screen).toContainText('TERM_E2E_OK', { timeout: 10_000 });

  // collapsing hides the pane but keeps the session alive; reopening restores the output
  await page.getByTestId('terminal-collapse').click();
  await expect(page.getByTestId('terminal-pane')).toBeHidden();
  await expect(page.getByTestId('terminal-rail')).toBeVisible();
  await page.getByTestId('terminal-open').click();
  await expect(page.getByTestId('terminal-pane')).toBeVisible();
  await expect(host.locator('.xterm-rows')).toContainText('TERM_E2E_OK');

  // clear and restart start a fresh shell in the same directory
  await page.getByTestId('terminal-clear').click();
  await expect(host.locator('.xterm-rows')).not.toContainText('TERM_E2E_OK');
  await page.getByTestId('terminal-restart').click();
  await expect(host.locator('.xterm-rows')).toBeVisible({ timeout: 10_000 });
  await expect(host.locator('textarea')).toBeFocused({ timeout: 10_000 });
  await page.keyboard.type('echo RESTARTED_OK');
  await page.keyboard.press('Enter');
  await expect(host.locator('.xterm-rows')).toContainText('RESTARTED_OK', { timeout: 10_000 });

  // multiple tabs: + opens a second independent shell, switching keeps both alive
  await expect(page.getByTestId('terminal-tab')).toHaveCount(1);
  await page.getByTestId('terminal-new-tab').click();
  await expect(page.getByTestId('terminal-tab')).toHaveCount(2);
  await expect(page.getByTestId('terminal-tab').nth(1)).toHaveAttribute('data-active', '1');
  await expect(host.locator('.xterm-rows')).toBeVisible({ timeout: 10_000 });
  await expect(host.locator('textarea')).toBeFocused({ timeout: 10_000 });
  await page.keyboard.type('echo TAB_TWO_OK');
  await page.keyboard.press('Enter');
  await expect(host.locator('.xterm-rows')).toContainText('TAB_TWO_OK', { timeout: 10_000 });

  await page.getByTestId('terminal-tab').nth(0).click();
  await expect(page.getByTestId('terminal-tab').nth(0)).toHaveAttribute('data-active', '1');
  await expect(host.locator('.xterm-rows')).toContainText('RESTARTED_OK');
  await expect(host.locator('.xterm-rows')).not.toContainText('TAB_TWO_OK');

  // rename a tab by double-clicking its title, and another via the right-click menu
  await page.getByTestId('terminal-tab').nth(0).getByTestId('terminal-tab-name').dblclick();
  const renameInput = page.getByTestId('terminal-tab-rename-input');
  await expect(renameInput).toBeVisible();
  await expect(renameInput).toHaveValue('Terminal 1');
  await renameInput.fill('Build');
  await renameInput.press('Enter');
  await expect(page.getByTestId('terminal-tab').nth(0).getByTestId('terminal-tab-name')).toHaveText('Build');

  await page.getByTestId('terminal-tab').nth(1).getByTestId('terminal-tab-name').click({ button: 'right' });
  await expect(page.getByTestId('terminal-tab-menu')).toBeVisible();
  await page.getByTestId('terminal-tab-menu-rename').click();
  await expect(renameInput).toBeVisible();
  await renameInput.fill('Logs');
  await renameInput.press('Enter');
  await expect(page.getByTestId('terminal-tab').nth(1).getByTestId('terminal-tab-name')).toHaveText('Logs');

  // custom names survive collapsing and reopening the panel
  await page.getByTestId('terminal-collapse').click();
  await expect(page.getByTestId('terminal-pane')).toBeHidden();
  await page.getByTestId('terminal-open').click();
  await expect(page.getByTestId('terminal-tab').nth(0).getByTestId('terminal-tab-name')).toHaveText('Build');
  await expect(page.getByTestId('terminal-tab').nth(1).getByTestId('terminal-tab-name')).toHaveText('Logs');

  // closing a tab removes only that shell; closing the last tab collapses the panel
  await page.getByTestId('terminal-tab').nth(1).locator('[data-testid="terminal-tab-close"]').click();
  await expect(page.getByTestId('terminal-tab')).toHaveCount(1);
  await expect(page.getByTestId('terminal-tab').nth(0).getByTestId('terminal-tab-name')).toHaveText('Build');
  await expect(host.locator('.xterm-rows')).toContainText('RESTARTED_OK');
  await page.getByTestId('terminal-tab').nth(0).locator('[data-testid="terminal-tab-close"]').click();
  await expect(page.getByTestId('terminal-pane')).toBeHidden();
  await expect(page.getByTestId('terminal-rail')).toBeVisible();
});

test('approval → file edit → hunk reject and accept', async ({ page }) => {
  await boot(page);
  await createTask(page, 'E2E review flow');

  await send(page, 'mock:edit e2e-a.js export const a = 1;\\nexport const b = 2;');
  await allowWrite(page);
  await expect(page.getByTestId('changes-card')).toBeVisible();
  await expect(page.getByTestId('changes-card')).toContainText('e2e-a.js');
  await expect(page.locator('.chat__inner')).toContainText('Done — write_file');

  await page.getByTestId('review-changes').click();
  await expect(page.getByTestId('changes-tab')).toBeVisible();
  const fileItemA = page.locator('[data-testid="changes-file"][data-path="e2e-a.js"]');
  await expect(fileItemA).toBeVisible();
  await expect(fileItemA).toHaveAttribute('data-active', '1');
  const view = page.locator('[data-testid="changes-file-view"][data-path="e2e-a.js"]');
  await expect(view.getByTestId('full-file')).toBeVisible();
  await expect(view.locator('.dl__row--add')).toHaveCount(2);
  await view.getByTestId('hunk-reject').first().click();
  await expect(page.getByText('No pending changes')).toBeVisible();
  expect(fs.existsSync(path.join(REPO, 'e2e-a.js'))).toBe(false);

  // second edit: accepting a hunk keeps the change on disk
  await page.getByTestId('tab-chat').click();
  await send(page, 'mock:edit e2e-b.js export const kept = true;');
  await allowWrite(page);
  await expect(page.getByTestId('changes-card')).toContainText('e2e-b.js');
  await page.getByTestId('tab-changes').click();
  const fileItemB = page.locator('[data-testid="changes-file"][data-path="e2e-b.js"]');
  await expect(fileItemB).toBeVisible();
  const viewB = page.locator('[data-testid="changes-file-view"][data-path="e2e-b.js"]');
  await expect(viewB.getByTestId('full-file')).toContainText('export const kept = true;');
  await viewB.getByTestId('hunk-accept').first().click();
  await expect(page.getByText('No pending changes')).toBeVisible();
  expect(fs.existsSync(path.join(REPO, 'e2e-b.js'))).toBe(true);
  // tab badge clears with no pending files
  await expect(page.getByTestId('changes-badge')).toHaveCount(0);
});

test('changes tab: file list, full file with inline hunks, per-file actions', async ({ page }) => {
  await boot(page);
  await createTask(page, 'E2E full-file changes');

  // two separated edits in a tracked 20-line file → two hunks in the full-file view
  const changed = Array.from({ length: 20 }, (_, i) => `line ${String(i + 1).padStart(2, '0')}`);
  changed[2] = 'line 03 changed';
  changed[15] = 'line 16 changed';
  await send(page, `mock:edit notes.txt ${changed.join('\\n')}`);
  await allowWrite(page);
  await expect(page.getByTestId('changes-card')).toContainText('notes.txt');
  await page.getByTestId('review-changes').click();
  await expect(page.getByTestId('changes-tab')).toBeVisible();

  const item = page.locator('[data-testid="changes-file"][data-path="notes.txt"]');
  await expect(item).toBeVisible();
  await expect(item).toContainText('2'); // two pending hunks badge
  const view = page.locator('[data-testid="changes-file-view"][data-path="notes.txt"]');
  const full = view.getByTestId('full-file');
  await expect(full).toBeVisible();
  // whole file is present: untouched lines between the hunks appear as plain context rows
  const ctx = full.locator('.dl__row--ctx');
  await expect(ctx.filter({ hasText: 'line 10' })).toBeVisible();
  await expect(full).toContainText('line 20');
  await expect(view.getByTestId('file-hunk')).toHaveCount(2);

  // accept the first hunk → one hunk left, accepted change now a plain line in the full file
  await view.getByTestId('file-hunk').first().getByTestId('hunk-accept').click();
  await expect(view.getByTestId('file-hunk')).toHaveCount(1);
  await expect(ctx.filter({ hasText: 'line 03 changed' })).toBeVisible();
  await expect(ctx.filter({ hasText: 'line 10' })).toBeVisible();

  // reject the remaining hunk → file reverted on disk, nothing left to review
  await view.getByTestId('file-hunk').first().getByTestId('hunk-reject').click();
  await expect(page.getByText('No pending changes')).toBeVisible();
  const onDisk = fs.readFileSync(path.join(REPO, 'notes.txt'), 'utf8').split('\n');
  expect(onDisk[2]).toBe('line 03 changed');
  expect(onDisk[15]).toBe('line 16');

  // file list selection + per-file accept/reject buttons
  await page.getByTestId('tab-chat').click();
  await send(page, 'mock:edit e2e-c.js export const c = 1;');
  await allowWrite(page);
  await expect(page.getByTestId('changes-card')).toContainText('e2e-c.js');
  await send(page, 'mock:edit e2e-d.js export const d = 2;');
  await allowWrite(page);
  await expect(page.getByTestId('changes-card')).toContainText('e2e-d.js');
  await page.getByTestId('tab-changes').click();
  await expect(page.locator('[data-testid="changes-file"]')).toHaveCount(2);
  await page.locator('[data-testid="changes-file"][data-path="e2e-d.js"]').click();
  const viewD = page.locator('[data-testid="changes-file-view"][data-path="e2e-d.js"]');
  await expect(viewD.getByTestId('full-file')).toContainText('export const d = 2;');
  await viewD.getByTestId('file-accept').click();
  await expect(page.locator('[data-testid="changes-file"]')).toHaveCount(1);
  await expect(page.locator('[data-testid="changes-file-view"]')).toHaveAttribute('data-path', 'e2e-c.js');
  expect(fs.existsSync(path.join(REPO, 'e2e-d.js'))).toBe(true);
  await page.locator('[data-testid="changes-file-view"][data-path="e2e-c.js"]').getByTestId('file-reject').click();
  await expect(page.getByText('No pending changes')).toBeVisible();
  expect(fs.existsSync(path.join(REPO, 'e2e-c.js'))).toBe(false);
});

test('changes tab: full file renders via Files API fallback when a server omits content', async ({ page }) => {
  // Older Salfa backends don't include `content` in /changes — the UI must still show the whole
  // file by fetching it from the Files API (so remote servers on 0.1.x work too).
  await page.route(/\/api\/tasks\/[^/]+\/changes$/, async (route) => {
    if (route.request().method() !== 'GET') return route.continue();
    const resp = await route.fetch();
    const body = await resp.json();
    for (const f of body.files || []) {
      delete f.content;
      delete f.content_truncated;
      delete f.content_error;
    }
    await route.fulfill({ response: resp, json: body });
  });
  await boot(page);
  await createTask(page, 'E2E fallback full file');
  const baseLines = fs.readFileSync(path.join(REPO, 'notes.txt'), 'utf8').replace(/\n$/, '').split('\n');
  const changed = [...baseLines];
  changed[5] = 'line 06 fallback';
  changed[15] = 'line 16 fallback';
  await send(page, `mock:edit notes.txt ${changed.join('\\n')}`);
  await allowWrite(page);
  await expect(page.getByTestId('changes-card')).toContainText('notes.txt');
  await page.getByTestId('review-changes').click();
  const view = page.locator('[data-testid="changes-file-view"][data-path="notes.txt"]');
  const full = view.getByTestId('full-file');
  await expect(full).toBeVisible();
  await expect(view.getByTestId('file-hunk')).toHaveCount(2);
  // untouched line between the hunks comes from the Files API fallback, so the whole file shows
  await expect(full.locator('.dl__row--ctx').filter({ hasText: 'line 11' })).toBeVisible();
  await expect(full).toContainText('line 20');
  await view.getByTestId('file-hunk').first().getByTestId('hunk-accept').click();
  await expect(view.getByTestId('file-hunk')).toHaveCount(1);
  await expect(full.locator('.dl__row--ctx').filter({ hasText: 'line 06 fallback' })).toBeVisible();
  await expect(full.locator('.dl__row--ctx').filter({ hasText: 'line 11' })).toBeVisible();
});

test('files tab: directory tree and syntax-highlighted preview', async ({ page }) => {
  await boot(page);
  await createTask(page, 'E2E files tab');
  await page.getByTestId('tab-files').click();
  await expect(page.getByTestId('files-tab')).toBeVisible();
  await page.locator('[data-testid="tree-dir"][data-name="src"]').click();
  await page.locator('[data-testid="tree-file"][data-path="src/math.js"]').click();
  await expect(page.getByTestId('code-view')).toBeVisible();
  await expect(page.locator('.cm-content')).toContainText('export function add');
  await expect(page.locator('.files__view-head')).toContainText('JavaScript');
  // CodeMirror wraps tokens in styled spans when a language is active
  await expect.poll(() => page.locator('.cm-content .cm-line span').count()).toBeGreaterThan(3);
});

test('files tab: image files preview inline instead of a binary placeholder', async ({ page }) => {
  const pngPath = path.join(REPO, 'e2e-pixel.png');
  fs.writeFileSync(pngPath, PNG_1X1);
  try {
    await boot(page);
    await createTask(page, 'E2E files image');
    await page.getByTestId('tab-files').click();
    const row = page.locator('[data-testid="tree-file"][data-path="e2e-pixel.png"]');
    await expect(row).toBeVisible();
    await row.click();
    await expect(page.getByTestId('file-image-preview')).toBeVisible();
    const img = page.getByTestId('file-image');
    await expect(img).toBeVisible();
    await expect.poll(() => img.evaluate((el: HTMLImageElement) => el.naturalWidth)).toBe(1);
    await expect(img).toHaveAttribute('src', /^blob:/);
    await expect(page.getByTestId('files-tab')).not.toContainText('Binary file');
  } finally {
    fs.rmSync(pngPath, { force: true });
  }
});

test('review tab: branch compare, stash and commit diffs', async ({ page }) => {
  await boot(page);
  await createTask(page, 'E2E review tab');
  await page.getByTestId('tab-review').click();
  await expect(page.getByTestId('review-tab')).toBeVisible();
  await expect(page.getByTestId('repo-picker')).toContainText('.repo');
  await expect(page.locator('.review__bar')).toContainText('main');

  // the folder dropdown only lists folders loaded into this task — no recent locations/browser
  await page.getByTestId('repo-picker').click();
  const folderMenu = page.getByTestId('repo-menu');
  await expect(folderMenu).toContainText('Task folders');
  await expect(page.getByTestId('repo-option')).toHaveCount(1);
  await expect(page.getByTestId('repo-option').first()).toHaveAttribute('data-path', /\.repo$/);
  await expect(folderMenu).not.toContainText('Recent locations');
  await expect(folderMenu).not.toContainText('Choose a folder');
  await page.getByTestId('repo-picker').click();

  // compare the current branch with feature/calc
  await page.getByTestId('compare-run').click();
  await expect(page.getByTestId('review-label')).toContainText('→');
  await page.getByTestId('review-file').filter({ hasText: 'src/math.js' }).click();
  await expect(page.locator('.review__pane')).toContainText('export function mul');

  // stash diff
  await page.getByTestId('review-stash').first().click();
  await expect(page.getByTestId('review-label')).toContainText('stash@{0}');
  await expect(page.locator('.review__pane')).toContainText('stashed change');

  // commit diff from history
  await page.getByTestId('review-commit').filter({ hasText: 'Add subtract helper' }).click();
  await expect(page.getByTestId('review-label')).toContainText('Add subtract helper');
  await expect(page.locator('.review__pane')).toContainText('export function sub');
  await expect(page.locator('.commit-card')).toContainText('Add subtract helper');
});

test('learning: reflection updates memory, user profile and skills; undo works', async ({ page }) => {
  await boot(page);
  await createTask(page, 'E2E learning');
  await send(
    page,
    'Please save: LEARN: e2e npm test runs the suite\nLEARN_USER: e2e prefers short answers\nSKILL: e2e-check | E2E quick check',
  );
  await expect(page.locator('.chat__inner')).toContainText('Mock reply:');
  await expect(page.getByTestId('statusbar')).toContainText('Idle');
  await page.waitForTimeout(300);
  // learning is manual-only: nothing was learned automatically — click the Learn button
  await page.getByTestId('learn-now').click();
  await expect(page.locator('.toast', { hasText: 'Reflection complete' })).toBeVisible({ timeout: 20_000 });

  await page.locator('.navitem', { hasText: 'Memory & learning' }).click();
  await expect(page.locator('[data-testid="learning-row"]')).toHaveCount(3, { timeout: 20_000 });
  await expect(page.locator('[data-testid="learning-row"][data-status="applied"]')).toHaveCount(3);
  await expect(page.getByTestId('memory-editor')).toHaveValue(/e2e npm test runs the suite/);

  await page.locator('.navitem', { hasText: 'Skills' }).first().click();
  await expect(page.locator('[data-testid="skill-card"][data-skill="e2e-check"]')).toBeVisible();

  await page.locator('.navitem', { hasText: 'Memory' }).click();
  const memRow = page.locator('[data-testid="learning-row"]', { hasText: 'e2e npm test' });
  await memRow.getByTestId('learning-undo').click();
  await expect(memRow).toHaveAttribute('data-status', 'undone');
  await expect(page.getByTestId('memory-editor')).not.toHaveValue(/e2e npm test runs the suite/);
});

test('steer mode injects a message while the agent is running', async ({ page }) => {
  await boot(page);
  await createTask(page, 'E2E steer');
  await send(page, 'mock:slow 2.5 First slow answer');
  await expect(page.getByTestId('composer-stop')).toBeVisible();
  await page.locator('.composer .segmented__item', { hasText: 'Steer' }).click();
  await send(page, 'steer-note-please');
  await expect(page.getByTestId('pending-messages')).toContainText(/steering/i);
  await expect(page.getByTestId('pending-messages')).toContainText('steer-note-please');
  await expect(page.locator('.msg__meta .badge', { hasText: 'steered' })).toBeVisible({ timeout: 20_000 });
  await expect(page.locator('.chat__inner')).toContainText('Mock reply: steer-note-please');
  await expect(page.getByTestId('pending-messages')).toHaveCount(0);
});

test('queue mode delivers a follow-up after the current turn', async ({ page }) => {
  await boot(page);
  await createTask(page, 'E2E queue');
  await send(page, 'mock:slow 2 First queued-run answer');
  await expect(page.getByTestId('composer-stop')).toBeVisible();
  await send(page, 'queued-note-please');
  await expect(page.getByTestId('pending-messages')).toContainText(/queued/i);
  await expect(page.locator('.chat__inner')).toContainText('Mock reply: queued-note-please', { timeout: 20_000 });
  await expect(page.getByTestId('pending-messages')).toHaveCount(0);
});

test('tasks run in parallel and the sidebar shows live status', async ({ page }) => {
  await boot(page);
  await createTask(page, 'E2E parallel A');
  await send(page, 'mock:slow 4 background work for A');
  await expect(page.getByTestId('composer-stop')).toBeVisible();

  // create a second task while A keeps running in the backend
  await createTask(page, 'E2E parallel B');
  const itemA = page.locator('.task-item', { hasText: 'E2E parallel A' });
  await expect(itemA).toHaveAttribute('data-status', 'running');
  await expect(itemA.locator('.tg')).toHaveClass(/tg--running/);

  // A finishes in the background and gets an unread marker
  await expect(itemA).toHaveAttribute('data-status', 'idle', { timeout: 20_000 });
  await expect(itemA.locator('.task-item__unread')).toBeVisible();
  await itemA.click();
  await expect(page.getByTestId('task-title')).toHaveText('E2E parallel A');
  await expect(page.locator('.chat__inner')).toContainText('background work for A');
  await expect(itemA.locator('.task-item__unread')).toHaveCount(0);
});

test('appearance settings apply instantly', async ({ page }) => {
  await boot(page);
  await page.locator('.navitem', { hasText: 'Settings' }).click();
  await page.getByTestId('settings-nav-appearance').click();
  await page.getByTestId('accent-violet').click();
  await expect(page.locator('html')).toHaveAttribute('data-accent', 'violet');
  await page.getByTestId('accent-indigo').click();
  await expect(page.locator('html')).toHaveAttribute('data-accent', 'indigo');

  await page.getByTestId('status-item-cost').click();
  await expect(page.getByTestId('status-item-cost')).not.toHaveClass(/is-on/);
  await page.getByTestId('status-item-cost').click();
  await expect(page.getByTestId('status-item-cost')).toHaveClass(/is-on/);
  // the cold/hot cache-state segment is on by default and togglable like the others
  await expect(page.getByTestId('status-item-cache_state')).toHaveClass(/is-on/);
  await page.getByTestId('status-item-cache_state').click();
  await expect(page.getByTestId('status-item-cache_state')).not.toHaveClass(/is-on/);
  await page.getByTestId('status-item-cache_state').click();
  await expect(page.getByTestId('status-item-cache_state')).toHaveClass(/is-on/);
});

test('files tab: edit a file and save with Ctrl+S', async ({ page }) => {
  await boot(page);
  await createTask(page, 'E2E edit file');
  await page.getByTestId('tab-files').click();
  await page.locator('[data-testid="tree-dir"][data-name="src"]').click();
  await page.locator('[data-testid="tree-file"][data-path="src/math.js"]').click();
  await expect(page.locator('.cm-content')).toBeVisible();

  // append a line at the end of the file, then save with Ctrl+S
  await page.locator('.cm-line').last().click();
  await page.keyboard.press('Control+End');
  await page.keyboard.type('\n// e2e edit');
  await expect(page.getByTestId('unsaved-badge')).toBeVisible();
  await page.keyboard.press('Control+s');
  await expect(page.getByTestId('unsaved-badge')).toHaveCount(0);
  await expect(page.locator('.toast', { hasText: 'File saved' })).toBeVisible();
  await expect.poll(() => fs.readFileSync(path.join(REPO, 'src', 'math.js'), 'utf8')).toContain('// e2e edit');
  // the edited file is now a pending change against the task baseline
  await expect(page.locator('[data-testid="tree-file"][data-path="src/math.js"] .dfile__status')).toHaveText('M');
});

test('Ctrl+Shift+F searches the project and jumps to the matching line', async ({ page }) => {
  await boot(page);
  await createTask(page, 'E2E project search');
  await page.keyboard.press('Control+Shift+F');
  const input = page.getByTestId('search-input');
  await expect(input).toBeFocused();
  await input.fill('return a + b');
  await expect(page.getByTestId('search-summary')).toContainText('1 result in 1 file');
  const match = page.getByTestId('search-match').first();
  await expect(match).toContainText('return a + b');
  await match.click();
  await expect(page.getByTestId('files-tab')).toBeVisible();
  await expect(page.locator('.files__view-head')).toContainText('src/math.js');
  await expect(page.locator('.cm-activeLine')).toContainText('return a + b');

  // options: case sensitivity toggle narrows results (the search panel stays open beside the file)
  await page.getByTestId('search-input').fill('RETURN A + B');
  await expect(page.getByTestId('search-summary')).toContainText('1 result in 1 file');
  await page.getByTestId('search-case').click();
  await expect(page.getByTestId('search-empty')).toBeVisible();
});

test('Ctrl+Shift+P quick-opens a file by name', async ({ page }) => {
  await boot(page);
  await createTask(page, 'E2E quick open');
  await page.keyboard.press('Control+Shift+P');
  const input = page.getByTestId('quick-open-input');
  await expect(input).toBeFocused();
  await input.fill('readme');
  await expect(page.getByTestId('quick-open-row').first()).toContainText('README.md');
  await input.press('Enter');
  await expect(page.getByTestId('quick-open')).toHaveCount(0);
  await expect(page.locator('.files__view-head')).toContainText('README.md');
  await expect(page.locator('.cm-content')).toContainText('# E2E Repo');
});

test('provider editor discovers models and adds the selected one', async ({ page }) => {
  await boot(page);
  await page.route('**/api/providers/discover', async (route) => {
    await route.fulfill({
      json: {
        models: [
          { id: 'mock', context_window: 128000, max_tokens: 8000, reasoning: 'none' },
          { id: 'mock-mini', context_window: 64000, max_tokens: 4000, reasoning: 'none' },
          { id: 'mock-pro', context_window: 256000, max_tokens: 16000, reasoning: 'openai' },
        ],
        count: 3,
        provider: '',
      },
    });
  });
  await page.locator('.navitem', { hasText: 'Settings' }).click();
  await page.getByTestId('settings-nav-providers').click();
  await page.getByTestId('add-provider').click();
  await page.locator('[data-testid="preset-card"][data-preset="custom"]').click();
  await page.getByTestId('provider-type').selectOption('mock');
  await page.getByTestId('provider-name').fill('E2E Discovered');
  await page.getByTestId('discover-models').click();
  await expect(page.getByTestId('discover-check')).toHaveCount(3);
  await expect(page.locator('.discover-row').first()).toContainText('mock');
  await expect(page.getByTestId('discover-add')).toContainText('Add selected (3)');
  // select / deselect all controls
  await expect(page.getByTestId('discover-select-all')).toBeDisabled();
  await expect(page.getByTestId('discover-deselect-all')).toBeEnabled();
  await page.getByTestId('discover-deselect-all').click();
  await expect(page.getByTestId('discover-add')).toBeDisabled();
  await expect(page.getByTestId('discover-select-all')).toBeEnabled();
  await page.getByTestId('discover-select-all').click();
  await expect(page.getByTestId('discover-add')).toContainText('Add selected (3)');
  await page.getByTestId('discover-deselect-all').click();
  await page.getByTestId('discover-check').first().check();
  await expect(page.getByTestId('discover-add')).toContainText('Add selected (1)');
  await page.getByTestId('discover-add').click();
  await expect(page.getByTestId('model-id-input')).toHaveValue('mock');
  await page.getByTestId('save-provider').click();
  await expect(page.locator('.toast', { hasText: 'Provider saved' })).toBeVisible();
  await expect(page.locator('[data-testid="provider-row"][data-provider="my-provider"]')).toContainText('E2E Discovered');
});

test('composer model picker collapses providers and expands only one at a time', async ({ page }) => {
  await boot(page);
  const token = fs.readFileSync(path.join(HOME, 'token'), 'utf8').trim();
  const headers = { 'x-salfa-token': token };
  const settingsRes = await page.request.get('/api/settings', { headers });
  const settings = await settingsRes.json();
  const baseProvider = settings.providers.mock || Object.values(settings.providers)[0];
  const providers = {
    ...settings.providers,
    'e2e-alt': {
      ...baseProvider,
      name: 'E2E Alt Provider',
      models: [{ id: 'alt-model', context_window: 128000, max_tokens: 8000, reasoning: 'none' }],
      enabled: true,
    },
  };
  const patch = await page.request.patch('/api/settings', { headers, data: { providers } });
  expect(patch.ok()).toBe(true);
  await boot(page);
  await createTask(page, 'E2E model picker');
  await page.getByTestId('model-picker').click();
  const toggles = page.getByTestId('model-provider-toggle');
  await expect(toggles.nth(0)).toBeVisible();
  expect(await toggles.count()).toBeGreaterThanOrEqual(2);
  // every provider starts collapsed
  await expect(page.getByTestId('model-provider-models')).toHaveCount(0);
  const mockToggle = page.locator('[data-testid="model-provider-toggle"][data-provider="mock"]');
  const altToggle = page.locator('[data-testid="model-provider-toggle"][data-provider="e2e-alt"]');
  await mockToggle.click();
  await expect(mockToggle).toHaveAttribute('aria-expanded', 'true');
  await expect(page.getByTestId('model-provider-models')).toHaveCount(1);
  // opening another provider collapses the previous one
  await altToggle.click();
  await expect(altToggle).toHaveAttribute('aria-expanded', 'true');
  await expect(mockToggle).toHaveAttribute('aria-expanded', 'false');
  await expect(page.getByTestId('model-provider-models')).toHaveCount(1);
  await expect(page.getByTestId('model-provider-models')).toContainText('alt-model');
  // clicking the open provider again collapses all providers
  await altToggle.click();
  await expect(altToggle).toHaveAttribute('aria-expanded', 'false');
  await expect(page.getByTestId('model-provider-models')).toHaveCount(0);
});

test('settings update section reports the checkout status', async ({ page }) => {
  await boot(page);
  await page.locator('.navitem', { hasText: 'Settings' }).click();
  await page.getByTestId('settings-nav-update').click();
  await expect(page.getByTestId('update-status')).toBeVisible();
  await expect(page.getByTestId('update-current-version')).toContainText('v');
  await expect(page.getByTestId('update-last-checked')).toContainText('Last checked');
  await expect(page.getByTestId('update-check')).toBeVisible();
  // the page is minimal: no update settings card, branch/remote fields or step logs
  await expect(page.getByTestId('update-branch')).toHaveCount(0);
  await expect(page.getByTestId('save-update-settings')).toHaveCount(0);
  await expect(page.getByTestId('update-repository')).toHaveCount(0);
});

test('new task chat shows only the @ reference hint', async ({ page }) => {
  await boot(page);
  await openNewTask(page);
  await page.getByTestId('new-task-workdir').fill(REPO);
  await page.locator('.modal input[placeholder="Auto"]').fill('Empty hint');
  await page.getByTestId('create-task').click();
  await expect(page.getByTestId('chat-empty-help')).toContainText('reference files or functions');
  await expect(page.getByTestId('chat-empty')).not.toContainText('Describe the task');
  await expect(page.getByTestId('chat-empty')).not.toContainText('Ready when you are');
  await expect(page.getByTestId('composer-input')).toHaveAttribute('placeholder', /^Type @ to reference a file or function/);
});


test('task view: compact single-row header, composer pickers and sidebar New button', async ({ page }) => {
  await boot(page);
  // sidebar brand: no S icon, just the larger script wordmark; New sits on the right
  await expect(page.locator('.brand__ver')).toHaveCount(0);
  await expect(page.locator('.brand .brand__mark')).toHaveCount(0);
  await expect(page.locator('.brand')).not.toContainText(/\bv\d+\.\d+/);
  await expect.poll(async () => page.evaluate(() => getComputedStyle(document.querySelector('.brand__name')!).fontFamily)).toContain('Salfa Script');
  const brandFont = await page.evaluate(() => parseFloat(getComputedStyle(document.querySelector('.brand__name')!).fontSize));
  expect(brandFont).toBeGreaterThanOrEqual(27);
  await expect.poll(async () => page.evaluate(async () => {
    await document.fonts.ready;
    return document.fonts.check('16px "Salfa Script"');
  })).toBe(true);
  await expect.poll(async () => page.evaluate(() => getComputedStyle(document.querySelector('[data-testid="task-title"], .sidebar')!).fontFamily)).not.toContain('Salfa Script');
  const brandLayout = await page.evaluate(() => {
    const brand = document.querySelector('.brand')!.getBoundingClientRect();
    const menu = document.querySelector('[data-testid="new-menu"]')!.getBoundingClientRect();
    const name = document.querySelector('.brand__name')!.getBoundingClientRect();
    return { gapRight: brand.right - menu.right, menuTop: menu.top, nameTop: name.top };
  });
  expect(brandLayout.gapRight).toBeLessThan(20);
  expect(Math.abs(brandLayout.menuTop - brandLayout.nameTop)).toBeLessThan(12);
  await page.getByTestId('new-menu').click();
  await expect(page.getByTestId('new-menu-popover')).toBeVisible();
  await expect(page.getByTestId('new-task')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.getByTestId('new-menu-popover')).toHaveCount(0);

  await createTask(page, 'E2E compact header');
  // header is a single line: title on the left; skills/workflow/state/PRs/approval/actions right
  const headerText = await page.locator('.tv__head').innerText();
  expect(headerText).not.toContain(REPO);
  expect(headerText).not.toContain('.repo');
  await expect(page.locator('.tv__meta')).toHaveCount(0);
  // the agent name lives only in the sidebar task rows, not in the header
  await expect(page.getByTestId('task-agent-chip')).toHaveCount(0);
  expect(headerText).not.toContain('Default');
  // reload-context button was removed; compact + learn remain
  await expect(page.getByTestId('reload-context')).toHaveCount(0);
  await expect(page.getByTestId('compact-context')).toBeVisible();
  await expect(page.getByTestId('learn-now')).toBeVisible();
  // approval pill has the same fully-rounded pill shape as the state and PR pills
  const pillRadii = await page.evaluate(() => ({
    approval: getComputedStyle(document.querySelector('[data-testid="approval-pill"]')!).borderRadius,
    pr: getComputedStyle(document.querySelector('[data-testid="pr-button"]')!).borderRadius,
    state: getComputedStyle(document.querySelector('[data-testid="task-state-pill"]')!).borderRadius,
  }));
  expect(pillRadii.approval).toBe('999px');
  expect(pillRadii.approval).toBe(pillRadii.pr);
  expect(pillRadii.approval).toBe(pillRadii.state);
  const headerLayout = await page.evaluate(() => {
    const head = document.querySelector('.tv__head')!.getBoundingClientRect();
    const title = document.querySelector('[data-testid="task-title"]')!.getBoundingClientRect();
    const controls = document.querySelector('.tv__controls')!.getBoundingClientRect();
    return { height: head.height, titleTop: title.top, controlsTop: controls.top, titleRight: title.right, controlsLeft: controls.left };
  });
  expect(headerLayout.height).toBeLessThan(64);
  expect(Math.abs(headerLayout.titleTop - headerLayout.controlsTop)).toBeLessThan(12);
  expect(headerLayout.titleRight).toBeLessThanOrEqual(headerLayout.controlsLeft + 2);

  // layout: the status bar spans the full width along the bottom and is split at the
  // sidebar/main divider — servers + Idle on the left, task segments on the right. The
  // vertical divider runs straight from the top to the bottom edge.
  const layout = await page.evaluate(() => {
    const sidebar = document.querySelector('.sidebar')!.getBoundingClientRect();
    const status = document.querySelector('[data-testid="statusbar"]')!.getBoundingClientRect();
    const side = document.querySelector('[data-testid="statusbar-side"]')!.getBoundingClientRect();
    const main = document.querySelector('[data-testid="statusbar-main"]')!.getBoundingClientRect();
    const switcher = document.querySelector('[data-testid="server-switcher-statusbar"]')!.getBoundingClientRect();
    const statusPill = document.querySelector('[data-testid="statusbar-side"] .sb-pill')!.getBoundingClientRect();
    const app = document.querySelector('.app')!.getBoundingClientRect();
    const sideEl = document.querySelector('[data-testid="statusbar-side"]')!;
    const mainEl = document.querySelector('[data-testid="statusbar-main"]')!;
    const firstIsSwitcher = !!document.querySelector('[data-testid="statusbar"]')!.firstElementChild?.querySelector('[data-testid="server-switcher-statusbar"]');
    return {
      appLeft: app.left, appRight: app.right, appBottom: app.bottom,
      sidebarBottom: sidebar.bottom, sidebarRight: sidebar.right,
      statusLeft: status.left, statusRight: status.right, statusTop: status.top, statusBottom: status.bottom,
      sideLeft: side.left, sideRight: side.right, sideTop: side.top, sideBottom: side.bottom,
      mainLeft: main.left, mainRight: main.right,
      switcherLeft: switcher.left, pillLeft: statusPill.left, firstIsSwitcher,
      sideHasSwitcher: !!sideEl.querySelector('[data-testid="server-switcher-statusbar"]'),
      sideHasPill: !!sideEl.querySelector('.sb-pill'),
      mainHasPill: !!mainEl.querySelector('.sb-pill'),
      mainHasBranch: !!mainEl.querySelector('[data-testid="branch-switcher"]'),
    };
  });
  expect(layout.firstIsSwitcher).toBe(true);
  // status bar runs edge to edge across sidebar + main area
  expect(layout.statusLeft).toBeLessThanOrEqual(layout.appLeft + 2);
  expect(layout.statusRight).toBeGreaterThanOrEqual(layout.appRight - 2);
  // sidebar stops at the status bar; its width continues as the status bar's left cell,
  // which reaches the bottom edge — continuous vertical divider
  expect(Math.abs(layout.sidebarBottom - layout.statusTop)).toBeLessThanOrEqual(2);
  expect(layout.sidebarBottom).toBeLessThan(layout.appBottom - 10);
  expect(Math.abs(layout.sideRight - layout.sidebarRight)).toBeLessThanOrEqual(2);
  expect(layout.sideLeft).toBeLessThanOrEqual(layout.appLeft + 2);
  expect(Math.abs(layout.sideTop - layout.statusTop)).toBeLessThanOrEqual(2);
  expect(Math.abs(layout.sideBottom - layout.appBottom)).toBeLessThanOrEqual(2);
  expect(Math.abs(layout.mainLeft - layout.sideRight)).toBeLessThanOrEqual(2);
  expect(layout.mainRight).toBeGreaterThanOrEqual(layout.appRight - 2);
  // generic side: server switcher + Idle; task main: branches and the rest, no status pill
  expect(layout.sideHasSwitcher).toBe(true);
  expect(layout.sideHasPill).toBe(true);
  expect(layout.mainHasPill).toBe(false);
  expect(layout.mainHasBranch).toBe(true);
  expect(layout.switcherLeft).toBeLessThan(layout.pillLeft);
  await expect(page.getByTestId('statusbar-side')).toContainText('Idle');
  await expect(page.getByTestId('statusbar-main')).not.toContainText('Idle');

  // new header controls: workflow is off by default; the skills picker is present
  await expect(page.getByTestId('workflow-toggle')).toHaveAttribute('data-enabled', '0');
  await expect(page.getByTestId('workflow-toggle-state')).toHaveText('off');
  await expect(page.getByTestId('skills-pill')).toBeVisible();

  // model + effort moved from the header into the composer footer before send
  await expect(page.locator('.tv__head').getByTestId('model-picker')).toHaveCount(0);
  await expect(page.locator('.tv__head').getByTestId('effort-picker')).toHaveCount(0);
  await expect(page.locator('.composer').getByTestId('model-picker')).toBeVisible();
  await expect(page.locator('.composer').getByTestId('effort-picker')).toBeVisible();
  await expect(page.locator('.composer__hint')).toHaveCount(0);
  const composerBar = await page.locator('.composer__bar').innerText();
  expect(composerBar).not.toContain('Enter to send');
  expect(composerBar).not.toContain('Shift+Enter');
});

test('quick chat: no workspace, no tabs, just the system prompt', async ({ page }) => {
  await boot(page);
  await openQuickChat(page);
  await expect(page.getByTestId('task-view')).toBeVisible();
  // the quick-chat header is clean: no meta chips (model + effort live in the composer)
  await expect(page.locator('.tv__meta')).toHaveCount(0);
  await expect(page.locator('.composer').getByTestId('model-picker')).toBeVisible();
  await expect(page.locator('.composer').getByTestId('effort-picker')).toBeVisible();
  // …and no "No context · just the quick-chat prompt" hint under the composer
  await expect(page.getByText('No context · just the quick-chat prompt')).toHaveCount(0);
  // quick chats expose no Files / Changes / Review / Workflow tabs and no approval pill
  await expect(page.locator('.tv__tabs')).toHaveCount(0);
  await expect(page.getByTestId('approval-pill')).toHaveCount(0);
  await expect(page.getByTestId('reload-context')).toHaveCount(0);
  await expect(page.getByTestId('workflow-toggle')).toHaveCount(0);
  await expect(page.getByTestId('skills-pill')).toBeVisible();
  await expect(page.getByTestId('chat-empty-title')).toHaveCount(0);
  await expect(page.locator('.chat-empty__title')).toContainText('Quick chat');
  await expect(page.getByTestId('quick-chats-section')).toBeVisible();
  await expect(page.locator('[data-testid=task-item][data-kind=quick]')).toContainText('Quick chat');
  await send(page, 'hello quick');
  await expect(page.locator('.chat__inner')).toContainText('Mock reply: hello quick');
  // no tool calls happen in a quick chat
  await expect(page.getByTestId('tool-card')).toHaveCount(0);
  // the placeholder title "Quick chat" is auto-titled from the first message
  await expect(page.getByTestId('task-title')).toHaveText('Mock: hello quick');
  await expect(page.locator('[data-testid=task-item][data-kind=quick]').first()).toContainText('Mock: hello quick');
  // the session cost is shown in the status bar (from provider-reported cost or model pricing)
  await expect(page.getByTestId('sb-cost')).toBeVisible();
  await expect(page.getByTestId('sb-cost')).toContainText('$');
  // the session cost carries no long tooltip itself — the explanation lives in Settings
  await expect(page.getByTestId('sb-cost')).not.toHaveAttribute('title', /Session cost/);
  // per-answer meta no longer repeats the cache percentage (the status bar has the cache info)
  await expect(page.locator('.msg__assistant-meta').last()).not.toContainText('cache');
  // status bar cache-state flag: cold after the first (uncached) answer …
  await expect(page.getByTestId('sb-cache-state')).toHaveAttribute('data-state', 'cold');
  await expect(page.getByTestId('sb-cache-state')).toContainText('cache cold');
  // … and hot once a follow-up reuses the cached prefix
  await send(page, 'tell me more');
  await expect(page.locator('.chat__inner')).toContainText('Mock reply: tell me more');
  await expect(page.getByTestId('sb-cache-state')).toHaveAttribute('data-state', 'hot');
  await expect(page.getByTestId('sb-cache-state')).toContainText('cache hot');
});

test('quick chat header gives the title the remaining horizontal space (long titles fit)', async ({ page }) => {
  await boot(page);
  await openQuickChat(page);
  await expect(page.getByTestId('task-view')).toBeVisible();
  await send(page, 'plan a weekend trip to the mountains with three friends and a dog and list what to pack');
  await expect(page.locator('.chat__inner')).toContainText('Mock reply:');
  await expect(page.getByTestId('task-title')).toContainText('Mock: plan a weekend trip to the mountains');
  const sizes = await page.evaluate(() => {
    const title = document.querySelector('[data-testid="task-title"]') as HTMLElement;
    const block = document.querySelector('.tv__titleblock') as HTMLElement;
    const controls = document.querySelector('.tv__controls') as HTMLElement;
    return { titleClient: title.clientWidth, titleScroll: title.scrollWidth, block: block.clientWidth, controls: controls.clientWidth };
  });
  // the title block takes the leftover header width instead of hugging its text and being
  // squeezed by the right-hand controls
  expect(sizes.block).toBeGreaterThan(sizes.controls);
  expect(sizes.block).toBeGreaterThan(300);
  expect(sizes.titleScroll).toBeLessThanOrEqual(sizes.titleClient + 1);
});

test('skills dropdown chooses which skills enter a task or quick chat prompt', async ({ page }) => {
  await boot(page);
  await createTask(page, 'E2E skills picker');
  const pill = page.getByTestId('skills-pill');
  await expect(pill).toBeVisible();
  await expect.poll(async () => Number(await pill.getAttribute('data-skills-total'))).toBeGreaterThan(0);
  const total = Number(await pill.getAttribute('data-skills-total'));
  // tasks default to every globally enabled skill
  await expect(pill).toHaveAttribute('data-skills-on', String(total));

  await pill.click();
  const menu = page.getByTestId('skills-menu');
  await expect(menu).toBeVisible();
  await expect(menu).toContainText('Skills for this chat');
  await expect(menu).toContainText('name and description');
  expect(await page.getByTestId('skill-option').count()).toBeGreaterThanOrEqual(total);
  const debugOpt = page.locator('[data-testid="skill-option"][data-skill-name="debugging"]');
  await expect(debugOpt).toHaveAttribute('data-checked', '1');
  await debugOpt.locator('input[type=checkbox]').click();
  await expect(debugOpt).toHaveAttribute('data-checked', '0');
  await expect(pill).toHaveAttribute('data-skills-on', String(total - 1));

  // persisted on the task (per-chat selection, epoch rebuilt server-side)
  const token = fs.readFileSync(path.join(HOME, 'token'), 'utf8').trim();
  const taskId = await page.locator('.task-item.is-active').getAttribute('data-task-id');
  const readTask = async (id: string) => {
    const r = await page.request.get(`/api/tasks/${id}`, { headers: { 'x-salfa-token': token } });
    return (await r.json()).task as { skills_enabled: string[] | null };
  };
  await expect.poll(async () => (await readTask(taskId || '')).skills_enabled?.includes('debugging')).toBe(false);

  // enable it back from the same dropdown
  await debugOpt.locator('input[type=checkbox]').click();
  await expect(debugOpt).toHaveAttribute('data-checked', '1');
  await expect(pill).toHaveAttribute('data-skills-on', String(total));
  await expect.poll(async () => (await readTask(taskId || '')).skills_enabled?.includes('debugging')).toBe(true);
  await page.keyboard.press('Escape');
  await expect(menu).toHaveCount(0);

  // quick chats start with no skills and can opt into individual ones before sending
  await openQuickChat(page);
  const quickPill = page.getByTestId('skills-pill');
  await expect(quickPill).toHaveAttribute('data-skills-on', '0');
  await quickPill.click();
  await expect(page.getByTestId('skills-menu')).toBeVisible();
  const quickOpt = page.locator('[data-testid="skill-option"][data-skill-name="debugging"]');
  await expect(quickOpt).toHaveAttribute('data-checked', '0');
  await quickOpt.locator('input[type=checkbox]').click();
  await expect(quickOpt).toHaveAttribute('data-checked', '1');
  await expect(quickPill).toHaveAttribute('data-skills-on', '1');
  const quickId = await page.locator('.task-item.is-active').getAttribute('data-task-id');
  await expect.poll(async () => (await readTask(quickId || '')).skills_enabled).toEqual(['debugging']);
  await page.keyboard.press('Escape');
});

test('multiple servers: add remote backend, switch from status bar, create task and quick chat on the active server', async ({ page }) => {
  const REMOTE_HOME = path.join(E2E_DIR, '.home-remote');
  const REMOTE_REPO = path.join(E2E_DIR, '.repo-remote');
  fs.rmSync(REMOTE_HOME, { recursive: true, force: true });
  fs.rmSync(REMOTE_REPO, { recursive: true, force: true });
  fs.mkdirSync(REMOTE_HOME, { recursive: true });
  fs.mkdirSync(REMOTE_REPO, { recursive: true });
  fs.writeFileSync(path.join(REMOTE_HOME, 'config.yaml'), [
    'model:',
    '  provider: mock',
    '  model: mock',
    'agent:',
    '  verify_nudge: false',
    'providers:',
    '  mock:',
    '    name: Mock (Remote)',
    '    type: mock',
    "    base_url: ''",
    '    enabled: true',
    '    models:',
    '      - id: mock',
    '        context_window: 128000',
    '        max_tokens: 8000',
    '        reasoning: none',
    '        pricing:',
    '          input_per_m: 1.0',
    '          cached_input_per_m: 0.1',
    '          output_per_m: 2.0',
    '',
  ].join('\n'));
  const remote = spawn(path.join(ROOT, 'backend', '.venv', 'bin', 'python'), [
    '-m', 'salfa', 'serve', '--port', '8793', '--no-open', '--home', REMOTE_HOME,
  ], {
    cwd: ROOT,
    env: { ...process.env, SALFA_HOME: REMOTE_HOME, SALFA_NO_OPEN: '1' },
    stdio: 'ignore',
  });
  try {
    await expect.poll(() => fs.existsSync(path.join(REMOTE_HOME, 'token')), { timeout: 20_000 }).toBe(true);
    const remoteToken = fs.readFileSync(path.join(REMOTE_HOME, 'token'), 'utf8').trim();
    await expect.poll(async () => {
      try {
        const r = await fetch('http://127.0.0.1:8793/api/health');
        return r.ok;
      } catch {
        return false;
      }
    }, { timeout: 20_000 }).toBe(true);

    await boot(page);
    await expect(page.getByTestId('server-switcher-statusbar')).toContainText('Live · Local');

    // Settings → Backend: the local server is listed by default; add the remote one
    await page.locator('.navitem', { hasText: 'Settings' }).click();
    await page.getByTestId('settings-nav-backend').click();
    await expect(page.locator('[data-testid="server-row"]')).toHaveCount(1);
    await expect(page.locator('[data-testid="server-row"][data-active="1"]')).toHaveAttribute('data-server-name', 'Local');

    // "Add backend" opens a modal; Escape closes it without adding or keeping the draft
    await page.getByTestId('server-add-button').click();
    await expect(page.locator('.modal')).toContainText('Add backend');
    await page.getByTestId('server-add-name').fill('Should vanish');
    await page.keyboard.press('Escape');
    await expect(page.locator('.modal')).toHaveCount(0);
    await expect(page.locator('[data-testid="server-row"]')).toHaveCount(1);
    await page.getByTestId('server-add-button').click();
    await expect(page.getByTestId('server-add-name')).toHaveValue('');
    await page.getByTestId('server-add-name').fill('Remote Box');
    await page.getByTestId('server-add-url').fill('http://127.0.0.1:8793');
    await page.getByTestId('server-add-token').fill(remoteToken);
    await page.getByTestId('server-add-submit').click();
    await expect(page.locator('.modal')).toHaveCount(0);
    const remoteRow = page.locator('[data-testid="server-row"][data-server-name="Remote Box"]');
    await expect(remoteRow).toBeVisible();
    await expect(remoteRow).toContainText('http://127.0.0.1:8793');
    await expect(page.locator('[data-testid="server-row"]')).toHaveCount(2);
    // every backend row (local + remote) offers Restart
    await expect(page.locator('[data-testid="server-row"] [data-testid="server-restart"]')).toHaveCount(2);

    // Restart the non-active remote backend: the UI calls its restart endpoint, waits for a
    // down→up health cycle and refreshes the row (network mocked so the test server stays up).
    let restartHealthFailed = false;
    await page.route('http://127.0.0.1:8793/api/system/restart', async (route) => {
      restartHealthFailed = true;
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ ok: true, restarting: true, host: '127.0.0.1', port: 8793 }),
      });
    });
    await page.route('http://127.0.0.1:8793/api/health', async (route) => {
      if (restartHealthFailed) {
        restartHealthFailed = false;
        await route.fulfill({ status: 503, contentType: 'application/json', body: '{"ok":false}' });
        return;
      }
      await route.continue();
    });
    await remoteRow.getByTestId('server-restart').click();
    await expect(page.locator('.toast', { hasText: 'Remote Box restarted' })).toBeVisible({ timeout: 15_000 });
    await expect(remoteRow.getByTestId('server-restart')).toBeEnabled();
    await page.unroute('http://127.0.0.1:8793/api/system/restart');
    await page.unroute('http://127.0.0.1:8793/api/health');

    // The status bar starts with the server chip, listing every server (with live status dots)
    // and switching the default; the sidebar no longer carries a duplicate.
    await expect(page.getByTestId('server-switcher-sidebar')).toHaveCount(0);
    const firstStatusChild = await page.getByTestId('statusbar').evaluate((el) => !!el.firstElementChild?.querySelector('[data-testid="server-switcher-statusbar"]'));
    expect(firstStatusChild).toBe(true);
    await page.getByTestId('server-switcher-statusbar').click();
    await expect(page.getByTestId('server-menu')).toBeVisible();
    await expect(page.getByTestId('server-option')).toHaveCount(2);
    // every backend in the status-bar menu has its own restart icon; restart the remote one
    await expect(page.locator('[data-testid="server-menu"] [data-testid="server-restart"]')).toHaveCount(2);
    let menuRestartHealthFailed = false;
    await page.route('http://127.0.0.1:8793/api/system/restart', async (route) => {
      menuRestartHealthFailed = true;
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ ok: true, restarting: true, host: '127.0.0.1', port: 8793 }),
      });
    });
    await page.route('http://127.0.0.1:8793/api/health', async (route) => {
      if (menuRestartHealthFailed) {
        menuRestartHealthFailed = false;
        await route.fulfill({ status: 503, contentType: 'application/json', body: '{"ok":false}' });
        return;
      }
      await route.continue();
    });
    const menuRestart = page.locator('[data-testid="server-menu"] [data-testid="server-restart"][data-server-name="Remote Box"]');
    await menuRestart.click();
    await expect(page.locator('.toast', { hasText: 'Remote Box restarted' }).last()).toBeVisible({ timeout: 15_000 });
    await expect(menuRestart).toBeEnabled();
    await expect(page.getByTestId('server-menu')).toBeVisible();
    await page.unroute('http://127.0.0.1:8793/api/system/restart');
    await page.unroute('http://127.0.0.1:8793/api/health');
    await expect(page.locator('[data-testid="server-option"][data-server-name="Remote Box"] .srv-dot.is-online')).toBeVisible();
    // Every server row is one unified card inside the menu: name + local/remote tag, address or
    // "this device" + version, and the restart icon right-aligned in the same box.
    const remoteMenuRow = page.locator('[data-testid="server-menu-row"]', { has: page.locator('[data-testid="server-option"][data-server-name="Remote Box"]') });
    await expect(remoteMenuRow).toContainText('Remote Box');
    await expect(remoteMenuRow).toContainText('remote');
    await expect(remoteMenuRow).toContainText('127.0.0.1:8793');
    await expect(remoteMenuRow).toContainText(/v\d+\.\d+\.\d+/);
    await expect(remoteMenuRow.locator('[data-testid="server-restart"]')).toHaveCount(1);
    const localMenuRow = page.locator('[data-testid="server-menu-row"]', { has: page.locator('[data-testid="server-option"][data-server-name="Local"]') });
    await expect(localMenuRow).toContainText('local');
    await expect(localMenuRow).toContainText('this device');
    await expect(localMenuRow.locator('[data-testid="server-restart"]')).toHaveCount(1);
    const menuGeometry = await remoteMenuRow.evaluate((row) => {
      const r = row.getBoundingClientRect();
      const item = row.querySelector('[data-testid="server-option"]')!.getBoundingClientRect();
      const restart = row.querySelector('[data-testid="server-restart"]')!.getBoundingClientRect();
      const cs = getComputedStyle(row);
      return {
        restartInside: restart.left >= r.left && restart.right <= r.right + 1 && restart.top >= r.top - 1 && restart.bottom <= r.bottom + 1,
        restartRightAligned: r.right - restart.right < 3,
        itemRightOfRestartGap: restart.left - item.right,
        borderWidth: cs.borderTopWidth,
        radius: parseFloat(cs.borderTopLeftRadius),
      };
    });
    expect(menuGeometry.restartInside).toBe(true);
    expect(menuGeometry.restartRightAligned).toBe(true);
    expect(menuGeometry.itemRightOfRestartGap).toBeLessThanOrEqual(0.5);
    expect(parseFloat(menuGeometry.borderWidth)).toBeGreaterThan(0);
    expect(menuGeometry.radius).toBeGreaterThan(0);
    await page.locator('[data-testid="server-option"][data-server-name="Remote Box"]').click();
    await expect(page.getByTestId('server-switcher-statusbar')).toContainText('Live · Remote Box');

    // Quick chat has no server picker: it is created on the active server (Remote Box here) and
    // opens there without switching back to local.
    await openQuickChat(page);
    await expect(page.getByTestId('server-switcher-statusbar')).toContainText('Live · Remote Box');
    await expect(page.getByTestId('task-view')).toBeVisible();
    await expect(page.locator('.tv__meta')).toHaveCount(0);
    await expect.poll(async () => {
      const r = await fetch('http://127.0.0.1:8793/api/tasks', { headers: { 'x-salfa-token': remoteToken } });
      const j = await r.json();
      return j.tasks.map((t: { kind: string }) => t.kind).join('|');
    }, { timeout: 10_000 }).toContain('quick');

    // Back to Local for the New task dialog's server-switching check below.
    await page.getByTestId('server-switcher-statusbar').click();
    await page.locator('[data-testid="server-option"][data-server-name="Local"]').click();
    await expect(page.getByTestId('server-switcher-statusbar')).toContainText('Live · Local');

    // New task dialog: pick the remote server → folders/agents/providers come from that server
    await openNewTask(page);
    await expect(page.getByTestId('new-task-server')).toBeVisible();
    await page.getByTestId('new-task-workdir').fill('/tmp/local-only-folder');
    await page.getByTestId('add-workspace-folder').click();
    await expect(page.getByTestId('workspace-folder-chip')).toHaveCount(1);
    const remoteOption = page.getByTestId('new-task-server').locator('option', { hasText: 'Remote Box' });
    const remoteServerId = await remoteOption.getAttribute('value');
    await page.getByTestId('new-task-server').selectOption(remoteServerId || '');
    await expect(page.getByTestId('workspace-folder-chip')).toHaveCount(0);
    await expect(page.getByTestId('new-task-server-loading')).toHaveCount(0);
    await expect(page.getByTestId('new-task-provider').locator('option', { hasText: 'Mock (Remote)' })).toHaveCount(1);
    await expect(page.getByTestId('new-task-agent')).toContainText('Default');
    await page.getByTestId('new-task-workdir').fill(REMOTE_REPO);
    await page.locator('.modal input[placeholder="Auto"]').fill('Remote task');
    await page.getByTestId('create-task').click();
    await expect(page.getByTestId('task-view')).toBeVisible();
    await expect(page.getByTestId('task-title')).toHaveText('Remote task');
    await expect(page.getByTestId('server-switcher-statusbar')).toContainText('Live · Remote Box');
    await expect.poll(async () => {
      const r = await fetch('http://127.0.0.1:8793/api/tasks', { headers: { 'x-salfa-token': remoteToken } });
      const j = await r.json();
      return j.tasks.map((t: { title: string }) => t.title).join('|');
    }, { timeout: 10_000 }).toContain('Remote task');

    // Reload: the remote default + server list persist (local token comes from page injection)
    await page.reload();
    await expect(page.locator('.app')).toBeVisible();
    await expect(page.getByTestId('server-switcher-statusbar')).toContainText('Live · Remote Box');
    await expect(page.getByTestId('task-title')).toHaveText('Remote task');
    await page.locator('.navitem', { hasText: 'Settings' }).click();
    await page.getByTestId('settings-nav-backend').click();
    await expect(page.locator('[data-testid="server-row"]')).toHaveCount(2);
    await expect(page.locator('[data-testid="server-row"][data-active="1"]')).toHaveAttribute('data-server-name', 'Remote Box');

    // A fresh browser origin (desktop restarts on a new port / post-update) has an empty
    // localStorage — the server-side registry must restore the remote list and active choice.
    await page.evaluate(() => localStorage.clear());
    await page.reload();
    await expect(page.locator('.app')).toBeVisible();
    await expect(page.getByTestId('server-switcher-statusbar')).toContainText('Live · Remote Box');
    await page.locator('.navitem', { hasText: 'Settings' }).click();
    await page.getByTestId('settings-nav-backend').click();
    await expect(page.locator('[data-testid="server-row"]')).toHaveCount(2);
    await expect(page.locator('[data-testid="server-row"][data-active="1"]')).toHaveAttribute('data-server-name', 'Remote Box');

    // Leave the shared fixture on the local server so later tests boot normally.
    await page.getByTestId('server-switcher-statusbar').click();
    await page.locator('[data-testid="server-option"][data-server-name="Local"]').click();
    await expect(page.getByTestId('server-switcher-statusbar')).toContainText('Live · Local');

    // Modify an existing server: the modal is prefilled, saves the new name and closes
    await page.locator('.navitem', { hasText: 'Settings' }).click();
    await page.getByTestId('settings-nav-backend').click();
    await remoteRow.getByTestId('server-edit').click();
    await expect(page.locator('.modal')).toContainText('Modify backend');
    await expect(page.getByTestId('server-add-name')).toHaveValue('Remote Box');
    await expect(page.getByTestId('server-add-url')).toHaveValue('http://127.0.0.1:8793');
    await page.getByTestId('server-add-name').fill('Remote Box 2');
    await page.getByTestId('server-add-submit').click();
    await expect(page.locator('.modal')).toHaveCount(0);
    const modifiedRow = page.locator('[data-testid="server-row"][data-server-name="Remote Box 2"]');
    await expect(modifiedRow).toBeVisible();
    await expect(modifiedRow).toContainText('http://127.0.0.1:8793');
  } finally {
    remote.kill('SIGTERM');
  }
});

test('update panel always refreshes on open and sidebar shows an update badge', async ({ page }) => {
  const baseStatus = {
    available: true, enabled: true, version: '0.4.0', repository: 'fm94/Salfa',
    repo: 'https://github.com/fm94/Salfa', repo_url: 'https://github.com/fm94/Salfa',
    error: '', mode: 'binary', branch: 'releases', current_branch: 'releases',
    ahead: 0, behind: 1, commits: [], can_update: true, dirty: false, dirty_files: [], dirty_count: 0,
    latest_version: '9.9.9', latest_tag: 'v9.9.9', release_url: 'https://github.com/fm94/Salfa/releases/tag/v9.9.9',
    published_at: '2026-12-29T00:00:00Z', release_notes: '', asset: 'salfa-test',
    asset_url: 'https://dl/salfa-test', sha256_url: 'https://dl/SHA256SUMS.txt', asset_size: 1,
    asset_kind: 'binary', executable: '/tmp/salfa', fetched: true, checked_at: 1_800_000_000,
    reason: 'update_available', auto_restart: true, auto_check: false,
    settings: { remote: 'origin', branch: '', repository: 'fm94/Salfa' },
  };
  await page.route('**/api/update/status**', async (route) => {
    const url = new URL(route.request().url());
    const fresh = url.searchParams.get('fetch') === 'true';
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(fresh
        ? { ...baseStatus, reason: 'up_to_date', behind: 0, can_update: false, latest_version: '0.4.0', latest_tag: 'v0.4.0' }
        : baseStatus),
    });
  });
  await boot(page);
  await expect(page.getByTestId('update-badge')).toBeVisible();
  await page.getByTestId('update-badge').click();
  await expect(page.getByTestId('settings-section-update')).toBeVisible();
  await expect(page.getByTestId('update-status')).toHaveAttribute('data-reason', 'up_to_date');
  await expect(page.getByTestId('update-badge')).toHaveCount(0);
  await page.unroute('**/api/update/status**');
});

test('context injection settings can be toggled and persisted', async ({ page }) => {
  await boot(page);
  await page.locator('.navitem', { hasText: 'Settings' }).click();
  await page.getByTestId('settings-nav-context').click();
  await expect(page.locator('.ctx-toggle')).toHaveCount(8);
  await expect(page.getByTestId('ctx-quick-prompt')).toHaveValue(/quick-chat mode/);
  // location starts enabled → switch it off and save
  await expect(page.getByTestId('ctx-toggle-location')).toHaveAttribute('aria-checked', 'true');
  await page.getByTestId('ctx-toggle-location').click();
  await expect(page.getByTestId('ctx-toggle-location')).toHaveAttribute('aria-checked', 'false');
  await page.getByTestId('ctx-custom').fill('Always answer in English.');
  await page.getByTestId('save-context').click();
  await expect(page.locator('.toast', { hasText: 'Context injection saved' })).toBeVisible();
  await expect.poll(() => fs.readFileSync(path.join(HOME, 'config.yaml'), 'utf8')).toContain('location: false');
  const config = fs.readFileSync(path.join(HOME, 'config.yaml'), 'utf8');
  expect(config).toContain('custom_instructions: Always answer in English.');
  // switch location back on for later tests
  await page.getByTestId('ctx-toggle-location').click();
  await page.getByTestId('ctx-custom').fill('');
  await page.getByTestId('save-context').click();
  await expect.poll(() => fs.readFileSync(path.join(HOME, 'config.yaml'), 'utf8')).toContain('location: true');
});

test('multi-root workspace: extra folder, root switcher and cross-root search', async ({ page }) => {
  const OTHER = path.join(E2E_DIR, 'e2e-other');
  fs.rmSync(OTHER, { recursive: true, force: true });
  fs.mkdirSync(OTHER, { recursive: true });
  fs.writeFileSync(path.join(OTHER, 'notes.md'), 'a cross-root needle lives here\n');
  fs.writeFileSync(path.join(OTHER, 'lib.js'), 'export function helper(x) {\n  return x * 2;\n}\n');

  await boot(page);
  await openNewTask(page);
  // workspace folders: add each repo directly — no parent folder
  await page.getByTestId('new-task-workdir').fill(REPO);
  await page.getByTestId('add-workspace-folder').click();
  await expect(page.getByTestId('workspace-folder-chip')).toHaveCount(1);
  await expect(page.getByTestId('workspace-folder-chip').first()).toContainText('main');
  await page.getByTestId('new-task-workdir').fill(OTHER);
  await page.getByTestId('add-workspace-folder').click();
  await expect(page.getByTestId('workspace-folder-chip')).toHaveCount(2);
  await expect(page.getByTestId('workspace-folders')).toContainText('e2e-other');
  await page.locator('.modal input[placeholder="Auto"]').fill('E2E multi-root');
  await page.getByTestId('create-task').click();
  await expect(page.getByTestId('task-title')).toHaveText('E2E multi-root');
  await expect(page.locator('.tv__meta')).toHaveCount(0);
  await expect(page.getByTestId('task-agent-chip')).toHaveCount(0);

  // Review folder dropdown lists only the two task folders, never recent locations
  await page.getByTestId('tab-review').click();
  await expect(page.getByTestId('review-tab')).toBeVisible();
  await page.getByTestId('repo-picker').click();
  await expect(page.getByTestId('repo-menu')).toContainText('Task folders');
  await expect(page.getByTestId('repo-option')).toHaveCount(2);
  await expect(page.getByTestId('repo-option').nth(1)).toContainText('e2e-other');
  await expect(page.getByTestId('repo-menu')).not.toContainText('Recent locations');
  await expect(page.getByTestId('repo-menu')).not.toContainText('Choose a folder');

  await page.getByTestId('tab-files').click();
  const rootSel = page.getByTestId('root-select');
  await expect(rootSel).toBeVisible();
  await expect(rootSel.locator('option')).toHaveCount(2);
  await rootSel.selectOption('e2e-other');
  await expect(page.locator('[data-testid="tree-file"][data-path="notes.md"]')).toBeVisible();
  await expect(page.locator('[data-testid="tree-file"][data-path="lib.js"]')).toBeVisible();

  // Ctrl+Shift+F searches every root; clicking a hit jumps into that file (and switches root)
  await page.keyboard.press('Control+Shift+F');
  await page.getByTestId('search-input').fill('cross-root needle');
  await expect(page.getByTestId('search-summary')).toContainText('1 result in 1 file');
  await expect(page.locator('[data-testid="search-file"][data-path="e2e-other/notes.md"]')).toBeVisible();
  await page.getByTestId('search-match').first().click();
  await expect(page.locator('.files__view-head')).toContainText('notes.md');
  await expect(page.locator('.cm-activeLine')).toContainText('cross-root needle');
});

test('new task: create a folder from the Browse… picker and select it', async ({ page }) => {
  const parent = path.join(E2E_DIR, 'e2e-browse-parent');
  fs.rmSync(parent, { recursive: true, force: true });
  fs.mkdirSync(parent, { recursive: true });
  try {
    await boot(page);
    await openNewTask(page);
    await page.getByTestId('browse-workspace-folder').click();
    const pathInput = page.getByTestId('dir-path-input');
    await expect(pathInput).toBeVisible();
    await pathInput.fill(parent);
    await page.getByTestId('dir-go').click();
    await expect(page.getByTestId('dir-current')).toContainText('e2e-browse-parent');

    await page.getByTestId('dir-new-folder').click();
    const nameInput = page.getByTestId('dir-new-folder-input');
    await expect(nameInput).toBeVisible();
    await expect(nameInput).toHaveValue('New folder');
    await expect(nameInput).toBeFocused();
    await nameInput.fill('created-here');
    await nameInput.press('Enter');
    await expect(page.getByTestId('dir-new-folder-input')).toHaveCount(0);
    expect(fs.statSync(path.join(parent, 'created-here')).isDirectory()).toBe(true);
    // entering the new folder and selecting it adds it to the workspace
    await expect(page.getByTestId('dir-current')).toContainText('created-here');
    await page.getByTestId('dir-select').click();
    await expect(page.getByTestId('workspace-folder-chip')).toHaveCount(1);
    await expect(page.getByTestId('workspace-folders')).toContainText('created-here');

    // Escape cancels the inline editor without creating anything
    await page.getByTestId('browse-workspace-folder').click();
    await page.getByTestId('dir-path-input').fill(parent);
    await page.getByTestId('dir-go').click();
    await page.getByTestId('dir-new-folder').click();
    await page.getByTestId('dir-new-folder-input').fill('never-created');
    await page.getByTestId('dir-new-folder-input').press('Escape');
    await expect(page.getByTestId('dir-new-folder-input')).toHaveCount(0);
    expect(fs.existsSync(path.join(parent, 'never-created'))).toBe(false);
    // a duplicate name shows an inline error instead of creating anything
    await page.getByTestId('dir-new-folder').click();
    await page.getByTestId('dir-new-folder-input').fill('created-here');
    await page.getByTestId('dir-new-folder-ok').click();
    await expect(page.getByTestId('dir-new-folder-error')).toContainText('already exists');
    await page.getByTestId('dir-new-folder-cancel').click();
  } finally {
    fs.rmSync(parent, { recursive: true, force: true });
  }
});

test('@ mentions reference files and symbols like Copilot', async ({ page }) => {
  await boot(page);
  await createTask(page, 'E2E mentions');
  const input = page.getByTestId('composer-input');
  await input.click();
  await input.pressSequentially('explain @math');
  await expect(page.getByTestId('composer-mentions')).toBeVisible();
  await expect(page.locator('[data-testid="mention-item"][data-kind="file"]').first()).toContainText('math.js');
  await input.press('Enter');
  await expect(input).toHaveValue('explain @src/math.js');
  await input.pressSequentially('#su');
  await expect(page.locator('[data-testid="mention-item"][data-kind="symbol"]').first()).toContainText('sub');
  await input.press('Enter');
  await expect(input).toHaveValue('explain @src/math.js#sub');
  await input.pressSequentially(' please');
  await input.press('Enter');

  const user = page.getByTestId('msg-user').last();
  await expect(user).toContainText('explain @src/math.js#sub please');
  await expect(user).not.toContainText('referenced-context');
  await expect(user.getByTestId('msg-refs')).toContainText('src/math.js');
  await expect(user.getByTestId('msg-refs')).toContainText('src/math.js#sub');
  await expect(page.locator('.chat__inner')).toContainText('Mock reply:');
});

test('workflow tab: toggle gates planning, steps turn green, added steps and full timeline are shown', async ({ page }) => {
  await boot(page);
  await createTask(page, 'E2E workflow');
  // workflow planning is off by default: no workflow prompt/tools are sent
  const toggle = page.getByTestId('workflow-toggle');
  await expect(toggle).toHaveAttribute('data-enabled', '0');
  await expect(page.getByTestId('workflow-toggle-state')).toHaveText('off');
  await page.getByTestId('tab-workflow').click();
  const wf = page.getByTestId('workflow-tab');
  await expect(wf).toBeVisible();
  await expect(wf).toHaveAttribute('data-has-plan', '0');
  await expect(wf).toContainText('Workflow planning is off for this task');
  await expect(page.getByTestId('wf-ask-plan')).toBeDisabled();
  await expect(page.locator('[data-testid="wf-stage"]')).toHaveCount(0); // old palette is gone

  // with the toggle off a mock workflow_plan call is rejected and no plan appears
  await page.getByTestId('tab-chat').click();
  await send(page, 'mock:wfplan Skipped :: A | B');
  await expect(page.locator('.chat__inner')).toContainText('Workflow planning is off for this task');
  await expect(page.getByTestId('workflow-badge')).toHaveCount(0);

  // turning the toggle on injects the workflow instructions/tools and unlocks planning
  await toggle.click();
  await expect(toggle).toHaveAttribute('data-enabled', '1');
  await expect(page.getByTestId('workflow-toggle-state')).toHaveText('on');
  await page.getByTestId('tab-workflow').click();
  await expect(wf).toContainText('Waiting for the agent to plan this task');
  await expect(page.getByTestId('wf-ask-plan')).toBeEnabled();
  await expect(page.getByTestId('wf-empty-help')).toContainText('workflow_plan');

  // the agent creates the plan when the task starts
  await page.getByTestId('tab-chat').click();
  await send(page, 'mock:wfplan Build the feature :: Inspect code | Implement | Run tests');
  await expect(page.locator('.chat__inner')).toContainText('Workflow plan created');
  await page.getByTestId('tab-workflow').click();
  await expect(wf).toHaveAttribute('data-has-plan', '1');
  await expect(page.getByTestId('wf-tabs')).toBeVisible();
  await expect(page.getByTestId('wf-tab-plan')).toHaveAttribute('aria-selected', 'true');
  await expect(page.getByTestId('wf-tab-compare')).toContainText('Planned vs executed');
  await expect(page.getByTestId('wf-tab-timeline')).toContainText('Timeline');
  // only the selected workflow tab's content is rendered
  await expect(page.getByTestId('wf-breakdown-panel')).toHaveCount(0);
  await expect(page.getByTestId('wf-timeline-panel')).toHaveCount(0);
  await expect(page.getByTestId('wf-goal')).toHaveText('Build the feature');
  const steps = page.getByTestId('wf-step');
  await expect(steps).toHaveCount(3);
  await expect(steps.nth(0)).toHaveAttribute('data-step-id', 's1');
  await expect(steps.nth(0)).toHaveAttribute('data-status', 'in_progress');
  await expect(steps.nth(0)).toHaveAttribute('data-origin', 'planned');
  await expect(steps.nth(1)).toHaveAttribute('data-status', 'pending');
  await expect(page.getByTestId('workflow-badge')).toHaveText('0/3');
  await expect(page.getByTestId('wf-diagram')).toBeVisible();

  // finishing step 1 turns it green and activates step 2
  await page.getByTestId('tab-chat').click();
  await send(page, 'mock:wfupdate s1 done read the code');
  await expect(page.locator('.chat__inner')).toContainText('Workflow updated.');
  await page.getByTestId('tab-workflow').click();
  await expect(page.locator('[data-testid="wf-step"][data-step-id="s1"]')).toHaveAttribute('data-status', 'done');
  await expect(page.locator('[data-testid="wf-step"][data-step-id="s1"]')).toHaveClass(/is-done/);
  await expect(page.locator('[data-testid="wf-step"][data-step-id="s1"]')).toContainText('read the code');
  await expect(page.locator('[data-testid="wf-step"][data-step-id="s2"]')).toHaveAttribute('data-status', 'in_progress');
  await expect(page.getByTestId('workflow-badge')).toHaveText('1/3');
  await expect(page.getByTestId('wf-progress')).toContainText('1/3');

  // getting stuck: an unplanned step is added after s2 and labelled as added later
  await page.getByTestId('tab-chat').click();
  await send(page, 'mock:wfadd s2 :: Fix flaky test');
  await expect(page.locator('.chat__inner')).toContainText('Workflow updated.');
  await page.getByTestId('tab-workflow').click();
  await expect(page.getByTestId('wf-step')).toHaveCount(4);
  const added = page.locator('[data-testid="wf-step"][data-origin="added"]');
  await expect(added).toHaveCount(1);
  await expect(added).toContainText('Fix flaky test');
  await expect(added).toContainText('Added later');
  // planned vs executed lives in its own tab
  await page.getByTestId('wf-tab-compare').click();
  await expect(page.getByTestId('wf-tab-compare')).toHaveAttribute('aria-selected', 'true');
  await expect(page.getByTestId('wf-diagram')).toHaveCount(0);
  await expect(page.getByTestId('wf-breakdown')).toBeVisible();
  await expect(page.getByTestId('wf-added-step')).toHaveCount(1);
  await expect(page.getByTestId('wf-planned-step')).toHaveCount(3);
  await expect(page.getByTestId('wf-breakdown')).toContainText('Added while executing (1)');
  // timeline lives in the third tab
  await page.getByTestId('wf-tab-timeline').click();
  await expect(page.getByTestId('wf-timeline')).toContainText('Step added');
  await expect(page.getByTestId('wf-breakdown-panel')).toHaveCount(0);
  await expect(page.getByTestId('wf-timeline-panel')).toBeVisible();
  await page.getByTestId('wf-tab-plan').click();
  await expect(page.getByTestId('wf-diagram')).toBeVisible();

  // complete the rest: the final workflow records planned, added, skipped and the timeline
  await page.getByTestId('tab-chat').click();
  await send(page, 'mock:wfupdate s2 done implemented');
  await page.getByTestId('tab-workflow').click();
  await expect(page.locator('[data-testid="wf-step"][data-step-id="s2"]')).toHaveAttribute('data-status', 'done');
  await expect(page.locator('[data-testid="wf-step"][data-step-id="s4"]')).toHaveAttribute('data-status', 'in_progress');
  await page.getByTestId('tab-chat').click();
  await send(page, 'mock:wfupdate s4 done fixed');
  await page.getByTestId('tab-workflow').click();
  await expect(page.locator('[data-testid="wf-step"][data-step-id="s4"]')).toHaveAttribute('data-status', 'done');
  await expect(page.locator('[data-testid="wf-step"][data-step-id="s3"]')).toHaveAttribute('data-status', 'in_progress');
  await page.getByTestId('tab-chat').click();
  await send(page, 'mock:wfupdate s3 skipped no test suite');
  await page.getByTestId('tab-workflow').click();
  await expect(wf).toHaveAttribute('data-completed', '1');
  await expect(page.locator('[data-testid="wf-step"][data-step-id="s3"]')).toHaveAttribute('data-status', 'skipped');
  await expect(page.locator('[data-testid="wf-step"][data-status="done"]')).toHaveCount(3);
  await expect(page.getByTestId('wf-progress')).toContainText('3/4');
  await expect(page.getByTestId('workflow-badge')).toHaveText('3/4');
  await expect(page.locator('.wf__stats')).toContainText('Workflow complete');
  await page.getByTestId('wf-tab-compare').click();
  await expect(page.getByTestId('wf-breakdown')).toContainText('Completed');
  await page.getByTestId('wf-tab-timeline').click();
  await expect(page.locator('[data-testid="wf-event"][data-action="added"]')).toHaveCount(1);
  await expect(page.locator('[data-testid="wf-event"][data-action="skipped"]')).toHaveCount(1);
  await expect(page.locator('[data-testid="wf-event"][data-action="done"]').first()).toBeVisible();
  await expect(page.getByTestId('wf-tab-timeline')).toContainText('Timeline');

  // reload keeps the whole plan and progress
  await page.reload();
  await expect(page.locator('.app')).toBeVisible();
  const item = page.locator('[data-testid="task-item"]', { hasText: 'E2E workflow' });
  await item.click();
  await page.getByTestId('tab-workflow').click();
  await expect(page.getByTestId('wf-goal')).toHaveText('Build the feature');
  await expect(page.locator('[data-testid="wf-step"]')).toHaveCount(4);
  await expect(page.locator('[data-testid="wf-step"][data-origin="added"]')).toHaveCount(1);
  await page.getByTestId('wf-tab-timeline').click();
  await expect(page.getByTestId('wf-timeline')).toContainText('Step added');
});

test('skill creator assistant drafts a skill and saves it', async ({ page }) => {
  await boot(page);
  await page.locator('.navitem', { hasText: 'Skills' }).click();
  await page.getByTestId('skill-assistant').click();
  await expect(page.getByTestId('skill-assistant-modal')).toBeVisible();
  await page.getByTestId('skill-assist-input').fill('deploy checklist');
  await page.getByTestId('skill-assist-send').click();
  await expect(page.getByTestId('skill-assist-msg-assistant')).toContainText('```skill');
  const draft = page.getByTestId('skill-assist-draft');
  await expect(draft).toContainText('deploy-checklist');
  await page.getByTestId('skill-assist-use').click();
  await expect(page.getByTestId('skill-name')).toHaveValue('deploy-checklist');
  await page.getByTestId('save-skill').click();
  await expect(page.locator('.toast', { hasText: 'Skill created' })).toBeVisible();
  await expect(page.locator('[data-testid="skill-card"][data-skill="deploy-checklist"]')).toBeVisible();
});

test('provider editor offers GitHub Copilot sign-in', async ({ page }) => {
  await boot(page);
  await page.locator('.navitem', { hasText: 'Settings' }).click();
  await page.getByTestId('settings-nav-providers').click();
  await page.getByTestId('add-provider').click();
  await page.locator('[data-testid="preset-card"][data-preset="copilot"]').click();
  await expect(page.getByTestId('provider-type')).toHaveValue('copilot');
  await expect(page.getByTestId('provider-base-url')).toHaveValue('https://api.githubcopilot.com');
  // New Copilot provider: connect directly (no save/reopen round-trip) and no API-key field.
  await expect(page.getByTestId('copilot-connect')).toBeVisible();
  await expect(page.getByTestId('copilot-connect')).toContainText('Connect GitHub account');
  await expect(page.locator('.modal')).not.toContainText('Save the provider first');
  await expect(page.getByTestId('provider-api-key')).toHaveCount(0);
  // Saving before connecting is disabled: connecting auto-saves the provider.
  await expect(page.getByTestId('save-provider')).toBeDisabled();
  await page.locator('.modal button', { hasText: 'Cancel' }).click();
});

test('GitHub Copilot connect flow: auto-saves, refreshes and imports discovered models', async ({ page }) => {
  await page.route('**/api/providers/copilot/device', (route) => route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify({ device_code: 'dev-e2e', user_code: 'E2E-CODE', verification_uri: 'https://github.com/login/device', verification_uri_complete: '', expires_in: 120, interval: 2 }),
  }));
  await page.route('**/api/providers/copilot/poll', (route) => route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify({ status: 'ok', user: 'e2e-octocat', provider_id: 'copilot', connected: true }),
  }));
  let discoverBody: Record<string, unknown> | null = null;
  await page.route('**/api/providers/discover', async (route) => {
    discoverBody = route.request().postDataJSON() as Record<string, unknown>;
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        count: 3,
        provider: 'copilot',
        models: [
          { id: 'gpt-6-astra', reasoning: 'openai', context_window: 1000000, max_tokens: 128000, api: 'responses', known: false },
          { id: 'claude-sonnet-5', reasoning: 'none', context_window: 200000, max_tokens: 64000, api: 'messages', known: false },
          { id: 'gpt-4o', reasoning: 'none', context_window: 128000, max_tokens: 16000, api: 'chat', known: false },
        ],
      }),
    });
  });
  await boot(page);
  await page.locator('.navitem', { hasText: 'Settings' }).click();
  await page.getByTestId('settings-nav-providers').click();
  await page.getByTestId('add-provider').click();
  await page.locator('[data-testid="preset-card"][data-preset="copilot"]').click();
  await page.getByTestId('copilot-connect').click();
  // The provider row appears with the auto-imported models; no manual Discover/Save/reopen needed.
  const row = page.locator('[data-testid="provider-row"][data-provider="copilot"]');
  await expect(row).toBeVisible({ timeout: 15000 });
  await expect(row).toContainText('3 models', { timeout: 15000 });
  await expect(page.locator('.modal')).toHaveCount(0);
  expect(discoverBody?.['provider_id']).toBe('copilot');
  // Reopen: the three model ids (with their stored API routes) are in the editor.
  await row.locator('[data-testid="provider-edit"]').click();
  const idInputs = page.getByTestId('model-id-input');
  await expect(idInputs).toHaveCount(3);
  await expect(idInputs.nth(0)).toHaveValue('gpt-6-astra');
  await expect(idInputs.nth(1)).toHaveValue('claude-sonnet-5');
  await expect(idInputs.nth(2)).toHaveValue('gpt-4o');
  await page.locator('.modal button', { hasText: 'Cancel' }).click();
});

test('phone home: clean task list first, pages behind an icon, back button — at 390px', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await boot(page);
  // phones land on the task list (home), not inside a task; the desktop sidebar is gone
  await expect(page.getByTestId('home-list')).toBeVisible();
  await expect(page.getByTestId('task-view')).toHaveCount(0);
  await expect(page.locator('.sidebar')).toBeHidden();
  await expect(page.getByTestId('mobilebar')).toHaveCount(0);
  // pages (Tools, MCP, …) are NOT on the main screen — they live behind the page-menu icon
  await expect(page.locator('.navitem:visible')).toHaveCount(0);
  await expect(page.getByTestId('pages-sheet')).toHaveCount(0);
  // quick chats and tasks are listed; tapping a task opens it with its tabs + composer
  await expect(page.getByTestId('home-quick-section')).toBeVisible();
  await expect(page.getByTestId('home-task-section')).toBeVisible();
  await page.locator('[data-testid="home-row"][data-kind="task"]').first().click();
  await expect(page.getByTestId('task-view')).toBeVisible();
  await expect(page.getByTestId('mobilebar')).toBeVisible();
  await expect(page.getByTestId('tab-workflow')).toBeVisible();
  await expect(page.getByTestId('composer-input')).toBeVisible();
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
  expect(overflow).toBe(false);

  // the top-bar back button returns to the list
  await page.getByTestId('mobile-home').click();
  await expect(page.getByTestId('home-list')).toBeVisible();
  await expect(page.getByTestId('task-view')).toHaveCount(0);

  // start a quick chat from the home screen, send a message, go back: the row shows the auto title
  await page.getByTestId('home-quick-chat').click();
  await expect(page.getByTestId('task-view')).toBeVisible();
  await expect(page.getByTestId('mobilebar')).toContainText('Quick chat');
  await send(page, 'hello phone');
  await expect(page.locator('.chat__inner')).toContainText('Mock reply: hello phone');
  await page.getByTestId('mobile-home').click();
  await expect(page.getByTestId('home-list')).toBeVisible();
  await expect(page.locator('[data-testid="home-row"][data-kind="quick"]').first()).toContainText('Mock: hello phone');

  // the page-menu icon opens the pages sheet; Settings is one tap away and back returns home
  await page.getByTestId('home-pages').click();
  await expect(page.getByTestId('pages-sheet')).toBeVisible();
  await expect(page.getByTestId('home-page-tools')).toBeVisible();
  await expect(page.getByTestId('home-page-mcp')).toBeVisible();
  await page.getByTestId('home-page-settings').click();
  await expect(page.getByTestId('pages-sheet')).toHaveCount(0);
  await expect(page.getByTestId('settings-nav-agent')).toBeVisible();
  await page.getByTestId('mobile-home').click();
  await expect(page.getByTestId('home-list')).toBeVisible();
});


test('assistant replies stream progressively and thinking is collapsed until expanded', async ({ page }) => {
  await boot(page);
  await createTask(page, 'E2E streaming');

  // 1) a real stream (mock:slow): the live bubble reveals the text progressively
  await page.evaluate(() => {
    (window as any).__live = [];
    (window as any).__liveTimer = window.setInterval(() => {
      const lt = document.querySelector('[data-testid="live-text"]') as HTMLElement | null;
      (window as any).__live.push(lt ? Number(lt.dataset.revealed) : -1);
    }, 20);
  });
  await send(page, 'mock:slow 1.5 alpha bravo charlie delta echo foxtrot golf hotel india juliet kilo lima');
  const slowReply = page.getByTestId('msg-assistant').last();
  await expect(slowReply).toContainText('juliet kilo lima', { timeout: 20_000 });
  const liveSamples: number[] = await page.evaluate(() => {
    window.clearInterval((window as any).__liveTimer);
    return (window as any).__live;
  });
  const revealed = liveSamples.filter((n) => n >= 0);
  const liveDistinct = new Set(revealed);
  expect(revealed.length).toBeGreaterThan(3);
  expect(liveDistinct.size).toBeGreaterThanOrEqual(3);
  expect(Math.max(...revealed)).toBeGreaterThan(Math.min(...revealed));

  // 2) a single-chunk burst (mock:burst): still revealed smoothly (live → finish handoff),
  //    and the reasoning block arrives collapsed by default with a smaller font when opened
  await page.evaluate(() => {
    (window as any).__fin = [];
    (window as any).__finTimer = window.setInterval(() => {
      const ft = document.querySelector('[data-testid="finish-text"]') as HTMLElement | null;
      const lt = document.querySelector('[data-testid="live-text"]') as HTMLElement | null;
      const el = ft || lt;
      (window as any).__fin.push(el ? Number(el.dataset.revealed) : -1);
    }, 20);
  });
  const burstText = Array.from({ length: 12 }, (_, i) => `burst sentence number ${i + 1}`).join('. ') + '.';
  await send(page, `mock:burst mock:reason ${burstText}`);
  const last = page.getByTestId('msg-assistant').last();
  await expect(last).toContainText('burst sentence number 12', { timeout: 20_000 });
  const finSamples: number[] = await page.evaluate(() => {
    window.clearInterval((window as any).__finTimer);
    return (window as any).__fin;
  });
  const finVals = finSamples.filter((n) => n >= 0);
  expect(new Set(finVals).size).toBeGreaterThanOrEqual(3);

  // the turn's single thinking section arrives collapsed by default and shows the reasoning
  // in a smaller font than the answer markdown when opened
  const tt = page.getByTestId('turn-thinking').last();
  await expect(tt).toHaveAttribute('data-open', '0');
  await expect(tt.getByTestId('turn-thinking-body')).toHaveCount(0);
  await expect(tt).toContainText('Thought');
  // collapsed header: icon + label must be laid out as a flex row with a real gap and the
  // small thinking font (a missing .reasoning__head rule glued the brain SVG to "Thought").
  const collapsedHeader = await tt.getByTestId('turn-thinking-toggle').evaluate((el) => {
    const s = getComputedStyle(el);
    const icon = el.querySelector('svg');
    const label = el.querySelector('.reasoning__label');
    const gap = icon && label ? label.getBoundingClientRect().left - icon.getBoundingClientRect().right : -1;
    return { display: s.display, gap: parseFloat(s.gap), fontSize: parseFloat(s.fontSize), iconGap: gap };
  });
  expect(collapsedHeader.display).toBe('flex');
  expect(collapsedHeader.gap).toBeGreaterThanOrEqual(5);
  expect(collapsedHeader.fontSize).toBeLessThanOrEqual(12);
  expect(collapsedHeader.iconGap).toBeGreaterThanOrEqual(4);
  await tt.getByTestId('turn-thinking-toggle').click();
  await expect(tt).toHaveAttribute('data-open', '1');
  await expect(tt.getByTestId('turnstep-reasoning').last()).toContainText('Thinking about the request.');
  const fonts = await page.evaluate(() => {
    const bodies = document.querySelectorAll('[data-testid="turnstep-reasoning"]');
    const mds = document.querySelectorAll('[data-testid="msg-assistant"] .md');
    const body = bodies[bodies.length - 1] as HTMLElement;
    const md = mds[mds.length - 1] as HTMLElement;
    return { body: parseFloat(getComputedStyle(body).fontSize), md: parseFloat(getComputedStyle(md).fontSize) };
  });
  expect(fonts.body).toBeLessThan(fonts.md);
  expect(fonts.body).toBeLessThanOrEqual(12);
  await tt.getByTestId('turn-thinking-toggle').click();
  await expect(tt).toHaveAttribute('data-open', '0');
});

test('live thinking appears once and folds into the turn section while streaming', async ({ page }) => {
  await boot(page);
  await createTask(page, 'E2E live thinking');
  await page.evaluate(() => {
    (window as any).__think = [];
    (window as any).__thinkTimer = window.setInterval(() => {
      const cards = Array.from(document.querySelectorAll('[data-testid="turn-thinking"]'));
      const tags = cards.map((c) => c.querySelector('.reasoning__tag')?.textContent || '');
      const live = document.querySelector('[data-testid="live-message"]');
      const line = document.querySelector('[data-testid="thinking-line"]');
      (window as any).__think.push({
        cards: cards.length,
        thinkingWords: tags.filter((t) => t.startsWith('Thinking')).length,
        live: live ? 1 : 0,
        line: line ? 1 : 0,
        reasoningBlocks: document.querySelectorAll('[data-testid="reasoning-block"]').length,
      });
    }, 20);
  });
  await send(page, 'mock:slow 1.8 mock:reason slow thinking before answering nicely');
  const last = page.getByTestId('msg-assistant').last();
  await expect(last).toContainText('slow thinking before answering nicely', { timeout: 20_000 });
  await expect(page.getByTestId('statusbar')).toContainText('Idle');
  const samples: { cards: number; thinkingWords: number; live: number; line: number; reasoningBlocks: number }[] = await page.evaluate(() => {
    window.clearInterval((window as any).__thinkTimer);
    return (window as any).__think;
  });
  const busy = samples.filter((s) => s.cards > 0 || s.live > 0);
  expect(busy.length).toBeGreaterThan(3);
  // no extra thinking-line, no second reasoning block, and never more than one "Thinking" header
  for (const s of busy) {
    expect(s.line).toBe(0);
    expect(s.reasoningBlocks).toBe(0);
    expect(s.thinkingWords).toBeLessThanOrEqual(1);
    expect(s.cards).toBeLessThanOrEqual(1);
  }
  // during the answer stream both the single thinking section and the live answer bubble coexist
  expect(samples.some((s) => s.live > 0 && s.cards === 1)).toBe(true);
  // after completion the round is appended to the same collapsed section
  const tt = page.getByTestId('turn-thinking').last();
  await expect(tt).toHaveAttribute('data-rounds', '1');
  await expect(tt).toHaveAttribute('data-open', '0');
  await expect(tt).toContainText('Thought');
  await tt.getByTestId('turn-thinking-toggle').click();
  await expect(tt.getByTestId('turnstep-reasoning')).toContainText('Thinking about the request.');
  await expect(tt.getByTestId('turn-step')).toHaveCount(1);
});

test('gateway inline <think> blocks become the turn thinking section', async ({ page }) => {
  await boot(page);
  await createTask(page, 'E2E inline think');
  await send(page, 'mock:inline hidden chain of thought | The visible answer.');
  const last = page.getByTestId('msg-assistant').last();
  await expect(last).toContainText('The visible answer.', { timeout: 20_000 });
  await expect(last).not.toContainText('<think>');
  const tt = page.getByTestId('turn-thinking').last();
  await expect(tt).toHaveAttribute('data-open', '0');
  await tt.getByTestId('turn-thinking-toggle').click();
  await expect(tt.getByTestId('turnstep-reasoning')).toContainText('hidden chain of thought');
});

test('turn header shows total time, tokens and tool count instead of the reasoning preview', async ({ page }) => {
  await boot(page);
  await createTask(page, 'E2E turn metrics');

  // single reasoning round: the collapsed header no longer previews the thinking text,
  // instead showing duration + token count next to "Thought"
  await send(page, 'mock:reason hidden preview text');
  await expect(page.locator('.chat__inner')).toContainText('hidden preview text');
  const tt = page.getByTestId('turn-thinking').last();
  await expect(tt).toHaveAttribute('data-open', '0');
  await expect(tt.locator('.reasoning__preview')).toHaveCount(0);
  await expect(tt).not.toContainText('Thinking about the request.');
  await expect(tt.getByTestId('turn-duration')).toHaveText(/\d+(\.\d+)?(ms|s)|m/);
  await expect(tt.getByTestId('turn-tokens')).toContainText('tok');
  // the token figure is the real model usage sum, and its tooltip breaks input/output down
  await expect(tt.getByTestId('turn-tokens')).toHaveAttribute('title', /input .*cached .*output/);
  // meta items are separated by the same middle dot as "Thought · N rounds"
  expect(await tt.locator('.reasoning__meta, .reasoning__dot').evaluateAll((els) => els.map((el) => (el.classList.contains('reasoning__dot') ? '·' : el.getAttribute('data-testid')))))
    .toEqual(['turn-duration', '·', 'turn-tokens']);

  // tool turn: tools + total time and token usage are shown alongside "Thought"
  await send(page, 'mock:reads README.md|src/math.js');
  await expect(page.locator('.chat__inner')).toContainText('Done — read_file');
  const tt2 = page.getByTestId('turn-thinking').last();
  await expect(tt2).toHaveAttribute('data-rounds', '1');
  await expect(tt2).toContainText('Thought');
  await expect(tt2.locator('.reasoning__preview')).toHaveCount(0);
  await expect(tt2.getByTestId('turn-tools')).toHaveText('2 tools');
  await expect(tt2.getByTestId('turn-tokens')).toContainText('tok');
  await expect(tt2.getByTestId('turn-duration')).toHaveText(/\d+(\.\d+)?(ms|s)|m/);
  await expect(tt2.getByTestId('turn-duration')).toHaveAttribute('title', /Total time for this turn/);
  expect(await tt2.locator('.reasoning__meta, .reasoning__dot').evaluateAll((els) => els.map((el) => (el.classList.contains('reasoning__dot') ? '·' : el.getAttribute('data-testid')))))
    .toEqual(['turn-duration', '·', 'turn-tokens', '·', 'turn-tools']);
});

test('web tools: listed on the Tools page and gated from Settings → Web access', async ({ page }) => {
  await boot(page);
  // Tools page lists the two free web tools as read-only, never-gated built-ins
  await page.locator('.navitem', { hasText: 'Tools' }).click();
  const tiles = page.getByTestId('builtin-tool');
  await expect(tiles).toHaveCount(15);
  await expect(page.locator('[data-testid="builtin-tool"][data-tool="vision_analyze"]')).toBeVisible();
  await expect(page.locator('[data-testid="builtin-tool"][data-tool="process_manage"]')).toBeVisible();
  await expect(page.locator('[data-testid="builtin-tool"][data-tool="workflow_plan"]')).toBeVisible();
  await expect(page.locator('[data-testid="builtin-tool"][data-tool="workflow_update"]')).toBeVisible();
  await expect(page.locator('[data-testid="builtin-tool"][data-tool="grep"]')).toContainText('read-only');
  await expect(page.locator('[data-testid="builtin-tool"][data-tool="grep"]')).toContainText('Search file contents');
  await expect(page.locator('[data-testid="builtin-tool"][data-tool="glob"]')).toContainText('Find files by glob pattern');
  const searchTile = page.locator('[data-testid="builtin-tool"][data-tool="web_search"]');
  await expect(searchTile).toContainText('read-only');
  await expect(searchTile).toContainText('never gated');
  await expect(searchTile).toContainText('Search the web');
  await expect(page.locator('[data-testid="builtin-tool"][data-tool="web_extract"]')).toContainText('readable content');

  // Settings → Agent & compaction → Web access card: toggle, edit and save
  await page.locator('.navitem', { hasText: 'Settings' }).click();
  await page.getByTestId('settings-nav-agent').click();
  await expect(page.getByTestId('web-enabled')).toHaveAttribute('aria-checked', 'true');
  await expect(page.getByTestId('web-backend')).toHaveValue('auto');
  await expect(page.getByTestId('web-allow-private')).toHaveAttribute('aria-checked', 'false');
  await page.getByTestId('web-max-results').fill('5');
  await page.getByTestId('web-enabled').click();
  await expect(page.getByTestId('web-enabled')).toHaveAttribute('aria-checked', 'false');
  await page.getByTestId('save-web-settings').click();
  await expect(page.locator('.toast', { hasText: 'Web access settings saved' })).toBeVisible();
  await expect.poll(() => fs.readFileSync(path.join(HOME, 'config.yaml'), 'utf8')).toContain('max_results: 5');
  let config = fs.readFileSync(path.join(HOME, 'config.yaml'), 'utf8');
  expect(config).toMatch(/web:\s*\n\s+enabled: false/);

  // restore defaults for the remaining tests
  await page.getByTestId('web-enabled').click();
  await page.getByTestId('web-max-results').fill('8');
  await page.getByTestId('save-web-settings').click();
  await expect.poll(() => fs.readFileSync(path.join(HOME, 'config.yaml'), 'utf8')).toContain('max_results: 8');
  config = fs.readFileSync(path.join(HOME, 'config.yaml'), 'utf8');
  expect(config).toMatch(/web:\s*\n\s+enabled: true/);
});

test('dictation: mic starts/stops recording, inserts into the draft, appends, and settings hides it', async ({ page, context }) => {
  await context.grantPermissions(['microphone'], { origin: 'http://127.0.0.1:8792' });
  // Stub the local TinyASR worker + model downloads for the UI flow; the real WebAssembly engine
  // is exercised separately (the e2e fixture home has no 34 MiB model).
  const replies = ['hello from dictation', 'second dictated phrase'];
  await page.route('**/stt/tinyasr-worker.js', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/javascript',
      body: `let call = 0; const replies = ${JSON.stringify(replies)};
        self.onmessage = (ev) => {
          const m = ev.data || {};
          if (m.type === 'init') postMessage({ type: 'ready' });
          else if (m.type === 'load') postMessage({ type: 'loaded' });
          else if (m.type === 'transcribe') {
            const text = replies[Math.min(call++, replies.length - 1)];
            setTimeout(() => postMessage({ type: 'result', id: m.id, text }), 40);
          }
        };`,
    });
  });
  await page.route('**/api/stt/asset/**', async (route) => {
    await route.fulfill({ status: 200, contentType: 'application/octet-stream', body: Buffer.alloc(64) });
  });

  await boot(page);
  await createTask(page, 'E2E dictation');
  const mic = page.getByTestId('composer-mic');
  const input = page.getByTestId('composer-input');
  await expect(mic).toBeVisible();
  await expect(mic).toHaveAttribute('data-recording', '0');
  // the mic sits immediately before Send in the composer footer
  expect(await page.evaluate(() => document.querySelector('[data-testid="composer-mic"]')?.nextElementSibling?.getAttribute('data-testid'))).toBe('composer-send');

  // first click starts recording silently — nothing appears in the composer yet
  await mic.click();
  await expect(mic).toHaveAttribute('data-recording', '1');
  await expect(input).toHaveValue('');
  await page.waitForTimeout(350);
  await mic.click();
  // second click stops, transcribes locally and inserts the text into the draft
  await expect(input).toHaveValue('hello from dictation');
  await expect(mic).toHaveAttribute('data-recording', '0');
  await expect(page.locator('.chat__inner')).not.toContainText('hello from dictation');
  await expect(page.locator('.msg--user')).toHaveCount(0);

  // the user can edit the draft before sending; dictating again appends to that text
  await input.fill('edited prompt');
  await mic.click();
  await expect(mic).toHaveAttribute('data-recording', '1');
  await page.waitForTimeout(350);
  await mic.click();
  await expect(input).toHaveValue('edited prompt second dictated phrase');
  await expect(page.locator('.msg--user')).toHaveCount(0);

  // Settings → Dictation (its own section): off hides the mic, on restores it
  await page.locator('.navitem', { hasText: 'Settings' }).click();
  await page.getByTestId('settings-nav-dictation').click();
  const sttSwitch = page.getByTestId('stt-enabled');
  await expect(sttSwitch).toHaveAttribute('aria-checked', 'true');
  await expect(page.getByTestId('stt-status')).toBeVisible();
  await sttSwitch.click();
  await expect(sttSwitch).toHaveAttribute('aria-checked', 'false');
  await expect.poll(() => fs.readFileSync(path.join(HOME, 'config.yaml'), 'utf8')).toMatch(/stt:\s*\n\s+enabled: false/);
  await page.locator('.task-item', { hasText: 'E2E dictation' }).click();
  await expect(page.getByTestId('composer-mic')).toHaveCount(0);
  await page.locator('.navitem', { hasText: 'Settings' }).click();
  await page.getByTestId('settings-nav-dictation').click();
  await page.getByTestId('stt-enabled').click();
  await expect(page.getByTestId('stt-enabled')).toHaveAttribute('aria-checked', 'true');
  await expect.poll(() => fs.readFileSync(path.join(HOME, 'config.yaml'), 'utf8')).toMatch(/stt:\s*\n\s+enabled: true/);
  await page.locator('.task-item', { hasText: 'E2E dictation' }).click();
  await expect(page.getByTestId('composer-mic')).toBeVisible();
});

test('settings: Agent & compaction and Dictation survive an older backend without stt settings', async ({ page }) => {
  await page.route('**/api/settings', async (route) => {
    if (route.request().method() !== 'GET') { await route.continue(); return; }
    const resp = await route.fetch();
    const body = await resp.json();
    delete body.stt;
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) });
  });
  await boot(page);
  await openQuickChat(page);
  // missing settings.stt means an older backend: no mic and no crash on Settings
  await expect(page.getByTestId('composer-mic')).toHaveCount(0);
  await page.locator('.navitem', { hasText: 'Settings' }).click();
  await page.getByTestId('settings-nav-agent').click();
  await expect(page.getByTestId('web-enabled')).toBeVisible();
  await page.getByTestId('settings-nav-dictation').click();
  await expect(page.getByTestId('stt-status')).toContainText('Restart Salfa');
  await expect(page.getByTestId('stt-enabled')).toBeDisabled();
});

test('composer: reasoning effort can be changed mid-chat and persists', async ({ page }) => {
  await boot(page);
  await createTask(page, 'E2E effort');
  const picker = page.getByTestId('effort-picker');
  // model + effort are flat text controls (icon + label), not bordered buttons
  await expect(picker).toHaveText('default');
  await expect(picker).not.toContainText('effort:');
  for (const id of ['model-picker', 'effort-picker']) {
    const look = await page.getByTestId(id).evaluate((el) => {
      const s = getComputedStyle(el);
      return {
        borderTop: s.borderTopWidth, borderLeft: s.borderLeftWidth, borderRight: s.borderRightWidth,
        background: s.backgroundColor, shadow: s.boxShadow, svg: el.querySelectorAll('svg').length,
      };
    });
    expect(look.borderTop).toBe('0px');
    expect(look.borderLeft).toBe('0px');
    expect(look.borderRight).toBe('0px');
    expect(look.background).toBe('rgba(0, 0, 0, 0)');
    expect(look.shadow).toBe('none');
    expect(look.svg).toBe(1);
  }
  await expect(page.getByTestId('model-picker')).toHaveText('mock');
  // model name and effort level share the same typography
  const pickerFonts = await page.evaluate(() => {
    const look = (sel: string) => {
      const el = document.querySelector(sel);
      if (!el) return null;
      const s = getComputedStyle(el);
      return { family: s.fontFamily, size: s.fontSize, weight: s.fontWeight, color: s.color };
    };
    return {
      model: look('.composer-textpick--model .composer-textpick__label'),
      effort: look('.composer-textpick--effort .composer-textpick__label'),
    };
  });
  expect(pickerFonts.model).toEqual(pickerFonts.effort);
  // the send control is a clean round accent button (no gradient)
  const sendLook = await page.getByTestId('composer-send').evaluate((el) => {
    const s = getComputedStyle(el);
    return { radius: s.borderRadius, backgroundImage: s.backgroundImage };
  });
  expect(sendLook.radius).toBe('999px');
  expect(sendLook.backgroundImage).toBe('none');
  // switching effort does not need a new task — it applies from the next turn
  await send(page, 'hello effort');
  await expect(page.locator('.chat__inner')).toContainText('Mock reply: hello effort');
  await picker.click();
  await expect(page.getByTestId('effort-option-off')).toBeVisible();
  await page.getByTestId('effort-option-high').click();
  await expect(page.locator('.toast', { hasText: 'Reasoning effort: High' })).toBeVisible();
  await expect(picker).toHaveText('high');
  // persisted on the backend (PATCH /api/tasks/{id} reasoning_effort)
  const token = fs.readFileSync(path.join(HOME, 'token'), 'utf8').trim();
  await expect.poll(async () => {
    const res = await page.request.get('/api/tasks', { headers: { 'x-salfa-token': token } });
    const data = await res.json();
    const t = (data.tasks as { id: string; title: string; reasoning_effort: string | null }[]).find((x) => x.title === 'E2E effort');
    return t?.reasoning_effort ?? null;
  }).toBe('high');
  // back to the model default
  await picker.click();
  await page.getByTestId('effort-option-default').click();
  await expect(picker).toHaveText('default');
  await expect.poll(async () => {
    const res = await page.request.get('/api/tasks', { headers: { 'x-salfa-token': token } });
    const data = await res.json();
    const t = (data.tasks as { id: string; title: string; reasoning_effort: string | null }[]).find((x) => x.title === 'E2E effort');
    return t?.reasoning_effort ?? null;
  }).toBeNull();
});

test('debug tab: captures requests (system prompt, history) and responses when enabled', async ({ page }) => {
  await boot(page);
  // enable capture in Settings → Agent & compaction → Debug
  await page.locator('.navitem', { hasText: 'Settings' }).click();
  await page.getByTestId('settings-nav-agent').click();
  await expect(page.getByTestId('debug-enabled')).toHaveAttribute('aria-checked', 'false');
  await page.getByTestId('debug-enabled').click();
  await page.getByTestId('save-debug-settings').click();
  await expect(page.locator('.toast', { hasText: 'Debug settings saved' })).toBeVisible();
  await expect.poll(() => fs.readFileSync(path.join(HOME, 'config.yaml'), 'utf8')).toMatch(/debug:\s*\n\s+enabled: true/);

  await createTask(page, 'E2E debug');
  await expect(page.getByTestId('tab-debug')).toBeVisible();
  await page.getByTestId('tab-debug').click();
  await expect(page.getByTestId('debug-tab')).toBeVisible();
  await expect(page.getByTestId('debug-empty')).toBeVisible();

  await page.getByTestId('tab-chat').click();
  await send(page, 'hello debug e2e');
  await expect(page.locator('.chat__inner')).toContainText('Mock reply: hello debug e2e');

  await page.getByTestId('tab-debug').click();
  const mainEntry = page.locator('[data-testid="debug-entry"][data-purpose="main"]').first();
  await expect(mainEntry).toBeVisible();
  await expect(mainEntry).toHaveAttribute('data-status', 'ok');
  await mainEntry.click();
  // Request view: the exact outbound body — system prompt + messages + tool names
  const pre = page.getByTestId('debug-json');
  await expect(pre).toContainText('"system"');
  // JSON syntax highlighting tokens are rendered (keys + strings + numbers)
  await expect(pre.locator('.dbg-tok-key').first()).toBeVisible();
  await expect(pre.locator('.dbg-tok-string').first()).toBeVisible();
  await expect(pre.locator('.dbg-tok-key').first()).toHaveCSS('color', 'rgb(96, 165, 250)');
  await expect(pre).toContainText('Salfa');
  await expect(pre).toContainText('Operating rules');
  await expect(pre).toContainText('hello debug e2e');
  await expect(pre).toContainText('web_search');
  // Response view: assembled text + usage
  await page.getByTestId('debug-view-response').click();
  await expect(page.getByTestId('debug-json')).toContainText('Mock reply: hello debug e2e');
  await expect(page.getByTestId('debug-json')).toContainText('"finish_reason"');
  // Raw stream events
  await page.getByTestId('debug-view-events').click();
  await expect(page.getByTestId('debug-json')).toContainText('event 1');
  await expect(page.getByTestId('debug-json')).toContainText('"type"');

  // Clear empties the capture list
  await page.getByTestId('debug-clear').click();
  await expect(page.locator('.toast', { hasText: 'Debug log cleared' })).toBeVisible();
  await expect(page.getByTestId('debug-entry')).toHaveCount(0);
  await expect(page.getByTestId('debug-empty')).toBeVisible();

  // leave capture off for the remaining runs
  await page.locator('.navitem', { hasText: 'Settings' }).click();
  await page.getByTestId('settings-nav-agent').click();
  await page.getByTestId('debug-enabled').click();
  await page.getByTestId('save-debug-settings').click();
  await expect(page.getByTestId('debug-enabled')).toHaveAttribute('aria-checked', 'false');
  await expect.poll(() => fs.readFileSync(path.join(HOME, 'config.yaml'), 'utf8')).toMatch(/debug:\s*\n\s+enabled: false/);
});

test('task states and PR links: lifecycle pills, sidebar icons and PR list persist', async ({ page }) => {
  await boot(page);
  await createTask(page, 'E2E lifecycle & PRs');
  const item = page.locator('[data-testid="task-item"]', { hasText: 'E2E lifecycle & PRs' });

  // add a PR link for the primary workspace folder
  await page.getByTestId('pr-button').click();
  await expect(page.getByTestId('pr-dialog')).toBeVisible();
  await expect(page.getByTestId('pr-root')).toHaveValue('.repo');
  await page.getByTestId('pr-url').fill('https://github.com/acme/e2e/pull/9');
  await expect(page.getByTestId('pr-title')).toHaveCount(0);
  await page.getByTestId('pr-submit').click();
  await expect(page.getByTestId('pr-item')).toHaveCount(1);
  await expect(page.getByTestId('pr-item')).toContainText('#9');
  await expect(page.getByTestId('pr-item')).toContainText('.repo');
  await expect(page.getByTestId('pr-link')).toHaveAttribute('href', 'https://github.com/acme/e2e/pull/9');
  await expect(page.getByTestId('pr-count')).toHaveText('1');
  await expect(item.getByTestId('task-pr-count')).toHaveText('1');

  // validation error stays inside the form
  await page.getByTestId('pr-url').fill('not-a-url');
  await page.getByTestId('pr-submit').click();
  await expect(page.getByTestId('pr-error')).toContainText('http://');
  await page.getByRole('button', { name: 'Close' }).click();

  // persists across reload
  await page.reload();
  await expect(page.locator('.app')).toBeVisible();
  await item.click();
  await expect(page.getByTestId('pr-count')).toHaveText('1');
  await page.getByTestId('pr-button').click();
  await expect(page.getByTestId('pr-item')).toContainText('#9');
  await page.getByTestId('pr-remove').click();
  await expect(page.getByTestId('pr-dialog')).toContainText('No PR links yet');
  await expect(page.getByTestId('pr-count')).toHaveCount(0);
  await page.getByRole('button', { name: 'Close' }).click();

  // mark done → green check + Done tag in the sidebar
  await page.getByTestId('task-state-pill').click();
  await page.getByTestId('task-state-option-done').click();
  await expect(item).toHaveAttribute('data-lifecycle', 'done');
  await expect(item).toHaveClass(/task-life-done/);
  await expect(item.getByTestId('task-state-tag')).toHaveCount(0);
  await expect(item.locator('.task-life-icon.is-done')).toBeVisible();
  await expect(page.getByTestId('task-state-pill')).toContainText('Done');

  // abandoned → dimmed/struck-through with X icon
  await page.getByTestId('task-state-pill').click();
  await page.getByTestId('task-state-option-abandoned').click();
  await expect(item).toHaveAttribute('data-lifecycle', 'abandoned');
  await expect(item).toHaveClass(/task-life-abandoned/);
  await expect(item.getByTestId('task-state-tag')).toHaveCount(0);
  await expect(item.locator('.task-life-icon.is-abandoned')).toBeVisible();

  // back to active
  await page.getByTestId('task-state-pill').click();
  await page.getByTestId('task-state-option-active').click();
  await expect(item).toHaveAttribute('data-lifecycle', 'active');
  await expect(item.getByTestId('task-state-tag')).toHaveCount(0);
});

test('status bar branch dropdown shows each workspace folder, branch and GitHub link', async ({ page }) => {
  await boot(page);
  await createTask(page, 'E2E branches');
  const switcher = page.getByTestId('branch-switcher');
  await expect(switcher).toBeVisible();
  await expect(switcher).toContainText('main');
  await switcher.click();
  await expect(page.getByTestId('branch-menu')).toBeVisible();
  const row = page.getByTestId('branch-row');
  await expect(row).toHaveCount(1);
  await expect(row).toHaveAttribute('data-root', '.repo');
  await expect(row).toHaveAttribute('data-branch', 'main');
  await expect(row).toHaveAttribute('data-git', '1');
  await expect(row).toContainText('.repo');
  await expect(row).toContainText('primary');
  await expect(row).toContainText('main');
  await expect(page.getByTestId('branch-github-link')).toHaveAttribute('href', 'https://github.com/e2e/salfa-fixture/tree/main');
  await page.keyboard.press('Escape');
  await expect(page.getByTestId('branch-menu')).toHaveCount(0);
  // quick chats have no workspace branch segment
  await openQuickChat(page);
  await expect(page.getByTestId('task-view')).toBeVisible();
  await expect(page.getByTestId('branch-switcher')).toHaveCount(0);
});

test('settings statistics page shows token, cost, cache, model and task stats with period switching', async ({ page }) => {
  await boot(page);
  await page.locator('.navitem', { hasText: 'Settings' }).click();
  await page.getByTestId('settings-nav-stats').click();
  const stats = page.getByTestId('stats-section');
  await expect(stats).toBeVisible();
  await expect(page.getByTestId('stats-kpis')).toBeVisible();
  await expect(page.locator('[data-testid="stat-total-tokens"] .stats-kpi__value')).not.toHaveText('0');
  await expect(page.getByTestId('stat-cache-hit')).toContainText('%');
  await expect(page.getByTestId('stat-cost')).toContainText('$');
  await expect(page.getByTestId('stats-models')).toContainText('mock');
  await expect(page.getByTestId('stats-purposes')).toContainText('Tasks (main loop)');
  await expect(page.locator('[data-testid="stats-chart"] svg rect').first()).toBeVisible();
  await expect(page.getByTestId('stats-top-tasks')).toBeVisible();

  await page.getByTestId('stats-period-7').click();
  await expect(page.getByTestId('stats-section')).toContainText('last 7 days');
  await expect(page.locator('[data-testid="stat-total-tokens"] .stats-kpi__value')).not.toHaveText('0');
  await page.getByTestId('stats-period-0').click();
  await expect(page.getByTestId('stats-section')).toContainText('all recorded usage');
  await expect(page.getByTestId('stats-tasks')).toContainText('Created');

  // clicking a top task opens it
  const top = page.getByTestId('stats-top-task').first();
  await expect(top).toBeVisible();
  await top.click();
  await expect(page.getByTestId('task-view')).toBeVisible();
});

test('files tab: several files open as tabs; the tree follows and highlights the active file', async ({ page }) => {
  await boot(page);
  await createTask(page, 'E2E file tabs');
  await page.getByTestId('tab-files').click();
  // open README.md from the tree, then src/math.js
  await page.locator('[data-testid="tree-file"][data-path="README.md"]').click();
  await expect(page.locator('.files__view-head')).toContainText('README.md');
  await page.locator('[data-testid="tree-dir"][data-path="src"]').click();
  await page.locator('[data-testid="tree-file"][data-path="src/math.js"]').click();
  await expect(page.locator('.files__view-head')).toContainText('src/math.js');

  // two tabs, the second one active
  const tabs = page.getByTestId('file-tab');
  await expect(tabs).toHaveCount(2);
  await expect(tabs.nth(0)).toContainText('README.md');
  await expect(tabs.nth(1)).toContainText('math.js');
  await expect(tabs.nth(1)).toHaveAttribute('data-active', '1');
  await expect(tabs.nth(0)).toHaveAttribute('data-active', '0');

  // the tree highlights the active (nested) file and keeps its folder expanded
  const mathRow = page.locator('[data-testid="tree-file"][data-path="src/math.js"]');
  await expect(mathRow).toBeVisible();
  await expect(mathRow).toHaveAttribute('data-active', '1');
  await expect(mathRow).toHaveClass(/is-active/);
  await expect(page.locator('[data-testid="tree-file"][data-path="README.md"]')).toHaveAttribute('data-active', '0');

  // switching tabs swaps the editor content and the tree highlight (tree stays visible)
  await tabs.nth(0).click();
  await expect(page.locator('.files__view-head')).toContainText('README.md');
  await expect(page.locator('.cm-content')).toContainText('# E2E Repo');
  await expect(page.locator('[data-testid="tree-file"][data-path="README.md"]')).toHaveAttribute('data-active', '1');
  await expect(page.locator('.files__tree')).toBeVisible();

  // an unsaved edit stays attached to its tab (dirty dot) and comes back when the tab is re-activated
  await page.locator('.cm-line').first().click();
  await page.keyboard.press('Control+Home');
  await page.keyboard.type('draft ');
  await expect(page.getByTestId('unsaved-badge')).toBeVisible();
  await expect(tabs.nth(0).getByTestId('file-tab-dirty')).toBeVisible();
  await tabs.nth(1).click();
  await expect(page.locator('.files__view-head')).toContainText('src/math.js');
  await expect(page.getByTestId('unsaved-badge')).toHaveCount(0);
  await tabs.nth(0).click();
  await expect(page.getByTestId('unsaved-badge')).toBeVisible();
  await expect(page.locator('.cm-content')).toContainText('draft');
  await page.getByTestId('revert-file').click();
  await expect(page.getByTestId('unsaved-badge')).toHaveCount(0);

  // closing the active tab activates its neighbour; closing the last tab shows the empty state
  await tabs.nth(0).getByTestId('file-tab-close').click();
  await expect(page.getByTestId('file-tab')).toHaveCount(1);
  await expect(page.locator('.files__view-head')).toContainText('src/math.js');
  await expect(page.locator('.files__view-head')).toHaveCount(1);
  await page.getByTestId('file-tab').nth(0).getByTestId('file-tab-close').click();
  await expect(page.getByTestId('file-tab')).toHaveCount(0);
  await expect(page.locator('.files__view-head')).toHaveCount(0);
  await expect(page.locator('.empty-state, .empty')).toBeVisible();
});

test('files tab: opening a nested file via quick open expands the tree to it', async ({ page }) => {
  await boot(page);
  await createTask(page, 'E2E reveal in tree');
  await page.keyboard.press('Control+Shift+P');
  await page.getByTestId('quick-open-input').fill('math');
  await expect(page.getByTestId('quick-open-row').first()).toHaveAttribute('data-path', 'src/math.js');
  await page.getByTestId('quick-open-input').press('Enter');
  await expect(page.locator('.files__view-head')).toContainText('src/math.js');
  const row = page.locator('[data-testid="tree-file"][data-path="src/math.js"]');
  await expect(row).toBeVisible();
  await expect(row).toHaveAttribute('data-active', '1');
  await expect(row).toHaveClass(/is-active/);
  await expect(page.locator('[data-testid="tree-dir"][data-path="src"]')).toContainText('src');
});

test('chat transcript detail: one collapsed thinking section per turn, Everything / Answers + thinking / Answers only', async ({ page }) => {
  await boot(page);
  await createTask(page, 'E2E transcript detail');
  // turn 1: a tool step (memory, no approval needed) followed by the final answer
  await send(page, 'mock:memory e2e transcript note');
  await expect(page.locator('.chat__inner')).toContainText('Done — memory');
  // turn 2: a reply with reasoning
  await send(page, 'mock:burst mock:reason Short final answer.');
  await expect(page.locator('.chat__inner')).toContainText('Short final answer.');

  // Everything (default): ONE thinking section per turn, collapsed; tool cards live inside
  const thinking = page.getByTestId('turn-thinking');
  await expect(thinking).toHaveCount(2);
  await expect(thinking.nth(0)).toHaveAttribute('data-steps', '2');
  await expect(thinking.nth(0)).toHaveAttribute('data-rounds', '1');
  await expect(thinking.nth(0)).toHaveAttribute('data-open', '0');
  await expect(thinking.nth(1)).toHaveAttribute('data-rounds', '1');
  await expect(page.getByTestId('tool-card')).toHaveCount(0);
  await thinking.nth(0).getByTestId('turn-thinking-toggle').click();
  await expect(thinking.nth(0).getByTestId('turn-step')).toHaveCount(1);
  await expect(page.getByTestId('tool-card')).toHaveCount(1);
  await expect(page.getByTestId('tool-card')).toContainText('memory');
  await thinking.nth(1).getByTestId('turn-thinking-toggle').click();
  await expect(thinking.nth(1).getByTestId('turnstep-reasoning')).toContainText('Thinking about the request.');

  // Answers + thinking: thinking sections stay, tool cards and intermediate text are gone
  await page.locator('.navitem', { hasText: 'Settings' }).click();
  await page.getByTestId('settings-nav-appearance').click();
  await page.getByTestId('chat-detail-thinking').click();
  await expect(page.getByTestId('chat-detail-current')).toContainText('Answers + thinking');
  // the session-cost explanation lives here in Settings (not as a tooltip on the status bar)
  await expect(page.getByTestId('status-cost-help')).toContainText('provider-reported');
  await expect.poll(() => fs.readFileSync(path.join(HOME, 'config.yaml'), 'utf8')).toMatch(/chat_detail: thinking/);
  await page.locator('.task-item', { hasText: 'E2E transcript detail' }).click();
  await expect(page.getByTestId('tool-card')).toHaveCount(0);
  await expect(page.getByTestId('turn-thinking')).toHaveCount(2);
  await page.getByTestId('turn-thinking').nth(0).getByTestId('turn-thinking-toggle').click();
  await expect(page.getByTestId('turnstep-used')).toContainText('tools: memory');
  await expect(page.getByTestId('tool-card')).toHaveCount(0);
  await expect(page.locator('.chat__inner')).toContainText('Short final answer.');
  await expect(page.locator('.chat__inner')).toContainText('Done — memory');

  // Answers only: no thinking section at all — just the questions and final answers
  await page.locator('.navitem', { hasText: 'Settings' }).click();
  await page.getByTestId('settings-nav-appearance').click();
  await page.getByTestId('chat-detail-answer').click();
  await expect.poll(() => fs.readFileSync(path.join(HOME, 'config.yaml'), 'utf8')).toMatch(/chat_detail: answer/);
  await page.locator('.task-item', { hasText: 'E2E transcript detail' }).click();
  await expect(page.getByTestId('turn-thinking')).toHaveCount(0);
  await expect(page.getByTestId('reasoning-block')).toHaveCount(0);
  await expect(page.getByTestId('tool-card')).toHaveCount(0);
  await expect(page.getByTestId('msg-assistant')).toHaveCount(2);
  await expect(page.locator('.chat__inner')).toContainText('Short final answer.');
  await expect(page.locator('.chat__inner')).toContainText('Done — memory');

  // restore the default for the following specs
  await page.locator('.navitem', { hasText: 'Settings' }).click();
  await page.getByTestId('settings-nav-appearance').click();
  await page.getByTestId('chat-detail-everything').click();
  await expect.poll(() => fs.readFileSync(path.join(HOME, 'config.yaml'), 'utf8')).toMatch(/chat_detail: everything/);
});

test('quick chats: Debug tab while capture is on, and the delete dialog says quick chat', async ({ page }) => {
  await boot(page);
  // turn capture on
  await page.locator('.navitem', { hasText: 'Settings' }).click();
  await page.getByTestId('settings-nav-agent').click();
  await page.getByTestId('debug-enabled').click();
  await page.getByTestId('save-debug-settings').click();
  await expect.poll(() => fs.readFileSync(path.join(HOME, 'config.yaml'), 'utf8')).toMatch(/debug:\s*\n\s+enabled: true/);

  await openQuickChat(page);
  await expect(page.getByTestId('task-view')).toBeVisible();
  // quick chats get Chat + Debug tabs (no Files/Changes/Review/Workflow)
  await expect(page.getByTestId('tab-chat')).toBeVisible();
  await expect(page.getByTestId('tab-debug')).toBeVisible();
  await expect(page.getByTestId('tab-files')).toHaveCount(0);
  await send(page, 'hello debug quick');
  await expect(page.locator('.chat__inner')).toContainText('Mock reply: hello debug quick');
  await page.getByTestId('tab-debug').click();
  await expect(page.getByTestId('debug-tab')).toBeVisible();
  const quickMain = page.locator('[data-testid="debug-entry"][data-purpose="main"]').last();
  await expect(quickMain).toBeVisible();
  await quickMain.click();
  await expect(page.getByTestId('debug-json')).toContainText('hello debug quick');
  await expect(page.getByTestId('debug-json')).toContainText('web_search');
  await page.getByTestId('tab-chat').click();

  // delete flow wording for quick chats
  const item = page.locator('[data-testid=task-item][data-kind=quick]').first();
  await item.hover();
  await item.getByTestId('delete-quick-chat').click();
  const modal = page.locator('.modal');
  await expect(modal).toContainText('Delete this quick chat?');
  await expect(modal).toContainText('Nothing on disk is touched');
  await expect(modal.getByTestId('confirm-delete')).toHaveText('Delete quick chat');
  await modal.getByRole('button', { name: 'Cancel' }).click();
  await expect(page.locator('.modal')).toHaveCount(0);

  // a regular task still says task
  const taskItem = page.locator('[data-testid=task-item][data-kind=task]').first();
  await taskItem.hover();
  await taskItem.getByTestId('delete-task').click();
  await expect(page.locator('.modal')).toContainText('Delete this task?');
  await expect(page.locator('.modal').getByTestId('confirm-delete')).toHaveText('Delete task');
  await page.locator('.modal').getByRole('button', { name: 'Cancel' }).click();

  // capture off again
  await page.locator('.navitem', { hasText: 'Settings' }).click();
  await page.getByTestId('settings-nav-agent').click();
  await page.getByTestId('debug-enabled').click();
  await page.getByTestId('save-debug-settings').click();
  await expect.poll(() => fs.readFileSync(path.join(HOME, 'config.yaml'), 'utf8')).toMatch(/debug:\s*\n\s+enabled: false/);
});

test('provider presets: CommandCode carries the ZDR header; DeepSeek endpoint preset removed', async ({ page }) => {
  await boot(page);
  await page.locator('.navitem', { hasText: 'Settings' }).click();
  await page.getByTestId('settings-nav-providers').click();
  await page.getByTestId('add-provider').click();
  await expect(page.locator('[data-testid="preset-card"][data-preset="deepseek"]')).toHaveCount(0);
  const cc = page.locator('[data-testid="preset-card"][data-preset="commandcode"]');
  await expect(cc).toContainText('x-cmd-zdr');
  await cc.click();
  // the Extra headers textarea is prefilled with the ZDR header (default for new CommandCode providers)
  await expect(page.getByTestId('provider-base-url')).toHaveValue('https://api.commandcode.ai/provider/v1');
  const heads = await page.locator('.modal textarea').evaluateAll((els) => els.map((e) => (e as HTMLTextAreaElement).value));
  expect(heads.some((v) => v.includes('"x-cmd-zdr"') && v.includes('"1"'))).toBe(true);
  await page.locator('.modal').getByRole('button', { name: 'Cancel' }).click();
  await expect(page.getByTestId('provider-base-url')).toHaveCount(0);
});

test('agent loop: parallel read-only tool calls in one step render two cards in call order', async ({ page }) => {
  await boot(page);
  await createTask(page, 'E2E loop parallel reads');
  await send(page, 'mock:reads README.md|src/math.js');
  await expect(page.locator('.chat__inner')).toContainText('Done — read_file');
  // the whole turn collapses into one thinking section — expand it to reach the tool cards
  const tt = page.getByTestId('turn-thinking');
  await expect(tt).toHaveAttribute('data-open', '0');
  await expect(page.getByTestId('tool-card')).toHaveCount(0);
  await tt.getByTestId('turn-thinking-toggle').click();
  const cards = page.locator('[data-testid="tool-card"][data-tool="read_file"]');
  await expect(cards).toHaveCount(2);
  await expect(cards.nth(0)).toContainText('README.md');
  await expect(cards.nth(1)).toContainText('src/math.js');
  // expanding each card shows its own file result (persisted in the original call order)
  await cards.nth(0).locator('.toolcard__head').click();
  await expect(cards.nth(0)).toContainText('Hello world');
  await cards.nth(1).locator('.toolcard__head').click();
  await expect(cards.nth(1)).toContainText('add(a, b)');
  // one assistant step carried both calls
  await expect(page.locator('.chat__inner')).not.toContainText('run error');
});

test('agent loop: verified edit flow completes with a passing check and no verification nudge', async ({ page }) => {
  await boot(page);
  await createTask(page, 'E2E loop verify flow');
  await send(page, 'mock:verifyflow e2e-flow.js');
  await allowWrite(page);
  // the verification shell command asks for approval too (auto mode gates every shell call)
  const shellApproval = page.locator('[data-testid="approval-card"][data-tool="shell"]');
  await expect(shellApproval).toContainText('Run a shell command');
  await shellApproval.getByTestId('approval-allow').click();
  await expect(page.locator('.chat__inner')).toContainText('Implemented and verified.');
  // expand the turn's thinking section to inspect the verification tool card
  await page.getByTestId('turn-thinking').getByTestId('turn-thinking-toggle').click();
  const shellCard = page.locator('[data-testid="tool-card"][data-tool="shell"]');
  await expect(shellCard).toHaveCount(1);
  await expect(shellCard).toContainText('exit 0');
  await expect(shellCard).toContainText('compileall');
  await expect(page.locator('.chat__inner')).not.toContainText('fresh passing test');
});

test('attachments: attach an image and a text file to a quick chat message', async ({ page }) => {
  await boot(page);
  const imgPath = path.join(HOME, 'e2e-pixel.png');
  const txtPath = path.join(HOME, 'e2e-notes.txt');
  fs.writeFileSync(imgPath, PNG_1X1);
  fs.writeFileSync(txtPath, '# Attached notes\n\nhello from e2e\n');

  await openQuickChat(page);
  await expect(page.getByTestId('task-view')).toBeVisible();
  await expect(page.getByTestId('composer-attach')).toBeVisible();
  // The paperclip opens a small menu with Insert image / Insert file (not the file explorer directly)
  await page.getByTestId('composer-attach').click();
  const menu = page.getByTestId('composer-attach-menu');
  await expect(menu).toBeVisible();
  await expect(page.getByTestId('composer-insert-image')).toContainText('Insert image');
  await expect(page.getByTestId('composer-insert-file')).toContainText('Insert file');
  await page.keyboard.press('Escape');
  await expect(menu).toHaveCount(0);
  await page.getByTestId('composer-attach').click();
  const [imgChooser] = await Promise.all([
    page.waitForEvent('filechooser'),
    page.getByTestId('composer-insert-image').click(),
  ]);
  await expect(menu).toHaveCount(0);
  await imgChooser.setFiles(imgPath);
  await expect(page.getByTestId('composer-attachment')).toHaveCount(1);
  // Insert file opens the file picker for the second attachment
  await page.getByTestId('composer-attach').click();
  const [fileChooser] = await Promise.all([
    page.waitForEvent('filechooser'),
    page.getByTestId('composer-insert-file').click(),
  ]);
  await fileChooser.setFiles(txtPath);
  await expect(page.getByTestId('composer-attachment')).toHaveCount(2);
  await expect(page.getByTestId('composer-attachment-image')).toHaveCount(1);
  await expect(page.getByTestId('composer-attachments')).toContainText('e2e-notes.txt');
  await expect(page.locator('[data-testid="composer-attachment"][data-uploading="1"]')).toHaveCount(0);
  await page.getByTestId('composer-input').fill('mock:hello attachments');
  await page.getByTestId('composer-send').click();
  await expect(page.getByTestId('composer-attachments')).toHaveCount(0);

  const userMsg = page.locator('.msg--user').last();
  await expect(userMsg).toBeVisible();
  await expect(userMsg.getByTestId('msg-attachment-image')).toBeVisible();
  await expect(userMsg.getByTestId('msg-attachment-image').locator('img')).toHaveJSProperty('complete', true);
  await expect.poll(async () => userMsg.getByTestId('msg-attachment-image').locator('img').evaluate((el: HTMLImageElement) => el.naturalWidth)).toBeGreaterThan(0);
  await expect(userMsg.getByTestId('msg-attachment-file')).toContainText('e2e-notes.txt');
  await expect(userMsg.locator('.msg__text')).toContainText('mock:hello attachments');
  await expect(userMsg.locator('.msg__text')).not.toContainText('<attachments>');
  await expect(userMsg.locator('.msg__text')).not.toContainText('[Image attached:');
  await expect(page.locator('.chat__inner')).toContainText('Mock reply: mock:hello attachments');
});

test('inline screenshots: assistant MEDIA: image renders inline in chat', async ({ page }) => {
  await boot(page);
  const shot = path.join(HOME, 'e2e-shot.png');
  fs.writeFileSync(shot, PNG_1X1);
  await createTask(page, 'E2E inline screenshot');
  await send(page, `mock:show ${shot}`);
  const answer = page.locator('.msg--assistant').last();
  await expect(answer).toContainText('Here is the image.');
  const gen = answer.getByTestId('generated-image');
  await expect(gen).toBeVisible();
  const img = gen.locator('img');
  await expect(img).toHaveAttribute('src', /^blob:/);
  await expect.poll(async () => img.evaluate((el: HTMLImageElement) => el.naturalWidth)).toBeGreaterThan(0);
  await expect(answer).not.toContainText('MEDIA:');
});

test('new menu groups task and quick chat; sidebar rows show timestamp and agent name', async ({ page }) => {
  await boot(page);
  // the old separate buttons are gone; one New button opens a small menu
  await expect(page.getByTestId('quick-chat')).toHaveCount(0);
  await expect(page.getByTestId('complex-chat')).toHaveCount(0);
  const trigger = page.getByTestId('new-menu');
  await expect(trigger).toContainText('New');
  await trigger.click();
  await expect(page.getByTestId('new-menu-popover')).toBeVisible();
  await expect(page.getByTestId('new-task')).toContainText('New task');
  await expect(page.getByTestId('new-quick-chat')).toContainText('New quick chat');
  await page.getByTestId('new-task').click();
  await expect(page.getByTestId('new-task-workdir')).toBeVisible();
  await page.getByTestId('new-task-workdir').fill(REPO);
  await page.locator('.modal input[placeholder="Auto"]').fill('E2E compact row');
  await page.getByTestId('create-task').click();
  await expect(page.getByTestId('task-title')).toHaveText('E2E compact row');

  const item = page.locator('[data-testid="task-item"]', { hasText: 'E2E compact row' });
  const meta = item.locator('.task-item__meta');
  await expect(meta).toContainText(/just now|\d+[mhd] ago/);
  await expect(meta).toContainText('Default'); // agent name next to the time
  await expect(item.getByTestId('task-agent')).toHaveText('Default');
  await expect(meta).not.toContainText('mock');
  await expect(meta).not.toContainText('Running');
  await expect(item.getByTestId('task-state-tag')).toHaveCount(0);
  await expect(page.locator('[data-testid="task-item"][data-kind="chat"]')).toHaveCount(0);
  await expect(page.getByTestId('complex-chats-section')).toHaveCount(0);
});

test('user prompt bubble has a copy icon that copies the prompt', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write']);
  await boot(page);
  await openQuickChat(page);
  await expect(page.getByTestId('task-view')).toBeVisible();
  await send(page, 'copy this prompt 42');
  const user = page.locator('.msg--user').last();
  await expect(user.locator('.msg__text')).toContainText('copy this prompt 42');
  const copy = user.getByTestId('copy-user-message');
  await expect(copy).toBeVisible();
  await copy.click();
  await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe('copy this prompt 42');
  await expect(copy).toHaveAttribute('title', 'Copied');
});

test('delete task closes the dialog and removes the row immediately (no dark screen, no refresh)', async ({ page }) => {
  await boot(page);
  await createTask(page, 'E2E delete without refresh');
  const item = page.locator('[data-testid="task-item"]', { hasText: 'E2E delete without refresh' });
  await expect(item).toBeVisible();
  await item.hover();
  await item.getByTestId('delete-task').click();
  await expect(page.locator('.modal')).toContainText('Delete this task?');
  await page.getByTestId('confirm-delete').click();
  await expect(page.locator('.modal')).toHaveCount(0);
  await expect(page.locator('.modal-backdrop')).toHaveCount(0);
  await expect(page.locator('[data-testid="task-item"]', { hasText: 'E2E delete without refresh' })).toHaveCount(0);
  await expect(page.locator('.app')).toBeVisible();
});

test('files tab: right-click menu renames, duplicates, copies path/contents and deletes files', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write']);
  const fileName = 'e2e-ctx.txt';
  const filePath = path.join(REPO, fileName);
  const copyName = 'e2e-ctx copy.txt';
  const renamedName = 'e2e-ctx-renamed.txt';
  fs.writeFileSync(filePath, 'context menu body 7\n');
  try {
    await boot(page);
    await createTask(page, 'E2E file context menu');
    await page.getByTestId('tab-files').click();
    const rowFor = (name: string) => page.locator(`[data-testid="tree-file"][data-path="${name}"]`);
    await expect(rowFor(fileName)).toBeVisible();

    // right-click opens the file menu
    await rowFor(fileName).click({ button: 'right' });
    await expect(page.getByTestId('file-context-menu')).toBeVisible();
    await expect(page.getByTestId('file-menu-rename')).toBeVisible();
    await expect(page.getByTestId('file-menu-duplicate')).toBeVisible();
    await expect(page.getByTestId('file-menu-copy-path')).toBeVisible();
    await expect(page.getByTestId('file-menu-copy-contents')).toBeVisible();
    await expect(page.getByTestId('file-menu-delete')).toBeVisible();

    // copy path → absolute path on the clipboard
    await page.getByTestId('file-menu-copy-path').click();
    await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe(filePath);

    // copy contents → file text on the clipboard
    await rowFor(fileName).click({ button: 'right' });
    await page.getByTestId('file-menu-copy-contents').click();
    await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe('context menu body 7\n');

    // duplicate creates a sibling copy and refreshes the tree
    await rowFor(fileName).click({ button: 'right' });
    await page.getByTestId('file-menu-duplicate').click();
    await expect(rowFor(copyName)).toBeVisible();
    expect(fs.readFileSync(path.join(REPO, copyName), 'utf8')).toBe('context menu body 7\n');

    // rename through the dialog
    await rowFor(copyName).click({ button: 'right' });
    await page.getByTestId('file-menu-rename').click();
    await expect(page.getByTestId('rename-file-input')).toBeVisible();
    await expect(page.getByTestId('rename-file-input')).toHaveValue(copyName);
    await page.getByTestId('rename-file-input').fill(renamedName);
    await page.getByTestId('rename-file-confirm').click();
    await expect(rowFor(renamedName)).toBeVisible();
    await expect(rowFor(copyName)).toHaveCount(0);
    expect(fs.existsSync(path.join(REPO, copyName))).toBe(false);
    expect(fs.readFileSync(path.join(REPO, renamedName), 'utf8')).toBe('context menu body 7\n');

    // delete asks for confirmation, then removes the file from disk and the tree
    await rowFor(renamedName).click({ button: 'right' });
    await page.getByTestId('file-menu-delete').click();
    await expect(page.locator('.modal')).toContainText('Delete file?');
    await expect(page.getByTestId('confirm-delete-file')).toBeVisible();
    await page.getByTestId('confirm-delete-file').click();
    await expect(rowFor(renamedName)).toHaveCount(0);
    expect(fs.existsSync(path.join(REPO, renamedName))).toBe(false);
  } finally {
    for (const name of [fileName, copyName, renamedName]) fs.rmSync(path.join(REPO, name), { force: true });
  }
});


test('notes tab: add, edit, delete and persist task notes', async ({ page }) => {
  await boot(page);
  await createTask(page, 'E2E notes');
  await page.getByTestId('tab-notes').click();
  await expect(page.getByTestId('notes-tab')).toBeVisible();
  await expect(page.getByTestId('notes-empty')).toBeVisible();

  await page.getByTestId('notes-input').fill('First note\nsecond line');
  await page.getByTestId('notes-add').click();
  await expect(page.getByTestId('note-item')).toHaveCount(1);
  await expect(page.getByTestId('note-text')).toHaveText('First note\nsecond line');
  await expect(page.getByTestId('notes-badge')).toHaveText('1');

  await page.getByTestId('notes-input').fill('Another note');
  await page.press('[data-testid="notes-input"]', 'Control+Enter');
  await expect(page.getByTestId('note-item')).toHaveCount(2);
  await expect(page.getByTestId('notes-badge')).toHaveText('2');

  // notes are persisted on the task (survive a full reload)
  await page.reload();
  await expect(page.locator('.app')).toBeVisible();
  await page.locator('[data-testid="task-item"]', { hasText: 'E2E notes' }).click();
  await page.getByTestId('tab-notes').click();
  await expect(page.getByTestId('note-item')).toHaveCount(2);

  // edit the first note
  await page.getByTestId('note-edit').first().click();
  await expect(page.getByTestId('note-edit-input')).toHaveValue('First note\nsecond line');
  await page.getByTestId('note-edit-input').fill('First note edited');
  await page.getByTestId('note-save').click();
  await expect(page.getByTestId('note-text').first()).toHaveText('First note edited');

  // delete the second note
  await page.getByTestId('note-delete').last().click();
  await expect(page.getByTestId('note-item')).toHaveCount(1);
  await expect(page.getByTestId('notes-badge')).toHaveText('1');
  await expect(page.getByTestId('note-text').first()).toHaveText('First note edited');
});

test('settings cleanup and direct update progress', async ({ page }) => {
  const baseStatus = {
    available: true, enabled: true, version: '0.8.0', repository: 'fm94/Salfa',
    repo: 'https://github.com/fm94/Salfa', repo_url: 'https://github.com/fm94/Salfa',
    error: '', mode: 'binary', branch: 'releases', current_branch: 'releases',
    ahead: 0, behind: 1, commits: [], can_update: true, dirty: false, dirty_files: [], dirty_count: 0,
    latest_version: '9.9.9', latest_tag: 'v9.9.9', release_url: 'https://github.com/fm94/Salfa/releases/tag/v9.9.9',
    published_at: '2026-12-29T00:00:00Z', release_notes: '', asset: 'salfa-test',
    asset_url: 'https://dl/salfa-test', sha256_url: 'https://dl/SHA256SUMS.txt', asset_size: 1,
    asset_kind: 'binary', executable: '/tmp/salfa', fetched: true, checked_at: 1_800_000_000,
    reason: 'update_available', auto_restart: true, auto_check: false,
    settings: { remote: 'origin', branch: '', repository: 'fm94/Salfa' },
  };
  await page.route('**/api/update/status**', async (route) => {
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(baseStatus) });
  });
  let releaseApply!: () => void;
  const applyGate = new Promise<void>((resolve) => { releaseApply = resolve; });
  await page.route('**/api/update/apply', async (route) => {
    await applyGate;
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        ok: true, error: '', before: '0.8.0', after: '9.9.9', steps: [], restarting: false,
        status: { ...baseStatus, reason: 'up_to_date', behind: 0, can_update: false, latest_version: '9.9.9', latest_tag: 'v9.9.9' },
      }),
    });
  });

  await boot(page);
  await page.locator('.navitem', { hasText: 'Settings' }).click();

  // About: title + four facts only, no description and no "What makes it fast" block
  await page.getByTestId('settings-nav-about').click();
  const about = page.getByTestId('settings-section-about');
  await expect(about).toContainText('Salfa');
  for (const label of ['Salfa home', 'Backend platform', 'Built-in tools', 'Providers configured']) {
    await expect(about).toContainText(label);
  }
  await expect(about).not.toContainText('A fast, cache-first');
  await expect(about).not.toContainText('What makes it fast');

  // Models & auxiliary: only the routing card remains
  await page.getByTestId('settings-nav-models').click();
  const models = page.getByTestId('settings-section-models');
  await expect(models).toContainText('Auxiliary model routing');
  await expect(models).not.toContainText('Why route auxiliary work separately?');
  await expect(page.getByTestId('aux-row-title')).toBeVisible();

  // Backend: servers list only — no bind address card, no connection/disconnect card
  await page.getByTestId('settings-nav-backend').click();
  const backend = page.getByTestId('settings-section-backend');
  await expect(backend).toContainText('Servers');
  await expect(backend).not.toContainText('Backend bind address');
  await expect(backend).not.toContainText('This connection');
  await expect(page.getByTestId('disconnect-backend')).toHaveCount(0);
  await expect(page.getByTestId('server-host')).toHaveCount(0);
  await expect(page.getByTestId('save-backend')).toHaveCount(0);
  await expect(page.getByTestId('server-add-button')).toBeVisible();
  await expect(page.locator('[data-testid="server-row"][data-active="1"] [data-testid="server-restart"]')).toHaveCount(1);

  // Update: current version + last check, no settings card; clicking Update starts a progress bar
  await page.getByTestId('settings-nav-update').click();
  await expect(page.getByTestId('update-current-version')).toContainText('v');
  await expect(page.getByTestId('update-last-checked')).toContainText('Last checked');
  await expect(page.getByTestId('save-update-settings')).toHaveCount(0);
  await expect(page.getByTestId('update-status')).toHaveAttribute('data-reason', 'update_available');
  await page.getByTestId('update-apply').click();
  await expect(page.locator('.modal')).toHaveCount(0);
  await expect(page.getByTestId('update-progress')).toHaveAttribute('data-phase', 'applying');
  await expect(page.getByTestId('update-state')).toContainText('Updating');
  releaseApply();
  await expect(page.getByTestId('update-progress')).toHaveAttribute('data-phase', 'done');
  await expect(page.getByTestId('update-state')).toContainText('Updated to 9.9.9');
});


test('subagents: new-task checkbox default/off, sidebar agent name', async ({ page }) => {
  await boot(page);
  await openNewTask(page);
  await expect(page.getByTestId('new-task-subagents')).toBeChecked();
  const agentLabel = (await page.getByTestId('new-task-agent').locator('option:checked').textContent()) || '';
  const agentName = agentLabel.split(' — ')[0].trim();
  await page.getByTestId('new-task-workdir').fill(REPO);
  await page.locator('.modal input[placeholder="Auto"]').fill('E2E subagents default on');
  await page.getByTestId('create-task').click();
  await expect(page.getByTestId('task-title')).toHaveText('E2E subagents default on');
  const row = page.locator('.task-item.is-active');
  await expect(row.getByTestId('task-agent')).toHaveText(agentName);

  // per-task checkbox off removes the tool: a subagent call is rejected with a clear error
  await openNewTask(page);
  await expect(page.getByTestId('new-task-subagents')).toBeChecked();
  await page.getByTestId('new-task-subagents').uncheck();
  await page.getByTestId('new-task-workdir').fill(REPO);
  await page.locator('.modal input[placeholder="Auto"]').fill('E2E subagents off');
  await page.getByTestId('create-task').click();
  await expect(page.getByTestId('task-title')).toHaveText('E2E subagents off');
  await send(page, 'mock:subagent hello');
  await expect(page.locator('.chat__inner')).toContainText('Done — subagent: Subagents are disabled', { timeout: 15_000 });
  // tool cards live inside the turn's collapsed thinking section
  const turn = page.getByTestId('turn-thinking').last();
  await expect(turn).toBeVisible();
  if ((await turn.getAttribute('data-open')) !== '1') await turn.getByTestId('turn-thinking-toggle').click();
  const failed = turn.locator('[data-testid="tool-card"][data-tool="subagent"]');
  await expect(failed).toHaveCount(1);
  await expect(failed).toHaveClass(/is-fail/);
  await failed.locator('.toolcard__head').click();
  await expect(failed).toContainText('disabled for this task');
});

test('subagents: settings persist, parallel delegation and max-parallel limit', async ({ page }) => {
  await boot(page);
  await page.locator('.navitem', { hasText: 'Settings' }).click();
  await page.getByTestId('settings-nav-subagents').click();
  const panel = page.locator('[data-testid="settings-section-subagents"]');
  await expect(panel).toBeVisible();
  await expect(page.getByTestId('subagents-enabled')).toHaveAttribute('aria-checked', 'true');
  await expect(page.getByTestId('subagents-max')).toHaveValue('3');

  // global off → new task checkbox is disabled/unchecked
  await page.getByTestId('subagents-enabled').click();
  await page.getByTestId('save-subagents').click();
  await expect(page.locator('.toast', { hasText: 'Subagent settings saved' }).last()).toBeVisible();
  await openNewTask(page);
  await expect(page.getByTestId('new-task-subagents')).toBeDisabled();
  await expect(page.getByTestId('new-task-subagents')).not.toBeChecked();
  await page.locator('.modal').getByRole('button', { name: 'Cancel' }).click();
  await expect(page.locator('.modal')).toHaveCount(0);

  // back on, max parallel 2, persisted across reload
  await page.locator('.navitem', { hasText: 'Settings' }).click();
  await page.getByTestId('settings-nav-subagents').click();
  await page.getByTestId('subagents-enabled').click();
  await page.getByTestId('subagents-max').fill('2');
  await page.getByTestId('save-subagents').click();
  await expect(page.locator('.toast', { hasText: 'Subagent settings saved' }).last()).toBeVisible();
  await page.reload();
  await expect(page.locator('.app')).toBeVisible();
  await page.locator('.navitem', { hasText: 'Settings' }).click();
  await page.getByTestId('settings-nav-subagents').click();
  await expect(page.getByTestId('subagents-enabled')).toHaveAttribute('aria-checked', 'true');
  await expect(page.getByTestId('subagents-max')).toHaveValue('2');

  // 3 calls in one step with max_parallel=2: two fresh subagents run, the third is refused
  await createTask(page, 'E2E subagent fanout');
  await send(page, 'mock:subagents 3 delegated work');
  await expect(page.locator('.chat__inner')).toContainText('Done — subagent', { timeout: 20_000 });
  const turn = page.getByTestId('turn-thinking').last();
  await expect(turn).toBeVisible();
  if ((await turn.getAttribute('data-open')) !== '1') await turn.getByTestId('turn-thinking-toggle').click();
  const cards = turn.locator('[data-testid="tool-card"][data-tool="subagent"]');
  await expect(cards).toHaveCount(3);
  await expect(turn.locator('[data-testid="tool-card"][data-tool="subagent"].is-ok')).toHaveCount(2);
  await expect(turn.locator('[data-testid="tool-card"][data-tool="subagent"].is-fail')).toHaveCount(1);
  await cards.nth(0).locator('.toolcard__head').click();
  await expect(cards.nth(0)).toContainText('Subagent result: delegated work #1');
  await cards.nth(2).locator('.toolcard__head').click();
  await expect(cards.nth(2)).toContainText('Subagent limit reached');
  await expect(cards.nth(2)).toContainText('at most 2');

  // single delegation after the batch still works and returns just the result
  const turnsBefore = await page.getByTestId('turn-thinking').count();
  await send(page, 'mock:subagent solo check');
  await expect(page.locator('.chat__inner')).toContainText('Subagent result: solo check', { timeout: 20_000 });
  await expect(page.getByTestId('turn-thinking')).toHaveCount(turnsBefore + 1);
  const soloTurn = page.getByTestId('turn-thinking').last();
  if ((await soloTurn.getAttribute('data-open')) !== '1') await soloTurn.getByTestId('turn-thinking-toggle').click();
  const soloCard = soloTurn.locator('[data-testid="tool-card"][data-tool="subagent"]');
  await expect(soloCard).toHaveCount(1);
  await expect(soloCard).toHaveClass(/is-ok/);
  await soloCard.locator('.toolcard__head').click();
  await expect(soloCard).toContainText('Subagent result: solo check');

  // restore defaults for later specs
  await page.locator('.navitem', { hasText: 'Settings' }).click();
  await page.getByTestId('settings-nav-subagents').click();
  await page.getByTestId('subagents-max').fill('3');
  await page.getByTestId('save-subagents').click();
  await expect(page.locator('.toast', { hasText: 'Subagent settings saved' }).last()).toBeVisible();
});

test('background shell commands show a running strip and can be stopped', async ({ page }) => {
  await boot(page);
  await createTask(page, 'E2E background process');
  await send(page, 'mock:bg sleep 25 # bg-strip-check');
  await expect(page.getByTestId('approval-card')).toBeVisible();
  await page.getByTestId('approval-allow').click();
  await expect(page.locator('.chat__inner')).toContainText('Running in background.', { timeout: 20_000 });
  const strip = page.getByTestId('process-strip');
  await expect(strip).toBeVisible();
  const bar = strip.getByTestId('process-bar').first();
  await expect(bar).toContainText('running');
  await expect(bar).toContainText('sleep 25');
  await expect(bar).toContainText(/\d+s/);
  await bar.getByTestId('process-kill').click();
  await expect(strip).toHaveCount(0, { timeout: 15_000 });

  // process_manage wait returns the background output in the tool card
  await send(page, 'mock:bgwait echo bg-wait-check; sleep 0.4; echo bg-wait-done');
  await expect(page.getByTestId('approval-card')).toBeVisible();
  await page.getByTestId('approval-allow').click();
  await expect(page.locator('.chat__inner')).toContainText('Background process managed', { timeout: 20_000 });
  const turn = page.getByTestId('turn-thinking').last();
  if ((await turn.getAttribute('data-open')) !== '1') await turn.getByTestId('turn-thinking-toggle').click();
  const card = turn.locator('[data-testid="tool-card"][data-tool="process_manage"]');
  await expect(card).toHaveCount(1);
  await card.locator('.toolcard__head').click();
  await expect(card).toContainText('bg-wait-done');
  await expect(card).toContainText('exit_code: 0');
  await expect(strip).toHaveCount(0);
});

test('background completion notice renders as a divider, not raw XML', async ({ page }) => {
  await boot(page);
  await createTask(page, 'E2E background notice');
  await send(page, 'mock:bg echo notice-ui-check');
  await expect(page.getByTestId('approval-card')).toBeVisible();
  await page.getByTestId('approval-allow').click();
  const notice = page.getByTestId('background-notice');
  await expect(notice).toBeVisible({ timeout: 20_000 });
  await expect(notice).toContainText('Background command finished');
  await expect(notice).toContainText('notice-ui-check');
  await expect(page.locator('.chat__inner')).not.toContainText('<background-result');
});
