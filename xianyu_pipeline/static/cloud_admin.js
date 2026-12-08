(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const escape = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
  const icons = () => window.lucide?.createIcons();
  function message(id, text) { $(id).textContent = text; $(id).hidden = !text; }
  async function request(path, options = {}) {
    const response = await fetch(path, {credentials: 'same-origin', cache: 'no-store', ...options});
    let data;
    try { data = await response.json(); } catch { throw new Error('服务器响应无效，请稍后重试'); }
    if (!response.ok) {
      if (response.status === 401 && !$('login-form')) {
        // Keep a freshly issued code visible until the administrator closes its dialog.
        if (!$('issued-dialog').open) location.replace('/admin/login');
      }
      throw new Error(data.message || '请求失败，请稍后重试');
    }
    return data;
  }
  const post = (path, body = {}) => request(path, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
  icons();
  if ($('login-form')) {
    $('login-form').addEventListener('submit', async event => {
      event.preventDefault();
      $('login').disabled = true;
      message('error', '');
      try {
        await post('/admin/api/login', {username: $('username').value, password: $('password').value});
        location.replace('/admin/');
      } catch (error) { message('error', error.message); $('password').focus(); }
      finally { $('login').disabled = false; $('password').value = ''; }
    });
    return;
  }
  let grants = [], pendingDelete = '', returnFocus = null, busy = false, loaded = false;
  let shared = null;
  $('shared-url').value = location.origin;
  const usageText = {used: '有使用记录', unused: '尚未使用', unknown: '无历史使用记录'};
  const date = value => value ? new Date(value).toLocaleString('zh-CN', {hour12: false}) : '—';
  async function refreshShared() {
    const status = await request('/admin/api/shared-sync');
    const firstLoad = shared === null;
    shared = status;
    $('shared-status').textContent = status.configured ? `统一密码已设置 · ${status.enabled ? '同步已启用' : '同步已停用'} · 所有电脑共享空间 ${status.workspace}` : '尚未设置统一同步密码';
    $('shared-usage').textContent = status.configured ? `最近使用：${date(status.last_used_at)} · 最近同步：${date(status.last_sync_at)} · 成功请求 / 同步：${status.request_count} / ${status.sync_count}` : '';
    if (firstLoad || status.configured) $('shared-workspace').value = status.workspace;
    $('shared-workspace').readOnly = status.configured;
    $('shared-password').required = !status.configured;
    $('shared-confirm').required = !status.configured;
    $('existing-workspaces').innerHTML = (status.existing_workspaces || []).map(space => `<option value="${escape(space)}"></option>`).join('');
    if (!status.configured && status.existing_workspaces?.length > 1) {
      $('shared-help').textContent = `已有空间：${status.existing_workspaces.join('、')}。请选择需要共享的原空间，不会自动合并数据。`;
    }
    $('legacy-management').hidden = status.configured;
    if (firstLoad && !status.configured) $('legacy-management').open = true;
    $('toggle-shared').hidden = !status.configured;
    $('toggle-shared').textContent = status.enabled ? '停用同步' : '启用同步';
    $('save-shared').textContent = status.configured ? '更换同步密码' : '保存同步密码';
    $('save-shared').disabled = busy;
    $('usage-warning').hidden = !status.usage_warning;
  }
  function render() {
    const query = $('search').value.trim().toLocaleLowerCase();
    const status = $('status').value;
    const rows = grants.filter(g => (!query || [g.id, g.workspace, g.label].some(v => String(v).toLocaleLowerCase().includes(query))) &&
      (status === 'all' || status === 'enabled' && g.enabled || status === 'disabled' && !g.enabled || status === g.usage_status));
    $('grant-list').innerHTML = rows.map(g => `<article class="admin-grant" data-id="${escape(g.id)}">
      <div><h3>${escape(g.label || '未填写客户备注')}</h3><div class="admin-state"><span class="badge ${g.enabled ? '' : 'red'}">${g.enabled ? '已启用' : '已停用'}</span><span class="badge gray">${usageText[g.usage_status] || '无历史使用记录'}</span></div>
      <p>工作空间：<code>${escape(g.workspace)}</code></p><p>授权标识：<code title="${escape(g.id)}">${escape(g.id.slice(0, 16))}…</code></p></div>
      <dl><dt>发放时间</dt><dd>${escape(g.created_at ? date(g.created_at) : '旧授权，时间未知')}</dd><dt>首次使用</dt><dd>${escape(date(g.first_used_at))}</dd><dt>最近使用</dt><dd>${escape(date(g.last_used_at))}</dd><dt>最近同步</dt><dd>${escape(date(g.last_sync_at))}</dd><dt>成功请求 / 同步</dt><dd>${escape(g.request_count)} / ${escape(g.sync_count)}</dd></dl>
      <div class="admin-row-actions"><button data-action="toggle" ${busy ? 'disabled' : ''}>${g.enabled ? '停用' : '启用'}</button><button data-action="delete" class="danger-button" ${busy ? 'disabled' : ''}>删除</button></div>
    </article>`).join('');
    $('empty').hidden = rows.length > 0 || !loaded;
    $('empty').querySelector('h2').textContent = grants.length ? '没有匹配的授权码' : '暂无授权记录';
    $('empty-text').textContent = grants.length ? '调整搜索内容或筛选条件后重试。' : '生成第一条授权码后，在这里管理客户访问权限。';
    $('list-count').textContent = loaded ? `显示 ${rows.length} 条，共 ${grants.length} 条授权记录` : '';
    icons();
  }
  async function refresh() {
    $('refresh').disabled = true;
    $('loading').hidden = false;
    try {
      const result = await request('/admin/api/grants');
      grants = result.grants;
      loaded = true;
      for (const name of ['total', 'enabled', 'used', 'disabled']) $(name).textContent = result.summary[name];
      $('usage-warning').hidden = !result.usage_warning;
      render();
    } finally { $('refresh').disabled = busy; $('loading').hidden = true; }
  }
  function setBusy(value) {
    busy = value;
    $('issue').disabled = value;
    $('refresh').disabled = value;
    $('logout').disabled = value;
    $('confirm-delete').disabled = value;
    $('cancel-delete').disabled = value;
    for (const name of ['save-shared', 'toggle-shared', 'refresh-shared', 'shared-password', 'shared-confirm', 'shared-workspace']) $(name).disabled = value;
    $('save-shared').disabled = value || shared === null;
    document.querySelectorAll('[data-action]').forEach(button => { button.disabled = value; });
  }
  function restoreFocus(action) {
    const row = [...document.querySelectorAll('.admin-grant')].find(row => row.dataset.id === pendingDelete);
    (row?.querySelector(`[data-action="${action}"]`) || returnFocus?.isConnected && returnFocus || $('refresh')).focus();
  }
  $('search').addEventListener('input', render);
  $('status').addEventListener('change', render);
  $('refresh-shared').addEventListener('click', async () => {
    if (busy) return;
    setBusy(true); message('error', '');
    try { await refreshShared(); } catch (error) { message('error', error.message); }
    finally { setBusy(false); }
  });
  $('shared-form').addEventListener('submit', async event => {
    event.preventDefault();
    if (busy || !shared) return;
    const password = $('shared-password').value;
    if (!/^[!-~]{12,256}$/.test(password)) {
      message('error', '同步密码须为12至256位英文字母、数字或符号，不含空格'); $('shared-password').focus(); return;
    }
    if (password !== $('shared-confirm').value) {
      message('error', '两次输入的同步密码不一致'); $('shared-confirm').focus(); return;
    }
    setBusy(true); message('error', ''); message('notice', '');
    try {
      await post('/admin/api/shared-sync', {password, workspace: $('shared-workspace').value, enabled: true});
      $('shared-password').value = ''; $('shared-confirm').value = '';
      message('notice', '同步密码已保存。所有电脑使用此密码连接，共享原空间数据。');
      await refreshShared();
    } catch (error) { message('error', error.message); }
    finally { setBusy(false); $('save-shared').focus(); }
  });
  $('toggle-shared').addEventListener('click', async () => {
    if (busy || !shared?.configured) return;
    setBusy(true); message('error', '');
    try {
      await post('/admin/api/shared-sync', {enabled: !shared.enabled});
      await refreshShared();
      message('notice', shared.enabled ? '云端同步已启用，使用原密码连接。' : '云端同步已停用，本地资料和共享数据保留。');
    } catch (error) { message('error', error.message); }
    finally { setBusy(false); $('toggle-shared').focus(); }
  });
  $('refresh').addEventListener('click', async () => {
    message('error', '');
    try { await refresh(); } catch (error) { message('error', error.message); }
  });
  $('issue-form').addEventListener('submit', async event => {
    event.preventDefault();
    if (busy) return;
    setBusy(true); message('error', ''); message('notice', '');
    try {
      const result = await post('/admin/api/grants', {workspace: $('grant-workspace').value.trim(), label: $('grant-label').value.trim()});
      $('issued-url').value = location.origin;
      $('issued-code').value = result.code;
      $('issued-detail').textContent = `客户备注：${result.grant.label || '未填写'} · 工作空间：${result.grant.workspace}`;
      message('copy-result', '');
      $('issued-dialog').showModal();
      $('copy-issued').focus();
      await refresh();
    } catch (error) { message('error', error.message); }
    finally { setBusy(false); }
  });
  $('close-issued').addEventListener('click', () => $('issued-dialog').close());
  $('issued-dialog').addEventListener('close', () => {
    $('issued-code').value = ''; $('issued-url').value = ''; $('issued-detail').textContent = '';
    message('copy-result', ''); $('issue').focus();
  });
  $('copy-issued').addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(`服务地址：${$('issued-url').value}\n授权码：${$('issued-code').value}`);
      message('copy-result', '已复制，请通过安全渠道交付给客户。');
    } catch { $('issued-code').focus(); $('issued-code').select(); message('copy-result', '自动复制失败，请手动复制服务地址和授权码。'); }
  });
  $('grant-list').addEventListener('click', async event => {
    const button = event.target.closest('button[data-action]');
    if (!button || busy) return;
    const grant = grants.find(g => g.id === button.closest('[data-id]').dataset.id);
    if (!grant) return;
    returnFocus = button; pendingDelete = grant.id;
    if (button.dataset.action === 'delete') {
      $('delete-detail').textContent = `客户：${grant.label || '未填写'}，空间：${grant.workspace}，授权标识：${grant.id.slice(0, 16)}…`;
      message('delete-error', ''); $('delete-dialog').showModal(); $('cancel-delete').focus(); return;
    }
    setBusy(true); message('error', ''); message('notice', '');
    try {
      await post(`/admin/api/grants/${grant.id}`, {enabled: !grant.enabled});
      message('notice', grant.enabled ? '授权码已停用，后续请求立即失效。' : '授权码已启用。');
      await refresh();
    } catch (error) { message('error', error.message); }
    finally { setBusy(false); restoreFocus('toggle'); }
  });
  $('cancel-delete').addEventListener('click', () => $('delete-dialog').close());
  $('delete-dialog').addEventListener('cancel', event => { if (busy) event.preventDefault(); });
  $('delete-dialog').addEventListener('close', () => restoreFocus('delete'));
  $('confirm-delete').addEventListener('click', async () => {
    if (busy) return;
    setBusy(true); message('delete-error', ''); message('error', '');
    try {
      await post(`/admin/api/grants/${pendingDelete}/delete`);
      $('delete-dialog').close();
      message('notice', '授权码已删除，客户业务数据保留。');
      await refresh();
    } catch (error) { message($('delete-dialog').open ? 'delete-error' : 'error', error.message); }
    finally { setBusy(false); if (!$('delete-dialog').open) restoreFocus('delete'); }
  });
  $('logout').addEventListener('click', async () => {
    setBusy(true);
    try { await post('/admin/api/logout'); location.replace('/admin/login'); }
    catch (error) { message('error', error.message); setBusy(false); }
  });
  window.addEventListener('pagehide', () => { $('issued-code').value = ''; $('shared-password').value = ''; $('shared-confirm').value = ''; });
  refreshShared().then(() => { if (!shared.configured) return refresh(); }).catch(error => message('error', error.message));
})();
