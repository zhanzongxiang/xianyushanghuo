const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { spawn } = require('node:child_process');
const { prepareData } = require('../app-paths.cjs');

const FIELDS = ['inbox_dir', 'work_dir', 'output_dir', 'telegram_session',
  'telegram_browser_profile', 'quark_browser_profile', 'qianniu_browser_profile'];

function fixture(t) {
  const root = fs.mkdtempSync(path.join(fs.realpathSync.native(os.tmpdir()), 'xianyu-app-paths-'));
  t.after(() => fs.rmSync(root, { recursive: true, force: true, maxRetries: 3, retryDelay: 20 }));
  const base = path.join(root, 'application');
  const userData = path.join(root, 'user-data');
  fs.mkdirSync(base);
  const example = path.join(base, 'test.example.json');
  const sample = {
    ...Object.fromEntries(FIELDS.map(field => [field, 'sample_data/' + field])),
    telegram_session: 'sample_data/telegram.session',
    telegram_api_id: 0, telegram_api_hash: '', quark_cookie: '',
    data_server_enabled: false, data_server_db_password: '', data_server_token: '',
    browser_executable_path: '', source_channel_url: 'https://t.me/example',
  };
  fs.writeFileSync(example, JSON.stringify(sample));
  return { root, base, userData, example, sample };
}

function read(filename) { return JSON.parse(fs.readFileSync(filename, 'utf8')); }

function localAppData(t, value) {
  const previous = process.env.LOCALAPPDATA;
  if (value === undefined) delete process.env.LOCALAPPDATA;
  else process.env.LOCALAPPDATA = value;
  t.after(() => {
    if (previous === undefined) delete process.env.LOCALAPPDATA;
    else process.env.LOCALAPPDATA = previous;
  });
}

test('fresh installs resolve data paths under userData and preserve the fixed session migration', t => {
  const options = fixture(t);
  const original = fs.readFileSync(options.example);
  const target = prepareData(options);
  assert.equal(target, path.join(options.userData, 'test.local.json'));
  const config = read(target);
  for (const field of FIELDS) {
    assert.equal(config[field], field === 'telegram_session' ? 'sample_data/telegram.session'
      : path.resolve(options.userData, options.sample[field]));
  }
  assert.equal(config.telegram_api_hash, '');
  assert.equal(config.source_channel_url, options.sample.source_channel_url);
  assert.deepEqual(fs.readFileSync(options.example), original);
  assert.deepEqual(fs.readdirSync(options.userData), ['test.local.json']);
  assert.deepEqual(fs.readdirSync(options.base), ['test.example.json']);
});

test('fresh custom session paths are resolved under userData; absolute paths stay unchanged', t => {
  const options = fixture(t);
  options.sample.telegram_session = 'accounts/custom.session';
  options.sample.inbox_dir = path.join(options.root, 'external-downloads');
  fs.writeFileSync(options.example, JSON.stringify(options.sample));
  const config = read(prepareData(options));
  assert.equal(config.telegram_session, path.join(options.userData, 'accounts/custom.session'));
  assert.equal(config.inbox_dir, options.sample.inbox_dir);
  assert.equal(fs.existsSync(config.inbox_dir), false);
});

