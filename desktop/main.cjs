const { app, BrowserWindow, dialog, shell, Menu, ipcMain } = require('electron');
const { existsSync, mkdirSync, copyFileSync, constants, readFileSync } = require('node:fs');
const path = require('node:path');
const { execFile } = require('node:child_process');
const { promisify } = require('node:util');
const { pathToFileURL } = require('node:url');
const { Backend } = require('./backend.cjs');
const { workbenchURL, externalURL, downloadFilename } = require('./security.cjs');
const { prepareData } = require('./app-paths.cjs');
const { Updates } = require('./updates.cjs');

const ROOT = path.resolve(__dirname, '..');
const TITLE = '闲鱼素材工作台';
const INSTALLED = app.isPackaged && require('./package.json').distribution === 'installer';
const argv = process.argv.slice(app.isPackaged ? 1 : 2);
function option(name) {
  const index = argv.indexOf(name);
  if (index === -1) return '';
  if (!argv[index + 1] || argv[index + 1].startsWith('--')) throw new Error('Missing ' + name);
  return path.resolve(argv[index + 1]);
}
const dataDir = option('--desktop-data-dir');
app.setName('XianYuMaterialDesktop');
if (dataDir) app.setPath('userData', dataDir);
else if (INSTALLED && process.env.LOCALAPPDATA) app.setPath('userData', path.join(process.env.LOCALAPPDATA, 'XianYuMaterialDesktop'));
let window, backend, updates, updateWindow, origin, updateTimer;
let quitting = false, stopped = false, closePending = false;

function focusWindow() {
  if (!window) return;
  if (window.isMinimized()) window.restore();
  window.show();
  window.focus();
}

async function prepare() {
  const base = app.isPackaged ? path.dirname(process.execPath) : ROOT;
  const explicitConfig = option('--config');
  const example = app.isPackaged ? path.join(process.resourcesPath, 'test.example.json') : path.join(ROOT, 'config/test.example.json');
  let legacyConfig = '';
  if (INSTALLED && !explicitConfig && !existsSync(path.join(app.getPath('userData'), 'test.local.json'))) {
    const choice = await dialog.showMessageBox({ type: 'question', title: TITLE,
      message: '首次启动', detail: '可以导入旧版 test.local.json，继续使用原下载目录和任务记录。',
      buttons: ['全新开始', '导入旧版配置'], defaultId: 0, cancelId: 0, noLink: true });
    if (choice.response === 1) {
      const selected = await dialog.showOpenDialog({ title: '选择旧版配置文件', properties: ['openFile'],
        filters: [{ name: 'JSON 配置', extensions: ['json'] }] });
      if (!selected.canceled) legacyConfig = selected.filePaths[0];
    }
  }
  const config = INSTALLED ? prepareData({ base, userData: app.getPath('userData'), example, explicitConfig, legacyConfig })
    : explicitConfig || path.join(base, app.isPackaged ? 'test.local.json' : 'config/test.local.json');
  if (!existsSync(config)) {
    mkdirSync(path.dirname(config), { recursive: true });
    copyFileSync(app.isPackaged ? path.join(process.resourcesPath, 'test.example.json')
      : path.join(ROOT, 'config/test.example.json'), config, constants.COPYFILE_EXCL);
  }
  const tunnel = app.isPackaged ? path.join(process.resourcesPath, 'start_database_tunnel.ps1')
    : path.join(ROOT, 'start_database_tunnel.ps1');
  const settings = JSON.parse(readFileSync(config, 'utf8'));
  if (process.platform === 'win32' && settings.data_server_enabled && settings.data_server_backend === 'mysql'
    && settings.data_server_db_host === '127.0.0.1' && settings.data_server_db_port === 13306
    && settings.data_server_db_tls === 'disable') {
    await promisify(execFile)('powershell.exe', ['-NoProfile', '-ExecutionPolicy', 'Bypass',
      '-File', tunnel, '-ConfigPath', config], { windowsHide: true, timeout: 30000 });
  }
  const executable = option('--backend') || (app.isPackaged
    ? path.join(process.resourcesPath, INSTALLED ? 'backend/XianYuMaterialPipeline.exe' : 'backend/XianYuMaterialPipeline_v60_electron_backend.exe') : '');
  const command = executable || option('--python') || path.join(ROOT, '.venv/Scripts/python.exe');
  if (!existsSync(command)) throw new Error('Missing backend');
  return { command, args: [...(executable ? [] : [path.join(ROOT, 'run_pipeline.py')]), '--config', config],
    base: INSTALLED ? path.dirname(config) : base };
}

