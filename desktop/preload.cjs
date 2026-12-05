const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('desktopApp', Object.freeze({
  updates: () => ipcRenderer.invoke('desktop:updates'),
}));
