(() => {
  const element = id => document.getElementById(id);
  const labels = {
    disabled: '当前运行方式不支持自动更新，请使用安装版。',
    idle: '可以检查是否有新版本。', checking: '正在检查新版本…',
    current: '当前已是最新版本。', available: '发现新版本',
    downloading: '正在下载更新', ready: '更新已下载，重启后安装。',
    installing: '正在保存并退出，请稍候…', error: '更新未完成。',
  };
  let invoking = false;
  function render(state) {
    element('version').textContent = '当前版本 ' + state.version + (state.nextVersion ? ' · 新版本 ' + state.nextVersion : '');
    element('status').textContent = labels[state.phase] + (state.phase === 'downloading' ? ' ' + state.percent.toFixed(1) + '%' : '');
    element('error').textContent = state.error;
    element('progress').hidden = state.phase !== 'downloading';
    element('progress').value = state.percent;
    element('check').disabled = invoking || !['idle', 'current', 'error', 'available'].includes(state.phase);
    element('download').hidden = state.phase !== 'available';
    element('install').hidden = state.phase !== 'ready';
    for (const id of ['download', 'install']) element(id).disabled = invoking;
  }
  for (const command of ['check', 'download', 'install']) {
    element(command).addEventListener('click', async () => {
      if (invoking) return;
      invoking = true;
      try { render(await window.desktopUpdates[command]()); }
      catch { element('error').textContent = '操作未完成，请稍后重试。'; }
      finally { invoking = false; await refresh(); }
    });
  }
  async function refresh() {
    try { render(await window.desktopUpdates.status()); } catch {}
  }
  void refresh();
  setInterval(refresh, 600);
})();