async function showUpdates() {
  if (updateWindow && !updateWindow.isDestroyed()) { updateWindow.show(); updateWindow.focus(); return; }
  updateWindow = new BrowserWindow({ width: 520, height: 520, minWidth: 420, minHeight: 320, parent: window,
    title: '闲鱼素材工作台 · 版本与更新', autoHideMenuBar: true, resizable: true,
    webPreferences: { preload: path.join(__dirname, 'update-preload.cjs'), sandbox: true,
      contextIsolation: true, nodeIntegration: false, webSecurity: true },
  });
  updateWindow.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
  updateWindow.webContents.on('will-navigate', event => event.preventDefault());
  updateWindow.on('closed', () => { updateWindow = null; });
  await updateWindow.loadFile(path.join(__dirname, 'update.html'));
}

async function beforeUpdateInstall() {
  if (quitting || closePending || !window || window.isDestroyed()) return false;
  const response = await fetch(origin + '/api/workbench', { signal: AbortSignal.timeout(5000) });
  if (!response.ok) return false;
  const state = await response.json();
  const dirty = await window.webContents.executeJavaScript(
    "Boolean(document.getElementById('config-dirty')?.textContent || window.ProductDrafts?.hasUnsaved() || document.getElementById('draft-template-dialog')?.open)");
  if (state.running || state.telegram_login?.active || dirty
    || (Array.isArray(state.busy_reasons) && state.busy_reasons.length)) return false;
  quitting = true;
  window.setTitle('正在保存并更新 · ' + TITLE);
  try {
    if (!await backend.prepareUpdate()) {
      quitting = false;
      window.setTitle(TITLE);
      return false;
    }
    clearInterval(updateTimer);
    stopped = true;
    return true;
  } catch { quitting = false; throw new Error('Backend did not stop'); }
}

function prepareUpdates() {
  const enabled = INSTALLED && existsSync(path.join(process.resourcesPath, 'app-update.yml'));
  const updater = enabled ? require('electron-updater').autoUpdater : new (require('node:events').EventEmitter)();
  updates = new Updates(updater, { version: app.getVersion(), enabled, beforeInstall: beforeUpdateInstall,
    installFailed: () => {
      if (!stopped) return;
      dialog.showErrorBox(TITLE, '更新安装程序未能启动。数据已保存，请重新启动工作台后重试更新。');
      app.quit();
    },
  });
  ipcMain.handle('desktop:updates', event => {
    if (event.sender !== window.webContents || event.senderFrame !== window.webContents.mainFrame
      || !workbenchURL(event.senderFrame.url, origin)) throw new Error('Invalid update request');
    void showUpdates();
    return true;
  });
  ipcMain.handle('desktop:update-action', (event, command) => {
    if (!updateWindow || event.sender !== updateWindow.webContents || event.senderFrame !== updateWindow.webContents.mainFrame
      || event.senderFrame.url !== pathToFileURL(path.join(__dirname, 'update.html')).href) throw new Error('Invalid update action');
    if (!['status', 'check', 'download', 'install'].includes(command)) throw new Error('Invalid update command');
    return updates[command]();
  });
  updates.on('change', state => {
    if (window && !window.isDestroyed()) window.setProgressBar(state.phase === 'downloading' ? state.percent / 100 : -1);
    if (state.phase === 'available' || state.phase === 'ready') void showUpdates();
  });
  if (enabled) {
    const first = setTimeout(() => void updates.check(), 10000);
    first.unref();
    updateTimer = setInterval(() => void updates.check(), 4 * 60 * 60 * 1000);
    updateTimer.unref();
  }
}