for (const inConfigDirectory of [false, true]) {
  test('explicit legacy migration resolves paths from ' + (inConfigDirectory ? 'the project root' : 'the config parent'), t => {
    const options = fixture(t);
    localAppData(t, undefined);
    const legacyRoot = path.join(options.root, 'legacy');
    const parent = inConfigDirectory ? path.join(legacyRoot, 'config') : legacyRoot;
    fs.mkdirSync(parent, { recursive: true });
    const legacyConfig = path.join(parent, 'test.local.json');
    const absolute = path.join(options.root, 'existing-work');
    const previous = { ...options.sample, work_dir: absolute, telegram_api_id: 123,
      telegram_api_hash: 'fixture-hash', quark_cookie: 'fixture-cookie',
      new_setting: { keep: ['existing-value'] } };
    fs.writeFileSync(legacyConfig, JSON.stringify(previous, null, 4));
    const original = fs.readFileSync(legacyConfig);
    const oldData = path.resolve(legacyRoot, previous.inbox_dir);
    fs.mkdirSync(oldData, { recursive: true });
    fs.writeFileSync(path.join(oldData, 'resource.rar'), 'fixture-only');
    const config = read(prepareData({ ...options, legacyConfig }));
    for (const field of FIELDS) {
      assert.equal(config[field], field === 'work_dir' ? absolute : path.resolve(legacyRoot, previous[field]));
    }
    assert.equal(config.telegram_api_hash, 'fixture-hash');
    assert.equal(config.quark_cookie, 'fixture-cookie');
    assert.deepEqual(config.new_setting, previous.new_setting);
    assert.deepEqual(fs.readFileSync(legacyConfig), original);
    assert.equal(fs.readFileSync(path.join(oldData, 'resource.rar'), 'utf8'), 'fixture-only');
    assert.deepEqual(fs.readdirSync(options.userData), ['test.local.json']);
  });
}

for (const absoluteDefaults of [false, true]) {
  test('migration preserves the old fixed account locations for ' + (absoluteDefaults ? 'absolute' : 'relative') + ' defaults', t => {
    const options = fixture(t);
    const local = path.join(options.root, 'local-app-data');
    localAppData(t, local);
    const parent = path.join(options.base, 'config');
    fs.mkdirSync(parent);
    const legacyConfig = path.join(parent, 'test.local.json');
    const old = { ...options.sample, telegram_api_id: 123, telegram_api_hash: 'fixture-hash' };
    if (absoluteDefaults) {
      old.telegram_session = path.resolve(options.base, 'sample_data/telegram.session');
      old.telegram_browser_profile = path.resolve(options.base, 'sample_data/telegram_browser_profile');
    }
    fs.writeFileSync(legacyConfig, JSON.stringify(old));
    const config = read(prepareData({ ...options, legacyConfig }));
    assert.equal(config.telegram_session, path.join(local, 'XianYuMaterialPipeline/telegram_api.session'));
    assert.equal(config.telegram_browser_profile, path.join(local, 'XianYuMaterialPipeline/telegram_browser_profile'));
    assert.equal(config.quark_browser_profile, path.resolve(options.base, old.quark_browser_profile));
    assert.equal(config.qianniu_browser_profile, path.resolve(options.base, old.qianniu_browser_profile));
    assert.deepEqual(read(legacyConfig), old);
    assert.equal(fs.existsSync(local), false);
  });
}

test('migration keeps custom account paths even when LOCALAPPDATA is available', t => {
  const options = fixture(t);
  localAppData(t, path.join(options.root, 'local-app-data'));
  const legacyConfig = path.join(options.base, 'legacy.json');
  const old = { ...options.sample, telegram_session: 'accounts/specific.session',
    telegram_browser_profile: path.join(options.root, 'custom-profile') };
  fs.writeFileSync(legacyConfig, JSON.stringify(old));
  const config = read(prepareData({ ...options, legacyConfig }));
  assert.equal(config.telegram_session, path.join(options.base, 'accounts/specific.session'));
  assert.equal(config.telegram_browser_profile, old.telegram_browser_profile);
  assert.deepEqual(read(legacyConfig), old);
});

test('migration preserves absolute paths and resolves parent references without copying data', t => {
  const options = fixture(t);
  const legacyConfig = path.join(options.base, 'legacy.json');
  const previous = Object.fromEntries(FIELDS.map(field => [field, path.join(options.root, field)]));
  previous.inbox_dir = '../old-downloads';
  fs.writeFileSync(legacyConfig, JSON.stringify(previous));
  const config = read(prepareData({ ...options, legacyConfig, example: 'missing.json' }));
  assert.deepEqual(config, { ...previous, inbox_dir: path.join(options.root, 'old-downloads') });
  assert.equal(fs.existsSync(path.join(options.root, 'old-downloads')), false);
});

