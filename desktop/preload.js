// Sandboxed preload: exposes the small window-chrome bridge the web UI uses for its custom
// title bar (minimize / maximize / close + live maximized state). No Node APIs leak through.
const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('salfaDesktop', {
  isDesktop: true,
  platform: process.platform,
  isMac: process.platform === 'darwin',
  minimize: () => ipcRenderer.send('window:minimize'),
  toggleMaximize: () => ipcRenderer.send('window:toggle-maximize'),
  close: () => ipcRenderer.send('window:close'),
  isMaximized: () => ipcRenderer.invoke('window:is-maximized'),
  onMaximizedChange: (callback) => {
    if (typeof callback !== 'function') return () => {};
    const handler = (_event, value) => callback(!!value);
    ipcRenderer.on('window:maximized-changed', handler);
    return () => ipcRenderer.removeListener('window:maximized-changed', handler);
  },
});
