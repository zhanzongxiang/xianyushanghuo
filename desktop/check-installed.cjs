const { _electron: electron } = require('playwright-core');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');

async function main() {
  const executable = path.resolve(process.argv[2]);
  const base = path.resolve(process.argv[3]);
  const userData = path.join(base, 'local', 'XianYuMaterialDesktop');
  fs.mkdirSync(userData, { recursive: true });
  const config = path.join(userData, 'test.local.json');
  if (!fs.existsSync(config)) {
    fs.writeFileSync(config, JSON.stringify({ source_channel_url: 'https://t.me/offline_fixture', telegram_api_id: 12345, telegram_api_hash: 'a'.repeat(32),
      data_server_enabled: false, upload_provider: 'local', inbox_dir: path.join(base, 'inbox'),
      work_dir: path.join(base, 'work'), output_dir: path.join(base, 'output'),
      telegram_session: path.join(base, 'telegram.session'), recent_message_limit: 23 }));
  }
  const env = { ...process.env, LOCALAPPDATA: path.join(base, 'local'), APPDATA: path.join(base, 'roaming') };
  delete env.ELECTRON_RUN_AS_NODE;
  let app;
  try {
    app = await electron.launch({ executablePath: executable, cwd: path.dirname(executable), env,
      args: [], timeout: 60000 });
    const page = await app.firstWindow();
    page.on('dialog', dialog => void dialog.accept().catch(() => {}));
    page.setDefaultTimeout(10000);
    await page.waitForFunction(() => document.getElementById('save-config') && !document.getElementById('save-config').disabled);
    console.log('Installed window loaded');
    const origin = new URL(page.url()).origin;
    await page.goto(origin + '/?view=settings');
    assert.equal(await page.locator('#recent_message_limit').inputValue(), '23');
    assert.equal(fs.existsSync(path.join(path.dirname(executable), 'test.local.json')), false);
    assert.equal(fs.existsSync(path.join(path.dirname(executable), 'sample_data')), false);
    const opened = app.waitForEvent('window');
    await page.locator('#desktop-updates').click();
    const updates = await opened;
    console.log('Update window opened');
    await updates.locator('#check:enabled').waitFor();
    const current = await updates.evaluate(() => window.desktopUpdates.status());
    assert.equal(current.version, require('./package.json').version);
    if (process.argv.includes('--check-feed')) {
      await updates.locator('#check').click();
      await updates.waitForFunction(() => ['current', 'error'].includes(document.getElementById('status').textContent.includes('最新') ? 'current' : document.getElementById('error').textContent ? 'error' : 'checking'), null, { timeout: 60000 });
      const state = await updates.evaluate(() => window.desktopUpdates.status());
      assert.equal(state.phase, 'current', 'Published update feed must resolve to this release');
      console.log('PASS: installed client read published GitHub update feed and is current');
    }
    // No application code or credentials cross the renderer bridge.
    await assert.rejects(page.evaluate(() => window.desktopUpdates.status()));
    assert.equal(await updates.evaluate(() => typeof process), 'undefined');
    assert.equal(await updates.evaluate(() => typeof require), 'undefined');
    await updates.close();
    console.log('Checking persistent settings');
    const desired = process.argv.includes('--check-feed') ? '25' : '23';
    await page.locator('#recent_message_limit').fill(desired);
    await page.locator('#save-config').click();
    await page.waitForFunction(() => !document.getElementById('config-dirty').textContent, null, { timeout: 10000 });
    const confirmation = JSON.parse(fs.readFileSync(config, 'utf8'));
    assert.equal(confirmation.recent_message_limit, Number(desired));
    assert.equal(path.resolve(confirmation.inbox_dir), path.join(base, 'inbox'));
    assert.equal(fs.existsSync(path.join(path.dirname(executable), 'test.local.json')), false);
    const screenshots = path.join(__dirname, '../tests/artifacts');
    fs.mkdirSync(screenshots, { recursive: true });
    await page.screenshot({ path: path.join(screenshots, 'installed-desktop-settings.png') });
    console.log('PASS: installed application uses persistent user config, leaves installation files clean and opens isolated update window');
  } finally {
    if (app) {
      await app.evaluate(({ dialog }) => { dialog.showMessageBox = async () => ({ response: 1 }); }).catch(() => {});
      await app.close().catch(() => {});
    }
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