test('implicit legacy files are never probed or imported', t => {
  const options = fixture(t);
  fs.mkdirSync(path.join(options.base, 'config'));
  fs.writeFileSync(path.join(options.base, 'config/test.local.json'), 'invalid private file');
  fs.writeFileSync(path.join(options.base, 'test.local.json'), '{"telegram_api_hash":"PRIVATE"}');
  assert.equal(read(prepareData(options)).telegram_api_hash, '');
});

test('explicit configs only resolve a path and never read, create, or rewrite any file', t => {
  const options = fixture(t);
  const explicitConfig = path.join(options.base, 'custom.json');
  fs.writeFileSync(explicitConfig, 'invalid JSON remains untouched');
  const original = fs.readFileSync(explicitConfig);
  assert.equal(prepareData({ ...options, explicitConfig: './custom.json',
    example: 'missing.json', legacyConfig: 'missing-legacy.json', userData: null }), explicitConfig);
  assert.deepEqual(fs.readFileSync(explicitConfig), original);
  const missing = path.join(options.base, 'not-created.json');
  assert.equal(prepareData({ ...options, explicitConfig: missing }), missing);
  assert.equal(fs.existsSync(missing), false);
  assert.equal(fs.existsSync(options.userData), false);
});

test('an existing user configuration wins and is left byte-for-byte unchanged', t => {
  const options = fixture(t);
  fs.mkdirSync(options.userData);
  const target = path.join(options.userData, 'test.local.json');
  const contents = '{ "telegram_api_hash": "SAVED", "inbox_dir": "kept-relative" }\n';
  fs.writeFileSync(target, contents);
  assert.equal(prepareData({ ...options, example: 'missing.json', legacyConfig: 'missing.json' }), target);
  assert.equal(fs.readFileSync(target, 'utf8'), contents);
});

for (const source of ['example', 'legacy', 'existing']) {
  for (const contents of ['not JSON: PRIVATE', 'null', '[]', '{"inbox_dir":17}',
    '{"output_dir":""}', '{"telegram_session":"bad\\u0000path"}',
    '{"__proto__":{"polluted":true}}', '{"extra":{"constructor":{}}}']) {
    test(source + ' invalid content is rejected without replacing any configuration: ' + contents.slice(0, 24), t => {
      const options = fixture(t);
      let filename = options.example;
      if (source === 'legacy') {
        filename = path.join(options.base, 'legacy.json');
        options.legacyConfig = filename;
      } else if (source === 'existing') {
        fs.mkdirSync(options.userData);
        filename = path.join(options.userData, 'test.local.json');
      }
      fs.writeFileSync(filename, contents);
      assert.throws(() => prepareData(options), error => !error.message.includes('PRIVATE'));
      assert.equal(fs.readFileSync(filename, 'utf8'), contents);
      assert.deepEqual(fs.existsSync(options.userData) ? fs.readdirSync(options.userData) : [],
        source === 'existing' ? ['test.local.json'] : []);
      assert.equal({}.polluted, undefined);
    });
  }
}

for (const field of ['telegram_api_id', 'telegram_api_hash', 'quark_cookie',
  'data_server_enabled', 'data_server_db_password', 'data_server_token', 'browser_executable_path']) {
  test('fresh example rejects populated local or account field ' + field, t => {
    const options = fixture(t);
    options.sample[field] = field === 'telegram_api_id' ? 123
      : field === 'data_server_enabled' ? true : 'PRIVATE';
    fs.writeFileSync(options.example, JSON.stringify(options.sample));
    assert.throws(() => prepareData(options), /empty credentials/);
    assert.equal(fs.existsSync(options.userData), false);
  });
}

