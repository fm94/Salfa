// Whole-app updater for the Electron desktop shell.
//
// One release asset per platform (Salfa-Setup-<ver>.exe, Salfa-<ver>-x86_64.AppImage,
// Salfa-<ver>-arm64.dmg). The shell downloads + verifies it, hands the swap to a detached
// helper that waits for this process to exit, installs the new version and relaunches the app.
// Only github.com / GitHub asset hosts over HTTPS are accepted, and the download must match
// SHA256SUMS.txt (or the release asset's sha256 digest) before anything is staged.
'use strict';

const crypto = require('node:crypto');
const fs = require('node:fs');
const https = require('node:https');
const os = require('node:os');
const path = require('node:path');
const { spawn, spawnSync } = require('node:child_process');

const MAX_ASSET_BYTES = 600 * 1024 * 1024;
const MAX_SUMS_BYTES = 1024 * 1024;
const MAX_REDIRECTS = 5;
// electron-builder NSIS flags: silent, mark as an update (skip pages / allow app exit) and
// launch the freshly installed app when the installer finishes.
const WINDOWS_INSTALLER_ARGS = ['--updated', '/S', '--force-run'];

function logLine(logPath, message) {
  if (!logPath) return;
  try {
    fs.mkdirSync(path.dirname(logPath), { recursive: true, mode: 0o700 });
    fs.appendFileSync(logPath, `[${new Date().toISOString()}] ${message}\n`, 'utf8');
  } catch { /* logging must never break the update */ }
}

function isAllowedUrl(raw) {
  let url;
  try {
    url = new URL(String(raw || ''));
  } catch {
    return false;
  }
  if (url.protocol !== 'https:' || url.username || url.password) return false;
  const host = url.hostname.toLowerCase();
  return host === 'github.com' || host === 'api.github.com' || host.endsWith('.githubusercontent.com');
}

function assetAllowedForPlatform(asset, platform) {
  if (typeof asset !== 'string' || !/^Salfa-[A-Za-z0-9][A-Za-z0-9._+-]*$/.test(asset)) return false;
  if (platform === 'win32') return /^Salfa-Setup-\d[^/\\]*\.exe$/.test(asset);
  if (platform === 'linux') return /^Salfa-\d[^/\\]*\.AppImage$/.test(asset);
  if (platform === 'darwin') return /^Salfa-\d[^/\\]*\.dmg$/.test(asset);
  return false;
}

function expectedShaFromSums(sumsText, asset) {
  for (const line of String(sumsText || '').split(/\r?\n/)) {
    const parts = line.trim().split(/\s+/);
    if (parts.length < 2) continue;
    const sha = parts[0].toLowerCase();
    const name = parts[1].replace(/^\*/, '');
    if (name === asset && /^[0-9a-f]{64}$/.test(sha)) return sha;
  }
  return '';
}

function digestFromAssetDigest(digest) {
  const m = /^sha256:([0-9a-f]{64})$/i.exec(String(digest || '').trim());
  return m ? m[1].toLowerCase() : '';
}

function requestStream(rawUrl, redirects = 0) {
  return new Promise((resolve, reject) => {
    if (!isAllowedUrl(rawUrl)) {
      reject(new Error('Refusing to download an update from an untrusted URL.'));
      return;
    }
    if (redirects > MAX_REDIRECTS) {
      reject(new Error('Too many redirects while downloading the update.'));
      return;
    }
    const req = https.get(rawUrl, { headers: { 'User-Agent': 'salfa-desktop-updater' } }, (res) => {
      const status = res.statusCode || 0;
      if ([301, 302, 303, 307, 308].includes(status) && res.headers.location) {
        res.resume();
        const next = new URL(res.headers.location, rawUrl).toString();
        requestStream(next, redirects + 1).then(resolve, reject);
        return;
      }
      if (status !== 200) {
        res.resume();
        reject(new Error(`Update download failed (HTTP ${status}).`));
        return;
      }
      resolve(res);
    });
    req.setTimeout(30_000, () => req.destroy(new Error('Update download timed out.')));
    req.on('error', reject);
  });
}

async function fetchText(url) {
  const res = await requestStream(url);
  const chunks = [];
  let total = 0;
  for await (const chunk of res) {
    total += chunk.length;
    if (total > MAX_SUMS_BYTES) {
      res.destroy();
      throw new Error('Checksum file is unexpectedly large.');
    }
    chunks.push(chunk);
  }
  return Buffer.concat(chunks).toString('utf8');
}

