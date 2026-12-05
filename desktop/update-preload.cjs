const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('desktopUpdates', Object.freeze({
  status: () => ipcRenderer.invoke('desktop:update-action', 'status'),
  check: () => ipcRenderer.invoke('desktop:update-action', 'check'),
  download: () => ipcRenderer.invoke('desktop:update-action', 'download'),
  install: () => ipcRenderer.invoke('desktop:update-action', 'install'),
}));
