// Salfa desktop shell: starts the bundled Salfa backend on a free local port, waits until it
// answers /api/health, then shows the web UI in its own window (taskbar entry, Start menu /
// dock shortcut from the installer). The CLI (`salfa serve`) and the browser UI stay available.
const { app, BrowserWindow, ipcMain, Menu, dialog, shell, session } = require('electron');
const { spawn, spawnSync } = require('node:child_process');
const fs = require('node:fs');
const http = require('node:http');
const net = require('node:net');
const path = require('node:path');

const APP_NAME = 'Salfa';
const HEALTH_TIMEOUT_MS = 45_000;

let mainWindow = null;
let serverProcess = null;
let serverUrl = '';
let serverLogPath = '';
let quitting = false;

function binaryName() {
  return process.platform === 'win32' ? 'salfa.exe' : 'salfa';
}

function resolveBinary() {
  if (process.env.SALFA_BIN) return process.env.SALFA_BIN;
  const name = binaryName();
  if (app.isPackaged) return path.join(process.resourcesPath, 'bin', name);
  // development: dist-bin/ in the repo, else a salfa binary from PATH
  const local = path.resolve(__dirname, '..', 'dist-bin', name);
  return fs.existsSync(local) ? local : name;
}

function logsDir() {
  const dir = path.join(app.getPath('userData'), 'logs');
  fs.mkdirSync(dir, { recursive: true, mode: 0o700 });
  try { fs.chmodSync(dir, 0o700); } catch { /* best effort on Windows */ }
  return dir;
}

// Strict origin comparison: startsWith() would accept "http://127.0.0.1:<port>@evil.example".
function isAppUrl(target) {
  if (!serverUrl || !target) return false;
  try {
    const t = new URL(target);
    const app = new URL(serverUrl);
    return t.origin === app.origin && !t.username && !t.password;
  } catch {
    return false;
  }
}

// Only hand web/mail links to the OS; never file:, javascript:, data: or custom protocol handlers.
function openExternalSafely(target) {
  try {
    const u = new URL(target);
    if (u.protocol === 'http:' || u.protocol === 'https:' || u.protocol === 'mailto:') {
      shell.openExternal(u.toString());
    }
  } catch {
    /* malformed or non-URL target: ignore */
  }
}

function tailServerLog(limit = 1600) {
  try {
    return fs.readFileSync(serverLogPath || path.join(logsDir(), 'server.log'), 'utf8').slice(-limit);
  } catch {
    return '';
  }
}

function findFreePort() {
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.unref();
    srv.on('error', reject);
    srv.listen(0, '127.0.0.1', () => {
      const { port } = srv.address();
      srv.close(() => resolve(port));
    });
  });
}

function healthy(url) {
  return new Promise((resolve) => {
    const req = http.get(`${url}/api/health`, { timeout: 1500 }, (res) => {
      res.resume();
      resolve(res.statusCode === 200);
    });
    req.on('timeout', () => { req.destroy(); resolve(false); });
    req.on('error', () => resolve(false));
  });
}

async function waitForHealth(url, child) {
  const deadline = Date.now() + HEALTH_TIMEOUT_MS;
  while (Date.now() < deadline) {
    if (child.exitCode !== null) {
      throw new Error(`The Salfa backend exited early (code ${child.exitCode}).\n\n${tailServerLog()}`);
    }
    if (await healthy(url)) return;
    await new Promise((r) => setTimeout(r, 250));
  }
  throw new Error(`The Salfa backend did not answer /api/health within ${HEALTH_TIMEOUT_MS / 1000} s.\n\n${tailServerLog()}`);
}

function startServer(port) {
  const bin = resolveBinary();
  if (path.isAbsolute(bin)) {
    try {
      fs.accessSync(bin, fs.constants.X_OK);
    } catch {
      try { fs.chmodSync(bin, 0o755); } catch { /* read-only bundle: spawn will report */ }
    }
  }
  const args = ['serve', '--host', '127.0.0.1', '--port', String(port), '--no-open'];
  serverLogPath = path.join(logsDir(), 'server.log');
  const log = fs.createWriteStream(serverLogPath, { flags: 'a', mode: 0o600 });
  try { fs.chmodSync(serverLogPath, 0o600); } catch { /* best effort on Windows */ }
  log.write(`\n--- ${new Date().toISOString()} ${bin} ${args.join(' ')} ---\n`);
  const child = spawn(bin, args, {
    env: { ...process.env, SALFA_NO_OPEN: '1', SALFA_DESKTOP: '1', SALFA_ELECTRON_PID: String(process.pid) },
    stdio: ['ignore', 'pipe', 'pipe'],
    windowsHide: true,
    // own process group on POSIX so quitting can terminate the PyInstaller bootloader + child
    detached: process.platform !== 'win32',
  });
  child.stdout.pipe(log);
  child.stderr.pipe(log);
  child.on('error', (err) => log.write(`spawn error: ${err.message}\n`));
  child.on('exit', (code, signal) => {
    log.end();
    if (!quitting && code !== 0 && code !== null) {
      dialog.showErrorBox(
        'Salfa backend stopped',
        `The Salfa backend exited unexpectedly (code ${code}${signal ? `, ${signal}` : ''}).\n\n${tailServerLog(2000)}`,
      );
      app.quit();
    }
  });
  return child;
}

