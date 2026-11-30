const { app, BrowserWindow, dialog, shell, Menu } = require('electron');
const { existsSync, mkdirSync, copyFileSync, constants, readFileSync } = require('node:fs');
const path = require('node:path');
const { execFile } = require('node:child_process');
const { promisify } = require('node:util');
const { Backend } = require('./backend.cjs');
const { workbenchURL, externalURL, downloadFilename } = require('./security.cjs');

const ROOT = path.resolve(__dirname, '..');
const TITLE = '闲鱼素材工作台';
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
let window, backend, quitting = false, stopped = false, closePending = false;

function focusWindow() {
  if (!window) return;
  if (window.isMinimized()) window.restore();
  window.show();
  window.focus();
}

async function prepare() {
  const base = app.isPackaged ? path.dirname(process.execPath) : ROOT;
  const config = option('--config') || path.join(base, app.isPackaged ? 'test.local.json' : 'config/test.local.json');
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
    ? path.join(process.resourcesPath, 'backend/XianYuMaterialPipeline_v58_electron_backend.exe') : '');
  const command = executable || option('--python') || path.join(ROOT, '.venv/Scripts/python.exe');
  if (!existsSync(command)) throw new Error('Missing backend');
  return { command, args: [...(executable ? [] : [path.join(ROOT, 'run_pipeline.py')]), '--config', config], base };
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
  const origin = await backend.start();
  window = new BrowserWindow({ width: 1440, height: 960, minWidth: 860, minHeight: 620,
    title: TITLE, backgroundColor: '#f5f7f6', show: false, autoHideMenuBar: true,
    webPreferences: { nodeIntegration: false, contextIsolation: true, sandbox: true, webSecurity: true,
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
  Menu.setApplicationMenu(Menu.buildFromTemplate([{ label: TITLE, submenu: [
    { role: 'undo', label: '撤销' }, { role: 'redo', label: '重做' }, { type: 'separator' },
    { role: 'cut', label: '剪切' }, { role: 'copy', label: '复制' }, { role: 'paste', label: '粘贴' },
    { role: 'selectAll', label: '全选' }, { type: 'separator' },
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
