const { test } = require('node:test');
const assert = require('node:assert/strict');
const { EventEmitter } = require('node:events');
const { Updates } = require('../updates.cjs');

function fixture(beforeInstall = async () => true) {
  const updater = new EventEmitter();
  updater.checkForUpdates = async () => updater.emit('update-available', { version: '0.62.0' });
  updater.downloadUpdate = async () => {
    updater.emit('download-progress', { percent: 41.5 });
    updater.emit('update-downloaded', { version: '0.62.0' });
  };
  updater.quitAndInstall = (...args) => { updater.installArgs = args; };
  return { updater, updates: new Updates(updater, { version: '0.61.0', enabled: true, beforeInstall }) };
}

test('checks, downloads real progress and installs only after backend preparation', async () => {
  let prepared = false;
  const { updater, updates } = fixture(async () => { prepared = true; return true; });
  assert.equal(updater.autoInstallOnAppQuit, false);
  assert.equal(updater.autoDownload, false);
  assert.equal(updater.allowDowngrade, false);
  const phases = [];
  updates.on('change', state => phases.push([state.phase, state.percent]));
  await updates.check();
  assert.equal(updates.status().nextVersion, '0.62.0');
  await updates.download();
  assert.ok(phases.some(([phase, percent]) => phase === 'downloading' && percent === 41.5));
  assert.equal(prepared, false);
  await updates.install();
  assert.equal(prepared, true);
  assert.deepEqual(updater.installArgs, [true, true]);
});

test('running tasks or unsaved settings defer installation, retry works', async () => {
  let busy = true;
  const { updater, updates } = fixture(async () => !busy);
  await updates.check(); await updates.download(); await updates.install();
  assert.equal(updater.installArgs, undefined);
  assert.equal(updates.status().phase, 'ready');
  assert.match(updates.status().error, /任务/);
  busy = false;
  await updates.install();
  assert.ok(updater.installArgs);
});

test('network failures are recoverable and never expose raw URLs or credentials', async () => {
  const { updater, updates } = fixture();
  updater.checkForUpdates = async () => { throw new Error('https://secret-token@host/'); };
  await updates.check();
  assert.equal(updates.status().phase, 'error');
  assert.ok(!JSON.stringify(updates.status()).includes('secret-token'));
  updater.checkForUpdates = async () => updater.emit('update-not-available');
  await updates.check();
  assert.equal(updates.status().phase, 'current');
});

test('duplicate actions and unsupported development updates do nothing', async () => {
  const { updater, updates } = fixture();
  await updates.install(); await updates.download();
  assert.equal(updater.installArgs, undefined);
  let release;
  let checks = 0;
  updater.checkForUpdates = () => { checks++; return new Promise(resolve => { release = resolve; }); };
  const first = updates.check();
  await updates.check();
  assert.equal(checks, 1);
  release(); await first;
  const disabled = new Updates(updater, { version: '0.61.0', enabled: false, beforeInstall: async () => true });
  await disabled.check();
  assert.equal(checks, 1);
});

test('installer launch failures trigger recovery after backend shutdown', async () => {
  for (const kind of ['throw', 'event']) {
    const { updater } = fixture();
    let recovered = false;
    const updates = new Updates(updater, { version: '0.61.0', enabled: true,
      beforeInstall: async () => true, installFailed: () => { recovered = true; } });
    updater.quitAndInstall = () => {
      if (kind === 'throw') throw new Error('launch failed');
      updater.emit('error', new Error('launch failed'));
    };
    await updates.check(); await updates.download(); await updates.install();
    assert.equal(recovered, true);
    assert.ok(['ready', 'error'].includes(updates.status().phase));
  }
});