async function closeDesktop() {
  if (quitting || closePending) return;
  closePending = true;
  try {
    const response = await dialog.showMessageBox(window, { type: 'question', title: TITLE,
      message: '退出工作台？', detail: '正在运行的任务会先停止并保存，保存完成后关闭窗口。',
      buttons: ['继续使用', '保存并退出'], defaultId: 0, cancelId: 0, noLink: true });
    if (response.response !== 1) return;
    quitting = true;
    clearInterval(updateTimer);
    window.setTitle('正在保存并退出 · ' + TITLE);
    window.webContents.setIgnoreMenuShortcuts(true);
    await backend?.stop();
    stopped = true;
    app.quit();
  } finally { closePending = false; }
}

async function start() {
  const settings = await prepare();
  backend = new Backend(settings.command, settings.args, { cwd: settings.base });
  backend.on('exit', () => {
    if (!quitting) {
      dialog.showErrorBox(TITLE, '后台服务已退出，请重新启动工作台。任务记录会在下次启动时恢复。');
      stopped = true;
      app.quit();
    }
  });
  origin = await backend.start();
  window = new BrowserWindow({ width: 1440, height: 960, minWidth: 860, minHeight: 620,
    title: TITLE, backgroundColor: '#f5f7f6', show: false, autoHideMenuBar: true,
    webPreferences: { preload: path.join(__dirname, 'preload.cjs'), nodeIntegration: false, contextIsolation: true, sandbox: true, webSecurity: true,
      allowRunningInsecureContent: false, webviewTag: false, spellcheck: false },
  });
  const session = window.webContents.session;
  session.setPermissionCheckHandler((_contents, permission, requestingOrigin) =>
    requestingOrigin === origin && permission === 'clipboard-sanitized-write');
  session.setPermissionRequestHandler((contents, permission, callback) =>
    callback(workbenchURL(contents.getURL(), origin) && permission === 'clipboard-sanitized-write'));
  session.on('will-download', (event, item, contents) => {
    const filename = downloadFilename(item.getURL(), origin);
    if (contents !== window.webContents || !filename) { event.preventDefault(); return; }
    item.setSaveDialogOptions({ title: filename === 'product-draft.zip' ? '保存商品资料' : '保存下载诊断',
      defaultPath: filename });
  });
  window.webContents.setWindowOpenHandler(({ url }) => {
    if (externalURL(url)) void shell.openExternal(url).catch(() => {});
    return { action: 'deny' };
  });
  const navigation = (event, url) => {
    if (workbenchURL(url, origin)) return;
    event.preventDefault();
    if (externalURL(url)) void shell.openExternal(url).catch(() => {});
  };
  window.webContents.on('will-navigate', navigation);
  window.webContents.on('will-redirect', navigation);
  window.webContents.on('will-attach-webview', event => event.preventDefault());
  window.webContents.on('page-title-updated', event => event.preventDefault());
  window.webContents.on('render-process-gone', () => {
    if (!quitting) dialog.showErrorBox(TITLE, '窗口显示异常，请重新启动工作台。');
  });
  window.on('close', event => {
    if (!stopped) { event.preventDefault(); void closeDesktop(); }
  });
  prepareUpdates();
  Menu.setApplicationMenu(Menu.buildFromTemplate([{ label: TITLE, submenu: [
    { role: 'undo', label: '撤销' }, { role: 'redo', label: '重做' }, { type: 'separator' },
    { role: 'cut', label: '剪切' }, { role: 'copy', label: '复制' }, { role: 'paste', label: '粘贴' },
    { role: 'selectAll', label: '全选' }, { type: 'separator' },
    { label: '应用更新', click: () => void showUpdates() },
    { label: '打开应用数据目录', click: () => void shell.openPath(app.getPath('userData')) },
    { label: '退出', accelerator: 'Alt+F4', click: () => void closeDesktop() },
  ] }]));
  await window.loadURL(origin + '/');
  focusWindow();
}

if (!app.requestSingleInstanceLock()) { app.quit(); } else {
  app.on('second-instance', focusWindow);
  app.on('before-quit', event => {
    if (!stopped) { event.preventDefault(); if (window) void closeDesktop(); }
  });
  app.on('window-all-closed', () => { if (stopped) app.quit(); });
  app.whenReady().then(start).catch(async () => {
    quitting = true;
    await backend?.stop();
    dialog.showErrorBox(TITLE, '工作台启动失败。请检查配置文件、数据库连接及后台程序是否完整。');
    stopped = true;
    app.quit();
  });
}
