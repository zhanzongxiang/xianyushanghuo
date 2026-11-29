const { test } = require('node:test');
const assert = require('node:assert/strict');
const { workbenchURL, externalURL, downloadFilename } = require('../security.cjs');

test('window navigation is limited to the owned workbench', () => {
  const origin = 'http://127.0.0.1:12345';
  assert.equal(workbenchURL(origin + '/?view=settings', origin), true);
  assert.equal(workbenchURL(origin + '/login', origin), true);
  for (const value of ['file:///C:/Windows', 'javascript:alert(1)', origin + '/api/config',
    'http://127.0.0.1:12346/', 'https://example.com/', 'http://user@127.0.0.1:12345/']) {
    assert.equal(workbenchURL(value, origin), false, value);
  }
});

test('downloads allow the existing diagnostic and product exports', () => {
  const origin = 'http://127.0.0.1:12345';
  const draft = '/api/product-drafts/' + 'a'.repeat(24) + '/export';
  assert.equal(downloadFilename(origin + draft, origin), 'product-draft.zip');
  assert.equal(downloadFilename(origin + '/api/download-diagnostics/export', origin), 'telegram-download-diagnostics.zip');
  assert.equal(downloadFilename('blob:' + origin + '/fixture', origin), 'telegram-download-diagnostics.zip');
  for (const value of ['https://example.com' + draft, origin + '/api/config',
    origin + draft + '?other=1', origin + '/api/product-drafts/invalid/export',
    'blob:http://127.0.0.1:12346/fixture', 'file:///C:/Windows']) {
    assert.equal(downloadFilename(value, origin), '', value);
  }
});

test('external links never launch arbitrary protocols or local files', () => {
  assert.equal(externalURL('https://t.me/example/123'), true);
  assert.equal(externalURL('https://pan.quark.cn/s/example'), true);
  for (const value of ['file:///C:/Windows', 'javascript:alert(1)', 'cmd:calc',
    'https://user:secret@example.com/', 'http://127.0.0.1:12345/', 'http://localhost/', 'broken']) {
    assert.equal(externalURL(value), false, value);
  }
});
