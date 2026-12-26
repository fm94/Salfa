import { test, expect, type Page } from '@playwright/test';
import * as fs from 'fs';
import * as path from 'path';

/**
 * End-to-end tests against the real backend (mock provider) and the real UI.
 * See start-server.sh for the isolated SALFA_HOME + git fixture repo.
 */

const E2E_DIR = path.resolve(__dirname, '..');
const HOME = path.join(E2E_DIR, '.home');
const REPO = path.join(E2E_DIR, '.repo');

test.describe.configure({ mode: 'serial' });

async function boot(page: Page) {
  const tokenPath = path.join(HOME, 'token');
  await expect.poll(() => fs.existsSync(tokenPath), { timeout: 10_000 }).toBe(true);
  const token = fs.readFileSync(tokenPath, 'utf8').trim();
  await page.goto('/#token=' + encodeURIComponent(token));
  await expect(page.locator('.sidebar')).toBeVisible();
  await expect(page.getByTestId('task-list')).toBeVisible();
}

async function createTask(page: Page, title: string) {
  await page.getByTestId('new-task').click();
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
  const fileA = page.locator('[data-testid="diff-file"][data-path="e2e-a.js"]');
  await expect(fileA).toBeVisible();
  await expect(fileA.locator('.dl__row--add')).toHaveCount(2);
  await fileA.getByTestId('hunk-reject').first().click();
  await expect(page.getByText('No pending changes')).toBeVisible();
  expect(fs.existsSync(path.join(REPO, 'e2e-a.js'))).toBe(false);

  // second edit: accepting a hunk keeps the change on disk
  await page.getByTestId('tab-chat').click();
  await send(page, 'mock:edit e2e-b.js export const kept = true;');
  await allowWrite(page);
  await expect(page.getByTestId('changes-card')).toContainText('e2e-b.js');
  await page.getByTestId('tab-changes').click();
  const fileB = page.locator('[data-testid="diff-file"][data-path="e2e-b.js"]');
  await expect(fileB).toBeVisible();
  await fileB.getByTestId('hunk-accept').first().click();
  await expect(page.getByText('No pending changes')).toBeVisible();
  expect(fs.existsSync(path.join(REPO, 'e2e-b.js'))).toBe(true);
  // tab badge clears with no pending files
  await expect(page.getByTestId('changes-badge')).toHaveCount(0);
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

test('review tab: branch compare, stash and commit diffs', async ({ page }) => {
  await boot(page);
  await createTask(page, 'E2E review tab');
  await page.getByTestId('tab-review').click();
  await expect(page.getByTestId('review-tab')).toBeVisible();
  await expect(page.getByTestId('repo-picker')).toContainText('.repo');
  await expect(page.locator('.review__bar')).toContainText('main');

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
});
