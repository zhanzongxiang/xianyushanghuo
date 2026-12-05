const { _electron: electron } = require('playwright-core');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');
const { execFile } = require('node:child_process');
const { promisify } = require('node:util');

const ROOT = path.resolve(__dirname, '..');
async function main() {
  const index = process.argv.indexOf('--executable');
  const executablePath = index === -1 ? require('electron') : path.resolve(process.argv[index + 1]);
  const base = fs.mkdtempSync(path.join(os.tmpdir(), 'xianyu-electron-check-'));
  const config = path.join(base, 'desktop-fixture.json');
  fs.writeFileSync(config, JSON.stringify({
    telegram_api_id: 12345, telegram_api_hash: 'a'.repeat(32), source_channel_url: '',
    upload_provider: 'local', telegram_access_mode: 'api', data_server_enabled: false,
    inbox_dir: path.join(base, 'inbox'), work_dir: path.join(base, 'work'),
    output_dir: path.join(base, 'output'), telegram_session: path.join(base, 'telegram.session'),
  }));
  const draftId = 'a'.repeat(24);
  const draftDir = path.join(base, 'output/.product-drafts');
  fs.mkdirSync(draftDir, { recursive: true });
  fs.writeFileSync(path.join(draftDir, 'records.json'), JSON.stringify([{
    id: draftId, task_id: 'b'.repeat(24), shop_name: '', filename: 'offline-fixture.zip',
    chat: '', message_id: 0, source_url: '', share_url: 'https://pan.quark.cn/s/offline-fixture',
    upload_remote_fid: '', title: 'Offline fixture', price: '9.90', stock: 1, category: 'Fixture',
    format: '', variant: '', description: 'Offline acceptance fixture', image_paths: [], image_indices: [],
    status: 'editing', error: '', remote_url: '', saved_at: '', confirmed_by: '', revision: 1,
    created_at: new Date().toISOString(), updated_at: new Date().toISOString(),
  }]));
  const env = { ...process.env, LOCALAPPDATA: path.join(base, 'local'), APPDATA: path.join(base, 'roaming') };
  delete env.ELECTRON_RUN_AS_NODE;
  let app, origin;
  try {
    const args = [...(index === -1 ? [__dirname] : []), '--config', config,
      '--desktop-data-dir', path.join(base, 'desktop-profile')];
    app = await electron.launch({ executablePath, cwd: ROOT, env, args, timeout: 60000 });
    const page = await app.firstWindow({ timeout: 60000 });
    page.setDefaultTimeout(10000);
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.waitForFunction(() => document.getElementById('save-config') &&
      !document.getElementById('save-config').disabled, { timeout: 30000 });
    origin = new URL(page.url()).origin;
    assert.equal(new URL(origin).hostname, '127.0.0.1');
    assert.equal(await page.evaluate(() => typeof require), 'undefined');
    assert.equal(await page.evaluate(() => typeof process), 'undefined');
    assert.equal(await app.evaluate(({ BrowserWindow }) => {
      const preferences = BrowserWindow.getAllWindows()[0].webContents.getLastWebPreferences();
      return preferences.contextIsolation && preferences.sandbox && !preferences.nodeIntegration;
    }), true);
    await page.goto(origin + '/?view=settings');
    const updateOpened = app.waitForEvent('window');
    await page.locator('#desktop-updates').click();
    const updatePage = await updateOpened;
    await updatePage.locator('#status').waitFor();
    assert.equal(await updatePage.evaluate(() => typeof require), 'undefined');
    assert.equal(await updatePage.evaluate(() => typeof process), 'undefined');
    await updatePage.close();
    await page.locator('#recent_message_limit').fill('17');
    await page.locator('#save-config').click();
    await page.waitForFunction(() => document.getElementById('config-dirty').textContent === '');
    assert.equal(JSON.parse(fs.readFileSync(config)).recent_message_limit, 17);
    const result = await page.evaluate(async () => {
      const response = await fetch('/api/workbench');
      return response.json();
    });
    assert.equal(result.running, false);
    assert.equal(result.tasks.length, 0);
    const exported = path.join(base, 'diagnostics.zip');
    await app.evaluate(({ BrowserWindow }, directory) => {
      BrowserWindow.getAllWindows()[0].webContents.session.on('will-download', (_event, item) => {
        item.setSavePath(directory + '/' +
          (item.getURL().includes('/product-drafts/') ? 'product-draft.zip' : 'diagnostics.zip'));
      });
    }, base);
    await page.goto(origin + '/?view=history');
    await page.locator('#export-download-diagnostics').click();
    await page.waitForFunction(() => document.getElementById('export-download-diagnostics').disabled === false);
    for (let count = 0; count < 100 && !fs.existsSync(exported); count++) {
      await new Promise(resolve => setTimeout(resolve, 50));
    }
    assert.equal(fs.existsSync(exported), true, 'Diagnostic download was blocked');
    assert.equal(fs.readFileSync(exported).subarray(0, 2).toString(), 'PK');
    await page.goto(origin + '/?view=drafts');
    await page.locator('#draft-export').waitFor({ state: 'visible' });
    const draftExport = path.join(base, 'product-draft.zip');
    await page.locator('#draft-export').click();
    for (let count = 0; count < 100 && !fs.existsSync(draftExport); count++) {
      await new Promise(resolve => setTimeout(resolve, 50));
    }
    assert.equal(fs.existsSync(draftExport), true, 'Product export was blocked');
    assert.equal(fs.readFileSync(draftExport).subarray(0, 2).toString(), 'PK');
    assert.equal(page.url(), origin + '/?view=drafts');
    const copied = await app.evaluate(({ clipboard }) => clipboard.readText());
    try {
      await page.evaluate(() => navigator.clipboard.writeText('desktop-check'));
      assert.equal(await app.evaluate(({ clipboard }) => clipboard.readText()), 'desktop-check');
    } finally { await app.evaluate(({ clipboard }, original) => clipboard.writeText(original), copied); }
    await page.evaluate(() => window.open('file:///C:/Windows'));
    assert.equal(app.windows().length, 1);
    await app.evaluate(({ BrowserWindow, dialog }) => {
      dialog.showMessageBox = async () => ({ response: 0 });
      BrowserWindow.getAllWindows()[0].close();
    });
    await page.waitForTimeout(100);
    assert.equal(app.windows().length, 1);
    await promisify(execFile)(executablePath, args, { cwd: ROOT, env, windowsHide: true, timeout: 10000 });
    assert.equal(app.windows().length, 1);
    await page.goto(origin + '/?view=settings');
    await page.locator('#save-config').waitFor();
    const shots = path.join(ROOT, 'tests/artifacts');
    fs.mkdirSync(shots, { recursive: true });
    await page.screenshot({ path: path.join(shots, 'electron-desktop-settings.png') });
    const added = await page.evaluate(async () => {
      const statuses = [];
      for (const [name, slug] of [['First channel', 'desktop_fixture_one'], ['Second channel', 'desktop_fixture_two']]) {
        const response = await fetch('/api/channels', { method: 'POST',
          headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name, url: 'https://t.me/' + slug }) });
        statuses.push(response.status);
      }
      return statuses;
    });
    assert.deepEqual(added, [200, 200]);
    await page.goto(origin + '/?view=messages');
    await page.locator('.heading #channel-select:enabled').waitFor();
    await page.locator('#channel-select').click();
    await page.locator('#channel-options [data-channel-key="desktop_fixture_one"]').click();
    await page.waitForFunction(() => document.getElementById('channel-selected-title').textContent === 'First channel');
    await page.locator('#channel-select:enabled').waitFor();
    await page.locator('#channel-select').click();
    await page.locator('#channel-picker-search').fill('Second');
    await page.keyboard.press('Enter');
    await page.waitForFunction(() => document.getElementById('channel-selected-title').textContent === 'Second channel');
    assert.equal(await page.locator('#channel-open-current').getAttribute('href'), 'https://t.me/desktop_fixture_two');
    assert.equal(await page.locator('#channel-source-actions').evaluate(
      element => element.previousElementSibling.id), 'scan-channel');
    assert.equal(await page.locator('#channel-remove-current').isDisabled(), true);
    await page.locator('#channel-edit-current:enabled').click();
    await page.locator('#channel-editor-name').fill('Desktop channel renamed');
    await page.locator('#channel-editor-save').click();
    await page.waitForFunction(() => document.getElementById('channel-selected-title').textContent === 'Desktop channel renamed');
    await page.waitForFunction(() => document.activeElement.id === 'channel-edit-current');
    assert.equal(JSON.parse(fs.readFileSync(config)).source_channel_url, 'https://t.me/desktop_fixture_two');
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
    await page.screenshot({ path: path.join(shots, 'electron-desktop-workbench.png') });
    assert.deepEqual(errors, []);
    // Exercise the same close flow as the title bar, accepting the native confirmation.
    await app.evaluate(({ BrowserWindow, dialog }) => {
      dialog.showMessageBox = async () => ({ response: 1 });
      BrowserWindow.getAllWindows()[0].close();
    });
    await Promise.race([app.waitForEvent('close'),
      new Promise((_, reject) => { const timer = setTimeout(() => reject(new Error('Desktop did not exit')), 45000); timer.unref(); })]);
    await assert.rejects(fetch(origin + '/api/config', { signal: AbortSignal.timeout(1500) }));
    console.log('PASS: Electron window, isolated renderer, config save, channel dropdown/search/switch/edit, adjacent actions, diagnostic/product exports, clipboard, links, single instance, cancel/confirm exit and backend cleanup');
  } finally {
    if (app) {
      await app.evaluate(({ dialog }) => { dialog.showMessageBox = async () => ({ response: 1 }); }).catch(() => {});
      await app.close().catch(() => {});
    }
    fs.rmSync(base, { recursive: true, force: true });
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
