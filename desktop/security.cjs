const WORKBENCH_PATHS = new Set(['/', '/login']);

function workbenchURL(value, origin) {
  try {
    const url = new URL(value);
    return url.origin === origin && !url.username && !url.password && WORKBENCH_PATHS.has(url.pathname);
  } catch { return false; }
}

function externalURL(value) {
  try {
    const url = new URL(value);
    return ['https:', 'http:'].includes(url.protocol) && !url.username && !url.password
      && !['localhost', '127.0.0.1', '[::1]'].includes(url.hostname);
  } catch { return false; }
}

function downloadFilename(value, origin) {
  if (value.startsWith('blob:' + origin + '/')) return 'telegram-download-diagnostics.zip';
  try {
    const url = new URL(value);
    if (url.origin !== origin || url.username || url.password || url.search || url.hash) return '';
    if (url.pathname === '/api/download-diagnostics/export') return 'telegram-download-diagnostics.zip';
    if (/^\/api\/product-drafts\/[a-f0-9]{24}\/export$/.test(url.pathname)) return 'product-draft.zip';
  } catch {}
  return '';
}

module.exports = { workbenchURL, externalURL, downloadFilename };