test('source paths must be JSON and are parsed as data without executing JavaScript', t => {
  const options = fixture(t);
  const dangerous = path.join(options.base, 'config.cjs');
  fs.writeFileSync(dangerous, 'throw new Error("executed-module");');
  assert.throws(() => prepareData({ ...options, legacyConfig: dangerous }), /JSON file/);
  assert.equal(require.cache[dangerous], undefined);
  assert.equal(fs.existsSync(options.userData), false);
});

test('relative option paths use base; path types, URLs and control characters are rejected', t => {
  const options = fixture(t);
  const target = prepareData({ ...options, userData: '../relative-user', example: 'test.example.json' });
  assert.equal(target, path.join(options.root, 'relative-user/test.local.json'));
  for (const value of [17, {}, ' ', 'bad\u0000path', 'https://example.com/config.json', 'C:relative.json']) {
    assert.throws(() => prepareData({ ...options, userData: value }));
    assert.throws(() => prepareData({ ...options, explicitConfig: value }));
  }
});

test('invalid UTF-8, oversized files, and directory sources are rejected without writes', t => {
  const options = fixture(t);
  fs.writeFileSync(options.example, Buffer.from([0x7b, 0x22, 0x61, 0x22, 0x3a, 0x22, 0xff, 0x22, 0x7d]));
  assert.throws(() => prepareData(options), /valid UTF-8 JSON/);
  fs.writeFileSync(options.example, Buffer.alloc(4 * 1024 * 1024 + 1, 32));
  assert.throws(() => prepareData(options), /4 MiB/);
  fs.unlinkSync(options.example);
  fs.mkdirSync(options.example);
  assert.throws(() => prepareData(options), /regular JSON file/);
  assert.equal(fs.existsSync(options.userData), false);
});

function directoryLink(target, link) { fs.symlinkSync(target, link, process.platform === 'win32' ? 'junction' : 'dir'); }

test('linked source and target directories are rejected without touching their contents', t => {
  const options = fixture(t);
  const linkedSource = path.join(options.root, 'linked-source');
  directoryLink(options.base, linkedSource);
  try {
    assert.throws(() => prepareData({ ...options, example: path.join(linkedSource, 'test.example.json') }), /not links/);
    assert.throws(() => prepareData({ ...options, legacyConfig: path.join(linkedSource, 'test.example.json') }), /not links/);
    directoryLink(options.base, options.userData);
    try {
      assert.throws(() => prepareData(options), /not links/);
      assert.equal(fs.existsSync(path.join(options.base, 'test.local.json')), false);
      assert.deepEqual(fs.readdirSync(options.base), ['test.example.json']);
    } finally { fs.unlinkSync(options.userData); }
  } finally { fs.unlinkSync(linkedSource); }
});

test('linked files, including broken destination links, are never followed or replaced', t => {
  const options = fixture(t);
  const original = fs.readFileSync(options.example);
  const linked = path.join(options.base, 'linked.json');
  try { fs.symlinkSync(options.example, linked, 'file'); } catch (error) {
    if (error.code !== 'EPERM' && error.code !== 'EACCES') throw error;
    t.skip('Creating file symlinks requires Windows developer mode or symlink permission');
    return;
  }
  assert.throws(() => prepareData({ ...options, example: linked }), /regular JSON file/);
  assert.throws(() => prepareData({ ...options, legacyConfig: linked }), /regular JSON file/);
  fs.mkdirSync(options.userData);
  const target = path.join(options.userData, 'test.local.json');
  const missing = path.join(options.root, 'missing.json');
  fs.symlinkSync(missing, target, 'file');
  try {
    assert.throws(() => prepareData(options), /regular JSON file/);
    assert.equal(fs.readdirSync(options.userData, { withFileTypes: true })[0].isSymbolicLink(), true);
    assert.deepEqual(fs.readFileSync(options.example), original);
  } finally {
    // Some Windows reparse points need their referent restored before unlink can remove the link.
    fs.writeFileSync(missing, '{}', { flag: 'wx' });
    fs.unlinkSync(target);
  }
});

