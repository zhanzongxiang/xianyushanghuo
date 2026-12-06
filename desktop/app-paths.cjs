const fs = require('node:fs');
const path = require('node:path');
const { randomBytes } = require('node:crypto');
const { TextDecoder } = require('node:util');
const { execFileSync } = require('node:child_process');

const PATH_FIELDS = [
  'inbox_dir', 'work_dir', 'output_dir', 'telegram_session',
  'telegram_browser_profile', 'quark_browser_profile', 'qianniu_browser_profile',
];
const MAX_CONFIG_BYTES = 4 * 1024 * 1024;

function pathString(value, label) {
  if (typeof value !== 'string' || !value.trim() || /[\x00-\x1f\x7f]/.test(value)) {
    throw new TypeError(label + ' must be a non-empty filesystem path');
  }
  if (/^[a-z][a-z0-9+.-]*:/i.test(value) && !/^[a-z]:[\\/]/i.test(value)) {
    throw new TypeError(label + ' must be a filesystem path, not a URL or drive-relative path');
  }
  if (process.platform === 'win32' && (/^[\\/]{2}[?.][\\/]/.test(value)
    || value.slice(path.parse(value).root.length).includes(':'))) {
    throw new TypeError(label + ' must not use a device path or alternate data stream');
  }
  return value;
}

function jsonPath(base, value, label) {
  const result = path.resolve(base, pathString(value, label));
  if (path.extname(result).toLowerCase() !== '.json') {
    throw new TypeError(label + ' must be a JSON file');
  }
  return result;
}

function directoryParts(directory) {
  const parts = [];
  for (let current = directory; ; current = path.dirname(current)) {
    parts.unshift(current);
    if (path.dirname(current) === current) return parts;
  }
}

function lstatUnlinked(filename) {
  try { return fs.lstatSync(filename); } catch (error) {
    if (error.code !== 'ENOENT') throw error;
    let entries;
    try { entries = fs.readdirSync(path.dirname(filename), { withFileTypes: true }); } catch (failure) {
      if (failure.code !== 'ENOENT') throw failure;
    }
    // Windows can report ENOENT for a dangling reparse point, including one made via an 8.3 path.
    const basename = path.basename(filename);
    const entry = entries?.find(item => process.platform === 'win32'
      ? item.name.toLowerCase() === basename.toLowerCase() : item.name === basename);
    if (entry?.isSymbolicLink()) {
      throw new Error('Configuration must use regular JSON files and real directories, not links or inaccessible entries');
    }
    // A concurrent startup may have created a real directory or published the config since lstat.
    if (entry) return fs.lstatSync(filename);
    throw error;
  }
}

function checkDirectory(directory, create = false) {
  for (const current of directoryParts(directory)) {
    let info;
    try { info = lstatUnlinked(current); } catch (error) {
      if (error.code !== 'ENOENT' || !create) throw error;
      try { fs.mkdirSync(current, { mode: 0o700 }); } catch (failure) {
        if (failure.code !== 'EEXIST') throw failure;
      }
      info = lstatUnlinked(current);
    }
    if (info.isSymbolicLink() || !info.isDirectory()) {
      throw new Error('Configuration directories must be real directories, not links');
    }
  }
}

function configInfo(filename) {
  checkDirectory(path.dirname(filename));
  const info = lstatUnlinked(filename);
  if (info.isSymbolicLink() || !info.isFile() || info.size > MAX_CONFIG_BYTES) {
    throw new Error('Configuration must be a regular JSON file of at most 4 MiB');
  }
  return info;
}

function validateObject(value) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) {
    throw new Error('Configuration must contain a JSON object');
  }
  // Keep unknown configuration fields, but never pass prototype keys to later merges.
  const pending = [value];
  while (pending.length) {
    for (const [key, child] of Object.entries(pending.pop())) {
      if (['__proto__', 'prototype', 'constructor'].includes(key)) {
        throw new Error('Configuration contains an unsafe object key');
      }
      if (child && typeof child === 'object') pending.push(child);
    }
  }
  for (const field of PATH_FIELDS) {
    if (Object.hasOwn(value, field)) pathString(value[field], field);
  }
  return value;
}