function sha256File(file) {
  return new Promise((resolve, reject) => {
    const hash = crypto.createHash('sha256');
    const stream = fs.createReadStream(file);
    stream.on('error', reject);
    stream.on('data', (chunk) => hash.update(chunk));
    stream.on('end', () => resolve(hash.digest('hex')));
  });
}

async function downloadAsset(url, dest, { onProgress } = {}) {
  await fs.promises.mkdir(path.dirname(dest), { recursive: true });
  const res = await requestStream(url);
  const declared = Number(res.headers['content-length'] || 0);
  if (declared > MAX_ASSET_BYTES) {
    res.resume();
    throw new Error('Update asset is too large.');
  }
  const hash = crypto.createHash('sha256');
  let received = 0;
  let lastPercent = -1;
  let lastSentAt = 0;
  const out = fs.createWriteStream(dest, { mode: 0o600 });
  const finished = new Promise((resolve, reject) => {
    out.on('finish', resolve);
    out.on('error', reject);
  });
  try {
    for await (const chunk of res) {
      received += chunk.length;
      if (received > MAX_ASSET_BYTES) throw new Error('Update asset is too large.');
      hash.update(chunk);
      if (!out.write(chunk)) {
        await new Promise((resolve, reject) => {
          out.once('drain', resolve);
          out.once('error', reject);
        });
      }
      if (onProgress) {
        // Throttle to ~1% steps / 120 ms: flooding IPC with one event per chunk made the
        // progress bar lag behind and freeze around 60% right before the window closed.
        const percent = declared > 0 ? Math.max(0, Math.min(99, Math.floor((received / declared) * 100))) : 0;
        const now = Date.now();
        if (percent !== lastPercent || now - lastSentAt >= 120) {
          lastPercent = percent;
          lastSentAt = now;
          onProgress(received, declared);
        }
      }
    }
    out.end();
    await finished;
  } catch (err) {
    out.destroy();
    await fs.promises.rm(dest, { force: true }).catch(() => {});
    throw err;
  }
  if (declared > 0 && received !== declared) {
    await fs.promises.rm(dest, { force: true }).catch(() => {});
    throw new Error(`Update download was incomplete (${received} of ${declared} bytes).`);
  }
  if (onProgress) onProgress(received, declared || received);
  return { size: received, sha256: hash.digest('hex') };
}