test('a publish failure removes temporary bytes and leaves the legacy configuration intact', t => {
  const options = fixture(t);
  const original = fs.readFileSync(options.example);
  const link = fs.linkSync;
  try {
    fs.linkSync = () => { throw Object.assign(new Error('fixture publication failure'), { code: 'EACCES' }); };
    assert.throws(() => prepareData({ ...options, legacyConfig: options.example }), /fixture publication failure/);
  } finally { fs.linkSync = link; }
  assert.deepEqual(fs.readFileSync(options.example), original);
  assert.deepEqual(fs.readdirSync(options.userData), []);
});

test('another startup winning publication is preserved, even when its JSON is invalid', t => {
  const options = fixture(t);
  const link = fs.linkSync;
  const target = path.join(options.userData, 'test.local.json');
  try {
    fs.linkSync = (_source, destination) => {
      fs.writeFileSync(destination, 'invalid winning file', { flag: 'wx' });
      throw Object.assign(new Error('already exists'), { code: 'EEXIST' });
    };
    assert.throws(() => prepareData(options), /valid UTF-8 JSON/);
  } finally { fs.linkSync = link; }
  assert.equal(fs.readFileSync(target, 'utf8'), 'invalid winning file');
  assert.deepEqual(fs.readdirSync(options.userData), ['test.local.json']);
});

test('concurrent processes publish exactly one complete configuration and leave no temporary files', async t => {
  const options = fixture(t);
  const helper = require.resolve('../app-paths.cjs');
  const jobs = [];
  const configurations = [];
  for (let i = 0; i < 8; i++) {
    const legacyConfig = path.join(options.base, 'legacy-' + i + '.json');
    const value = { ...options.sample, telegram_api_id: i + 1, telegram_api_hash: 'account-' + i,
      quark_cookie: 'cookie-' + i, inbox_dir: 'inbox-' + i };
    fs.writeFileSync(legacyConfig, JSON.stringify(value));
    configurations.push(value);
    const script = 'const {prepareData}=require(process.argv[1]);'
      + 'process.stdin.once("data",()=>{try{process.stdout.write(prepareData(JSON.parse(process.argv[2])));}'
      + 'catch(error){process.stderr.write(error.message);process.exitCode=1;}});';
    const child = spawn(process.execPath, ['-e', script, helper, JSON.stringify({ ...options, legacyConfig })],
      { stdio: ['pipe', 'pipe', 'pipe'], windowsHide: true });
    t.after(() => { if (child.exitCode === null) child.kill(); });
    jobs.push({ child, result: new Promise((resolve, reject) => {
      let stdout = '', stderr = '';
      child.stdout.on('data', data => { stdout += data; });
      child.stderr.on('data', data => { stderr += data; });
      child.on('error', reject);
      child.on('close', code => code === 0 ? resolve(stdout) : reject(new Error(stderr || 'Child exited: ' + code)));
    }) });
  }
  for (const { child } of jobs) child.stdin.end('start');
  const results = await Promise.all(jobs.map(job => job.result));
  const target = path.join(options.userData, 'test.local.json');
  assert.deepEqual(results, Array(8).fill(target));
  const config = read(target);
  const winner = configurations.find(value => value.telegram_api_id === config.telegram_api_id);
  assert.ok(winner);
  assert.equal(config.telegram_api_hash, winner.telegram_api_hash);
  assert.equal(config.quark_cookie, winner.quark_cookie);
  assert.equal(config.inbox_dir, path.resolve(options.base, winner.inbox_dir));
  assert.deepEqual(fs.readdirSync(options.userData), ['test.local.json']);
  for (let i = 0; i < configurations.length; i++) {
    assert.deepEqual(read(path.join(options.base, 'legacy-' + i + '.json')), configurations[i]);
  }
});