function readSnapshot(filename) {
  const before = configInfo(filename);
  const fd = fs.openSync(filename, fs.constants.O_RDONLY | (fs.constants.O_NOFOLLOW || 0));
  try {
    const opened = fs.fstatSync(fd);
    const after = configInfo(filename);
    if (!opened.isFile() || before.dev !== opened.dev || before.ino !== opened.ino
      || after.dev !== opened.dev || after.ino !== opened.ino) {
      throw new Error('Configuration changed while being opened');
    }
    const contents = fs.readFileSync(fd);
    if (contents.length > MAX_CONFIG_BYTES) throw new Error('Configuration exceeds 4 MiB');
    let value;
    try { value = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(contents)); } catch {
      throw new Error('Configuration must contain valid UTF-8 JSON');
    }
    return { value: validateObject(value), contents };
  } finally { fs.closeSync(fd); }
}

function readConfig(filename) { return readSnapshot(filename).value; }

function cleanExample(value) {
  for (const field of ['telegram_api_hash', 'quark_cookie', 'data_server_db_password',
    'data_server_token', 'browser_executable_path']) {
    if (Object.hasOwn(value, field) && value[field] !== '') {
      throw new Error('Example configuration must have empty credentials and local browser path');
    }
  }
  if ((Object.hasOwn(value, 'telegram_api_id') && value.telegram_api_id !== 0)
    || (Object.hasOwn(value, 'data_server_enabled') && value.data_server_enabled !== false)) {
    throw new Error('Example configuration must have empty credentials and cloud synchronization disabled');
  }
}

function restrictFile(filename) {
  if (process.platform !== 'win32') return;
  // Node's mode bits do not remove inherited Windows ACLs. Restrict before writing secrets.
  const script = "$ErrorActionPreference = 'Stop'; $filename = $env:XIANYU_PRIVATE_CONFIG_PATH; "
    + '$sid = [System.Security.Principal.WindowsIdentity]::GetCurrent().User; '
    + '$acl = [System.Security.AccessControl.FileSecurity]::new(); '
    + '$acl.SetOwner($sid); $acl.SetAccessRuleProtection($true, $false); '
    + '$rule = [System.Security.AccessControl.FileSystemAccessRule]::new($sid, "FullControl", "Allow"); '
    + '$acl.AddAccessRule($rule); [System.IO.File]::SetAccessControl($filename, $acl);';
  try {
    execFileSync(path.join(process.env.SystemRoot || 'C:\\Windows', 'System32/WindowsPowerShell/v1.0/powershell.exe'),
      ['-NoProfile', '-NonInteractive', '-Command', script],
      { env: { ...process.env, XIANYU_PRIVATE_CONFIG_PATH: filename }, windowsHide: true,
        timeout: 15000, stdio: ['pipe', 'pipe', 'pipe'] });
  } catch {
    throw new Error('Unable to restrict configuration file access to the current user');
  }
}

function writeTemporary(target, contents, restricted = false) {
  if (Buffer.byteLength(contents, 'utf8') > MAX_CONFIG_BYTES) throw new Error('Configuration exceeds 4 MiB');
  const parent = path.dirname(target);
  checkDirectory(parent, true);
  const temporary = path.join(parent, '.' + path.basename(target) + '.' + randomBytes(16).toString('hex') + '.tmp');
  let fd, temporaryOwned = false;
  try {
    fd = fs.openSync(temporary, 'wx', 0o600);
    temporaryOwned = true;
    if (restricted) restrictFile(temporary);
    fs.writeFileSync(fd, contents, 'utf8');
    fs.fsyncSync(fd);
    fs.closeSync(fd);
    fd = undefined;
    temporaryOwned = false;
    return temporary;
  } finally {
    if (fd !== undefined) fs.closeSync(fd);
    if (temporaryOwned) {
      try { fs.unlinkSync(temporary); } catch (error) {
        if (error.code !== 'ENOENT') throw error;
      }
    }
  }
}

function createExclusive(target, contents, restricted = false) {
  const temporary = writeTemporary(target, contents, restricted);
  try {
    checkDirectory(path.dirname(target));
    // A hard link publishes complete bytes atomically and cannot replace another startup's file.
    try { fs.linkSync(temporary, target); } catch (error) {
      if (error.code !== 'EEXIST') throw error;
    }
    readConfig(target);
  } finally { fs.unlinkSync(temporary); }
}