function shellQuote(value) {
  return `'${String(value).replace(/'/g, `'\\''`)}'`;
}


function writeHelper(dir, name, content, mode) {
  fs.mkdirSync(dir, { recursive: true, mode: 0o700 });
  const file = path.join(dir, name);
  fs.writeFileSync(file, content, { encoding: 'utf8', mode: mode || 0o700 });
  if (process.platform !== 'win32') {
    try { fs.chmodSync(file, mode || 0o700); } catch { /* best effort */ }
  }
  return file;
}

function stageWindows(info, workDir, dest, opts = {}) {
  const logDir = opts.logDir || path.join(opts.userData || os.tmpdir(), 'logs');
  fs.mkdirSync(logDir, { recursive: true, mode: 0o700 });
  const logPath = opts.logPath || path.join(logDir, 'update.log');
  if (!fs.existsSync(dest)) throw new Error('Downloaded Windows installer is missing.');
  if (opts.execPath) {
    try {
      fs.accessSync(path.dirname(opts.execPath), fs.constants.W_OK);
    } catch {
      throw new Error(`No write permission to update ${opts.execPath}. Re-run Salfa as administrator or reinstall it for the current user.`);
    }
  }
  // Modern approach (same as electron-updater): spawn the NSIS installer directly and let
  // it wait for / take over the running app (`--updated`), install silently (`/S`) and start
  // the new version when done (`--force-run`). No PowerShell helper script is involved, so
  // execution-policy / AV script blocking cannot break the update.
  logLine(logPath, `Windows installer staged: ${dest} (${fs.statSync(dest).size} bytes)`);
  return { kind: 'windows', installerPath: dest, workDir, logPath };
}

function stageLinux(info, workDir, dest, opts) {
  const target = opts.appImage || process.env.APPIMAGE || '';
  if (!target || !path.isAbsolute(target)) {
    throw new Error('This Salfa copy is not running from an AppImage, so it cannot self-update.');
  }
  const targetDir = path.dirname(target);
  try {
    fs.accessSync(targetDir, fs.constants.W_OK);
  } catch {
    throw new Error(`No write permission to update ${target}. Move the AppImage somewhere writable and try again.`);
  }
  const logDir = opts.logDir || path.join(opts.userData || os.tmpdir(), 'logs');
  fs.mkdirSync(logDir, { recursive: true, mode: 0o700 });
  const logPath = path.join(logDir, 'update.log');
  const staged = path.join(targetDir, `.${path.basename(target)}.update-${opts.pid || process.pid}`);
  fs.copyFileSync(dest, staged);
  fs.chmodSync(staged, 0o755);
  const script = `#!/bin/sh
while kill -0 ${Number(opts.pid || process.pid)} 2>/dev/null; do sleep 0.2; done
sleep 0.7
if mv -f ${shellQuote(staged)} ${shellQuote(target)} >>${shellQuote(logPath)} 2>&1; then
  chmod +x ${shellQuote(target)} >>${shellQuote(logPath)} 2>&1 || true
  rm -rf ${shellQuote(workDir)} >>${shellQuote(logPath)} 2>&1 || true
  ( cd "$HOME" 2>/dev/null || cd /; nohup ${shellQuote(target)} >>/dev/null 2>&1 & )
else
  echo "failed to replace ${target}" >>${shellQuote(logPath)} 2>&1
  exit 1
fi
`;
  const helperPath = writeHelper(logDir, `update-${Date.now()}.sh`, script, 0o700);
  return { kind: 'linux', helperPath, target, logPath };
}

function stageMac(info, workDir, dest, opts) {
  const execPath = opts.execPath;
  if (!execPath) throw new Error('Cannot determine the installed Salfa app bundle.');
  const bundle = path.resolve(path.dirname(execPath), '..', '..');
  if (!bundle.endsWith('.app')) throw new Error('This Salfa copy is not running from a .app bundle.');
  try {
    fs.accessSync(path.dirname(bundle), fs.constants.W_OK);
  } catch {
    throw new Error(`No write permission to update ${bundle}. Move Salfa to a writable folder and try again.`);
  }
  const mount = path.join(workDir, 'mnt');
  fs.mkdirSync(mount, { recursive: true });
  const attach = spawnSync('/usr/bin/hdiutil', ['attach', '-nobrowse', '-readonly', '-noautoopen', '-mountpoint', mount, dest], { encoding: 'utf8' });
  if (attach.status !== 0) throw new Error(`Could not open the update disk image: ${(attach.stderr || '').trim() || 'hdiutil failed'}`);
  try {
    const entries = fs.readdirSync(mount).filter((n) => n.endsWith('.app'));
    if (!entries.length) throw new Error('The update disk image does not contain Salfa.app.');
    const appName = entries.find((n) => n === 'Salfa.app') || entries[0];
    const stage = path.join(workDir, 'stage', 'Salfa.app');
    fs.mkdirSync(path.dirname(stage), { recursive: true });
    const copy = spawnSync('/usr/bin/ditto', [path.join(mount, appName), stage], { encoding: 'utf8' });
    if (copy.status !== 0) throw new Error(`Could not stage the new Salfa app: ${(copy.stderr || '').trim() || 'ditto failed'}`);
    const logDir = opts.logDir || path.join(opts.userData || os.tmpdir(), 'logs');
    fs.mkdirSync(logDir, { recursive: true, mode: 0o700 });
    const logPath = path.join(logDir, 'update.log');
    const script = `#!/bin/sh
while kill -0 ${Number(opts.pid || process.pid)} 2>/dev/null; do sleep 0.2; done
sleep 0.9
APP=${shellQuote(bundle)}
OLD="${APP}.old.$$"
if [ ! -d ${shellQuote(stage)} ]; then echo "missing staged app" >>${shellQuote(logPath)} 2>&1; exit 1; fi
if mv "$APP" "$OLD" >>${shellQuote(logPath)} 2>&1; then
  if /usr/bin/ditto ${shellQuote(stage)} "$APP" >>${shellQuote(logPath)} 2>&1; then
    rm -rf "$OLD" >>${shellQuote(logPath)} 2>&1 || true
    /usr/bin/xattr -dr com.apple.quarantine "$APP" >>${shellQuote(logPath)} 2>&1 || true
  else
    rm -rf "$APP"
    mv "$OLD" "$APP" >>${shellQuote(logPath)} 2>&1 || true
  fi
else
  echo "failed to move old app bundle" >>${shellQuote(logPath)} 2>&1
  exit 1
fi
/usr/bin/open -n "$APP" >>${shellQuote(logPath)} 2>&1 || true
rm -rf ${shellQuote(workDir)} >>${shellQuote(logPath)} 2>&1 || true
`;
    const helperPath = writeHelper(logDir, `update-${Date.now()}.sh`, script, 0o700);
    return { kind: 'darwin', helperPath, bundle, logPath };
  } finally {
    spawnSync('/usr/bin/hdiutil', ['detach', mount, '-quiet'], { encoding: 'utf8' });
  }
}

async function prepareUpdate(info, opts = {}) {
  const platform = opts.platform || process.platform;
  const asset = info && typeof info.asset === 'string' ? info.asset : '';
  const assetUrl = info && typeof info.asset_url === 'string' ? info.asset_url : '';
  if (!assetAllowedForPlatform(asset, platform)) throw new Error('The release has no valid installer for this platform.');
  if (!isAllowedUrl(assetUrl)) throw new Error('The release download URL is not trusted.');
  if (info.sha256_url && !isAllowedUrl(info.sha256_url)) throw new Error('The checksum URL is not trusted.');
  const expected = digestFromAssetDigest(info.asset_digest);
  if (!info.sha256_url && !expected) throw new Error('The release has no checksum; refusing to update.');

  const tmpRoot = opts.tmpRoot || os.tmpdir();
  await fs.promises.mkdir(tmpRoot, { recursive: true });
  const workDir = await fs.promises.mkdtemp(path.join(tmpRoot, 'salfa-update-'));
  const dest = path.join(workDir, path.basename(asset));
  const send = typeof opts.send === 'function' ? opts.send : () => {};
  const logPath = opts.logPath || (opts.logDir ? path.join(opts.logDir, 'update.log') : '');
  try {
    logLine(logPath, `downloading ${asset} (${info.version || 'unknown version'}) from ${assetUrl}`);
    send({ phase: 'downloading', percent: 0 });
    const result = await downloadAsset(assetUrl, dest, {
      onProgress: (received, total) => {
        const percent = total > 0 ? Math.max(0, Math.min(99, Math.floor((received / total) * 100))) : 0;
        send({ phase: 'downloading', percent, received, total });
      },
    });
    logLine(logPath, `downloaded ${result.size} bytes`);
    send({ phase: 'verifying', percent: 100 });
    let wanted = '';
    if (info.sha256_url) {
      const sums = await fetchText(info.sha256_url);
      wanted = expectedShaFromSums(sums, asset);
    }
    if (!wanted) wanted = expected;
    if (!wanted) throw new Error('SHA256SUMS.txt does not list this installer.');
    const actual = await sha256File(dest);
    if (actual !== wanted) throw new Error('The downloaded update failed checksum verification.');
    logLine(logPath, `checksum verified (${actual})`);
    send({ phase: 'installing', percent: 100 });
    if (platform === 'win32') return stageWindows(info, workDir, dest, { ...opts, logPath });
    if (platform === 'linux') return stageLinux(info, workDir, dest, opts);
    if (platform === 'darwin') return stageMac(info, workDir, dest, opts);
    throw new Error('Unsupported platform for desktop updates.');
  } catch (err) {
    logLine(logPath, `update failed: ${err && err.message ? err.message : String(err)}`);
    await fs.promises.rm(workDir, { recursive: true, force: true }).catch(() => {});
    throw err;
  }
}

function launchHelper(plan) {
  if (!plan) return Promise.reject(new Error('No update helper was prepared.'));
  let child;
  if (plan.kind === 'windows') {
    if (!plan.installerPath) return Promise.reject(new Error('No Windows installer was prepared.'));
    logLine(plan.logPath, `starting Windows installer ${plan.installerPath} ${WINDOWS_INSTALLER_ARGS.join(' ')}`);
    child = spawn(plan.installerPath, WINDOWS_INSTALLER_ARGS, { detached: true, stdio: 'ignore', windowsHide: true });
  } else {
    if (!plan.helperPath) return Promise.reject(new Error('No update helper was prepared.'));
    logLine(plan.logPath, `starting helper ${plan.helperPath}`);
    child = spawn('/bin/sh', [plan.helperPath], { detached: true, stdio: 'ignore' });
  }
  return new Promise((resolve, reject) => {
    let settled = false;
    child.once('spawn', () => {
      if (settled) return;
      settled = true;
      try { child.unref(); } catch { /* best effort */ }
      resolve(child.pid);
    });
    child.once('error', (err) => {
      logLine(plan.logPath, `could not start update process: ${err.message}`);
      if (!settled) {
        settled = true;
        reject(new Error(`Could not start the update installer: ${err.message}`));
      }
    });
  });
}

module.exports = {
  isAllowedUrl,
  assetAllowedForPlatform,
  expectedShaFromSums,
  digestFromAssetDigest,
  sha256File,
  prepareUpdate,
  launchHelper,
  windowsInstallerArgs: () => WINDOWS_INSTALLER_ARGS.slice(),
  _stageLinux: stageLinux,
  _stageWindows: stageWindows,
  _logLine: logLine,
};
