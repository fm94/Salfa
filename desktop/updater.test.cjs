// Unit tests for the pure parts of desktop/updater.js (run: node --test updater.test.cjs).
'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const test = require('node:test');
const updater = require('./updater');

test('only https GitHub hosts are accepted', () => {
  assert.equal(updater.isAllowedUrl('https://github.com/fm94/Salfa/releases/download/v1/Salfa-Setup-1.exe'), true);
  assert.equal(updater.isAllowedUrl('https://objects.githubusercontent.com/abc'), true);
  assert.equal(updater.isAllowedUrl('http://github.com/a'), false);
  assert.equal(updater.isAllowedUrl('https://github.com.evil.test/a'), false);
  assert.equal(updater.isAllowedUrl('https://user:pass@github.com/a'), false);
  assert.equal(updater.isAllowedUrl('file:///etc/passwd'), false);
});

test('one installer asset per platform', () => {
  assert.equal(updater.assetAllowedForPlatform('Salfa-Setup-0.9.0.exe', 'win32'), true);
  assert.equal(updater.assetAllowedForPlatform('Salfa-0.9.0-x86_64.AppImage', 'linux'), true);
  assert.equal(updater.assetAllowedForPlatform('Salfa-0.9.0-arm64.dmg', 'darwin'), true);
  assert.equal(updater.assetAllowedForPlatform('salfa-windows-x86_64.exe', 'win32'), false);
  assert.equal(updater.assetAllowedForPlatform('../evil.exe', 'win32'), false);
  assert.equal(updater.assetAllowedForPlatform('Salfa-0.9.0-x86_64.AppImage', 'win32'), false);
});

test('checksum parsing and digest normalization', () => {
  const sums = `aaaa${'0'.repeat(60)}  Salfa-0.9.0-x86_64.AppImage\n${'b'.repeat(64)} *Salfa-Setup-0.9.0.exe\n`;
  assert.equal(updater.expectedShaFromSums(sums, 'Salfa-0.9.0-x86_64.AppImage'), `aaaa${'0'.repeat(60)}`);
  assert.equal(updater.expectedShaFromSums(sums, 'Salfa-Setup-0.9.0.exe'), 'b'.repeat(64));
  assert.equal(updater.expectedShaFromSums(sums, 'missing'), '');
  assert.equal(updater.digestFromAssetDigest(`sha256:${'c'.repeat(64)}`), 'c'.repeat(64));
  assert.equal(updater.digestFromAssetDigest('md5:abc'), '');
});

test('sha256File hashes file contents', async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'salfa-updater-test-'));
  try {
    const file = path.join(dir, 'x');
    fs.writeFileSync(file, 'hello');
    assert.equal(await updater.sha256File(file), '2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824');
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

test('linux helper swaps the AppImage after the app exits and relaunches it', async () => {
  const { spawn } = require('node:child_process');
  const { once } = require('node:events');
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'salfa-updater-linux-'));
  try {
    const target = path.join(dir, 'Salfa-0.8.0-x86_64.AppImage');
    fs.writeFileSync(target, 'old-appimage');
    fs.chmodSync(target, 0o755);
    const work = path.join(dir, 'work');
    fs.mkdirSync(work);
    const marker = path.join(dir, 'launched.txt');
    const newApp = path.join(work, 'downloaded');
    fs.writeFileSync(newApp, `#!/bin/sh\necho launched > '${marker}'\n`);
    fs.chmodSync(newApp, 0o755);
    const sleeper = spawn('sleep', ['0.4'], { detached: true, stdio: 'ignore' });
    sleeper.unref();
    const exited = once(sleeper, 'exit');
    const plan = updater._stageLinux({}, work, newApp, {
      appImage: target,
      pid: sleeper.pid,
      logDir: path.join(dir, 'logs'),
    });
    updater.launchHelper(plan);
    await exited;
    const deadline = Date.now() + 8000;
    while (Date.now() < deadline && !fs.existsSync(marker)) await new Promise((r) => setTimeout(r, 100));
    assert.ok(fs.existsSync(marker), 'relaunched AppImage did not run');
    assert.match(fs.readFileSync(target, 'utf8'), /launched/);
    assert.equal(fs.existsSync(path.join(dir, '.Salfa-0.8.0-x86_64.AppImage.update-' + sleeper.pid)), false);
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

test('windows helper runs the installer silently, waits, then relaunches the app', () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'salfa-updater-win-'));
  try {
    const setup = path.join(dir, "Salfa's Setup.exe");
    fs.writeFileSync(setup, 'setup');
    const plan = updater._stageWindows({}, dir, setup, {
      execPath: 'C:\\Users\\O\'Brien\\AppData\\Local\\Programs\\Salfa\\Salfa.exe',
      pid: 12345,
      logDir: path.join(dir, 'logs'),
    });
    const script = fs.readFileSync(plan.helperPath, 'utf8');
    assert.equal(script.charCodeAt(0), 0xfeff);
    assert.match(script, /Start-Process -FilePath '[^']*Salfa''s Setup\.exe' -ArgumentList '\/S','--updated' -Wait -PassThru/);
    assert.match(script, /Start-Process -FilePath 'C:\\Users\\O''Brien\\[^']*Salfa\.exe'/);
    assert.match(script, /Start-Sleep -Milliseconds 900/);
    assert.match(script, /\$pidToWait = 12345/);
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});