function cloudMigration(value) {
  const backend = value.data_server_backend ?? 'auto';
  const effectiveBackend = backend === 'auto' ? (value.data_server_url ? 'http' : 'postgresql') : backend;
  const projectAccount = (value.data_server_db_name ?? 'xianyu') === 'xianyu'
    && (value.data_server_db_user ?? 'xianyu_app') === 'xianyu_app';
  const projectDatabase = projectAccount && ((effectiveBackend === 'postgresql'
    && value.data_server_db_host === '47.113.126.29' && value.data_server_db_port === 5432)
    || (effectiveBackend === 'mysql'
      && value.data_server_db_host === '127.0.0.1' && value.data_server_db_port === 13306));
  if (!projectDatabase) return null;
  return { ...value, data_server_backend: 'http', data_server_url: 'https://47.113.126.29',
    data_server_enabled: false, data_server_db_password: '' };
}

function backupConfiguration(directory, contents) {
  const backup = path.join(directory, 'test.before-v62.' + randomBytes(16).toString('hex') + '.local.json');
  createExclusive(backup, contents, true);
}

function migrateInstalledConfiguration(target) {
  const original = readSnapshot(target);
  const migrated = cloudMigration(original.value);
  if (!migrated) return;
  backupConfiguration(path.dirname(target), original.contents);
  const temporary = writeTemporary(target, JSON.stringify(migrated, null, 2) + '\n', true);
  try {
    if (!readSnapshot(target).contents.equals(original.contents)) {
      throw new Error('Configuration changed during cloud migration; restart to retry');
    }
    fs.renameSync(temporary, target);
  } finally {
    try { fs.unlinkSync(temporary); } catch (error) {
      if (error.code !== 'ENOENT') throw error;
    }
  }
}

/** Keep explicit configs untouched; initialize user data and migrate the project's old DB defaults. */
function prepareData({ base, userData, example, explicitConfig, legacyConfig }) {
  const root = path.resolve(pathString(base, 'base'));
  if (explicitConfig !== undefined && explicitConfig !== null && explicitConfig !== '') {
    return path.resolve(root, pathString(explicitConfig, 'explicitConfig'));
  }
  const directory = path.resolve(root, pathString(userData, 'userData'));
  const target = path.join(directory, 'test.local.json');
  try {
    configInfo(target);
  } catch (error) {
    if (error.code !== 'ENOENT') throw error;
    const migrating = legacyConfig !== undefined && legacyConfig !== null && legacyConfig !== '';
    const source = jsonPath(root, migrating ? legacyConfig : example, migrating ? 'legacyConfig' : 'example');
    const { value, contents } = readSnapshot(source);
    if (!migrating) cleanExample(value);
    const sourceDirectory = path.dirname(source);
    const origin = migrating
      ? (path.basename(sourceDirectory) === 'config' ? path.dirname(sourceDirectory) : sourceDirectory)
      : directory;
    for (const field of PATH_FIELDS) {
      if (!Object.hasOwn(value, field)) continue;
      const resolved = path.resolve(origin, value[field]);
      const defaultPath = field === 'telegram_session' ? 'sample_data/telegram.session'
        : field === 'telegram_browser_profile' ? 'sample_data/telegram_browser_profile' : '';
      const previousDefault = defaultPath && path.resolve(origin, defaultPath);
      const isDefault = previousDefault && (process.platform === 'win32'
        ? resolved.toLowerCase() === previousDefault.toLowerCase() : resolved === previousDefault);
      if (migrating && isDefault && process.env.LOCALAPPDATA) {
        const localAppData = pathString(process.env.LOCALAPPDATA, 'LOCALAPPDATA');
        if (!path.isAbsolute(localAppData)) throw new Error('LOCALAPPDATA must be absolute');
        value[field] = path.join(localAppData, 'XianYuMaterialPipeline', field === 'telegram_session'
          ? 'telegram_api.session' : 'telegram_browser_profile');
        continue;
      }
      if (path.isAbsolute(value[field])) continue;
      if (!migrating && field === 'telegram_session'
        && path.normalize(value[field]) === path.join('sample_data', 'telegram.session')) continue;
      value[field] = resolved;
    }
    const cloud = cloudMigration(value);
    if (migrating && cloud) backupConfiguration(directory, contents);
    createExclusive(target, JSON.stringify(cloud || value, null, 2) + '\n', migrating && !!cloud);
    migrateInstalledConfiguration(target);
    return target;
  }
  migrateInstalledConfiguration(target);
  return target;
}

module.exports = { prepareData };