function stopServer() {
  const child = serverProcess;
  serverProcess = null;
  if (!child || child.exitCode !== null) return;
  if (process.platform === 'win32') {
    // /T kills the whole tree (PyInstaller bootloader + server child); /F is required for a
    // process that is still running.
    spawnSync('taskkill', ['/pid', String(child.pid), '/T', '/F'], { windowsHide: true });
    return;
  }
  try {
    process.kill(-child.pid, 'SIGTERM');
  } catch {
    try { child.kill('SIGTERM'); } catch { /* already gone */ }
  }
}

function createWindow(url) {
  const isMac = process.platform === 'darwin';
  const win = new BrowserWindow({
    width: 1360,
    height: 900,
    minWidth: 960,
    minHeight: 640,
    title: APP_NAME,
    backgroundColor: '#0f1117',
    autoHideMenuBar: true,
    show: false,
    // Native-feeling chrome: macOS keeps the inset traffic lights (hidden title bar); Windows
    // and Linux remove the OS title frame entirely and the web UI draws its own controls.
    ...(isMac
      ? { titleBarStyle: 'hiddenInset', trafficLightPosition: { x: 14, y: 10 } }
      : { frame: false }),
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      webSecurity: true,
      webviewTag: false,
      allowRunningInsecureContent: false,
      spellcheck: false,
    },
  });
  win.once('ready-to-show', () => win.show());
  const sendMaximized = () => {
    if (!win.isDestroyed()) win.webContents.send('window:maximized-changed', win.isMaximized());
  };
  win.on('maximize', sendMaximized);
  win.on('unmaximize', sendMaximized);
  win.on('enter-full-screen', sendMaximized);
  win.on('leave-full-screen', sendMaximized);
  win.webContents.setWindowOpenHandler(({ url: target }) => {
    if (isAppUrl(target)) return { action: 'allow' };
    openExternalSafely(target);
    return { action: 'deny' };
  });
  const guardNavigation = (event, target) => {
    if (!isAppUrl(target)) {
      event.preventDefault();
      openExternalSafely(target);
    }
  };
  win.webContents.on('will-navigate', guardNavigation);
  win.webContents.on('will-redirect', guardNavigation);
  win.webContents.on('will-attach-webview', (event) => event.preventDefault());
  win.on('closed', () => { mainWindow = null; });
  win.loadURL(`${url}/`);
  return win;
}

function buildMenu() {
  const isMac = process.platform === 'darwin';
  const template = [
    ...(isMac ? [{ role: 'appMenu' }] : []),
    {
      label: 'File',
      submenu: [
        { label: 'Reload', role: 'reload' },
        { type: 'separator' },
        isMac ? { role: 'close' } : { role: 'quit' },
      ],
    },
    { role: 'editMenu' },
    {
      label: 'View',
      submenu: [
        { role: 'resetZoom' },
        { role: 'zoomIn' },
        { role: 'zoomOut' },
        { type: 'separator' },
        { role: 'togglefullscreen' },
        { role: 'toggleDevTools' },
      ],
    },
    { role: 'windowMenu' },
    {
      role: 'help',
      submenu: [
        { label: `Salfa ${app.getVersion()}`, enabled: false },
        { type: 'separator' },
        { label: 'Open logs folder', click: () => { shell.openPath(logsDir()); } },
        { label: 'Open release page', click: () => { shell.openExternal('https://github.com/fm94/Salfa/releases'); } },
      ],
    },
  ];
  Menu.setApplicationMenu(Menu.buildFromTemplate(template));
}

function registerWindowIpc() {
  ipcMain.on('window:minimize', (event) => {
    const win = BrowserWindow.fromWebContents(event.sender);
    if (win) win.minimize();
  });
  ipcMain.on('window:toggle-maximize', (event) => {
    const win = BrowserWindow.fromWebContents(event.sender);
    if (!win) return;
    if (win.isMaximized()) win.unmaximize();
    else win.maximize();
  });
  ipcMain.on('window:close', (event) => {
    const win = BrowserWindow.fromWebContents(event.sender);
    if (win) win.close();
  });
  ipcMain.handle('window:is-maximized', (event) => {
    const win = BrowserWindow.fromWebContents(event.sender);
    return !!(win && win.isMaximized());
  });
}

async function boot() {
  const port = await findFreePort();
  serverUrl = `http://127.0.0.1:${port}`;
  serverProcess = startServer(port);
  await waitForHealth(serverUrl, serverProcess);
  mainWindow = createWindow(serverUrl);
}

const gotLock = app.requestSingleInstanceLock();
if (!gotLock) {
  app.quit();
} else {
  app.on('second-instance', () => {
    if (mainWindow) {
      if (mainWindow.isMinimized()) mainWindow.restore();
      mainWindow.focus();
    }
  });
  app.whenReady().then(async () => {
    registerWindowIpc();
    // The UI only needs clipboard writes; deny camera, mic, geolocation, notifications, etc.
    try {
      const allowed = new Set(['clipboard-sanitized-write']);
      session.defaultSession.setPermissionRequestHandler((_wc, permission, callback) => callback(allowed.has(permission)));
      session.defaultSession.setPermissionCheckHandler((_wc, permission) => allowed.has(permission));
    } catch { /* older Electron: webPreferences guards still apply */ }
    buildMenu();
    try {
      await boot();
    } catch (err) {
      dialog.showErrorBox('Salfa could not start', String(err && err.stack ? err.stack : err));
      quitting = true;
      stopServer();
      app.quit();
      return;
    }
    app.on('activate', () => {
      if (!mainWindow && serverProcess && serverUrl) mainWindow = createWindow(serverUrl);
    });
  });
  app.on('window-all-closed', () => {
    if (process.platform !== 'darwin') app.quit();
  });
  app.on('before-quit', () => {
    quitting = true;
    stopServer();
  });
}
