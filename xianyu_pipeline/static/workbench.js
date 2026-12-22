/* Same-origin API client. Polling never loads form values or replaces task rows. */
(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const views = { messages: "频道消息", download: "下载任务", upload: "上传任务", library: "素材库", drafts: "商品草稿", history: "任务记录", channels: "来源频道", settings: "设置" };
  const downloadStates = {
    queued: ["等待下载", "gray"], downloading: ["下载中", ""], validating: ["校验中", "amber"],
    completed: ["已下载", ""], failed: ["下载失败", "red"], cancelled: ["已取消", "gray"], interrupted: ["下载中断", "red"]
  };
  const uploadStates = {
    waiting: ["待上传", "gray"], uploading: ["上传中", ""], link_pending: ["结果待确认 / 链接待获取", "amber"],
    completed: ["已完成", ""], local: ["本地模拟", "gray"], failed: ["上传失败", "red"],
    deleted: ["云端已删除", "gray"]
  };
  const retryable = new Set(["failed", "cancelled", "interrupted"]);
  const taskViews = new Set(["download", "upload", "library", "history"]);
  const actionLabels = { run: "执行流水线", download: "下载", retry: "重新下载", upload: "上传", "cloud-delete": "删除云端文件", "channel-scan": "获取频道消息", "telegram-channels-scan": "获取账号频道", "channel-download": "下载选中消息", "channel-cover": "加载高清图", "names/generate": "生成中文名称", "names/apply": "应用中文名称", "browser-check": "检查浏览器", "telegram-api-login": "Telegram API 登录", "quark-login": "夸克网页登录", "quark-cli-login": "夸克 CLI 登录", "quark-cli-check": "检查夸克 CLI", "quark-api-check": "检查夸克 API" };
  const pageActions = {
    drafts: ["drafts/publish", "drafts/renew", "qianniu/login", "qianniu/categories", "qianniu/products", "qianniu/product-template"],
    messages: ["channel-scan", "channel-cover", "channel-download", "channel-topics-scan"],
    download: ["run", "download", "retry", "channel-download"],
    upload: ["run", "upload"],
    library: ["upload", "cloud-delete", "names/generate", "names/apply"],
    channels: ["telegram-channels-scan", "channel-topics-scan"],
    settings: ["browser-check", "telegram-api-login", "quark-login", "quark-cli-login", "quark-cli-check", "quark-api-check", "qianniu/login", "qianniu/categories", "qianniu/products", "qianniu/product-template"]
  };
  const numberFields = ["quark_share_expire_days", "recent_message_limit", "channel_message_limit", "download_start_timeout_seconds", "download_transfer_timeout_seconds", "download_workers", "download_file_concurrency", "quark_cli_timeout_seconds", "quark_api_file_concurrency", "quark_api_timeout_seconds"];
  numberFields.push("source_topic_id");
  actionLabels["channel-topics-scan"] = "获取群组话题";
  actionLabels["drafts/publish"] = "保存千牛商品";
  actionLabels["drafts/renew"] = "更新商品交付链接";
  actionLabels["qianniu/login"] = "千牛登录";
  actionLabels["qianniu/categories"] = "读取淘宝类目";
  actionLabels["qianniu/products"] = "读取店铺商品";
  actionLabels["qianniu/product-template"] = "核对模板商品";
  const booleanFields = ["quark_headless", "exclude_forwarded_posts", "auto_upload_after_download"];
  const plainFields = ["source_channel_url", "telegram_api_proxy_url", "telegram_api_dc2_server", "inbox_dir", "browser_executable_path", "archive_test_executable_path", "upload_provider", "quark_folder_url", "quark_cli_mode", "quark_cli_executable_path", "quark_cli_wsl_distribution", "quark_cli_node_command", "quark_cli_script_path", "quark_cli_parent_fid", "quark_api_parent_fid", "rename_translation_provider", "rename_glossary"];
  plainFields.push("telegram_download_engine");
  plainFields.push("telegram_ghelper_profile");
  plainFields.push("quark_api_folder_path");
  plainFields.push("data_server_url", "data_server_workspace", "data_server_backend", "data_server_db_host",
    "data_server_db_name", "data_server_db_user", "data_server_db_tls", "data_server_db_ca");
  numberFields.push("data_server_interval_seconds", "data_server_db_port");
  booleanFields.push("data_server_enabled");
  const formFields = [...plainFields, ...numberFields, ...booleanFields, "telegram_api_id", "telegram_api_hash", "quark_cookie", "data_server_token", "data_server_db_password"];
  const savedHashMask = "********";
  const state = {
    view: "download", data: null, tasks: new Map(), rows: new Map(), selected: new Set(), active: null,
    images: new Map(), brokenImages: new Set(), filters: {}, errors: new Map(), config: null,
    configLoaded: false, apiConfigured: false, apiIdConfigured: false, proxyProtected: false, quarkConfigured: false, dataTokenConfigured: false, dataPasswordConfigured: false,
    dirtyFields: new Set(), get configDirty() { return this.dirtyFields.size > 0; },
    formRevision: 0, pending: false, logs: null, workbenchOK: false,
    lastSync: null, scroll: {}, browserRefreshPending: false, returnFocus: null, quarkLoginSavedAt: "",
    quarkLoginStarting: false, quarkLoginError: "", quarkRevision: 0,
    catalog: null, catalogRows: new Map(), catalogSelection: new Set(), scanRequested: false,
    catalogMode: "grid", resourceId: null, resourceReturnFocus: null, channelViews: new Map(),
    catalogGroups: new Map(), catalogModels: new Map(), resourceSelection: new Set(), resourceVersionRows: new Map(),
    restoredScope: "", restoreCatalogScroll: null, sidebarTopics: new Map(),
    previewReturnFocus: null, previewZoom: 1, previewMessageId: null, previewPhotoId: null, previewRequested: new Set(), previewErrors: new Map(),
    channels: null, joinedChannels: null, joinedScanRequested: false, channelManagerOpen: false,
    expandedTopics: new Set(), topicScanRequested: "",
    pickerOpen: false, pickerFocusKey: "", failedAvatars: new Set(), channelRevision: 0,
    channelEditorMode: "add", channelEditorKey: "", channelEditorReturnFocus: null,
    namingRows: new Map(), namingDirty: new Set(), namingSelected: new Set()
  };
  for (const view of Object.keys(views)) state.filters[view] = { query: "", status: "all", chat: "" };
  let workbenchRequest = null;
  let logsRequest = null;
  let configRequest = null;
  let catalogRequest = null;
  let channelsRequest = null;
  let joinedChannelsRequest = null;
  let catalogTaskIndex = null;
  let pollTimer = null;
  let noticeTimer = null;
  let tdlibPollTimer = null;
  let tdlibAuthState = "";
  let tdlibAuthPending = false;
  let tdlibLoginPending = false;
  let tdlibSavingConfig = false;
  let tdlibActionError = "";
  let tdlibStatusError = "";
  let tdlibStatus = { available: true, state: "loading" };
  let ghelperCheckRevision = 0;
  const quarkFolders = { revision: 0, trail: [], items: [], nextPage: null, page: 1,
    loading: false, ready: false, error: "", cookie: "" };

  const escape = (value) => String(value ?? "").replace(/[&<>"']/g, (char) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[char]));
  const icon = (name) => `<i data-lucide="${name}" aria-hidden="true"></i>`;
  if (!$("telegram_download_engine")) {
    $("download_workers").closest("label").insertAdjacentHTML("beforebegin",
      '<label>Telegram 下载引擎<select id="telegram_download_engine"><option value="telethon">Telethon</option><option value="tdlib">TDLib</option></select></label>' +
      '<div id="tdlib-controls" class="wide browser-info-field" hidden><span>TDLib</span><output id="tdlib-status" role="status">尚未读取</output><button id="tdlib-login" type="button"><i data-lucide="log-in"></i>登录 TDLib</button></div>');
  }
  if (!$("tdlib-dialog")) {
    document.body.insertAdjacentHTML("beforeend",
      '<dialog id="tdlib-dialog" class="channel-editor-dialog tdlib-dialog" aria-labelledby="tdlib-title"><form id="tdlib-auth-form" autocomplete="off">' +
      '<div class="channel-editor-head"><h2 id="tdlib-title">TDLib 登录</h2><button id="tdlib-close" type="button" class="icon-button" title="关闭" aria-label="关闭"><i data-lucide="x"></i></button></div>' +
      '<p id="tdlib-auth-status" role="status">请选择登录方式</p><div id="tdlib-login-methods" class="inline-actions"><button id="tdlib-qr-login" type="button"><i data-lucide="qr-code"></i>二维码登录</button><button id="tdlib-phone-login" type="button"><i data-lucide="smartphone"></i>手机号登录</button></div>' +
      '<img id="tdlib-qr-image" class="tdlib-qr-image" alt="Telegram 登录二维码" width="240" height="240" hidden>' +
      '<label id="tdlib-auth-field" hidden><span id="tdlib-auth-label">手机号</span><input id="tdlib-auth-value" type="text" maxlength="512" autocomplete="off" spellcheck="false"></label>' +
      '<p id="tdlib-auth-error" class="error-note" role="alert" hidden></p><div class="form-actions"><button id="tdlib-auth-submit" type="submit" class="primary" hidden><i data-lucide="check"></i>确认</button></div></form></dialog>');
  }
  if (!$("tdlib-save-config")) {
    $("tdlib-auth-submit").insertAdjacentHTML("beforebegin",
      '<button id="tdlib-save-config" type="button" class="primary" hidden><i data-lucide="save"></i>保存配置并继续</button>');
  }
  if (!$("channel-topic-bar")) {
    $("channel-messages-section").querySelector(".channel-toolbar").insertAdjacentHTML("beforebegin",
      '<div id="channel-topic-bar" class="channel-topic-bar" hidden><label for="channel-topic-select">话题分区</label><select id="channel-topic-select" aria-label="选择话题"></select><button id="refresh-channel-topics" type="button" class="icon-button" title="刷新话题列表" aria-label="刷新话题列表"><i data-lucide="refresh-cw"></i></button><span id="channel-topic-status" role="status"></span></div>');
  }
  if (!$("source_topic_id")) {
    $("source_channel_url").closest("label").insertAdjacentHTML("afterend",
      '<label id="source-topic-field" hidden>来源话题<select id="source_topic_id"><option value="0">请选择话题</option></select></label>');
  }
  // A running Python service may still hold the previous HTML template in memory.
  if (!$("channel-transfer-filter")) {
    const label = document.createElement("label");
    label.className = "channel-transfer-filter";
    label.innerHTML = icon("list-filter");
    const select = document.createElement("select");
    select.id = "channel-transfer-filter";
    select.setAttribute("aria-label", "筛选消息处理状态");
    for (const [value, title] of [["all", "全部状态"], ["new", "未下载"], ["downloaded", "已下载"], ["transferred", "已转存夸克"]]) {
      select.add(new Option(title, value));
    }
    label.append(select);
    $("channel-search").closest(".search-field").after(label);
  }
  if (!$("resource-model-group")) {
    $("resource-series")?.insertAdjacentHTML("beforebegin",
      '<p id="resource-model-group" class="resource-model-group" hidden></p>');
  }
  if (!$("channel-group-mode")) $("channel-sort").insertAdjacentHTML("afterend",
    '<select id="channel-group-mode" aria-label="资源分组"><option value="model">按模型合并</option><option value="file">逐个文件</option></select>');
  if (!$("resource-versions-section")) $("resource-badges").insertAdjacentHTML("afterend",
    '<section id="resource-versions-section" class="resource-detail-section" hidden><h4>版本与下载文件</h4><p class="model-download-note">选择需要的版本；分卷需全部下载。下方状态以每个原文件为准。</p><div id="resource-versions"></div><p id="resource-version-summary" role="status"></p></section>');
  $("channel-transfer-filter").add(new Option("分包待核对", "review"));
  $("resource-versions-section").insertAdjacentHTML("beforebegin", `
    <section id="resource-review" class="resource-detail-section" hidden>
      <h4 id="review-title"></h4><p id="review-reason"></p>
      <div id="review-files"></div>
      <div class="review-actions">
        <button type="button" data-review="together">确认为同一组</button>
        <button type="button" data-review="separate">标为独立文件</button>
        <button type="button" data-review="auto">恢复自动识别</button>
      </div>
      <small id="review-help"></small>
    </section>`);
  if (!$("resource-action-error")) document.querySelector(".resource-detail-actions").insertAdjacentHTML("beforebegin",
    '<p id="resource-action-error" class="error-note" role="alert" hidden></p>');
  if (!$("channel-catalog-pane")) $("channel-selected-count").after($("channel-scan-status"));
  $("channel-download-selected").innerHTML = `${icon("arrow-down-to-line")}仅下载`;
  $("channel-download-upload-selected").innerHTML = `${icon("cloud-upload")}下载并上传`;
  // Older running services retain their HTML template until restarted.
  if (!$("channel-header-picker")) {
    const switcher = $("channel-picker").closest(".channel-switcher");
    switcher.id = "channel-header-picker";
    switcher.querySelector("[data-view='channels']")?.remove();
    switcher.querySelector(".channel-switcher-label")?.remove();
    document.querySelector(".page-heading-title").append(switcher);
  }
  if (!$("channel-source-actions")) {
    $("scan-channel").insertAdjacentHTML("afterend",
      '<div id="channel-source-actions" class="channel-source-actions" role="group" aria-label="当前频道操作" hidden>' +
      '<a id="channel-open-current" class="button icon-button" target="_blank" rel="noopener noreferrer" title="打开当前频道" aria-label="打开当前频道" aria-disabled="true">' + icon("external-link") + '</a>' +
      '<button id="channel-edit-current" class="icon-button" type="button" title="编辑当前频道" aria-label="编辑当前频道" disabled>' + icon("pencil") + '</button>' +
      '<button id="channel-remove-current" class="icon-button" type="button" title="删除当前频道" aria-label="删除当前频道" disabled>' + icon("trash-2") + '</button></div>');
  }
  if (!$("channel-message-actions")) {
    const actions = document.createElement("div");
    actions.id = "channel-message-actions";
    actions.className = "channel-heading-actions";
    actions.hidden = true;
    $("scan-channel").before(actions);
    actions.append($("scan-channel"), $("channel-source-actions"));
  }
  const channelManagement = $("toggle-channel-manager");
  channelManagement.className = "icon-button";
  channelManagement.title = "管理来源频道";
  channelManagement.setAttribute("aria-label", "管理来源频道");
  channelManagement.innerHTML = icon("settings-2");
  if (!$("delete-cloud-task")) {
    const button = document.createElement("button");
    button.id = "delete-cloud-task";
    button.type = "button";
    button.className = "danger-button";
    button.hidden = true;
    button.innerHTML = `${icon("trash-2")}<span>删除云端文件</span>`;
    $("retry-link").after(button);
  }
  if (!$("remove-record-task")) {
    const button = document.createElement("button");
    button.id = "remove-record-task";
    button.type = "button";
    button.className = "danger-button";
    button.hidden = true;
    button.innerHTML = `${icon("list-x")}移除记录`;
    $("delete-cloud-task").after(button);
  }
  const text = (id, value) => { const element = $(id); const next = String(value ?? ""); if (element.textContent !== next) element.textContent = next; };
  const finite = (value) => typeof value === "number" && Number.isFinite(value) && value >= 0;
  const deletionInfo = (task) => ({
    deleting: ["正在删除云端文件", "amber"], pending: ["云端删除待确认", "amber"],
    failed: ["云端删除失败", "red"], completed: ["云端已删除", "gray"]
  }[task.cloud_delete_status]);
  const deletionPending = (task) => ["deleting", "pending"].includes(task.cloud_delete_status);
  const statusInfo = (task, upload = false) => (upload ? deletionInfo(task) || uploadStates[task.upload_status] : downloadStates[task.download_status]) || ["状态未知", "gray"];
  const taskName = (task) => String(task.remote_filename || task.rename_target || task.title || task.filename || `素材 ${task.id}`);
  const providerName = (value) => ({ local: "本地模拟", quark_browser: "夸克网页", quark_cli: "夸克 CLI / WSL", quark_api: "夸克 API" }[value] || value || "未提供");
  const uploadPhase = (task) => ({ hashing: "计算文件哈希", checking: "核对网盘文件", uploading: "上传中", merging: "合并分片", renaming: "应用中文名称", sharing: "生成分享链接" }[task.upload_phase] || "");
  const validationName = (task) => task.validation === "passed" ? "已校验" : task.validation === "pending" ? "待校验" : "校验状态未知";
  const allTasks = () => [...state.tasks.values()];
  const channelName = (value) => String(value ?? "").replace(/^https?:\/\/t\.me\//i, "").replace(/^@/, "").replace(/\/.*$/, "").toLowerCase();
  const activeTask = () => state.tasks.get(state.active);
  const isLibraryItem = (task) => !task.record_removed_at
    && (task.download_status === "completed" || ["completed", "deleted"].includes(task.upload_status));
  const isUploadTask = (task) => task.download_status === "completed" || ["uploading", "link_pending", "completed", "local", "failed"].includes(task.upload_status);
  const canUpload = (task) => !task.remote_device && !deletionPending(task) && (task.upload_status === "link_pending" || (task.download_status === "completed"
    && (["waiting", "failed", "deleted"].includes(task.upload_status) || (task.upload_status === "local" && ["quark_browser", "quark_cli", "quark_api"].includes(state.config?.upload_provider)))));
  const canDeleteCloud = (task) => state.view === "library" && state.data?.cloud_delete_supported === true
    && task && isLibraryItem(task) && !task.remote_device && task.upload_provider === "quark_api"
    && task.upload_status === "completed" && Boolean(task.upload_remote_fid) && task.upload_remote_fid !== "0";
  const canRemoveRecord = (task) => state.view === "library" && state.data?.record_remove_supported === true
    && task && isLibraryItem(task) && !task.remote_device;
  const removalBlocked = (task) => deletionPending(task) || ["queued", "downloading", "validating"].includes(task.download_status)
    || ["uploading", "link_pending"].includes(task.upload_status);
  const deleteCloudLabel = (task) => task.cloud_delete_status === "pending" ? "重新确认云端删除"
    : task.cloud_delete_status === "failed" ? "重试删除云端文件" : "删除云端文件";
  const canRetry = (task) => !task.remote_device && retryable.has(task.download_status);
  const selectedUploadTasks = () => [...state.selected].map((id) => state.tasks.get(id)).filter((task) => task && canUpload(task));
  const isBusy = () => state.pending || state.scanRequested || state.joinedScanRequested || !state.workbenchOK
    || Boolean(state.data?.running) || Boolean(state.data?.telegram_login?.active);
  const channelDirectoryBusy = () => state.pending || !state.workbenchOK
    || Boolean(state.data?.running && ["telegram-channels-scan", "channel-topics-scan"].includes(state.data.action));
  const taskBelongsToPage = () => state.data?.running
    && (state.view === "history" || pageActions[state.channelManagerOpen ? "channels" : state.view]?.includes(state.data.action));
  const savedChannels = () => state.channels?.channels || [];
  const selectedChannel = () => savedChannels().find((row) => row.key === state.channels.active
    && row.key === channelName(state.config?.source_channel_url));
  const channelFor = (value) => savedChannels().find((row) => row.key === channelName(value));
  const channelLabel = (value) => channelFor(value)?.name || String(value || "未提供");
  const selectedTopic = () => (selectedChannel()?.topics || []).find((row) => row.topic_id === state.config?.source_topic_id
    && row.topic_id === state.channels?.active_topic_id);
  const selectedScope = () => selectedChannel() ? `${selectedChannel().key}${selectedChannel().forum && selectedTopic() ? `~${selectedTopic().topic_id}` : ""}` : "";
  const sourceTitle = () => [selectedChannel()?.name, selectedTopic()?.title].filter(Boolean).join(" / ");
  const canReadChannel = () => state.configLoaded && Boolean(selectedChannel())
    && (!selectedChannel().forum || Boolean(selectedTopic()));
  const canLoadChannelMedia = () => state.configLoaded && state.workbenchOK && !state.pending
    && canReadChannel()
    && (!state.data?.running || state.data.channel_requests_open === true)
    && !(state.data?.running && state.data.action === "channel-scan" && state.data.channel_scan?.stop_requested);

  function icons(root = document) {
    if (window.lucide) window.lucide.createIcons({ root, nameAttr: "data-lucide" });
  }

  function html(element, value) {
    if (element.dataset.markup === value) return;
    element.innerHTML = value;
    element.dataset.markup = value;
    icons(element);
  }

  function redact(value) {
    return String(value ?? "")
      .replace(/\b[0-9a-f]{32}\b/gi, "[凭证已隐藏]")
      .replace(/((?:api[_ -]?(?:id|hash)|password|cookie|authorization|session_string)\s*[=:]\s*)[^\s,;]+/gi, "$1[已隐藏]")
      .replace(/([a-z][a-z0-9+.-]*:\/\/)[^\s/@]+@/gi, "$1[凭证已隐藏]@");
  }

  function safeURL(value) {
    if (typeof value !== "string" || !value.trim()) return "";
    try {
      const url = new URL(value, location.origin);
      return ["http:", "https:"].includes(url.protocol) && !url.username && !url.password ? url.href : "";
    } catch { return ""; }
  }

  function externalURL(value) {
    return typeof value === "string" && /^https?:\/\//i.test(value) ? safeURL(value) : "";
  }

  function bytes(value) {
    if (!finite(value)) return "未知";
    const units = ["B", "KB", "MB", "GB", "TB"];
    let unit = 0;
    while (value >= 1024 && unit < units.length - 1) { value /= 1024; unit++; }
    return `${value.toLocaleString("zh-CN", { maximumFractionDigits: unit ? 1 : 0 })} ${units[unit]}`;
  }

  function duration(value) {
    if (!finite(value)) return "剩余时间未知";
    const seconds = Math.ceil(value);
    if (seconds < 60) return `剩余 ${seconds} 秒`;
    if (seconds < 3600) return `剩余 ${Math.floor(seconds / 60)} 分 ${seconds % 60} 秒`;
    return `剩余 ${Math.floor(seconds / 3600)} 小时 ${Math.floor(seconds % 3600 / 60)} 分`;
  }

  function updated(value) {
    if (!value) return "未提供";
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? String(value) : date.toLocaleString("zh-CN", { hour12: false });
  }

  function setError(key, message, retry = "") {
    if (!message) state.errors.delete(key);
    else state.errors.set(key, { message: redact(message), retry });
    if (key === "action") {
      text("resource-action-error", redact(message));
      $("resource-action-error").hidden = !message;
    }
    html($("errors"), [...state.errors.entries()].map(([id, error]) => `<div class="alert" role="alert">${icon("circle-alert")}<span>${escape(error.message)}</span>${error.retry ? `<button type="button" data-retry="${escape(error.retry)}">重试</button>` : id === "action" ? '<button type="button" data-dismiss-error="action" aria-label="关闭操作错误提示">关闭</button>' : ""}</div>`).join(""));
  }

  function notice(message) {
    clearTimeout(noticeTimer);
    text("notice", redact(message));
    $("notice").hidden = !message;
    if (message) noticeTimer = setTimeout(() => { $("notice").hidden = true; }, 6500);
  }

  async function request(path, options = {}, timeoutMs = 15000) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    try {
      const response = await fetch(path, { cache: "no-store", credentials: "same-origin", ...options, signal: controller.signal });
      let payload;
      if (response.status !== 204) {
        try { payload = await response.json(); }
        catch { throw new Error(`${path}：${response.ok ? "返回了无效 JSON" : `HTTP ${response.status}，接口不可用`}`); }
      }
      if (!response.ok) throw new Error(`${path}：${payload?.message || payload?.error || `HTTP ${response.status}`}`);
      return payload ?? {};
    } catch (error) {
      if (error.name === "AbortError") throw new Error(`${path}：请求超时，请检查本地服务`);
      if (error instanceof TypeError) throw new Error(`${path}：无法连接本地服务`);
      throw error;
    } finally { clearTimeout(timer); }
  }

  const post = (path, body) => request(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body ?? {}) });

  function baseTasks(view = state.view) {
    if (view === "upload") return allTasks().filter(isUploadTask);
    if (view === "library") return allTasks().filter(isLibraryItem);
    return allTasks();
  }

  function matchesStatus(task, status) {
    if (status === "all") return true;
    if (state.view === "upload") {
      if (status === "waiting") return ["waiting", "local", "deleted"].includes(task.upload_status);
      if (status === "active") return task.upload_status === "uploading" || task.cloud_delete_status === "deleting";
      if (status === "done") return task.upload_status === "completed" && !deletionPending(task);
      return ["failed", "link_pending"].includes(task.upload_status) || ["pending", "failed"].includes(task.cloud_delete_status);
    }
    if (state.view === "library") {
      if (status === "pending") return task.validation !== "passed";
      if (status === "done") return task.validation === "passed";
      return task.upload_status !== "deleted" && !deletionPending(task) && Boolean(task.share_url);
    }
    if (status === "active") return ["queued", "downloading", "validating"].includes(task.download_status) || (state.view === "history" && task.upload_status === "uploading");
    if (status === "done") return task.download_status === "completed";
    return retryable.has(task.download_status) || (state.view === "history"
      && (["failed", "link_pending"].includes(task.upload_status) || ["pending", "failed"].includes(task.cloud_delete_status)));
  }

  function filteredTasks() {
    const filter = state.filters[state.view];
    const query = filter.query.trim().toLocaleLowerCase();
    return baseTasks().filter((task) => matchesStatus(task, filter.status)
      && (!filter.chat || channelName(task.chat) === filter.chat)
      && (!query || [task.title, task.filename, task.remote_filename, task.chinese_filename, task.chat, channelLabel(task.chat), task.id, task.message_id, task.local_path].some((value) => String(value ?? "").toLocaleLowerCase().includes(query))));
  }

  function progressMarkup(task, upload = false) {
    if (upload) {
      if (task.upload_status === "uploading") {
        const received = finite(task.upload_received) ? task.upload_received : 0;
        const total = finite(task.upload_size) && task.upload_size > 0 ? task.upload_size : 0;
        const known = total > 0;
        const percent = known ? Math.min(100, Math.max(0, received / total * 100)) : null;
        const preparing = ["hashing", "checking"].includes(task.upload_phase);
        const label = preparing ? uploadPhase(task) : known ? `${bytes(received)} / ${bytes(total)}` : "正在上传 / 等待网盘响应";
        const track = known
          ? `<div class="track" role="progressbar" aria-label="上传进度" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.floor(percent)}"><span style="width:${percent}%"></span></div>`
          : '<div class="track indeterminate" role="progressbar" aria-label="上传进度未知"><span></span></div>';
        const speed = finite(task.upload_speed) && task.upload_speed > 0 ? `${escape(bytes(task.upload_speed))}/s` : "速度未知";
        return `<div class="progress-label"><span>${escape(label)}</span>${known ? `<b>${Math.floor(percent)}%</b>` : ""}</div>${track}<div class="task-meta"><span>${escape(providerName(task.upload_provider))} · ${speed}</span><span>${escape(duration(task.upload_eta))}</span></div>`;
      }
      if (task.upload_status === "link_pending") return `<div class="task-meta"><span>${escape(state.data?.running && !task.error ? uploadPhase(task) || "结果待确认 / 链接待获取" : "结果待确认 / 链接待获取")}</span></div>`;
      return `<div class="task-meta"><span>${escape(bytes(task.size))} · ${escape(validationName(task))}</span><span>${escape(task.upload_status === "local" ? "本地模拟，未上传网盘" : statusInfo(task, true)[0])}</span></div>`;
    }
    const active = ["downloading", "validating"].includes(task.download_status);
    const known = finite(task.size) && task.size > 0 && finite(task.received);
    const percent = known ? Math.min(100, Math.max(0, task.received / task.size * 100)) : null;
    const receipt = finite(task.received) ? bytes(task.received) : "接收量未知";
    const size = finite(task.size) ? bytes(task.size) : "大小未知";
    let output = `<div class="progress-label"><span>${escape(finite(task.received) || active ? `${receipt} / ${size}` : size)}</span>${active && known ? `<b>${Math.floor(percent)}%</b>` : ""}</div>`;
    if (active) {
      const validating = task.download_status === "validating";
      output += `<div class="track ${validating ? "amber " : ""}${!known || validating ? "indeterminate" : ""}" role="progressbar" aria-label="${validating ? "正在校验，校验进度未知" : known ? "下载进度" : "下载进度未知"}"${known && !validating ? ` aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.floor(percent)}"` : ""}><span${known && !validating ? ` style="width:${percent}%"` : ""}></span></div>`;
      const current = finite(task.speed) && task.speed > 0 ? `${bytes(task.speed)}/s` : "测速中";
      const phase = task.download_phase === "retrying" ? task.download_note || "正在重试分块"
        : task.download_phase === "preparing" ? task.download_note || "正在读取文件信息"
        : task.download_phase === "waiting" ? "等待 Telegram 数据" : current;
      const average = finite(task.average_speed) && task.average_speed > 0 ? ` · 平均 ${bytes(task.average_speed)}/s` : "";
      output += `<div class="task-meta"><span>${validating ? "正在校验文件" : escape(phase + average)}</span><span>${validating ? "等待校验结果" : escape(duration(task.eta))}</span></div>`;
      if (task.resumed_bytes > 0) output += `<div class="task-meta"><span>${escape(`已恢复 ${bytes(task.resumed_bytes)} 的下载断点`)}</span></div>`;
    } else {
      output += `<div class="task-meta"><span>${escape(task.download_status === "completed" ? validationName(task) : statusInfo(task)[0])}</span><span>${escape(task.images?.length ? `${task.images.length} 张图片` : "暂无图片")}</span></div>`;
    }
    if (task.download_engine === "tdlib") output += '<div class="task-meta"><span>TDLib</span></div>';
    return output;
  }

  const imageLoads = new WeakMap();

  function cancelImageLoad(img) {
    imageLoads.get(img)?.();
    imageLoads.delete(img);
  }

  function loadImageWithRetry(img, url, { current, loaded, failed }) {
    cancelImageLoad(img);
    let timer = null;
    let attempts = 0;
    let cancelled = false;
    const cleanup = () => {
      clearTimeout(timer);
      img.onload = null;
      img.onerror = null;
    };
    imageLoads.set(img, () => { cancelled = true; cleanup(); });
    const active = () => !cancelled && current();
    const retry = () => {
      cleanup();
      if (!active()) return;
      if (attempts >= 2) { failed(); return; }
      attempts++;
      timer = setTimeout(start, attempts * 500);
    };
    const start = () => {
      if (!active()) return;
      img.onload = () => {
        cleanup();
        if (active()) loaded();
      };
      img.onerror = retry;
      const source = new URL(url);
      if (attempts && source.origin === location.origin) source.searchParams.set("_retry", `${Date.now()}-${attempts}`);
      img.src = source.href;
      // Lazy task thumbnails start their timeout only once the browser requests them.
      if (img.loading !== "lazy") timer = setTimeout(retry, 20000);
    };
    queueMicrotask(start);
  }

  function imageSlot(element, image, large = false) {
    const url = safeURL(image?.url);
    const broken = url && state.brokenImages.has(url);
    const key = JSON.stringify([url, image?.name, broken, large, image?.pending, image?.eager]);
    if (element.dataset.imageKey === key) return;
    element.dataset.imageKey = key;
    element.classList.add("image-slot");
    element.querySelectorAll("img").forEach(cancelImageLoad);
    element.replaceChildren();
    if (!url || broken) {
      const fallback = document.createElement("span");
      fallback.className = "image-fallback";
      fallback.innerHTML = icon(image?.pending ? "loader-circle" : "file") + (large ? `<span>${broken ? "图片加载失败" : image?.url ? "图片地址不可用" : "暂无展示图"}</span>` : "");
      element.append(fallback);
      element.dataset.imageState = image?.pending ? "loading" : broken ? "failed" : "empty";
      icons(fallback);
      if (image?.pending) fallback.querySelector(".lucide")?.classList.add("loading-spinner");
      return;
    }
    const img = document.createElement("img");
    img.alt = String(image.name || "素材展示图");
    img.referrerPolicy = "no-referrer";
    img.loading = large || image?.eager ? "eager" : "lazy";
    img.decoding = "async";
    element.dataset.imageState = "loading";
    element.append(img);
    loadImageWithRetry(img, url, {
      current: () => img.isConnected && element.dataset.imageKey === key,
      loaded: () => { element.dataset.imageState = "image"; },
      failed: () => {
        state.brokenImages.add(url);
        imageSlot(element, image, large);
        setError("images", "部分图片读取失败，可重试或点开图片重新获取。", "images");
      }
    });
  }

  function createRow(id) {
    const row = document.createElement("article");
    row.className = "task";
    row.dataset.taskId = id;
    row.innerHTML = `<input class="task-checkbox" type="checkbox"><button type="button" class="thumb-button" data-task-action="inspect"></button><div class="task-body"><div class="title-line"><button type="button" class="task-title" data-task-action="inspect"></button><span class="badge"></span></div><span class="badge row-cloud-badge" hidden></span><div class="task-sub"></div><div class="task-progress"></div><p class="error-note" hidden></p><button type="button" class="text-button row-retry" data-task-action="retry" hidden>${icon("rotate-cw")}重新下载</button><button type="button" class="text-button row-link" data-task-action="link" hidden>${icon("link")}重新获取链接</button><button type="button" class="text-button danger-button row-delete-cloud" data-task-action="delete-cloud" hidden>${icon("trash-2")}<span>删除云端文件</span></button><button type="button" class="text-button danger-button row-remove-record" data-task-action="remove-record" hidden>${icon("list-x")}移除记录</button></div><button type="button" class="task-tail" data-task-action="inspect" title="查看详情" aria-label="查看详情">${icon("chevron-right")}</button>`;
    icons(row);
    return row;
  }

  function updateRow(row, task) {
    const id = String(task.id);
    const upload = state.view === "upload" || (state.view === "history" && task.download_status === "completed")
      || (state.view === "library" && task.download_status !== "completed");
    const info = statusInfo(task, upload);
    row.classList.toggle("focused", state.active === id);
    row.classList.toggle("checked", state.selected.has(id));
    const checkbox = row.querySelector(".task-checkbox");
    checkbox.checked = state.selected.has(id);
    checkbox.disabled = Boolean(task.remote_device);
    checkbox.setAttribute("aria-label", `选择 ${taskName(task)}`);
    const title = row.querySelector(".task-title");
    title.textContent = taskName(task);
    title.setAttribute("aria-pressed", String(state.active === id));
    const badge = row.querySelector(".badge");
    badge.textContent = info[0];
    badge.className = `badge ${info[1]}`;
    const cloudBadge = row.querySelector(".row-cloud-badge");
    const cloudInfo = deletionInfo(task);
    cloudBadge.hidden = upload || !cloudInfo;
    cloudBadge.textContent = cloudInfo?.[0] || "";
    cloudBadge.className = `badge row-cloud-badge ${cloudInfo?.[1] || ""}`;
    row.querySelector(".task-sub").textContent = [task.filename, task.chat ? channelLabel(task.chat) : "", task.remote_device ? "其他设备" : ""].filter(Boolean).join(" · ") || "来源未提供";
    const thumb = row.querySelector(".thumb-button");
    thumb.setAttribute("aria-label", `查看 ${taskName(task)} 的详情`);
    imageSlot(thumb, task.images?.[0]);
    html(row.querySelector(".task-progress"), progressMarkup(task, upload));
    const error = row.querySelector(".error-note");
    error.hidden = !(task.cloud_delete_error || task.error || task.naming_error);
    error.textContent = redact(task.cloud_delete_error || task.error || task.naming_error);
    const retry = row.querySelector(".row-retry");
    retry.hidden = !canRetry(task);
    retry.disabled = isBusy();
    html(retry, `${icon("rotate-cw")}${task.resumable ? "继续下载" : "重新下载"}`);
    const link = row.querySelector(".row-link");
    link.hidden = task.remote_device || task.upload_status !== "link_pending";
    link.disabled = isBusy();
    const remove = row.querySelector(".row-delete-cloud");
    remove.hidden = !canDeleteCloud(task);
    remove.disabled = isBusy();
    remove.querySelector("span").textContent = deleteCloudLabel(task);
    const removeRecord = row.querySelector(".row-remove-record");
    removeRecord.hidden = !canRemoveRecord(task);
    removeRecord.disabled = isBusy() || removalBlocked(task);
    removeRecord.title = removalBlocked(task) ? "请先完成当前任务并确认云端结果" : "移除记录，保留本地文件和云端文件";
  }

  function renderFilters() {
    let tabs = [["all", "全部"], ["active", "进行中"], ["done", "已下载"], ["attention", "需处理"]];
    if (state.view === "upload") tabs = [["all", "全部"], ["waiting", "待上传"], ["active", "上传中"], ["done", "已完成"], ["attention", "待处理"]];
    if (state.view === "library") tabs = [["all", "全部"], ["done", "已校验"], ["pending", "待校验"], ["shared", "有分享链接"]];
    const filter = state.filters[state.view];
    const filterKey = tabs.map(([key]) => key).join(",");
    if ($("filters").dataset.filterKey !== `${state.view}:${filterKey}`) {
      html($("filters"), tabs.map(([key, label]) => `<button type="button" class="filter" data-filter="${key}" aria-pressed="false">${label}<small></small></button>`).join(""));
      $("filters").dataset.filterKey = `${state.view}:${filterKey}`;
    }
    for (const button of $("filters").children) {
      const selected = button.dataset.filter === filter.status;
      button.classList.toggle("active", selected);
      button.setAttribute("aria-pressed", String(selected));
      button.querySelector("small").textContent = state.data ? baseTasks().filter((task) => matchesStatus(task, button.dataset.filter)).length : "—";
    }
    const chats = savedChannels();
    if (filter.chat && !chats.some((row) => row.key === filter.chat)) filter.chat = "";
    const options = '<option value="">全部频道</option>' + chats.map((row) => `<option value="${escape(row.key)}">${escape(row.name)}</option>`).join("");
    if ($("channel-filter").dataset.options !== options) {
      $("channel-filter").innerHTML = options;
      $("channel-filter").dataset.options = options;
    }
    $("channel-filter").value = filter.chat;
  }

  function renderList() {
    if (!taskViews.has(state.view)) return;
    renderFilters();
    const tasks = filteredTasks();
    if (state.active === null && tasks.length) state.active = String(tasks[0].id);
    const visible = new Set(tasks.map((task) => String(task.id)));
    for (const [id, row] of state.rows) {
      row.hidden = !visible.has(id);
      if (!state.tasks.has(id)) { row.remove(); state.rows.delete(id); }
    }
    for (const task of tasks) {
      const id = String(task.id);
      if (!state.rows.has(id)) {
        const row = createRow(id);
        state.rows.set(id, row);
        $("task-list").append(row);
      }
      const row = state.rows.get(id);
      row.hidden = false;
      updateRow(row, task);
    }
    const hasFilters = Boolean(state.filters[state.view].query || state.filters[state.view].chat || state.filters[state.view].status !== "all");
    $("empty-state").hidden = tasks.length > 0;
    $("clear-filters").hidden = !hasFilters;
    if (!state.data) {
      text("empty-title", state.errors.has("workbench") ? "暂时无法读取任务" : "正在读取任务");
      text("empty-description", state.errors.has("workbench") ? "工作台接口不可用，可重试连接或前往设置。" : "等待工作台响应");
    } else if (hasFilters) {
      text("empty-title", "没有匹配的素材"); text("empty-description", "当前搜索或筛选下没有任务。");
    } else {
      text("empty-title", ({ download: "还没有下载任务", upload: "还没有可上传的素材", library: "素材库为空", history: "还没有任务记录" })[state.view]);
      text("empty-description", ({ download: state.config?.source_channel_url ? "当前来源尚无任务记录。" : "尚未配置来源频道。", upload: "已下载的素材会显示在这里。", library: "暂无下载成功或上传成功的素材。", history: "运行日志显示在下方。" })[state.view]);
    }
    text("result-count", state.data ? `${tasks.length} / ${baseTasks().length} 个素材` : "—");
    text("queue-status", state.view === "upload" ? "待校验素材将在上传前校验" : state.view === "library" ? "已收录素材" : state.data?.running ? "任务运行中" : state.data ? "当前空闲" : "状态未知");
    renderSelection(tasks);
    renderInspector();
  }

  function renderSelection(tasks = taskViews.has(state.view) ? filteredTasks() : []) {
    tasks = tasks.filter((task) => !task.remote_device);
    const checked = tasks.filter((task) => state.selected.has(String(task.id))).length;
    $("select-all").checked = tasks.length > 0 && checked === tasks.length;
    $("select-all").indeterminate = checked > 0 && checked < tasks.length;
    $("select-all").disabled = !tasks.length;
    const eligible = selectedUploadTasks();
    text("selection-count", state.selected.size ? `已选 ${state.selected.size} · 可处理 ${eligible.length}` : "未选择");
    $("clear-selection").hidden = !state.selected.size;
    const linkOnly = eligible.length && eligible.every((task) => task.upload_status === "link_pending");
    $("upload").querySelector("span").textContent = linkOnly ? `获取选中链接 (${eligible.length})` : eligible.length ? `上传 / 处理选中 (${eligible.length})` : "上传选中素材";
    $("upload").disabled = isBusy() || !eligible.length;
  }

  function renderInspector() {
    const task = activeTask();
    $("detail-empty").hidden = Boolean(task);
    $("detail-content").hidden = !task;
    if (!task) {
      $("detail-empty").querySelector("p").textContent = state.active ? "该素材已不在当前任务数据中" : "尚未选择素材";
      return;
    }
    const images = Array.isArray(task.images) ? task.images : [];
    let index = state.images.get(state.active) || 0;
    if (index >= images.length) index = 0;
    state.images.set(state.active, index);
    imageSlot($("preview"), images[index], true);
    const galleryKey = JSON.stringify([state.active, images]);
    if ($("preview-strip").dataset.gallery !== galleryKey) {
      $("preview-strip").replaceChildren();
      images.forEach((image, imageIndex) => {
        const button = document.createElement("button");
        button.type = "button";
        button.dataset.imageIndex = imageIndex;
        button.title = image.name || `图片 ${imageIndex + 1}`;
        button.setAttribute("aria-label", `查看 ${button.title}`);
        imageSlot(button, image);
        $("preview-strip").append(button);
      });
      $("preview-strip").dataset.gallery = galleryKey;
    }
    for (const button of $("preview-strip").children) {
      const selected = Number(button.dataset.imageIndex) === index;
      button.classList.toggle("active", selected);
      button.setAttribute("aria-pressed", String(selected));
    }
    text("photo-info", images.length ? `${index + 1} / ${images.length} 张` : "0 张图片");
    text("selected-name", taskName(task)); text("selected-filename", task.filename || "文件名未提供");
    text("detail-chat", channelLabel(task.chat)); text("detail-message", task.message_id ?? "未提供");
    const imageSources = {preceding_album: "前置图集（自动关联）", preceding_photo: "前置单图（自动关联）",
      document_thumbnail: "附件缩略图", zip: "ZIP 内图片", channel_cover: "频道已缓存封面"};
    text("detail-image-source", images.length ? imageSources[task.image_source] || "来源未记录" : "暂无图片");
    text("detail-image-messages", Array.isArray(task.image_message_ids) && task.image_message_ids.length ? task.image_message_ids.join(", ") : "无");
    text("detail-size", bytes(task.size)); text("detail-download", statusInfo(task)[0]);
    text("detail-validation", validationName(task)); text("detail-upload", statusInfo(task, true)[0]);
    text("detail-path", task.remote_device ? "文件位于其他设备" : task.local_path || "暂无本地路径"); text("detail-provider", providerName(task.upload_provider));
    text("detail-updated", updated(task.updated_at));
    html($("detail-progress"), progressMarkup(task, state.view === "upload" || task.upload_status === "uploading"
      || task.upload_status === "link_pending" || state.view === "library" && task.download_status !== "completed"));
    text("detail-error", redact(task.cloud_delete_error || task.error || task.naming_error));
    $("detail-error").hidden = !(task.cloud_delete_error || task.error || task.naming_error);
    const source = externalURL(task.source_url);
    $("source-link").hidden = !source;
    if (source) $("source-link").href = source; else $("source-link").removeAttribute("href");
    const share = task.upload_status === "deleted" || deletionPending(task) ? "" : externalURL(task.share_url);
    $("share-result").hidden = !share;
    text("share-link", share);
    if (share) $("share-link").href = share; else $("share-link").removeAttribute("href");
    $("open-task").hidden = !task.local_path; $("open-task").disabled = state.pending || !state.workbenchOK;
    $("retry-task").hidden = !canRetry(task); $("retry-task").disabled = isBusy();
    html($("retry-task"), `${icon("rotate-cw")}${task.resumable ? "继续下载" : "重新下载"}`);
    $("retry-link").hidden = task.remote_device || task.upload_status !== "link_pending"; $("retry-link").disabled = isBusy();
    $("delete-cloud-task").hidden = !canDeleteCloud(task); $("delete-cloud-task").disabled = isBusy();
    $("delete-cloud-task").querySelector("span").textContent = deleteCloudLabel(task);
    $("remove-record-task").hidden = !canRemoveRecord(task);
    $("remove-record-task").disabled = isBusy() || removalBlocked(task);
    $("remove-record-task").title = removalBlocked(task) ? "请先完成当前任务并确认云端结果" : "移除记录，保留本地文件和云端文件";
  }

  function renderMetrics() {
    const tasks = allTasks();
    let metrics;
    if (state.view === "upload") metrics = [
      ["待上传素材", tasks.filter((task) => task.download_status === "completed" && ["waiting", "local", "deleted"].includes(task.upload_status)).length, "个已下载文件", ""],
      ["正在上传", tasks.filter((task) => task.upload_status === "uploading").length, "个任务", "green"],
      ["上传已完成", tasks.filter((task) => task.upload_status === "completed" && !deletionPending(task)).length, "个素材", ""],
      ["需要处理", tasks.filter((task) => ["failed", "link_pending"].includes(task.upload_status)
        || ["pending", "failed"].includes(task.cloud_delete_status)).length, "个任务", "amber"]
    ];
    else if (state.view === "library") metrics = [
      ["素材总数", baseTasks().length, "个文件", ""], ["已校验", baseTasks().filter((task) => task.validation === "passed").length, "个文件", "green"],
      ["待校验", baseTasks().filter((task) => task.validation !== "passed").length, "个文件", "amber"],
      ["有分享链接", baseTasks().filter((task) => task.upload_status !== "deleted" && !deletionPending(task) && externalURL(task.share_url)).length, "个素材", ""]
    ];
    else {
      const downloading = tasks.filter((task) => task.download_status === "downloading");
      const speedKnown = downloading.length > 0 && downloading.every((task) => finite(task.speed));
      const received = tasks.filter((task) => finite(task.received));
      metrics = [["任务总数", tasks.length, "个素材文件", ""],
        ["实时下载速度", speedKnown ? `${bytes(downloading.reduce((sum, task) => sum + task.speed, 0))}/s` : "—", "", "green"],
        ["已接收数据", received.length ? bytes(received.reduce((sum, task) => sum + task.received, 0)) : "—", received.length && received.length !== tasks.length ? "已知接收量" : "", ""],
        ["需要处理", tasks.filter((task) => retryable.has(task.download_status) || (state.view === "history"
          && (["failed", "link_pending"].includes(task.upload_status) || ["pending", "failed"].includes(task.cloud_delete_status)))).length, "个任务", "amber"]];
    }
    html($("metrics"), metrics.map(([label, value, unit, tone]) => `<div class="metric ${tone}"><div class="metric-label">${label}</div><div class="metric-value">${escape(state.data ? value : "—")}<small>${unit}</small></div></div>`).join(""));
  }

  function catalogChannel(value) {
    const key = channelName(value).trim();
    if (!key) return "";
    const channel = savedChannels().find((row) => row.key === key || channelName(row.username) === key
      || Number.isSafeInteger(row.id) && row.id > 0 && String(-(1000000000000 + row.id)) === key);
    return channel?.id > 0 ? String(-(1000000000000 + channel.id)) : key;
  }

  function catalogTasks(message) {
    if (!catalogTaskIndex) {
      catalogTaskIndex = new Map();
      for (const task of allTasks()) {
        const key = `${catalogChannel(task.chat)}:${Number(task.message_id)}`;
        if (!catalogTaskIndex.has(key)) catalogTaskIndex.set(key, []);
        catalogTaskIndex.get(key).push(task);
      }
    }
    return catalogTaskIndex.get(`${catalogChannel(message.chat)}:${message.message_id}`) || [];
  }

  function catalogTask(message) {
    const tasks = catalogTasks(message).filter((task) => !task.remote_device);
    return tasks.find((task) => task.download_status === "completed")
      || tasks.find((task) => ["queued", "downloading", "validating"].includes(task.download_status))
      || tasks[0];
  }

  function catalogTransfer(message) {
    const tasks = catalogTasks(message);
    const downloaded = tasks.find((task) => !task.remote_device && task.download_status === "completed")
      || tasks.find((task) => task.download_status === "completed");
    const cloudTasks = tasks.filter((task) => ["quark_api", "quark_cli", "quark_browser"].includes(task.upload_provider));
    const deleted = cloudTasks.find((task) => task.upload_status === "deleted");
    const deletedBindings = new Set(cloudTasks.filter((task) => task.upload_status === "deleted")
      .map((task) => `${task.upload_target}:${task.upload_remote_fid}`));
    const uploaded = cloudTasks.find((task) => task.upload_status === "completed" && !deletionPending(task)
      && !(task.upload_remote_fid && deletedBindings.has(`${task.upload_target}:${task.upload_remote_fid}`)));
    const deleting = cloudTasks.find(deletionPending);
    const uploading = cloudTasks.find((task) => ["uploading", "link_pending", "failed"].includes(task.upload_status));
    return { downloaded, uploaded, uploading, deleting, deleted, task: catalogTask(message) || uploaded || downloaded || tasks[0] };
  }

  function catalogBadges(message) {
    const transfer = catalogTransfer(message);
    const badges = [];
    const badge = (label, tone, symbol, title = label) =>
      `<span class="badge ${tone}" title="${escape(title)}">${icon(symbol)}${escape(label)}</span>`;
    if (transfer.downloaded) {
      const remote = transfer.downloaded.remote_device;
      badges.push(badge(remote ? "已下载 · 其他设备" : "已下载", "", "circle-check",
        remote ? "其他设备的已完成下载记录，本机可另行下载" : "本机的已完成下载记录"));
    }
    const local = catalogTask(message);
    if (!transfer.downloaded || local && local.download_status !== "completed") {
      const status = local ? statusInfo(local) : ["未下载", "gray"];
      badges.push(badge(status[0], status[1], "arrow-down-to-line"));
    }
    if (transfer.uploaded) {
      badges.push(badge("已转存夸克", "", "cloud-check", "夸克上传已完成，记录已确认"));
    } else if (transfer.deleting) {
      badges.push(badge("云端删除待确认", "amber", "cloud-alert"));
    } else if (transfer.deleted) {
      badges.push(badge("云端已删除", "gray", "cloud-off"));
    } else if (transfer.uploading) {
      const status = ({ uploading: ["转存中", ""], link_pending: ["转存待确认", "amber"],
        failed: ["转存失败", "red"] })[transfer.uploading.upload_status];
      badges.push(badge(status[0], status[1], "cloud-upload"));
    }
    return badges.join("");
  }

  function visibleChannelMessages() {
    if (!canReadChannel()) return [];
    const query = $("channel-search").value.trim().toLocaleLowerCase();
    const filter = $("channel-transfer-filter").value;
    const format = $("channel-format").value;
    const rows = (state.catalog?.messages || []).filter((message) => {
      if (format !== "all" && !String(message.filename).toLowerCase().endsWith(`.${format}`)) return false;
      if (query && ![message.filename, message.text, message.message_id]
        .some((value) => String(value ?? "").toLocaleLowerCase().includes(query))) return false;
      const transfer = catalogTransfer(message);
      return filter === "all" || filter === "review" && needsPartReview(message)
        || filter === "new" && !transfer.downloaded && !transfer.uploaded
        || filter === "downloaded" && Boolean(transfer.downloaded)
        || filter === "transferred" && Boolean(transfer.uploaded);
    });
    const sort = $("channel-sort").value;
    return rows.sort((a, b) => sort === "name" ? String(a.filename).localeCompare(String(b.filename))
      : sort === "size" ? (a.size ?? Infinity) - (b.size ?? Infinity) || b.message_id - a.message_id
      : b.message_id - a.message_id);
  }

  function resourceName(message) {
    return String(message.filename || "").replace(/^@[\w]+\s+/, "").replace(/\.(rar|zip)$/i, "");
  }

  function rememberChannelView() {
    if (!state.catalog?.channel) return;
    state.channelViews.set(state.catalog.channel, {
      query: $("channel-search").value, filter: $("channel-transfer-filter").value,
      format: $("channel-format").value, sort: $("channel-sort").value,
      selected: new Set(state.catalogSelection), scroll: $("channel-catalog-pane").scrollTop
    });
  }

  function restoreChannelView(scope) {
    if (state.restoredScope === scope) return;
    state.restoredScope = scope;
    const saved = state.channelViews.get(scope);
    $("channel-search").value = saved?.query || "";
    $("channel-transfer-filter").value = saved?.filter || "all";
    $("channel-format").value = saved?.format || "all";
    $("channel-sort").value = saved?.sort || "latest";
    state.catalogSelection = new Set(saved?.selected || []);
    state.restoreCatalogScroll = saved?.scroll || 0;
  }

  function locallyDownloadableMessage(message) {
    const status = catalogTask(message)?.download_status;
    return !["completed", "queued", "downloading", "validating"].includes(status);
  }

  function downloadableMessage(message) {
    const transfer = catalogTransfer(message);
    return !transfer.downloaded && !transfer.uploaded && locallyDownloadableMessage(message);
  }

  function seriesLabel(message) {
    if (!message?.series) return "";
    const total = Number(message.series_total || 1);
    return `${message.series_name || "分卷系列"} · 已缓存 ${total} 个分卷`;
  }

  const partLabels = { candidate: "疑似分包", missing: "分卷不齐", first_only: "仅见首卷", check_tail: "核对尾卷", conflict: "卷号冲突" };
  const needsPartReview = (message) => Boolean(partLabels[message.model_part_state]);
  const isBundle = (message) => ["candidate", "confirmed"].includes(message.model_part_state);

  function partNotice(file) {
    switch (file.model_part_state) {
      case "conflict": return "卷号重复或总数冲突，已分开列出，请核对原消息";
      case "missing": {
        const absent = file.model_part_missing || [];
        const total = file.model_part_total;
        return `分卷不齐${total ? `（共 ${total} 卷）` : ""}：缺第 ${absent.join("、")}${absent.length === 8 ? " 等" : ""} 卷，请读取更多消息核对`;
      }
      case "first_only": return "仅见首卷，总卷数未知，请核对原消息";
      case "check_tail": return "编号连续，但每卷都一样大。总卷数未知，请核对是否还有尾卷";
      case "numbered": return `共 ${file.model_part_total} 卷，缓存编号已齐，文件完整性以下载校验为准`;
      case "confirmed": return "已手动确认同组，文件按消息顺序列出，未推断卷号";
      case "separate": return "已手动标为独立文件";
      default: return file.model_part_index != null ? "分卷需全部下载；总卷数未知，请核对原消息" : "";
    }
  }

  function modelGroupLabel(message) {
    if (!message?.model_group) return "";
    const total = Number(message.model_group_total || 1);
    return `${message.model_group_name || "模型组"} · ${total} 个版本 · ${message.model_group_file_total || 1} 个文件`;
  }

  function modelMembers(message) {
    return state.catalogModels.get(message?.model_group_key) || (message ? [message] : []);
  }

  function modelVersions(members) {
    const versions = new Map();
    for (const item of members) {
      const key = item.model_variant_key || item.series_key || String(item.message_id);
      if (!versions.has(key)) versions.set(key, []);
      versions.get(key).push(item);
    }
    return [...versions.values()].map((files) => files.sort((a, b) =>
      (a.model_part_index ?? a.series_index ?? 0) - (b.model_part_index ?? b.series_index ?? 0) || a.message_id - b.message_id));
  }

  function catalogDisplayGroups(rows) {
    const groups = new Map();
    for (const message of rows) {
      const merged = $("channel-group-mode").value === "model" && message.model_group;
      const key = merged ? `model:${message.model_group_key}` : message.message_id;
      if (!groups.has(key)) groups.set(key, { key, message, members: merged ? modelMembers(message) : [message], matches: [] });
      groups.get(key).matches.push(message);
    }
    return [...groups.values()];
  }

  function modelCover(members) {
    return members.find((item) => item.cover_url || item.full_cover_url) || members[0];
  }

  function downloadGroupKey(message) {
    if (message.model_variant_key && (message.model_part_index != null || message.model_part_state === "confirmed")) {
      return JSON.stringify([message.model_group_key, message.model_variant_key]);
    }
    if (!message.model_variant_key && message.series && message.series_key && message.series_index != null) {
      return `series:${message.series_key}`;
    }
    return message.message_id;
  }

  function relatedDownloadableMessages(message) {
    const key = downloadGroupKey(message);
    return (state.catalog?.messages || []).filter((item) => downloadGroupKey(item) === key && locallyDownloadableMessage(item));
  }

  function selectChannelMessages(matches, checked) {
    // Expand known volumes at selection time so the count, size and submitted IDs agree.
    const keys = new Set(matches.filter(downloadableMessage).map(downloadGroupKey));
    for (const item of state.catalog?.messages || []) {
      if (!keys.has(downloadGroupKey(item))) continue;
      if (!checked) state.catalogSelection.delete(item.message_id);
      else if (downloadableMessage(item)) state.catalogSelection.add(item.message_id);
    }
    renderCatalog();
  }

  function renderChannelLoading() {
    const scan = canReadChannel() ? state.data?.channel_scan || {} : {};
    const active = Boolean(state.scanRequested || state.data?.running && state.data.action === "channel-scan");
    const stage = state.scanRequested ? "connecting" : scan.stage || "";
    const box = $("channel-loading");
    box.hidden = !stage;
    box.dataset.stage = stage;
    $("channel-messages-section").setAttribute("aria-busy", String(active));
    const target = scan.target || state.config?.channel_message_limit || 100;
    const found = Number(scan.found || 0);
    const processed = Number(scan.processed || 0);
    const total = Number(scan.total || found);
    const ready = Number(scan.ready || 0);
    const failed = Number(scan.failed || 0);
    const elapsed = Math.max(0, Math.floor(Number(scan.elapsed_seconds || 0)));
    const terminal = ["completed", "failed", "cancelled"].includes(stage);
    let title, detail;
    if (active && scan.stop_requested) {
      title = "正在停止加载"; detail = `已读取 ${found} 条消息 · 封面已处理 ${processed}/${total}`;
    } else if (stage === "connecting") {
      title = "正在连接 Telegram"; detail = `本轮目标 ${target} 条压缩包消息`;
    } else if (stage === "scanning") {
      title = `正在读取消息 · ${found}/${target}`;
      detail = `已检查 ${scan.scanned || 0} 条原始消息 · 封面已处理 ${processed}/${found}`;
    } else if (stage === "covers") {
      title = `消息已读取 · 正在加载封面 ${processed}/${total}`;
      detail = `本轮 ${found} 条消息 · ${ready} 张封面可用${failed ? ` · ${failed} 张失败` : ""}${scan.cached ? ` · ${scan.cached} 张缓存` : ""}`;
    } else if (stage === "completed") {
      title = `加载完成 · 本轮 ${found} 条消息`;
      detail = `${ready} 张封面可用${failed ? ` · ${failed} 张失败` : ""}${scan.no_cover ? ` · ${scan.no_cover} 条无配图` : ""}${found < target ? ` · 目标 ${target} 条` : ""}`;
    } else if (stage === "cancelled") {
      title = "加载已停止"; detail = `已读取 ${found} 条消息 · ${ready} 张封面可用`;
    } else if (stage === "failed") {
      title = "加载失败"; detail = `已读取 ${found} 条消息 · ${redact(state.data?.error || "请查看任务日志")}`;
    } else { title = ""; detail = ""; }
    text("channel-loading-title", title);
    text("channel-loading-detail", detail);
    text("channel-loading-time", `${terminal ? "耗时" : "已用时"} ${elapsed} 秒`);
    html($("channel-loading-icon"), icon(active ? "loader-circle" : stage === "completed" ? "circle-check" : stage === "failed" ? "circle-alert" : "circle-pause"));
    $("channel-loading-icon").querySelector(".lucide")?.classList.toggle("loading-spinner", active);
    const bar = $("channel-loading-progress");
    bar.hidden = terminal;
    if (stage === "covers" && total) { bar.max = total; bar.value = processed; }
    else if (stage === "scanning") { bar.max = target; bar.value = found; }
    else bar.removeAttribute("value");
    text("channel-scan-status", stage ? active ? "加载中" : title
      : state.catalog?.scanned_at ? `最近读取 ${updated(state.catalog.scanned_at)}` : "尚未读取频道");
    return active;
  }

  function renderModelCard(row, group, canSelect, loading) {
    const badge = (label, tone, symbol) => `<span class="badge ${tone}">${icon(symbol)}${escape(label)}</span>`;
    const { message, members, matches } = group;
    const versions = modelVersions(members);
    const chosen = matches.filter(downloadableMessage);
    const checkbox = row.querySelector(".channel-checkbox");
    checkbox.setAttribute("aria-label", `选择 ${message.model_group_name} 中匹配的未下载文件`);
    checkbox.checked = chosen.length > 0 && chosen.every((item) => state.catalogSelection.has(item.message_id));
    checkbox.indeterminate = !checkbox.checked && chosen.some((item) => state.catalogSelection.has(item.message_id));
    checkbox.disabled = !canSelect || !chosen.length;
    row.classList.toggle("selected", checkbox.checked || checkbox.indeterminate);
    row.classList.toggle("focused", members.some((item) => item.message_id === state.resourceId));
    const picture = modelCover(members);
    const cover = row.querySelector(".channel-message-cover");
    cover.disabled = false;
    cover.dataset.channelAction = "inspect";
    cover.title = "查看版本与下载文件";
    cover.setAttribute("aria-label", `${message.model_group_name}：查看版本与下载文件`);
    imageSlot(cover, { url: picture.cover_url || picture.full_cover_url || "", name: message.model_group_name,
      pending: loading && members.some((item) => item.cover_status === "pending"), eager: true });
    const transfers = members.map(catalogTransfer);
    const downloaded = transfers.filter((item) => item.downloaded).length;
    const uploaded = transfers.filter((item) => item.uploaded).length;
    const active = members.filter((item) => ["queued", "downloading", "validating"].includes(catalogTask(item)?.download_status)).length;
    const badges = [downloaded ? badge(`已下载 ${downloaded}/${members.length}`, "", "check") : "",
      uploaded ? badge(`已转存 ${uploaded}/${members.length}`, "", "cloud-check") : "",
      active ? badge(`队列中 ${active}`, "amber", "download") : ""].join("") || badge("未下载", "gray", "arrow-down-to-line");
    const body = row.querySelector(".channel-message-body");
    if (row.dataset.cardKind !== "model") {
      body.innerHTML = `<div class="channel-message-copy">
        <div class="channel-message-head"><h2><button type="button" data-channel-action="inspect"></button></h2></div>
        <div class="channel-message-meta"><b class="resource-file-format"></b><span class="model-file-count"></span><span class="model-total-size"></span></div>
        <span class="resource-variant"></span><span class="resource-variant model-filter-note" hidden></span></div>
        <div class="channel-message-operation"><div class="channel-message-badges"></div><button type="button" class="model-open-button" data-channel-action="inspect">查看下载${icon("chevron-right")}</button></div>`;
      row.dataset.cardKind = "model"; icons(body);
    }
    const title = body.querySelector("h2 button");
    title.textContent = title.title = message.model_group_name;
    body.querySelector(".resource-file-format").textContent = `${versions.length} 个版本`;
    body.querySelector(".model-file-count").textContent = `${members.length} 个文件`;
    body.querySelector(".model-total-size").textContent = `${bytes(members.reduce((sum, item) => sum + (item.size || 0), 0))}${members.some((item) => !item.size) ? "+" : ""}`;
    const warning = members.find(needsPartReview);
    const label = warning ? partLabels[warning.model_part_state] : message.model_part_state === "confirmed" ? "已确认分包"
      : members.some((item) => item.model_batch) ? "多批次发布" : members.some((item) => item.model_part_index != null) ? "含分卷" : "";
    const variant = body.querySelector(".resource-variant");
    variant.textContent = [label, ...new Set(members.map((item) => item.model_variant || "标准版"))].filter(Boolean).join(" · ");
    variant.classList.toggle("review-warning", Boolean(warning));
    body.querySelector(".model-filter-note").hidden = matches.length === members.length;
    body.querySelector(".model-filter-note").textContent = `当前筛选匹配 ${matches.length} 个文件`;
    html(body.querySelector(".channel-message-badges"), badges);
  }

  function renderCatalog() {
    if (state.view !== "messages") return;
    $("channel-messages-section").dataset.mode = state.catalogMode;
    $("channel-grid-mode").setAttribute("aria-pressed", String(state.catalogMode === "grid"));
    $("channel-list-mode").setAttribute("aria-pressed", String(state.catalogMode === "list"));
    const rows = visibleChannelMessages();
    const groups = catalogDisplayGroups(rows);
    state.catalogGroups = new Map(groups.map((group) => [String(group.key), group]));
    const canAct = canLoadChannelMedia();
    const canScan = !isBusy() && canReadChannel();
    const canSelect = state.workbenchOK && canReadChannel() && !state.pending;
    const loading = renderChannelLoading();
    const selected = (state.catalog?.messages || []).filter((message) => state.catalogSelection.has(message.message_id) && downloadableMessage(message));
    state.catalogSelection = new Set(selected.map((message) => message.message_id));
    const selectable = rows.filter(downloadableMessage);
    $("channel-select-all").checked = selectable.length > 0 && selectable.every((message) => state.catalogSelection.has(message.message_id));
    $("channel-select-all").indeterminate = !$("channel-select-all").checked && selectable.some((message) => state.catalogSelection.has(message.message_id));
    $("channel-select-all").disabled = !canSelect || !selectable.length;
    $("channel-download-selected").disabled = !canAct || !selected.length;
    $("channel-download-upload-selected").disabled = !canAct || !selected.length;
    $("channel-load-older").hidden = !state.catalog?.has_more || !state.catalog?.oldest_scanned_id;
    $("channel-load-older").disabled = !canScan;
    const transfers = (state.catalog?.messages || []).map(catalogTransfer);
    const counts = { all: transfers.length, new: transfers.filter((item) => !item.downloaded && !item.uploaded).length,
      downloaded: transfers.filter((item) => item.downloaded).length, transferred: transfers.filter((item) => item.uploaded).length };
    counts.review = (state.catalog?.messages || []).filter(needsPartReview).length;
    html($("channel-status-tabs"), Object.entries({ all: "全部资源", new: "未下载", downloaded: "已下载", transferred: "已转存", review: "分包待核对" }).map(([key, label]) =>
      `<button type="button" data-catalog-filter="${key}" aria-pressed="${$("channel-transfer-filter").value === key}">${label}<span>${counts[key]}</span></button>`).join(""));
    text("channel-visible-count", $("channel-group-mode").value === "model" ? `${groups.length} 个模型 · ${rows.length} 个文件` : `${rows.length} 个文件`);
    text("channel-sort-label", ({ latest: "按发布时间排列", size: "按文件大小排列", name: "按名称排列" })[$("channel-sort").value]);
    const selectedGroups = new Set(selected.map((message) =>
      message.model_group && message.model_group_key ? `model:${message.model_group_key}`
        : message.series && message.series_key ? `series:${message.series_key}` : `message:${message.message_id}`));
    text("channel-selected-count", selected.length
      ? `已选择 ${selectedGroups.size} 个模型组 · ${selected.length} 个文件`
      : "未选择资源");
    const selectedSize = selected.reduce((sum, message) => sum + (message.size || 0), 0);
    text("channel-selected-size", selected.length ? `合计 ${bytes(selectedSize)}${selected.some((message) => !message.size) ? " · 部分大小未知" : ""}` : "当前频道");
    $("channel-clear-selection").hidden = !selected.length;
    const tasks = [...state.tasks.values()].filter((task) => !task.remote_device);
    const activeDownloads = tasks.filter((task) => ["downloading", "validating"].includes(task.download_status)).length;
    const queuedDownloads = tasks.filter((task) => task.download_status === "queued").length;
    text("channel-queue-status", activeDownloads || queuedDownloads ? `下载中 ${activeDownloads} · 等待 ${queuedDownloads}` : "下载队列空闲");
    text("channel-result-count", state.catalog ? `${rows.length} / ${state.catalog.messages.length} 条压缩包消息 · 已下载 ${transfers.filter((item) => item.downloaded).length} · 已转存 ${transfers.filter((item) => item.uploaded).length}` : "等待频道消息");
    const showEmpty = !rows.length;
    $("channel-empty").hidden = !showEmpty;
    $("channel-empty-action").hidden = loading || !canReadChannel() || Boolean(state.catalog?.messages.length);
    $("channel-empty-action").disabled = !canScan;
    if (showEmpty) {
      text("channel-empty-title", !savedChannels().length ? "尚未保存频道"
        : selectedChannel()?.forum && !selectedTopic() ? "请选择话题分区"
        : !canReadChannel() ? "尚未选择频道"
        : state.catalog?.messages.length ? "没有匹配的消息" : loading ? "正在读取消息" : state.catalog?.scanned_at ? "未找到 ZIP/RAR 消息" : "尚未获取频道消息");
      text("channel-empty-detail", state.catalog?.messages.length ? "试试其他文件名、消息 ID 或处理状态。" : "");
    }
    const list = $("channel-message-list");
    const visible = new Set(groups.map((group) => group.key));
    for (const [id, row] of state.catalogRows) {
      if (!visible.has(id)) { row.remove(); state.catalogRows.delete(id); }
    }
    groups.forEach((group, index) => {
      const { message, members, key } = group;
      const id = message.message_id;
      const merged = members.length > 1;
      let row = state.catalogRows.get(key);
      if (!row) {
        row = document.createElement("article");
        row.className = "channel-message";
        row.dataset.messageId = id;
        row.innerHTML = '<input type="checkbox" class="channel-checkbox"><button type="button" class="channel-message-cover" data-channel-action="preview"></button><div class="channel-message-body"></div>';
        state.catalogRows.set(key, row);
      }
      row.dataset.messageId = id;
      row.dataset.catalogKey = key;
      if (list.children[index] !== row) list.insertBefore(row, list.children[index] || null);
      if (merged) { renderModelCard(row, group, canSelect, loading); return; }
      delete row.dataset.cardKind;
      const checkbox = row.querySelector(".channel-checkbox");
      checkbox.setAttribute("aria-label", `选择 ${message.filename}`);
      checkbox.checked = state.catalogSelection.has(id);
      checkbox.disabled = !canSelect || !downloadableMessage(message);
      row.classList.toggle("selected", state.catalogSelection.has(id));
      row.classList.toggle("focused", state.resourceId === id);
      const cover = row.querySelector(".channel-message-cover");
      cover.dataset.channelAction = "preview";
      const pending = loading && message.cover_status === "pending" && !message.cover_url;
      const recoverable = ["failed", "cancelled"].includes(message.cover_status);
      cover.disabled = !message.cover_url && !(recoverable && canAct);
      cover.title = message.cover_url ? "放大图片" : pending ? "封面加载中" : recoverable ? `重新加载图片：${redact(message.cover_error || "图片未加载")}` : "暂无配图";
      cover.setAttribute("aria-label", `${message.filename}：${cover.title}`);
      imageSlot(cover, { url: message.cover_url || "", name: message.filename, pending, eager: true });
      const transfer = catalogTransfer(message);
      const task = transfer.task;
      const downloadLabel = (transfer.downloaded || transfer.uploaded) && locallyDownloadableMessage(message)
        ? "下载到本机" : "仅下载";
      const format = /\.zip$/i.test(message.filename) ? "ZIP" : "RAR";
      html(row.querySelector(".channel-message-body"), `
          <div class="channel-message-copy">
            <div class="channel-message-head"><h2><button type="button" data-channel-action="inspect" title="${escape(message.filename)}">${escape(resourceName(message))}</button></h2></div>
            <div class="channel-message-meta"><b class="resource-file-format">${format}</b><span>${escape(bytes(message.size))}</span><span class="resource-message-id" title="文件消息 ID">#${id}</span></div>
            ${message.model_group ? `<span class="resource-model-group" title="${escape(modelGroupLabel(message))}">${escape(modelGroupLabel(message))}</span>` : ""}
            ${message.model_group && message.model_variant !== "标准版" ? `<span class="resource-variant">${escape(message.model_variant)}</span>` : ""}
            ${needsPartReview(message) ? `<button type="button" class="text-button review-warning" data-channel-action="inspect">${partLabels[message.model_part_state]} · 查看</button>`
              : !message.model_group && message.series ? `<span class="resource-series" title="${escape(seriesLabel(message))}">${escape(seriesLabel(message))}</span>` : ""}
          </div>
          <div class="channel-message-operation">
            <div class="channel-message-badges">${catalogBadges(message)}</div>
            <div class="channel-message-actions">
              <button type="button" class="icon-button" data-channel-action="download" title="${downloadLabel}" aria-label="${downloadLabel}" ${!canAct || !locallyDownloadableMessage(message) ? "disabled" : ""}>${icon("arrow-down-to-line")}</button>
              <button type="button" class="icon-button" data-channel-action="download-upload" title="下载并上传" aria-label="下载并上传" ${!canAct || !locallyDownloadableMessage(message) ? "disabled" : ""}>${icon("cloud-upload")}</button>
            </div>
          </div>
          ${task && ["downloading", "validating", "queued"].includes(task.download_status) ? `<div class="resource-transfer-progress" title="${escape(statusInfo(task)[0])}" role="progressbar" aria-label="下载进度" ${task.size > 0 ? `aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.floor(Math.min(100, (task.received || 0) / task.size * 100))}"` : ""}><span style="width:${task.size > 0 ? Math.min(100, (task.received || 0) / task.size * 100) : 0}%"></span></div>` : ""}
      `);
    });
    renderResourceInspector();
    renderChannelPreview();
    if (state.restoreCatalogScroll !== null) {
      $("channel-catalog-pane").scrollTop = state.restoreCatalogScroll;
      state.restoreCatalogScroll = null;
    }
  }

  function openResourceInspector(message, trigger) {
    state.resourceId = message.message_id;
    state.resourceReturnFocus = trigger;
    state.resourceSelection.clear();
    const versions = modelVersions(modelMembers(message));
    if (versions.length === 1) for (const item of versions[0].filter(locallyDownloadableMessage)) state.resourceSelection.add(item.message_id);
    renderCatalog();
    $("resource-close").focus({ preventScroll: true });
  }

  function closeResourceInspector(focus = true) {
    const messageId = state.resourceId;
    state.resourceId = null;
    $("resource-inspector").hidden = true;
    $("channel-messages-section").classList.remove("with-resource");
    for (const row of state.catalogRows.values()) row.classList.remove("focused");
    if (focus) {
      const fallback = [...state.catalogRows.values()].find((row) => state.catalogGroups.get(row.dataset.catalogKey)?.members.some((item) => item.message_id === messageId));
      const trigger = state.resourceReturnFocus?.isConnected ? state.resourceReturnFocus : fallback?.querySelector("[data-channel-action='inspect']") || $("channel-search");
      trigger?.focus({ preventScroll: true });
    }
    state.resourceReturnFocus = null;
  }

  function renderPartReview(message) {
    const section = $("resource-review");
    const key = message.model_review_key;
    section.hidden = !key;
    if (!key) return;
    const stateName = message.model_part_state;
    const pending = stateName === "candidate";
    const decided = stateName === "separate" || stateName === "confirmed";
    const files = state.catalog.messages.filter((item) => item.model_review_key === key)
      .sort((a, b) => a.message_id - b.message_id);
    const reasons = {
      smaller_tail: "文件同名且连续发布，前面的文件大小固定，最后一个较小。",
      same_size: "同名大文件连续发布且大小相同，可能还有后续分包，也可能是重复发布。",
      sequence: "同格式的文件在短时间内连续编号，也可能是不同模型或章节。",
      numbered: "文件名带分卷编号。如果这些是独立模型，可以取消关联。"
    };
    text("review-title", `${pending ? "疑似分包" : stateName === "separate" ? "已标为独立文件" : stateName === "confirmed" ? "已确认同组" : "按卷号关联"} · ${files.length} 个文件`);
    text("review-reason", reasons[message.model_review_reason] || "");
    const list = $("review-files");
    list.hidden = !pending;
    if (pending) {
      if (list.dataset.group !== key) {
        list.dataset.group = key;
        list.innerHTML = files.map((item) => `<button type="button" data-review-file="${item.message_id}">
          <span>${escape(item.filename)}</span><small>#${item.message_id} · ${escape(bytes(item.size))} · ${escape(updated(item.date))}</small></button>`).join("");
      }
      for (const button of list.children) button.setAttribute("aria-pressed", String(Number(button.dataset.reviewFile) === message.message_id));
    }
    for (const button of section.querySelectorAll("[data-review]")) {
      button.hidden = button.dataset.review === "auto" ? !decided : button.dataset.review === "together" ? !pending : decided;
      button.disabled = state.pending || isBusy();
    }
    text("review-help", isBusy() ? "当前任务结束后可修改判断。" : pending
      ? "点击文件对照封面和原消息。确认后可一起下载，判断仅保存在本机。"
      : "判断仅保存在本机，不改动原文件。");
    if (isBundle(message) || message.model_part_index != null) {
      $("review-help").append(" 分包只下载，核对后请手动上传。");
    }
  }

  function renderResourceInspector() {
    const message = state.catalog?.messages.find((row) => row.message_id === state.resourceId);
    if (!message) { closeResourceInspector(false); return; }
    $("resource-inspector").hidden = false;
    $("channel-messages-section").classList.add("with-resource");
    const transfer = catalogTransfer(message);
    const members = modelMembers(message);
    const grouped = members.length > 1;
    const versionPicker = grouped || members.some((item) => item.model_part_index != null);
    const picture = grouped ? modelCover([message, ...members.filter((item) => item !== message)]) : message;
    const full = safeURL(picture.full_cover_url);
    imageSlot($("resource-picture"), { url: full && !state.brokenImages.has(full) ? full : picture.cover_url,
      name: message.filename, pending: message.cover_status === "pending" }, true);
    const canPreview = Boolean(picture.cover_url || picture.full_cover_url) || canLoadChannelMedia()
      && ["failed", "cancelled"].includes(picture.cover_status);
    $("resource-picture").disabled = $("resource-zoom").disabled = !canPreview;
    text("resource-picture-status", picture.full_cover_url ? "已缓存大图" : picture.cover_url ? "预览图片" : picture.cover_status === "pending" ? "图片加载中" : picture.cover_error || "暂无配图");
    text("resource-title", grouped ? message.model_group_name : resourceName(message));
    renderPartReview(message);
    renderModelVersions(members);
    html($("resource-badges"), catalogBadges(message));
    text("resource-filename", message.filename);
    text("resource-size", bytes(message.size));
    text("resource-format", /\.zip$/i.test(message.filename) ? "ZIP 压缩包" : "RAR 压缩包");
    const groupText = modelGroupLabel(message);
    $("resource-model-group").hidden = !groupText;
    text("resource-model-group", groupText);
    $("resource-series").hidden = !message.series;
    text("resource-series", seriesLabel(message));
    text("resource-channel", sourceTitle());
    text("resource-mid", `#${message.message_id}`);
    const photoId = message.cover_message_id || message.full_cover_message_id;
    text("resource-photo-id", photoId ? `#${photoId}` : "未记录");
    text("resource-association", !photoId ? "未记录" : photoId === message.message_id ? "附件缩略图" : "相邻消息匹配 · 待核对");
    text("resource-date", updated(message.date));
    const link = externalURL(message.source_url);
    $("resource-source").hidden = !link;
    if (link) $("resource-source").href = link; else $("resource-source").removeAttribute("href");
    text("resource-caption", message.text || "");
    $("resource-caption-section").hidden = !message.text;
    text("resource-local", transfer.task && !transfer.task.remote_device && transfer.task.local_path || state.config?.inbox_dir || "尚未配置");
    text("resource-cloud", transfer.uploaded?.upload_target || state.data?.upload_target || "尚未配置");
    const share = externalURL(transfer.uploaded?.share_url);
    $("resource-cloud-link").hidden = !share;
    if (share) $("resource-cloud-link").href = share; else $("resource-cloud-link").removeAttribute("href");
    $("resource-task").hidden = !transfer.task;
    const ready = versionPicker ? members.some((item) => state.resourceSelection.has(item.message_id) && locallyDownloadableMessage(item)) : locallyDownloadableMessage(message);
    $("resource-download").disabled = $("resource-download-upload").disabled = !canLoadChannelMedia() || !ready;
    $("resource-download").querySelector("span").textContent = versionPicker ? "下载所选文件" : (transfer.downloaded || transfer.uploaded) && locallyDownloadableMessage(message) ? "下载到本机" : "仅下载";
  }

  function renderModelVersions(members) {
    const show = members.length > 1 || members.some((item) => item.model_part_index != null);
    $("resource-versions-section").hidden = !show;
    if (!show) return;
    const versions = modelVersions(members);
    const visible = new Set(versions.map((files) => files[0].message_id));
    for (const [key, row] of state.resourceVersionRows) if (!visible.has(key)) { row.remove(); state.resourceVersionRows.delete(key); }
    const canAct = canLoadChannelMedia();
    for (const id of state.resourceSelection) if (!members.some((item) => item.message_id === id && locallyDownloadableMessage(item))) state.resourceSelection.delete(id);
    versions.forEach((files, index) => {
      const first = files[0];
      const id = first.message_id;
      let row = state.resourceVersionRows.get(id);
      if (!row) {
        row = document.createElement("section"); row.className = "model-version"; row.dataset.versionId = id;
        row.innerHTML = `<div class="model-version-head"><label><input type="checkbox" class="resource-version-check"><strong></strong></label><button type="button" data-model-action="version-download">${icon("download")}<span>下载此版本</span></button></div><p class="model-version-note"></p><div class="model-version-files"></div>`;
        state.resourceVersionRows.set(id, row); icons(row);
      }
      if ($("resource-versions").children[index] !== row) $("resource-versions").insertBefore(row, $("resource-versions").children[index] || null);
      row.querySelector("strong").textContent = `${first.model_variant || "标准版"} · ${/\.zip$/i.test(first.filename) ? "ZIP" : "RAR"}${first.model_batch ? ` · 批次 #${first.model_batch}` : ""}`;
      const available = files.filter(locallyDownloadableMessage);
      const check = row.querySelector("input");
      check.checked = available.length > 0 && available.every((item) => state.resourceSelection.has(item.message_id));
      check.indeterminate = !check.checked && available.some((item) => state.resourceSelection.has(item.message_id));
      check.disabled = !available.length || state.pending;
      row.querySelector("[data-model-action]").disabled = !canAct || !available.length;
      const note = row.querySelector(".model-version-note");
      note.classList.toggle("review-warning", needsPartReview(first));
      note.textContent = [`${files.length} 个文件`, `${bytes(files.reduce((sum, item) => sum + (item.size || 0), 0))}${files.some((item) => !item.size) ? "+" : ""}`, partNotice(first)].filter(Boolean).join(" · ");
      const container = row.querySelector(".model-version-files");
      const fileIds = new Set(files.map((item) => String(item.message_id)));
      for (const child of [...container.children]) if (!fileIds.has(child.dataset.messageId)) child.remove();
      files.forEach((file, order) => {
        let entry = container.querySelector(`[data-message-id="${file.message_id}"]`);
        if (!entry) {
          entry = document.createElement("div"); entry.className = "model-file"; entry.dataset.messageId = file.message_id;
          entry.innerHTML = `<div class="model-file-copy"><button type="button" data-model-action="inspect-file"></button><small></small><div class="channel-message-badges"></div></div><button type="button" class="icon-button" data-model-action="file-download" title="仅下载这个文件" aria-label="仅下载这个文件">${icon("arrow-down-to-line")}</button>`;
          icons(entry);
        }
        if (container.children[order] !== entry) container.insertBefore(entry, container.children[order] || null);
        entry.querySelector("[data-model-action='inspect-file']").textContent = file.filename;
        entry.querySelector("small").textContent = `${bytes(file.size)} · #${file.message_id}${file.model_part_index != null ? ` · 分卷 ${file.model_part_index}` : ""}`;
        html(entry.querySelector(".channel-message-badges"), catalogBadges(file));
        entry.querySelector("[data-model-action='file-download']").disabled = !canAct || !locallyDownloadableMessage(file);
        entry.classList.toggle("active", state.resourceId === file.message_id);
      });
    });
    const selected = members.filter((item) => state.resourceSelection.has(item.message_id) && locallyDownloadableMessage(item));
    text("resource-version-summary", selected.length ? `已选 ${selected.length} 个文件 · ${bytes(selected.reduce((sum, item) => sum + (item.size || 0), 0))}` : "请选择版本，或点击“下载此版本”");
  }

  function renderSidebarSources() {
    const query = $("sidebar-source-search").value.trim().toLocaleLowerCase();
    const rows = savedChannels().filter((row) => !query || [row.name, row.title, row.username, row.key,
      ...(row.topics || []).map((topic) => topic.title)].some((value) => String(value || "").toLocaleLowerCase().includes(query)));
    const busy = isBusy();
    html($("sidebar-source-list"), rows.map((row) => {
      const active = selectedChannel()?.key === row.key;
      const expanded = Boolean(query || (state.sidebarTopics.get(row.key) ?? active));
      return `<div class="sidebar-source-group"><div class="sidebar-source-row ${active ? "active" : ""}">
        <button type="button" data-source-select="${escape(row.key)}" title="${escape(row.name)}" ${busy ? "disabled" : ""} ${active ? 'aria-current="true"' : ""}><span class="channel-avatar">${avatarMarkup(row)}</span><span class="sidebar-source-copy"><strong>${escape(row.name)}</strong><small>${escape(channelSubtitle(row))}</small></span></button>
        ${row.forum ? `<button type="button" class="icon-button" data-source-expand="${escape(row.key)}" title="展开或收起话题" aria-label="${escape(row.name)}的话题" aria-expanded="${expanded}">${icon(expanded ? "chevron-down" : "chevron-right")}</button>` : ""}</div>
        ${row.forum && expanded ? `<div class="sidebar-topic-list">${(row.topics || []).map((topic) => `<button type="button" data-source-select="${escape(row.key)}" data-source-topic="${topic.topic_id}" ${busy ? "disabled" : ""} ${active && selectedTopic()?.topic_id === topic.topic_id ? 'aria-current="true"' : ""} title="${escape(topic.title)}">${icon("hash")}<span>${escape(topic.title)}</span></button>`).join("") || `<button type="button" data-source-scan="${escape(row.key)}" ${busy ? "disabled" : ""}>${icon("refresh-cw")}获取话题</button>`}</div>` : ""}</div>`;
    }).join(""));
    $("sidebar-source-empty").hidden = Boolean(rows.length);
    text("sidebar-source-empty", savedChannels().length ? "没有匹配的频道" : "暂无已保存频道");
  }

  function renderChannelSwitcher() {
    const rows = savedChannels();
    const current = selectedChannel();
    const select = $("channel-select");
    select.value = current?.key || "";
    select.disabled = isBusy() || !rows.length;
    text("channel-selected-title", current?.name || (rows.length ? "选择频道" : "尚未保存频道"));
    text("channel-active-hint", current ? channelSubtitle(current) : rows.length ? `${rows.length} 个已保存频道` : "");
    html($("channel-selected-avatar"), avatarMarkup(current));
    const link = externalURL(current?.url);
    const open = $("channel-open-current");
    if (link) open.href = link; else open.removeAttribute("href");
    open.setAttribute("aria-disabled", String(!link));
    open.tabIndex = link ? 0 : -1;
    open.title = link ? `打开 ${current.name}` : "当前频道暂无可打开的公开链接";
    const edit = $("channel-edit-current");
    edit.dataset.channelManagement = "edit";
    edit.dataset.channelKey = current?.key || "";
    edit.disabled = !current || channelDirectoryBusy();
    const remove = $("channel-remove-current");
    remove.disabled = true;
    remove.title = current ? "请先切换到其他频道，再在来源频道管理中删除此频道" : "尚未选择频道";
    renderTopicSwitcher();
    if (select.disabled && state.pickerOpen) closeChannelPicker(false);
    renderChannelOptions();
    const joined = state.joinedChannels;
    const scanning = state.joinedScanRequested || state.data?.running && state.data.action === "telegram-channels-scan";
    const status = $("joined-channel-status");
    status.dataset.stage = joined?.stage || "idle";
    text("joined-channel-status", scanning ? "正在获取账号频道"
      : joined?.stage === "failed" ? `获取失败：${redact(joined.error || "请重试")}；已保存频道保留`
      : joined?.stage === "cancelled" ? "获取已停止，已保存频道保留"
      : joined?.stage === "completed" ? `获取 ${joined.found || 0} 个 · 新增 ${joined.added || 0} 个 · 更新 ${joined.updated || 0} 个${joined.scanned_at ? ` · ${updated(joined.scanned_at)}` : ""}`
      : "");
    $("scan-joined-channels").disabled = isBusy() || !state.configLoaded || scanning;
    $("scan-joined-channels").title = state.data?.running && !scanning
      ? `正在${actionLabels[state.data.action] || "执行其他任务"}，结束后可获取账号频道` : "";
    html($("scan-joined-channels"), `${icon(scanning ? "loader-circle" : "radio-tower")}${scanning ? "获取中" : joined?.stage === "completed" ? "重新获取频道" : "获取账号频道"}`);
    $("scan-joined-channels").querySelector(".lucide")?.classList.toggle("loading-spinner", Boolean(scanning));
  }

  function channelSubtitle(row) {
    const kind = row.forum ? "话题群组" : row.kind === "supergroup" ? "超级群组" : "频道";
    return row.username ? `${kind} · @${row.username}` : `私有${kind} · ${row.key}`;
  }

  function topicScanLabel(key) {
    const scan = state.data?.telegram_topics;
    if (state.topicScanRequested === key || scan?.channel === key && scan.stage === "loading") return "正在获取话题";
    if (scan?.channel === key && scan.stage === "failed") return `获取失败：${redact(scan.error || "请重试")}；原列表保留`;
    if (scan?.channel === key && scan.stage === "cancelled") return "获取已停止，原列表保留";
    const row = channelFor(key);
    return row?.topics_scanned_at ? `${row.topics?.length || 0} 个话题 · ${updated(row.topics_scanned_at)}` : "尚未获取话题";
  }

  function topicOptions(row) {
    return '<option value="0">请选择话题</option>' + (row?.topics || []).map((topic) =>
      `<option value="${topic.topic_id}">${escape(topic.title)}${topic.closed ? " · 已关闭" : ""}${topic.hidden ? " · 已隐藏" : ""}</option>`).join("");
  }

  function renderTopicSwitcher() {
    const row = selectedChannel();
    $("channel-topic-bar").hidden = !row?.forum;
    if (!row?.forum) return;
    const select = $("channel-topic-select");
    html(select, topicOptions(row));
    select.value = String(selectedTopic()?.topic_id || 0);
    select.disabled = isBusy();
    $("refresh-channel-topics").disabled = isBusy();
    text("channel-topic-status", topicScanLabel(row.key));
  }

  function avatarMarkup(row) {
    const initial = Array.from(String(row?.name || row?.title || row?.username || "").trim())[0] || "";
    const url = String(row?.avatar_url || "");
    const source = /^\/api\/channel-avatar\/[0-9]+(?:\?[^#]*)?$/.test(url) && !state.failedAvatars.has(url) ? url : "";
    return `<span aria-hidden="true">${initial ? escape(initial.toLocaleUpperCase()) : icon("radio-tower")}</span>${source ? `<img src="${escape(source)}" alt="" decoding="async">` : ""}`;
  }

  function filteredChannelOptions() {
    const query = $("channel-picker-search").value.trim().toLocaleLowerCase();
    return savedChannels().filter((row) => !query
      || [row.name, row.title, row.username, row.key].some((value) => String(value ?? "").toLocaleLowerCase().includes(query)));
  }

  function renderChannelOptions() {
    if (!state.pickerOpen) return;
    const rows = filteredChannelOptions();
    const selected = selectedChannel()?.key;
    html($("channel-options"), rows.map((row) => `<div id="channel-option-${escape(row.key)}" class="channel-option" role="option" aria-selected="${row.key === selected}" title="${escape(row.name || row.title)}" data-channel-option data-channel-key="${escape(row.key)}">
      <span class="channel-avatar avatar-tone-${Number(row.id || 0) % 4}" aria-hidden="true">${avatarMarkup(row)}</span>
      <span class="channel-option-copy"><strong>${escape(row.name || row.title || row.key)}</strong><small>${escape(channelSubtitle(row))}${row.verified ? " · 已认证" : ""}</small></span>
      ${row.key === selected ? icon("check") : ""}
    </div>`).join(""));
    $("channel-picker-empty").hidden = Boolean(rows.length);
    if (!rows.some((row) => row.key === state.pickerFocusKey)) state.pickerFocusKey = rows[0]?.key || "";
    highlightChannelOption();
  }

  function highlightChannelOption(scroll = false) {
    let focused = null;
    for (const option of $("channel-options").children) {
      const active = option.dataset.channelKey === state.pickerFocusKey;
      option.classList.toggle("picker-focused", active);
      if (active) focused = option;
    }
    const search = $("channel-picker-search");
    if (focused) search.setAttribute("aria-activedescendant", focused.id);
    else search.removeAttribute("aria-activedescendant");
    if (scroll && focused) focused.scrollIntoView({ block: "nearest" });
  }

  function openChannelPicker() {
    if ($("channel-select").disabled) return;
    state.pickerOpen = true;
    $("channel-picker-search").value = "";
    state.pickerFocusKey = selectedChannel()?.key || savedChannels()[0]?.key || "";
    $("channel-picker-panel").hidden = false;
    $("channel-select").setAttribute("aria-expanded", "true");
    renderChannelOptions();
    highlightChannelOption(true);
    $("channel-picker-search").focus({ preventScroll: true });
  }

  function closeChannelPicker(focus = true) {
    state.pickerOpen = false;
    $("channel-picker-panel").hidden = true;
    $("channel-select").setAttribute("aria-expanded", "false");
    $("channel-picker-search").removeAttribute("aria-activedescendant");
    if (focus) $("channel-select").focus({ preventScroll: true });
  }

  function updatePreviewZoom() {
    const image = $("channel-preview-image");
    const zoomed = state.previewZoom > 1;
    image.style.width = zoomed ? `${state.previewZoom * 100}%` : "";
    image.style.maxWidth = zoomed ? "none" : "";
    image.style.maxHeight = zoomed ? "none" : "";
    text("channel-zoom-level", `${Math.round(state.previewZoom * 100)}%`);
    $("channel-zoom-out").disabled = !zoomed;
    $("channel-zoom-in").disabled = state.previewZoom >= 3;
  }

  function openChannelPreview(message, trigger) {
    state.previewReturnFocus = trigger;
    state.previewZoom = 1;
    state.previewMessageId = message.message_id;
    state.previewPhotoId = null;
    text("channel-preview-title", message.filename);
    const image = $("channel-preview-image");
    image.alt = `频道消息 ${message.message_id} 的封面`;
    cancelImageLoad(image);
    image.removeAttribute("src");
    delete image.dataset.sourceUrl;
    updatePreviewZoom();
    $("channel-preview-dialog").showModal();
    $("channel-preview-close").focus();
    renderChannelPreview();
    if (!message.full_images?.length || channelPreviewImages(message).some((item) => !item.full_cover_url)) void loadChannelFullImage(message.message_id);
  }

  function channelPreviewImages(message) {
    if (message.full_images?.length) return message.full_images.map((item, index) => ({ ...item,
      cover_url: item.message_id === message.cover_message_id || !message.cover_message_id && index === 0 ? message.cover_url : "" }));
    return [{ ...message, message_id: message.full_cover_message_id || message.cover_message_id || message.message_id }];
  }

  function selectChannelPhoto(index) {
    const message = state.catalog?.messages.find((row) => row.message_id === state.previewMessageId);
    if (!message) return;
    const images = channelPreviewImages(message);
    if (index < 0 || index >= images.length) return;
    state.previewPhotoId = images[index].message_id;
    state.previewZoom = 1;
    updatePreviewZoom();
    const canvas = $("channel-preview-image").parentElement;
    canvas.scrollTop = canvas.scrollLeft = 0;
    renderChannelPreview();
    const thumbnail = $("channel-preview-strip").querySelector('[aria-pressed="true"]');
    thumbnail?.focus({ preventScroll: true });
    thumbnail?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }

  function renderChannelPreview() {
    if (!$("channel-preview-dialog").open) return;
    const message = state.catalog?.messages.find((row) => row.message_id === state.previewMessageId);
    if (!message) return;
    const images = channelPreviewImages(message);
    let index = images.findIndex((item) => item.message_id === state.previewPhotoId);
    if (index < 0) index = 0;
    const selected = images[index];
    state.previewPhotoId = selected.message_id;
    const photoKey = `${message.message_id}:${selected.message_id}`;
    const candidate = safeURL(selected.full_cover_url);
    const full = state.brokenImages.has(candidate) ? "" : candidate;
    const cover = safeURL(selected.cover_url);
    const source = full || (state.brokenImages.has(cover) ? "" : cover);
    const image = $("channel-preview-image");
    image.alt = `${message.filename}，第 ${index + 1} 张，共 ${images.length} 张`;
    image.hidden = !source;
    if (!source) {
      cancelImageLoad(image);
      image.removeAttribute("src");
      delete image.dataset.sourceUrl;
    }
    if (source && image.dataset.sourceUrl !== source) {
      image.dataset.sourceUrl = source;
      const revision = state.channelRevision;
      loadImageWithRetry(image, source, {
        current: () => $("channel-preview-dialog").open && revision === state.channelRevision
          && state.previewMessageId === message.message_id && state.previewPhotoId === selected.message_id && image.dataset.sourceUrl === source,
        loaded: () => {
          if (full) {
            state.previewErrors.delete(photoKey);
            renderChannelPreview();
          }
        },
        failed: () => {
          state.brokenImages.add(source);
          state.previewErrors.set(photoKey, "图片缓存读取失败，可重新获取；已有预览图会保留");
          renderChannelPreview();
        }
      });
    }
    const albumLoading = message.full_status === "loading" || state.previewRequested.has(message.message_id);
    const loading = selected.full_status === "loading" || selected.full_status === "pending" && albumLoading || state.previewRequested.has(message.message_id);
    const error = state.previewErrors.get(photoKey) || state.previewErrors.get(message.message_id) || selected.full_error;
    const failed = !loading && (Boolean(error) || !full && ["failed", "cancelled"].includes(selected.full_status)
      || candidate && state.brokenImages.has(candidate) || !source && state.brokenImages.has(cover));
    const ready = images.filter((item) => item.full_cover_url && item.full_status === "ready").length;
    text("channel-preview-status-text", loading ? `正在加载图集 · ${ready}/${images.length} 张就绪` : failed ? `高清图未加载：${redact(error || "请重试")}`
      : full ? selected.full_quality === "document_thumbnail" ? "附件预览图" : selected.full_quality === "large" ? "清晰大图（非最大尺寸）" : "最大尺寸图" : "预览图");
    html($("channel-preview-status-icon"), icon(loading ? "loader-circle" : failed ? "circle-alert" : full ? "image" : "eye"));
    $("channel-preview-status-icon").querySelector(".lucide")?.classList.toggle("loading-spinner", loading);
    $("channel-preview-retry").hidden = !failed;
    $("channel-preview-retry").disabled = albumLoading || !canLoadChannelMedia();
    $("channel-preview-original").disabled = albumLoading || !canLoadChannelMedia();
    $("channel-preview-status").dataset.stage = loading ? "loading" : failed ? "failed" : "ready";
    $("channel-preview-gallery").hidden = images.length < 2;
    $("channel-preview-prev").disabled = index === 0;
    $("channel-preview-next").disabled = index === images.length - 1;
    text("channel-preview-count", `${index + 1} / ${images.length}`);
    const thumbnailFocused = $("channel-preview-strip").contains(document.activeElement);
    html($("channel-preview-strip"), images.map((item, position) => {
      const url = [item.full_cover_url, item.cover_url].map(safeURL).find((url) => url && !state.brokenImages.has(url));
      const failed = ["failed", "cancelled"].includes(item.full_status) || state.brokenImages.has(safeURL(item.full_cover_url));
      return `<button type="button" data-photo-index="${position}" aria-label="查看第 ${position + 1} 张图片" aria-pressed="${position === index}" title="第 ${position + 1} 张${failed ? ' · 加载失败' : ''}">${url ? `<img src="${escape(url)}" alt="" decoding="async">` : icon(failed ? "image-off" : "image")}${failed ? '<span class="gallery-image-error">!</span>' : ""}</button>`;
    }).join(""));
    if (thumbnailFocused) $("channel-preview-strip").querySelector('[aria-pressed="true"]')?.focus({ preventScroll: true });
  }

  async function loadChannelFullImage(id, original = false, photoId = 0) {
    if (!canLoadChannelMedia() || state.previewRequested.has(id)) return;
    const revision = state.channelRevision;
    const message = state.catalog?.messages.find((row) => row.message_id === id);
    const selected = message && channelPreviewImages(message).find((item) => item.message_id === photoId);
    const refresh = [selected?.full_cover_url || message?.full_cover_url, selected?.cover_url || message?.cover_url].some((url) => state.brokenImages.has(safeURL(url)));
    state.previewErrors.delete(id);
    if (selected) state.previewErrors.delete(`${id}:${photoId}`);
    state.previewRequested.add(id);
    renderChannelPreview();
    try {
      await post("/api/channel-cover", { id, original, gallery: true,
        ...(photoId && message?.full_images?.length ? { photo_id: photoId } : {}), ...(refresh ? { refresh: true } : {}) });
      if (revision !== state.channelRevision) return;
      await Promise.all([refreshCatalog(), refreshWorkbench()]);
    } catch (error) {
      if (revision === state.channelRevision) state.previewErrors.set(id, error.message);
    } finally {
      if (revision === state.channelRevision) {
        state.previewRequested.delete(id);
        renderChannelPreview();
      }
    }
  }

  function renderHeader() {
    const data = state.data;
    const source = state.config?.source_channel_url;
    const subtitle = ({ messages: sourceTitle() || "已保存频道", download: source ? sourceTitle() || channelLabel(source) : "尚未配置来源频道", upload: data?.upload_target || "上传目标尚未读取", library: "已下载或已上传的素材", history: "任务状态与运行日志", channels: `${savedChannels().length} 个已保存频道`, settings: "本地配置" })[state.view];
    text("page-subtitle", state.view === "drafts" ? "已上传素材 · 商品资料 · 千牛待审核商品" : state.configLoaded || state.view !== "download" ? subtitle : "来源配置尚未读取");
    text("page-title", views[state.view]);
    $("channel-header-picker").hidden = state.view !== "messages";
    $("channel-message-actions").hidden = state.view !== "messages";
    $("channel-source-actions").hidden = state.view !== "messages";
    $("page-channel-avatar").hidden = true;
    if (state.view === "messages") {
      text("page-subtitle", selectedChannel() ? channelSubtitle(selectedChannel()) : "已保存频道");
    }
    text("download-source", source ? sourceTitle() || channelLabel(source) : state.configLoaded ? "尚未配置来源频道" : "来源配置尚未读取");
    text("upload-target", data?.upload_target || "未配置");
    const runningLabel = actionLabels[data?.action] || "执行任务";
    const connectionLabel = !state.workbenchOK ? state.errors.has("workbench") ? "接口连接失败" : "正在读取状态"
      : data.running ? `${taskBelongsToPage() ? "正在" : "后台正在"}${runningLabel}` : "工作台可用";
    $("connection").querySelector("span:last-child").textContent = connectionLabel;
    $("connection").querySelector(".status-dot").className = `status-dot ${!state.workbenchOK ? state.errors.has("workbench") ? "error" : "unknown" : data.running ? "busy" : ""}`;
    $("connection").title = connectionLabel;
    $("connection").setAttribute("aria-label", connectionLabel);
    $("download").hidden = state.view !== "download";
    $("download").disabled = isBusy() || !state.configLoaded || Boolean(source && !canReadChannel());
    $("download-upload").hidden = state.view !== "download";
    $("download-upload").disabled = $("download").disabled;
    $("scan-channel").hidden = state.view !== "messages";
    $("scan-channel").disabled = isBusy() || !canReadChannel();
    const scanning = state.scanRequested || data?.running && data.action === "channel-scan";
    html($("scan-channel"), `${icon(scanning ? "loader-circle" : "messages-square")}${scanning ? "获取中" : "获取频道消息"}`);
    $("scan-channel").querySelector(".lucide")?.classList.toggle("loading-spinner", Boolean(scanning));
    $("stop").hidden = !taskBelongsToPage();
    $("stop").disabled = state.pending || !state.workbenchOK || !data?.task_id || Boolean(data?.stop_requested);
    $("stop").dataset.taskId = data?.task_id || "";
    $("stop").dataset.action = data?.action || "";
    html($("stop"), `${icon("square")}${data?.stop_requested ? "正在停止" : `停止${runningLabel}`}`);
    $("stop").title = data?.running && !data.task_id ? "请重启本地程序后再停止任务" : `停止${runningLabel}`;
    $("open-downloads").hidden = !["download", "library", "settings"].includes(state.view);
    $("open-downloads").disabled = state.pending || (!data && !state.configLoaded);
    const cloudURL = externalURL(data?.upload_target);
    $("open-cloud").hidden = state.view !== "upload" || !cloudURL;
    if (cloudURL) $("open-cloud").href = cloudURL; else $("open-cloud").removeAttribute("href");
    $("upload").hidden = !["upload", "library"].includes(state.view);
    $("open-naming").hidden = !["upload", "library"].includes(state.view);
    $("open-naming").disabled = isBusy() || !allTasks().some((task) => task.download_status === "completed" && !task.remote_device);
    $("edit-channel").hidden = state.view !== "channels";
    $("add-channel").hidden = state.view !== "channels";
    const mgrBtn = $("toggle-channel-manager");
    if (mgrBtn) {
      mgrBtn.hidden = state.view !== "messages";
      mgrBtn.classList.toggle("active", Boolean(state.channelManagerOpen));
      mgrBtn.setAttribute("aria-expanded", String(Boolean(state.channelManagerOpen)));
    }
    $("add-channel").disabled = channelDirectoryBusy();
    $("channel-add-section").disabled = channelDirectoryBusy();
    $("destination").hidden = state.view !== "upload";
    $("download-settings").hidden = state.view !== "download";
    for (const id of ["save-config", "telegram-login", "quark-login", "quark-api-login", "quark-logout", "quark-cli-login", "quark-cli-check", "quark-api-check", "browser-check"]) $(id).disabled = isBusy() || !state.configLoaded;
    $("telegram-login").disabled = state.pending || !state.configLoaded || !state.workbenchOK || Boolean(state.data?.running);
    $("quark-api-check").hidden = $("upload_provider").value !== "quark_api";
    $("quark-folder-browse").disabled = !state.configLoaded;
    $("quark-login").hidden = $("upload_provider").value !== "quark_browser";
    $("quark-cli-login").hidden = $("upload_provider").value !== "quark_cli";
    $("quark-cli-check").hidden = $("upload_provider").value !== "quark_cli";
    const quarkLogin = data?.quark_login;
    text("quark-api-login-status", state.quarkLoginError || (state.quarkLoginStarting
      ? "正在请求打开夸克登录窗口" : quarkLogin?.message || (state.quarkConfigured ? "已保存登录凭证" : "尚未登录")));
    $("quark-api-login-status").setAttribute("aria-busy", String(state.quarkLoginStarting || Boolean(data?.running && data.action === "quark-login")));
    $("config-fields").disabled = !state.configLoaded || state.pending;
    for (const id of ["data-cloud-connect", "data-cloud-disconnect"]) $(id).disabled = isBusy() || !state.configLoaded;
    text("nav-download", data ? state.tasks.size : "—");
    text("nav-messages", state.catalog ? state.catalog.messages.length : "—");
    text("nav-upload", data ? allTasks().filter(isUploadTask).length : "—");
    text("nav-library", data ? allTasks().filter(isLibraryItem).length : "—");
    const disk = data?.disk;
    const diskKnown = disk && finite(disk.free) && finite(disk.total) && disk.total > 0 && disk.free <= disk.total;
    $("disk-track").hidden = !diskKnown;
    if (diskKnown) {
      const used = (disk.total - disk.free) / disk.total * 100;
      text("disk-percent", `${Math.round(used)}%`);
      $("disk-track").firstElementChild.style.width = `${used}%`;
    } else text("disk-percent", "—");
    text("disk-space", disk && finite(disk.free) ? `可用空间 ${bytes(disk.free)}` : "存储信息不可用");
    text("access-mode", state.configLoaded ? "Telegram API 模式" : "获取方式未读取");
    text("footer-context", state.configLoaded ? "本地工作空间 / Telegram API" : "本地工作空间");
    text("last-sync", state.lastSync ? `${state.workbenchOK ? "最近同步" : "上次成功同步"} ${state.lastSync.toLocaleTimeString("zh-CN", { hour12: false })}` : "尚未同步");
    renderChannelSwitcher();
    renderSourceOptions();
    renderDataSync();
    renderSelection();
    renderCatalog();
  }

  function renderChannels() {
    const active = selectedChannel()?.key;
    const saved = savedChannels();
    text("saved-channel-count", saved.length);
    html($("saved-channel-list"), saved.length ? saved.map((row) => {
      const current = row.key === active;
      const link = externalURL(row.url);
      const count = allTasks().filter((task) => channelName(task.chat) === row.key).length;
      const expanded = state.expandedTopics.has(row.key);
      return `<div class="channel-row saved-channel-row${current ? " active" : ""}">
        <div class="saved-channel-info">${row.forum ? `<button class="icon-button topic-expand" type="button" data-channel-management="topics" data-channel-key="${escape(row.key)}" aria-label="${expanded ? "收起" : "展开"} ${escape(row.name)} 的话题" aria-expanded="${expanded}" title="${expanded ? "收起" : "展开"}话题">${icon(expanded ? "chevron-down" : "chevron-right")}</button>` : ""}<span class="channel-avatar avatar-tone-${Number(row.id || 0) % 4}" aria-hidden="true">${avatarMarkup(row)}</span><div><h3>${escape(row.name)}${current ? ' <span class="badge">当前</span>' : ""}</h3><p>${escape(channelSubtitle(row))} · ${count} 个素材</p></div></div>
        <div class="channel-actions">
          ${current ? `<button type="button" disabled>${icon("check")}当前频道</button>` : `<button type="button" data-channel-management="select" data-channel-key="${escape(row.key)}" ${isBusy() ? "disabled" : ""}>${icon("radio-tower")}切换</button>`}
          ${count ? `<button type="button" data-channel="${escape(row.key)}">${icon("list-checks")}任务</button>` : ""}
          ${link ? `<a class="button" href="${escape(link)}" target="_blank" rel="noopener noreferrer">${icon("external-link")}打开</a>` : ""}
          <button type="button" data-channel-management="edit" data-channel-key="${escape(row.key)}" ${channelDirectoryBusy() ? "disabled" : ""}>${icon("pencil")}编辑</button>
          <button type="button" data-channel-management="remove" data-channel-key="${escape(row.key)}" ${current || channelDirectoryBusy() ? "disabled" : ""}>${icon("trash-2")}删除</button>
        </div>
      </div>${row.forum && expanded ? `<div class="topic-children" data-topic-parent="${escape(row.key)}">
        <div class="topic-toolbar"><button type="button" data-channel-management="refresh-topics" data-channel-key="${escape(row.key)}" ${isBusy() ? "disabled" : ""}>${icon("refresh-cw")}刷新话题</button><span class="channel-topic-status" role="status">${escape(topicScanLabel(row.key))}</span></div>
        ${(row.topics || []).map((topic) => {
          const selected = current && selectedTopic()?.topic_id === topic.topic_id;
          return `<div class="topic-row${selected ? " active" : ""}" data-topic-id="${topic.topic_id}">
            <div class="topic-copy">${icon("hash")}<strong>${escape(topic.title)}</strong><small>#${topic.topic_id}${topic.closed ? " · 已关闭" : ""}${topic.hidden ? " · 已隐藏" : ""}</small></div>
            <button type="button" data-channel-management="select" data-channel-key="${escape(row.key)}" data-topic-id="${topic.topic_id}" ${selected || isBusy() ? "disabled" : ""}>${icon(selected ? "check" : "arrow-right")}${selected ? "当前话题" : "选择"}</button>
          </div>`;
        }).join("")}
      </div>` : ""}`;
    }).join("") : '<div class="empty-state compact"><p>暂无已保存频道</p></div>');
  }

  function renderSourceOptions() {
    const input = $("source_channel_url");
    const selected = state.configDirty ? input.value : state.config?.source_channel_url || "";
    const options = '<option value="">不选择频道</option>' + savedChannels().map((row) =>
      `<option value="${escape(row.url)}">${escape(row.name)}</option>`).join("");
    if (input.dataset.options !== options) {
      input.innerHTML = options;
      input.dataset.options = options;
    }
    input.value = savedChannels().find((row) => row.key === channelName(selected))?.url || "";
    const parent = channelFor(input.value);
    const topic = $("source_topic_id");
    const topicId = state.configDirty ? Number(topic.value) : state.config?.source_topic_id || 0;
    html(topic, topicOptions(parent));
    topic.value = String(parent?.topics?.some((row) => row.topic_id === topicId) ? topicId : 0);
    $("source-topic-field").hidden = !parent?.forum;
  }

  function renderDataSync() {
    const sync = state.data?.data_sync;
    const labels = {disabled: "未启用", waiting: "等待同步", syncing: "正在同步", connected: "已连接", offline: "连接失败"};
    text("data-sync-status", sync ? [labels[sync.stage] || "状态未知",
      sync.enabled ? `待同步 ${sync.pending || 0} 条` : "",
      sync.conflicts ? `冲突 ${sync.conflicts} 条` : "",
      sync.last_sync ? `最近同步 ${updated(sync.last_sync)}` : "", sync.error || ""].filter(Boolean).join(" · ") : state.workbenchOK ? "同步状态暂不可用" : "正在读取同步状态");
    $("data-sync-now").disabled = state.pending || !sync?.enabled || sync.stage === "syncing";
    $("data-sync-conflicts").hidden = !sync?.conflicts;
    const kinds = {channels: "频道", topics: "话题", messages: "消息", cursors: "读取游标", tasks: "任务"};
    html($("data-sync-conflict-list"), (sync?.conflict_rows || []).map((row) =>
      `<div class="sync-conflict"><strong>${escape(kinds[row.kind] || row.kind)} · ${escape(row.key)}</strong>
      ${row.local_deleted || row.server_deleted ? `<p>${row.local_deleted ? "本机已删除" : "服务器已删除"}</p>` : ""}
      ${(row.fields || []).map((field) => `<p><b>${escape(field.field)}</b><br>本机：${escape(field.local)}<br>服务器：${escape(field.server)}</p>`).join("")}</div>`).join(""));
    for (const id of ["data-sync-server", "data-sync-local"]) {
      $(id).hidden = !sync?.conflicts;
      $(id).disabled = state.pending || sync?.stage === "syncing";
    }
  }

  function render() {
    renderHeader();
    renderSidebarSources();
    if (taskViews.has(state.view)) { renderMetrics(); renderList(); }
    if (state.view === "channels" || (state.view === "messages" && state.channelManagerOpen)) renderChannels();
    renderNaming();
    window.ProductDrafts?.render();
  }

  function namingIds() { return [...state.namingSelected].filter((id) => state.tasks.has(id)); }

  function openNaming() {
    if (isBusy()) return;
    const selected = [...state.selected].map((id) => state.tasks.get(id)).filter((task) => task?.download_status === "completed" && !task.remote_device);
    const tasks = state.selected.size ? selected : filteredTasks().filter((task) => task.download_status === "completed" && !task.remote_device);
    state.namingRows.clear(); state.namingDirty.clear(); state.namingSelected.clear();
    $("naming-list").replaceChildren();
    for (const task of tasks.slice(0, 100)) {
      const row = document.createElement("div");
      const id = String(task.id);
      row.className = "naming-row";
      row.innerHTML = `<input type="checkbox" checked aria-label="选择此名称"><div class="naming-picture"></div><div class="naming-original"><strong></strong><small></small></div><div class="naming-proposal"><label><span>中文文件名</span><input type="text" autocomplete="off" spellcheck="false" aria-label="中文文件名"></label><small role="status"></small></div>`;
      row.querySelector("input[type=checkbox]").addEventListener("change", (event) => {
        if (event.target.checked) state.namingSelected.add(id); else state.namingSelected.delete(id);
        renderNaming();
      });
      row.querySelector("input[type=text]").addEventListener("input", () => state.namingDirty.add(id));
      imageSlot(row.querySelector(".naming-picture"), task.images?.[0]);
      state.namingRows.set(id, row); state.namingSelected.add(id);
      $("naming-list").append(row);
    }
    text("naming-error", ""); $("naming-error").hidden = true;
    $("naming-dialog").showModal();
    renderNaming();
  }

  function renderNaming() {
    if (!$("naming-dialog").open) return;
    const labels = {idle: "尚未生成", generating: "正在翻译", review: "待确认", approved: "已确认，上传后应用",
      ready: "上传后自动应用", unchanged: "保留原名", applying: "正在改名", completed: "已改名", failed: "需处理"};
    const reviewLabels = {partial: "含未识别名称，待确认", machine: "机器译名，待确认", matched: "术语已匹配，待确认"};
    let generated = 0;
    for (const [id, row] of state.namingRows) {
      const task = state.tasks.get(id);
      if (!task) continue;
      row.querySelector(".naming-original strong").textContent = task.filename;
      row.querySelector(".naming-original small").textContent = [
        task.remote_filename ? `云端：${task.remote_filename}` : "",
        task.naming_status === "review" ? reviewLabels[task.naming_quality] || "待确认" : labels[task.naming_status] || "尚未生成",
      ].filter(Boolean).join(" · ");
      const input = row.querySelector("input[type=text]");
      if (!state.namingDirty.has(id) && document.activeElement !== input) input.value = task.chinese_filename || "";
      input.disabled = isBusy();
      row.querySelector("input[type=checkbox]").disabled = isBusy();
      row.querySelector("input[type=checkbox]").checked = state.namingSelected.has(id);
      const note = row.querySelector(".naming-proposal small");
      const dirty = state.namingDirty.has(id);
      note.textContent = dirty ? "已编辑，待保存" : task.naming_error || task.naming_note || "";
      note.classList.toggle("failed", !dirty && Boolean(task.naming_error));
      note.classList.toggle("warning", !dirty && !task.naming_error && task.naming_quality === "partial");
      if (task.chinese_filename) generated++;
    }
    const selected = namingIds();
    $("naming-select-all").checked = selected.length > 0 && selected.length === state.namingRows.size;
    $("naming-select-all").indeterminate = selected.length > 0 && selected.length < state.namingRows.size;
    $("naming-select-all").disabled = isBusy();
    text("naming-summary", `已选 ${selected.length} / ${state.namingRows.size} · 已生成 ${generated}`);
    text("naming-result", state.data?.running && String(state.data.action).startsWith("names/")
      ? "正在处理，可关闭窗口后继续查看" : "夸克 API 上传时自动翻译；可在此修正名称");
    for (const id of ["naming-generate", "naming-save", "naming-apply"]) $(id).disabled = isBusy() || !selected.length;
  }

  async function namingAction(kind) {
    const ids = namingIds();
    if (isBusy() || !ids.length) return;
    if (state.configDirty) { text("naming-error", "系统设置尚未保存，请先保存"); $("naming-error").hidden = false; return; }
    await mutation(async () => {
      $("naming-error").hidden = true;
      try {
        const dirty = ids.filter((id) => state.namingDirty.has(id));
        if (dirty.length) {
          await post("/api/names/save", {entries: dirty.map((id) => ({id, name: state.namingRows.get(id).querySelector("input[type=text]").value.trim()}))});
          for (const id of dirty) state.namingDirty.delete(id);
        }
        if (kind !== "save") await post(`/api/names/${kind}`, {ids});
        notice(kind === "generate" ? "已开始生成中文候选名" : kind === "apply" ? "已提交中文名称应用任务" : "中文草稿已保存");
      } catch (error) {
        text("naming-error", error.message); $("naming-error").hidden = false;
      }
    });
  }

  function setView(view, push = true) {
    state.channelManagerOpen = view === "channels";
    if (state.channelManagerOpen) view = "messages";
    if (!views[view]) view = "download";
    state.scroll[state.view] = window.scrollY;
    state.view = view;
    closeChannelPicker(false);
    closeInspector();
    if (view !== "messages") closeResourceInspector(false);
    if (push) { const url = new URL(location.href); url.searchParams.set("view", view); history.pushState({}, "", url); }
    document.title = `${views[view]} · 素材工作台`;
    document.body.dataset.view = view;
    text("breadcrumb", views[view]); text("page-title", views[view]);
    for (const link of document.querySelectorAll(".nav-item")) {
      link.classList.toggle("active", link.dataset.view === view);
      if (link.dataset.view === view) link.setAttribute("aria-current", "page"); else link.removeAttribute("aria-current");
    }
    $("metrics").hidden = !taskViews.has(view);
    $("channel-messages-section").hidden = view !== "messages";
    $("task-workspace").hidden = !taskViews.has(view);
    $("logs-section").hidden = view !== "history";
    $("settings-section").hidden = view !== "settings";
    $("channels-section").hidden = !state.channelManagerOpen;
    $("product-drafts-section").hidden = view !== "drafts";
    $("task-search").value = state.filters[view].query;
    $("channel-filter").value = state.filters[view].chat;
    render();
    if (view === "messages") void refreshCatalog();
    if (["drafts", "settings"].includes(view)) void window.ProductDrafts?.refresh();
    requestAnimationFrame(() => window.scrollTo(0, state.scroll[view] || 0));
  }

  function goSettings(field = "source_channel_url") {
    setView("settings");
    requestAnimationFrame(() => { $(field)?.scrollIntoView({ block: "center" }); $(field)?.focus({ preventScroll: true }); });
  }

  function inspect(id, target) {
    state.active = id;
    state.returnFocus = target;
    for (const [rowId, row] of state.rows) row.classList.toggle("focused", rowId === id);
    renderInspector();
    if (matchMedia("(max-width: 900px)").matches) {
      $("inspector").classList.add("mobile-open");
      $("inspector").setAttribute("role", "dialog");
      $("inspector").setAttribute("aria-modal", "true");
      $("inspector").focus();
    }
  }

  function closeInspector() {
    if (!$("inspector").classList.contains("mobile-open")) return;
    $("inspector").classList.remove("mobile-open");
    $("inspector").removeAttribute("role");
    $("inspector").removeAttribute("aria-modal");
    if (state.returnFocus?.isConnected) state.returnFocus.focus({ preventScroll: true });
  }

  async function refreshWorkbench() {
    if (workbenchRequest) return workbenchRequest;
    const quarkRevision = state.quarkRevision;
    workbenchRequest = (async () => {
      try {
        const data = await request("/api/workbench");
        if (quarkRevision !== state.quarkRevision) return;
        if (!Array.isArray(data.tasks) || typeof data.running !== "boolean") throw new Error("/api/workbench：缺少有效 tasks 或 running 字段");
        const tasks = new Map();
        for (const task of data.tasks) {
          if (!task || !["string", "number"].includes(typeof task.id) || String(task.id) === "" || tasks.has(String(task.id))) throw new Error("/api/workbench：任务 ID 缺失或重复");
          tasks.set(String(task.id), { ...task, images: Array.isArray(task.images) ? task.images.filter((image) => image && typeof image.url === "string") : [] });
        }
        state.data = data;
        state.tasks = tasks;
        catalogTaskIndex = null;
        state.workbenchOK = true;
        state.lastSync = new Date();
        for (const id of state.selected) if (!tasks.has(id)) state.selected.delete(id);
        if (state.active && !tasks.has(state.active)) {
          state.active = null;
          closeInspector();
        }
        setError("workbench", ""); setError("backend", data.error ? `任务错误：${redact(data.error)}` : "");
        if (state.browserRefreshPending && !data.running) {
          state.browserRefreshPending = false;
          void refreshBrowserInfo();
        }
        if (data.quark_login?.stage === "completed" && data.quark_login.saved_at) {
          state.quarkConfigured = true;
          text("quark-cookie-status", "已保存");
          if (data.quark_login.saved_at !== state.quarkLoginSavedAt) {
            state.quarkLoginSavedAt = data.quark_login.saved_at;
            if (!$("quark_cookie").value.trim() || $("quark_cookie").value === savedHashMask) $("quark_cookie").value = savedHashMask;
            notice("夸克登录成功，Cookie 已自动保存");
          }
        }
      } catch (error) {
        state.workbenchOK = false;
        setError("workbench", `${error.message}${state.data ? "；当前保留上次成功数据。" : ""}`, "workbench");
      } finally { render(); }
    })();
    try { await workbenchRequest; } finally { workbenchRequest = null; }
  }

  async function refreshCatalog() {
    if (!canReadChannel()) {
      if (state.catalog) clearChannelView();
      render();
      return;
    }
    if (catalogRequest) return catalogRequest;
    const revision = state.channelRevision;
    catalogRequest = (async () => {
      try {
        const data = await request("/api/channel-messages");
        if (!Array.isArray(data.messages) || typeof data.channel !== "string") throw new Error("/api/channel-messages：消息列表无效");
        if (revision !== state.channelRevision || !canReadChannel() || data.channel !== selectedScope()) return;
        if (state.catalog?.channel !== data.channel) {
          state.catalogSelection.clear();
          for (const row of state.catalogRows.values()) row.remove();
          state.catalogRows.clear();
        }
        state.catalog = data;
        state.catalogModels.clear();
        for (const message of data.messages) {
          const key = message.model_group_key;
          if (!key) continue;
          if (!state.catalogModels.has(key)) state.catalogModels.set(key, []);
          state.catalogModels.get(key).push(message);
        }
        restoreChannelView(data.channel);
        setError("catalog", "");
      } catch (error) { setError("catalog", error.message, "catalog"); }
      render();
    })();
    try { await catalogRequest; } finally { catalogRequest = null; }
  }

  async function refreshChannels() {
    if (channelsRequest) return channelsRequest;
    channelsRequest = (async () => {
      try {
        const data = await request("/api/channels");
        if (!data || !Array.isArray(data.channels) || typeof data.active !== "string") throw new Error("/api/channels：频道列表无效");
        if (state.channels && (state.channels.active !== data.active
          || (state.channels.active_topic_id || 0) !== (data.active_topic_id || 0))) clearChannelView();
        state.channels = data;
        catalogTaskIndex = null;
        if (state.configLoaded && !state.configDirty && (channelName(state.config?.source_channel_url) !== data.active
          || (state.config?.source_topic_id || 0) !== (data.active_topic_id || 0))) await loadConfig();
        setError("channels", "");
      } catch (error) { setError("channels", error.message, "channels"); }
      render();
    })();
    try { await channelsRequest; } finally { channelsRequest = null; }
  }

  async function refreshJoinedChannels() {
    if (joinedChannelsRequest) return joinedChannelsRequest;
    joinedChannelsRequest = (async () => {
      try {
        const data = await request("/api/telegram-channels");
        if (!data || typeof data.stage !== "string") throw new Error("/api/telegram-channels：扫描状态无效");
        state.joinedChannels = data;
        setError("joined-channels", "");
      } catch (error) { setError("joined-channels", error.message, "joined-channels"); }
      render();
    })();
    try { await joinedChannelsRequest; } finally { joinedChannelsRequest = null; }
  }

  function renderLogs() {
    const query = $("log-search").value.trim().toLocaleLowerCase();
    const logs = state.logs?.filter((line) => !query || line.toLocaleLowerCase().includes(query));
    const value = logs ? logs.join("\n") || (query ? "没有匹配的日志" : "暂无运行日志") : state.errors.has("logs") ? "日志读取失败" : "正在读取日志";
    const box = $("logs");
    if (box.textContent !== value) {
      const top = box.scrollTop;
      box.textContent = value;
      box.scrollTop = $("follow-logs").checked ? box.scrollHeight : top;
    }
    text("latest-log", state.logs?.length ? state.logs[state.logs.length - 1] : state.logs ? "暂无运行日志" : state.errors.has("logs") ? "日志读取失败" : "正在读取日志");
  }

  async function refreshLogs() {
    if (logsRequest) return logsRequest;
    logsRequest = (async () => {
      try {
        const data = await request("/api/logs");
        if (!Array.isArray(data.logs)) throw new Error("/api/logs：缺少有效 logs 数组");
        state.logs = data.logs.map(redact);
        setError("logs", "");
      } catch (error) { setError("logs", error.message, "logs"); }
      renderLogs();
    })();
    try { await logsRequest; } finally { logsRequest = null; }
  }

  async function refreshPage() {
    const channels = refreshChannels();
    await Promise.all([refreshWorkbench(), ...(["drafts", "settings"].includes(state.view) ? [window.ProductDrafts?.refresh()] : []), Promise.all([channels, configRequest]).then(() => {
      if (state.view === "messages") return refreshCatalog();
    })]);
  }

  async function refreshAll() {
    await Promise.all([refreshPage(), refreshLogs(), refreshJoinedChannels()]);
  }

  async function poll() {
    clearTimeout(pollTimer);
    void refreshLogs();
    void refreshJoinedChannels();
    await refreshPage();
    pollTimer = setTimeout(poll, document.hidden ? 10000 : state.data?.running && state.data.channel_requests_open ? 1000 : 2000);
  }

  function markRequired() {
    const quark = $("upload_provider").value === "quark_browser";
    const quarkCLI = $("upload_provider").value === "quark_cli";
    const quarkAPI = $("upload_provider").value === "quark_api";
    const required = new Set(["recent_message_limit", "channel_message_limit", "download_start_timeout_seconds", "download_transfer_timeout_seconds", "download_workers", "download_file_concurrency", "inbox_dir"]);
    if (!state.apiIdConfigured) required.add("telegram_api_id");
    if (!state.apiConfigured) required.add("telegram_api_hash");
    if (quark && !$("browser-choice")?.value) required.add("browser_executable_path");
    if (quarkAPI) {
      required.add("quark_api_parent_fid");
    }
    const database = ["mysql", "postgresql"].includes($("data_server_backend").value);
    $("data-db-fields").hidden = !database;
    $("data-http-fields").hidden = database;
    $("data-sync-toggle").hidden = !database;
    $("data_server_workspace").readOnly = !database;
    text("data-workspace-label", database ? "工作空间" : "共享空间（连接后自动填写）");
    if (database) $("data-sync-advanced").open = true;
    $("data-cloud-disconnect").hidden = !state.config?.data_server_enabled || state.config?.data_server_backend !== "http";
    text("data-check-label", database ? "测试数据库连接" : "测试云端连接");
    if (!database && $("data_server_enabled").checked) {
      required.add("data_server_url");
      if (!state.dataTokenConfigured) required.add("data_server_token");
    }
    if (database && $("data_server_enabled").checked) {
      for (const id of ["data_server_db_host", "data_server_db_port", "data_server_db_name", "data_server_db_user"]) required.add(id);
      if (!state.dataPasswordConfigured) required.add("data_server_db_password");
    }
    for (const id of formFields) {
      $(id).required = required.has(id);
      $(id).setAttribute("aria-required", String(required.has(id)));
    }
    updateBrowserInfoVisibility();
    $("quark-fields").hidden = !quark;
    $("quark-cli-fields").hidden = !quarkCLI;
    $("quark-api-fields").hidden = !quarkAPI;
    $("quark-account").hidden = !quarkAPI && !quark;
    $("quark-api-login").hidden = !quarkAPI;
    $("quark-api-login-status").hidden = !quarkAPI;
    $("quark-web-hint").hidden = !quark;
    $("quark-api-check").hidden = !quarkAPI;
    text("quark-cookie-status", state.quarkConfigured ? "已保存" : "未配置");
    $("quark_api_folder_path").placeholder = $("quark_api_parent_fid").value === "0" ? "根目录" : "未记录目录名称";
    $("quark-cli-login").hidden = !quarkCLI;
    $("quark-cli-check").hidden = !quarkCLI;
    $("quark-login").hidden = !quark;
    const tdlib = $("telegram_download_engine").value === "tdlib";
    $("telegram_download_engine").closest("label").hidden = state.config?.telegram_download_engine === undefined;
    $("tdlib-controls").hidden = !tdlib;
    $("download_workers").closest("label").hidden = tdlib;
    $("download-crypto-info").parentElement.hidden = tdlib;
    if (tdlib) void refreshTdlibStatus();
    text("api-status", `API ID ${state.apiIdConfigured ? "已保存" : "未配置"} · API Hash ${state.apiConfigured ? "已保存" : "未配置"}`);
    renderHeader();
  }

  function quarkFolderPath() {
    return "/" + quarkFolders.trail.slice(1).map((entry) => entry.name).join("/");
  }

  function renderQuarkFolders() {
    const folder = quarkFolders.trail.at(-1);
    $("quark-folder-crumbs").innerHTML = quarkFolders.trail.map((entry, index) =>
      `<button type="button" class="text-button" data-folder-level="${index}" ${index === quarkFolders.trail.length - 1 ? 'aria-current="page"' : ""}>${index === 0 ? icon("hard-drive") : ""}${escape(entry.name)}</button>`).join('<span aria-hidden="true">/</span>');
    $("quark-folder-list").innerHTML = quarkFolders.items.map((entry, index) =>
      `<button type="button" class="quark-folder-row" data-folder-index="${index}" aria-label="进入 ${escape(entry.name)}" ${quarkFolders.loading ? "disabled" : ""}>${icon("folder")}<span>${escape(entry.name)}</span>${icon("chevron-right")}</button>`).join("");
    $("quark-folder-list").setAttribute("aria-busy", String(quarkFolders.loading));
    text("quark-folder-status", quarkFolders.loading ? "正在读取夸克目录…" : quarkFolders.error ? "目录读取失败" :
      quarkFolders.items.length ? `已加载 ${quarkFolders.items.length} 个子目录${quarkFolders.nextPage ? "，还有更多内容" : ""}` :
      quarkFolders.nextPage ? "本页没有子目录，还有更多内容" : "此目录没有子目录");
    $("quark-folder-error").hidden = !quarkFolders.error;
    $("quark-folder-error").querySelector("span").textContent = quarkFolders.error;
    $("quark-folder-retry").disabled = quarkFolders.loading;
    $("quark-folder-more").hidden = !quarkFolders.nextPage || Boolean(quarkFolders.error);
    $("quark-folder-more").disabled = quarkFolders.loading;
    $("quark-folder-up").disabled = quarkFolders.trail.length < 2;
    $("quark-folder-refresh").disabled = quarkFolders.loading;
    $("quark-folder-use").disabled = !quarkFolders.ready || quarkFolders.loading;
    text("quark-folder-current", folder ? `${quarkFolderPath()} · FID ${folder.fid}` : "");
    icons($("quark-folder-dialog"));
  }

  async function loadQuarkFolders(trail, page = 1) {
    const revision = ++quarkFolders.revision;
    const folder = trail.at(-1);
    if (page === 1) {
      quarkFolders.trail = trail;
      quarkFolders.items = [];
      quarkFolders.nextPage = null;
      quarkFolders.ready = false;
      $("quark-folder-dialog").querySelector(".quark-folder-body").scrollTop = 0;
    }
    quarkFolders.page = page;
    quarkFolders.loading = true;
    quarkFolders.error = "";
    renderQuarkFolders();
    try {
      const payload = { parent_fid: folder.fid, page };
      if (quarkFolders.cookie) payload.quark_cookie = quarkFolders.cookie;
      const data = await request("/api/quark-folders", { method: "POST",
        headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) }, 65000);
      if (revision !== quarkFolders.revision || !$("quark-folder-dialog").open) return;
      if (data.parent_fid !== folder.fid || data.page !== page || !Array.isArray(data.folders)
          || data.folders.some((entry) => typeof entry.name !== "string" || typeof entry.fid !== "string")
          || (data.next_page !== null && data.next_page !== page + 1)) throw new Error("夸克目录返回格式无效");
      const existing = new Set(quarkFolders.items.map((entry) => entry.fid));
      for (const entry of data.folders) if (!existing.has(entry.fid)) {
        quarkFolders.items.push(entry); existing.add(entry.fid);
      }
      quarkFolders.nextPage = data.next_page;
      quarkFolders.ready = true;
    } catch (error) {
      if (revision === quarkFolders.revision) quarkFolders.error = error.message;
    } finally {
      if (revision === quarkFolders.revision) { quarkFolders.loading = false; renderQuarkFolders(); }
    }
  }

  function openQuarkFolders() {
    if (!state.configLoaded) return;
    const cookie = $("quark_cookie").value.trim();
    if ((!cookie || cookie === savedHashMask) && !state.quarkConfigured) {
      failField("quark_cookie", "请先扫码登录夸克或填写 Cookie"); return;
    }
    quarkFolders.cookie = cookie && cookie !== savedHashMask ? cookie : "";
    $("quark-folder-dialog").showModal();
    void loadQuarkFolders([{ fid: "0", name: "根目录" }]);
  }

  function browserPath() {
    return $("browser-choice")?.value || $("browser_executable_path").value.trim();
  }

  function browserEdited() {
    return state.dirtyFields.has("browser-choice") || state.dirtyFields.has("browser_executable_path");
  }

  function updateBrowserInfoVisibility() {
    const info = $("browser-info");
    info.parentElement.hidden = $("upload_provider").value !== "quark_browser"
      || !info.textContent || browserPath() !== info.dataset.path;
  }

  function clearBrowserError() {
    const field = $("browser_executable_path");
    if (field.hasAttribute("aria-invalid") && browserPath()) {
      field.removeAttribute("aria-invalid");
      field.classList.remove("field-error");
      $("form-error").hidden = true;
      state.quarkLoginError = "";
    }
  }

  function updateBrowserChoice() {
    const choice = $("browser-choice");
    $("browser-custom").hidden = Boolean(choice.value);
    clearBrowserError();
    const version = choice.selectedOptions[0]?.dataset.version;
    text("browser-hint", choice.value ? [version, choice.value].filter(Boolean).join(" · ") : (choice.options.length > 1
      ? "可指定其他 Chromium 内核浏览器的主程序。"
      : "未检测到 Chrome、Edge 或 Chromium。可手动填写路径，或安装后重新检测。"));
  }

  function loadBrowserChoices(config, preserveSelection = false) {
    const choice = $("browser-choice");
    if (!choice) return; // A running service may still serve the previous HTML.
    const custom = $("browser_executable_path");
    const path = preserveSelection ? choice.value : config.browser_executable_path || "";
    const key = (value) => value.trim().replace(/^"|"$/g, "").replaceAll("/", "\\").toLowerCase();
    const options = config.browser_options || [];
    choice.replaceChildren();
    for (const { name, path, version } of options) {
      const duplicate = options.some((item) => item.name === name && item.path !== path);
      const option = new Option(duplicate ? `${name} · ${version}` : name, path);
      option.dataset.version = version || "";
      option.title = path;
      choice.add(option);
    }
    choice.add(new Option("自定义路径", ""));
    const match = options.find((item) => key(item.path) === key(path));
    choice.value = match?.path ?? (!path && !preserveSelection ? options[0]?.path || "" : "");
    if (!preserveSelection || (path && !choice.value)) custom.value = choice.value ? "" : path;
    updateBrowserChoice();
  }

  function showBrowser(config) {
    $("browser-info").dataset.path = config.browser_executable_path || "";
    text("browser-info", redact(config.browser_profile_error || [config.browser_version, config.browser_profile_status, config.browser_profile_dir].filter(Boolean).join(" | ")));
    updateBrowserInfoVisibility();
  }

  function tdlibLoginBlocker() {
    if (tdlibSavingConfig) return "正在保存配置";
    if (!state.configLoaded) return "设置尚未读取完成，请稍后重试";
    if (isBusy()) return "请在当前任务结束后登录 TDLib";
    if (state.configDirty) return "设置有未保存的修改，请先保存配置";
    return "";
  }

  function renderTdlibStatus(status) {
    tdlibStatus = status;
    const labels = { loading: "正在读取登录状态", idle: "尚未登录", initializing: "初始化中", phone: "等待手机号", qr_pending: "正在获取二维码",
      qr: "等待扫码确认", code: "等待验证码", password: "等待两步验证密码", email: "等待邮箱",
      email_code: "等待邮箱验证码", ready: "已登录", closing: "关闭中", closed: "已关闭",
      unsupported: "需要额外验证" };
    text("tdlib-status", !status.available ? status.error || "未安装 TDLib" :
      `${status.version ? status.version + " · " : ""}${labels[status.state] || "尚未登录"}`);
    if (!$("tdlib-dialog").open) return;
    const previous = tdlibAuthState;
    tdlibAuthState = status.state || "";
    tdlibAuthPending = status.auth_pending === true;
    const blocker = tdlibLoginBlocker();
    const error = tdlibActionError || blocker || status.error || tdlibStatusError;
    text("tdlib-auth-status", tdlibSavingConfig ? "正在保存配置" : blocker ? "暂时无法登录" :
      tdlibLoginPending ? "正在连接 TDLib" : status.state === "qr" ? "等待手机 Telegram 扫码确认" :
      status.state === "password" ? `两步验证${status.hint ? " · " + status.hint : ""}` :
      labels[status.state] || "请选择登录方式");
    $("tdlib-auth-error").hidden = !error || tdlibSavingConfig;
    text("tdlib-auth-error", error);
    $("tdlib-save-config").hidden = !state.configDirty || tdlibSavingConfig || isBusy();
    $("tdlib-qr-login").disabled = $("tdlib-phone-login").disabled = !!blocker || tdlibLoginPending || !status.available;
    $("tdlib-login-methods").hidden = !!blocker || !["idle", "closed", "phone"].includes(status.state)
      && !(status.state === "qr_pending" && status.error);
    const fields = { phone: ["手机号（含国际区号）", "tel"], code: ["登录验证码", "text"],
      password: ["两步验证密码", "password"], email: ["邮箱地址", "email"], email_code: ["邮箱验证码", "text"] };
    const field = !blocker && fields[status.state];
    $("tdlib-auth-field").hidden = !field;
    $("tdlib-auth-submit").hidden = !field;
    $("tdlib-auth-submit").disabled = tdlibAuthPending;
    $("tdlib-auth-value").required = !!field;
    if (field) {
      text("tdlib-auth-label", field[0]);
      $("tdlib-auth-value").type = field[1];
      if (previous !== status.state) { $("tdlib-auth-value").value = ""; $("tdlib-auth-value").focus(); }
    }
    const image = $("tdlib-qr-image");
    image.hidden = !!blocker || status.state !== "qr";
    if (!blocker && status.qr_url && image.getAttribute("src") !== status.qr_url) image.src = status.qr_url;
    if (blocker || status.state !== "qr") image.removeAttribute("src");
    if (status.authorized && !blocker) { $("tdlib-dialog").close(); notice("TDLib 登录成功"); }
  }

  async function refreshTdlibStatus() {
    try {
      const status = await request("/api/tdlib/status");
      tdlibStatusError = "";
      renderTdlibStatus(status);
    } catch (error) {
      text("tdlib-status", error.message);
      if ($("tdlib-dialog").open) {
        tdlibStatusError = error.message;
        renderTdlibStatus(tdlibStatus);
      }
    }
    clearTimeout(tdlibPollTimer);
    if ($("tdlib-dialog").open) tdlibPollTimer = setTimeout(refreshTdlibStatus, 1500);
  }

  async function beginTdlibLogin(method) {
    if (tdlibLoginPending || tdlibLoginBlocker()) { renderTdlibStatus(tdlibStatus); return; }
    tdlibActionError = "";
    tdlibLoginPending = true;
    renderTdlibStatus(tdlibStatus);
    try {
      renderTdlibStatus(await post("/api/tdlib/login", { method }));
      await refreshTdlibStatus();
    } catch (error) {
      tdlibActionError = error.message;
    } finally { tdlibLoginPending = false; renderTdlibStatus(tdlibStatus); }
  }

  async function saveTdlibConfig() {
    if (isBusy() || !state.configLoaded || tdlibSavingConfig) return;
    $("tdlib-dialog").close();
    if (!validate()) return;
    tdlibSavingConfig = true;
    tdlibActionError = "";
    state.pending = true;
    render();
    $("tdlib-dialog").showModal();
    renderTdlibStatus(tdlibStatus);
    try {
      if (!await saveConfig()) throw new Error("配置已保存，但重新读取失败，请检查本地服务后重试");
      setError("action", "");
    } catch (error) {
      tdlibActionError = error.message;
    } finally {
      state.pending = false;
      tdlibSavingConfig = false;
      render();
      await refreshTdlibStatus();
    }
  }

  async function refreshBrowserInfo() {
    try { showBrowser(await request("/api/config")); setError("browser-info", ""); }
    catch (error) { setError("browser-info", `浏览器检查结果读取失败：${error.message}`, "browser-info"); }
  }

  async function loadConfig({ preserveForm = false } = {}) {
    if (configRequest) return configRequest;
    const revision = state.formRevision;
    const quarkRevision = state.quarkRevision;
    configRequest = (async () => {
      try {
        const config = await request("/api/config");
        if (quarkRevision !== state.quarkRevision) return false;
        if (config.telegram_access_mode !== "api" || !["local", "quark_browser", "quark_cli", "quark_api"].includes(config.upload_provider)) throw new Error("/api/config：缺少有效获取方式或上传方式");
        state.quarkConfigured = config.quark_cookie_configured === true;
        state.dataTokenConfigured = config.data_server_token_configured === true;
        state.dataPasswordConfigured = config.data_server_db_password_configured === true;
        // Hashes stay server-side; the public API ID can be displayed as saved.
        state.apiConfigured = config.telegram_api_configured === true;
        state.apiIdConfigured = config.telegram_api_id_configured === true || (Number.isInteger(config.telegram_api_id) && config.telegram_api_id > 0);
        state.config = {};
        for (const id of [...plainFields, ...numberFields, ...booleanFields, "download_dir", "unverified_dir", "log_path"]) if (config[id] !== undefined) state.config[id] = config[id];
        state.proxyProtected = /:\/\/[^\s/@]+@/.test(String(config.telegram_api_proxy_url || ""));
        if (state.proxyProtected) state.config.telegram_api_proxy_url = "";
        state.configLoaded = true;
        if (!preserveForm && revision === state.formRevision) {
          for (const id of [...plainFields, ...numberFields]) {
            if (["source_channel_url", "source_topic_id"].includes(id)) continue;
            const input = $(id);
            const value = state.config[id];
            if (input instanceof HTMLSelectElement && value != null && ![...input.options].some((option) => option.value === String(value))) input.add(new Option(String(value), String(value)));
            if (value !== undefined) input.value = String(value ?? "");
          }
          for (const id of booleanFields) $(id).checked = state.config[id] === true;
          loadBrowserChoices(config);
          $("telegram_api_id").value = Number.isInteger(config.telegram_api_id) && config.telegram_api_id > 0 ? String(config.telegram_api_id) : "";
          $("telegram_api_hash").value = state.apiConfigured ? savedHashMask : "";
          $("quark_cookie").value = state.quarkConfigured ? savedHashMask : "";
          $("data_server_token").value = state.dataTokenConfigured ? savedHashMask : "";
          $("data_server_db_password").value = state.dataPasswordConfigured ? savedHashMask : "";
          $("data_server_token").setAttribute("aria-label", state.dataTokenConfigured ? "同步密码，已保存并隐藏" : "同步密码");
          $("telegram_api_hash").setAttribute("aria-label", state.apiConfigured ? "Telegram API Hash，已保存并隐藏" : "Telegram API Hash");
          state.dirtyFields.clear();
          text("config-dirty", "");
        }
        text("config-download-dir", config.download_dir || "未提供");
        text("config-unverified-dir", config.unverified_dir || "未提供");
        text("config-log-path", config.log_path || "未提供");
        text("download-crypto-info", config.telegram_crypto_backend === "cryptg" ? "cryptg · 已启用" :
          config.telegram_crypto_backend === "OpenSSL" ? "OpenSSL · 已启用" : "Python · 未启用原生加速");
        showBrowser(config);
        $("reload-config").hidden = true;
        setError("config", ""); markRequired(); render();
        return true;
      } catch (error) {
        setError("config", error.message, state.configLoaded ? "" : "config");
        $("reload-config").hidden = state.configLoaded;
        renderHeader();
        return false;
      }
    })();
    try { return await configRequest; } finally { configRequest = null; }
  }

  function failField(id, message) {
    $(id).classList.add("field-error"); $(id).setAttribute("aria-invalid", "true");
    text("form-error", message); $("form-error").hidden = false;
    if (state.view !== "settings") goSettings(id); else { $(id).focus(); $(id).scrollIntoView({ block: "center" }); }
    return false;
  }

  function validateCloud() {
    $("form-error").hidden = true;
    for (const id of ["data_server_url", "data_server_token"]) {
      $(id).classList.remove("field-error"); $(id).removeAttribute("aria-invalid");
    }
    let endpoint;
    try { endpoint = new URL($("data_server_url").value.trim()); } catch { return failField("data_server_url", "请填写管理员提供的云端服务地址"); }
    if (!["http:", "https:"].includes(endpoint.protocol) || endpoint.username || endpoint.password
        || endpoint.pathname !== "/" || endpoint.search || endpoint.hash
        || (endpoint.protocol === "http:" && !["127.0.0.1", "localhost", "[::1]"].includes(endpoint.hostname))) {
      return failField("data_server_url", "服务地址须为 HTTPS 根地址；仅 localhost、127.0.0.1 或 [::1] 可使用 HTTP，且不能包含账号、密码、路径、查询参数或片段");
    }
    const token = $("data_server_token").value.trim();
    if ((!token && !state.dataTokenConfigured) || (token && !(state.dataTokenConfigured && token === savedHashMask) && !/^[!-~]{12,256}$/.test(token))) {
      return failField("data_server_token", "请填写同步密码（12 至 256 位英文字母、数字或符号，不含空格）");
    }
    return true;
  }

  function validate(purpose = "save") {
    $("form-error").hidden = true;
    for (const id of formFields) { $(id).classList.remove("field-error"); $(id).removeAttribute("aria-invalid"); }
    if ($("data_server_enabled").checked && $("data_server_backend").value === "http" && !validateCloud()) return false;
    if ($("data_server_backend").value !== "http") {
      if (!/^[A-Za-z0-9_.:\-]{1,253}$/.test($("data_server_db_host").value.trim())) return failField("data_server_db_host", "请填写数据库 IP 或主机名");
      for (const id of ["data_server_db_name", "data_server_db_user"]) {
        if (!/^[A-Za-z0-9_.\-]{1,64}$/.test($(id).value.trim())) return failField(id, "请填写有效的数据库名和用户");
      }
      if ($("data_server_enabled").checked) {
        if (!$("data_server_db_password").value && !state.dataPasswordConfigured) return failField("data_server_db_password", "请填写数据库密码");
        if ($("data_server_db_tls").value === "disable" && !["127.0.0.1", "localhost", "::1"].includes($("data_server_db_host").value.trim())) {
          return failField("data_server_db_tls", "远程连接须使用 TLS；SSH 隧道请填写本机地址 127.0.0.1");
        }
      }
    }
    if (!/^[A-Za-z0-9_-]{1,64}$/.test($("data_server_workspace").value.trim())) return failField("data_server_workspace", "工作空间只能包含字母、数字、下划线或连字符");
    const directory = $("inbox_dir").value.trim();
    if (!directory) return failField("inbox_dir", "请填写下载保存目录");
    if (!/^(?:[A-Za-z]:[\\/]|\\\\[^\\]+\\[^\\]+\\)/.test(directory)) return failField("inbox_dir", "请填写完整的绝对目录路径");
    const quark = $("upload_provider").value === "quark_browser";
    const quarkCLI = $("upload_provider").value === "quark_cli";
    const quarkAPI = $("upload_provider").value === "quark_api";
    const cookie = $("quark_cookie").value.trim();
    if (quarkAPI && !cookie && !state.quarkConfigured && !["save", "quark-api-login", "browser"].includes(purpose)) return failField("quark_cookie", "请先扫码登录夸克或填写 Cookie");
    if (cookie && cookie !== savedHashMask && (!cookie.includes("=") || /[^\x20-\x7e]/.test(cookie))) return failField("quark_cookie", "请粘贴有效的 Cookie 请求头值");
    if (quarkAPI && !/^[A-Za-z0-9_-]{1,128}$/.test($("quark_api_parent_fid").value.trim())) return failField("quark_api_parent_fid", "请填写有效目录 FID，根目录填 0");
    for (const id of numberFields) {
      const value = Number($(id).value);
      if (!$(id).value || !Number.isInteger(value) || value < Number($(id).min) || value > Number($(id).max)) return failField(id, `请填写 ${$(id).min} 到 ${$(id).max} 的整数：${$(id).closest("label").firstChild.textContent.trim()}`);
    }
    if ((quark || ["browser", "quark", "quark-api-login"].includes(purpose)) && !browserPath()) return failField("browser_executable_path", "请选择浏览器或填写浏览器程序路径");
    if ((purpose === "quark-cli" || quarkCLI) && !$("quark_cli_executable_path").value.trim()) return failField("quark_cli_executable_path", "请填写夸克 CLI 执行程序或命令");
    if ((purpose === "quark-cli" || quarkCLI) && $("quark_cli_mode").value === "wsl"
        && !$("quark_cli_script_path").value.trim()
        && $("quark_cli_node_command").value.trim().toLowerCase() !== "quarkclouddrive") {
      return failField("quark_cli_script_path", "WSL 模式请填写 quark-drive.cjs 路径");
    }
    const parentFid = $("quark_cli_parent_fid").value.trim();
    if (parentFid && !/^[A-Za-z0-9_-]+$/.test(parentFid)) return failField("quark_cli_parent_fid", "目标目录 FID 只能包含字母、数字、下划线或连字符");
    const id = $("telegram_api_id").value.trim();
    if ((id || !state.apiIdConfigured) && (!/^\d+$/.test(id) || Number(id) < 1 || Number(id) > 2147483647)) return failField("telegram_api_id", "Telegram API ID 必须为有效正整数");
    const hash = $("telegram_api_hash").value.trim();
    if (!(state.apiConfigured && hash === savedHashMask)
        && (hash || !state.apiConfigured) && !/^[a-f0-9]{32}$/i.test(hash)) return failField("telegram_api_hash", "Telegram API Hash 必须为 32 位十六进制字符");
    const source = $("source_channel_url").value.trim();
    if ((source || purpose === "download") && !/^(?:https:\/\/t\.me\/[A-Za-z0-9_]+\/?|-100[1-9][0-9]*)$/.test(source)) return failField("source_channel_url", "请填写有效的 Telegram 频道链接或 ID");
    const folder = $("quark_folder_url").value.trim();
    if ((folder || (purpose === "upload" && quark)) && !externalURL(folder)) return failField("quark_folder_url", "请填写有效的夸克目标文件夹 URL");
    return true;
  }

  function values() {
    const output = { telegram_access_mode: "api", telegram_run_mode: "once", telegram_proxy_mode: "auto" };
    for (const id of plainFields) output[id] = $(id).value.trim();
    output.browser_executable_path = browserPath();
    for (const id of numberFields) if ($(id).value) output[id] = Number($(id).value);
    for (const id of booleanFields) output[id] = $(id).checked;
    if (state.proxyProtected && !output.telegram_api_proxy_url) delete output.telegram_api_proxy_url;
    const id = $("telegram_api_id").value.trim();
    const hash = $("telegram_api_hash").value.trim();
    if (id) output.telegram_api_id = Number(id);
    if (hash && !(state.apiConfigured && hash === savedHashMask)) output.telegram_api_hash = hash;
    const cookie = $("quark_cookie").value.trim();
    if (cookie && !(state.quarkConfigured && cookie === savedHashMask)) output.quark_cookie = cookie;
    const token = $("data_server_token").value.trim();
    if (token && !(state.dataTokenConfigured && token === savedHashMask)) output.data_server_token = token;
    const password = $("data_server_db_password").value;
    if (password && !(state.dataPasswordConfigured && password === savedHashMask)) output.data_server_db_password = password;
    // Omit non-form fields so advanced configuration remains unchanged.
    return output;
  }

  async function saveConfig() {
    const payload = values();
    await post("/api/config", payload);
    if (payload.telegram_api_hash) state.apiConfigured = true;
    if (payload.telegram_api_id) state.apiIdConfigured = true;
    if (payload.telegram_api_hash) $("telegram_api_hash").value = savedHashMask;
    if (!await loadConfig()) {
      notice("配置已保存，但重新读取失败；请检查接口提示。");
      return false;
    }
    return true;
  }

  async function mutation(operation) {
    if (state.pending) return;
    state.pending = true;
    setError("action", "");
    render();
    try { await operation(); }
    catch (error) { setError("action", error.message); }
    finally { state.pending = false; await refreshAll(); render(); }
  }

  async function configuredAction(path, purpose, success, payload = {}) {
    if (isBusy() || !state.configLoaded) return;
    const needsSave = state.configDirty || (path !== "/api/download" && purpose !== "browser");
    if (purpose === "browser" && !browserPath()) return failField("browser_executable_path", "请选择浏览器或填写浏览器程序路径");
    if (needsSave && !validate(purpose)) return;
    await mutation(async () => {
      if (needsSave && !await saveConfig()) return;
      await post(path, payload);
      if (purpose === "browser") state.browserRefreshPending = true;
      notice(success);
    });
  }

  async function logoutQuark() {
    if (isBusy() || !state.configLoaded) return;
    if (!window.confirm("退出本机工作台的夸克账号？\n\n将清除已保存和正在填写的夸克 Cookie，重置 API 和网页上传目录。下次登录可重新扫码换号。\n\n网盘文件、历史任务和其他设备的登录不受影响。")) return;
    let loggedOut = false;
    await mutation(async () => {
      const result = await post("/api/quark-logout", { confirm: true });
      loggedOut = true;
      state.quarkRevision++;
      state.formRevision++;
      state.quarkConfigured = false;
      state.quarkLoginSavedAt = "";
      state.quarkLoginError = "";
      state.data.quark_login = null;
      const targets = { quark_api_parent_fid: "0", quark_api_folder_path: "", quark_folder_url: "" };
      Object.assign(state.config, targets);
      for (const [id, value] of Object.entries({ quark_cookie: "", ...targets })) {
        $(id).value = value;
        state.dirtyFields.delete(id);
        if ($(id).hasAttribute("aria-invalid")) {
          $(id).removeAttribute("aria-invalid");
          $(id).classList.remove("field-error");
          $("form-error").hidden = true;
        }
      }
      text("config-dirty", state.configDirty ? "未保存更改" : "");
      Object.assign(quarkFolders, { revision: quarkFolders.revision + 1, cookie: "", trail: [], items: [],
        nextPage: null, ready: false, loading: false, error: "" });
      renderQuarkFolders();
      markRequired();
      notice(result.message);
      if (state.config.upload_provider === "quark_browser") await refreshBrowserInfo();
    });
    const login = $("upload_provider").value === "quark_api" ? "quark-api-login" : "quark-login";
    $(loggedOut ? login : "quark-logout").focus({ preventScroll: true });
  }

  async function startQuarkAPILogin() {
    if (isBusy() || !state.configLoaded) return;
    state.quarkLoginError = "";
    if (!browserPath()) {
      state.quarkLoginError = "请选择浏览器或填写浏览器程序路径";
      failField("browser_executable_path", state.quarkLoginError);
      renderHeader();
      return;
    }
    const needsSave = state.configDirty;
    if (needsSave && !validate("quark-api-login")) {
      state.quarkLoginError = $("form-error").textContent;
      renderHeader();
      return;
    }
    state.quarkLoginStarting = true;
    try {
      await mutation(async () => {
        try {
          if (needsSave && !await saveConfig()) throw new Error("配置已保存，但重新读取失败，请检查本地服务后重试");
          await post("/api/quark-login");
          notice("请在打开的夸克窗口使用夸克 App 扫码登录");
        } catch (error) {
          state.quarkLoginError = redact(error.message);
          throw error;
        }
      });
    } finally {
      state.quarkLoginStarting = false;
      renderHeader();
    }
  }

  async function uploadTasks(tasks) {
    if (isBusy() || !tasks.length) return;
    if (state.configDirty) {
      setError("action", "设置尚未保存，请先保存配置再上传或获取链接。");
      goSettings("upload_provider"); return;
    }
    const ids = tasks.map((task) => task.id);
    if (ids.length > 100) { setError("action", "每次最多处理 100 个素材，请减少选中数量。"); return; }
    await mutation(async () => {
      await post("/api/upload", { ids });
      notice(tasks.every((task) => task.upload_status === "link_pending") ? "已请求获取现有文件的分享链接" : `已提交 ${ids.length} 个素材`);
    });
  }

  async function retryTask(task) {
    if (!task || isBusy() || !canRetry(task)) return;
    await mutation(async () => { await post("/api/retry", { id: task.id, auto_upload_after_download: false }); notice(task.resumable ? "已请求继续下载" : "已请求重新下载"); });
  }

  async function deleteCloudTask(task) {
    if (isBusy() || !canDeleteCloud(task)) return;
    if (state.configDirty || state.config?.upload_provider !== "quark_api") {
      setError("action", "请先在设置中保存夸克 API 配置，再删除云端文件。");
      goSettings("upload_provider"); return;
    }
    const label = deleteCloudLabel(task);
    await mutation(async () => {
      const { items } = await post("/api/drafts/associations", { id: task.id });
      const linked = items.map((r) => `${r.shop || "未绑定店铺"} · ${r.title}${r.item_id ? `（商品 ${r.item_id}）` : ""}`).join("\n");
      if (items.some((r) => r.protected) && !(task.cloud_delete_status === "pending" && task.cloud_delete_task_id)) {
        throw new Error(`文件关联已保存或待确认的商品，不能删除：${linked}`);
      }
      if (!window.confirm(`${label}？\n\n${task.remote_filename || task.upload_filename || task.filename}\n原上传目录 FID：${task.upload_target}\n${linked ? `\n受影响的商品：\n${linked}\n` : ""}\n云端分享链接可能失效，本地文件和任务记录将保留。`)) return;
      await post("/api/cloud-delete", { id: task.id, remote_fid: task.upload_remote_fid, confirm: true,
        ...(items.length ? { associations: items } : {}) });
      notice("已提交云端删除核对，请等待任务结果");
    });
  }

  async function removeRecord(task) {
    if (isBusy() || !canRemoveRecord(task) || removalBlocked(task)) return;
    if (!window.confirm(`移除此条素材记录？\n\n${taskName(task)}\n\n该记录将从素材库和各个任务列表移除，本地文件、图片和夸克文件保留。`)) return;
    await mutation(async () => {
      await post("/api/library/remove", { id: task.id, confirm: true });
      notice("记录已移除，本地文件和云端文件保留");
    });
  }

  async function scanChannel(older = false) {
    if (isBusy() || !canReadChannel()) return;
    if (state.configDirty) { setError("action", "请先保存设置，再读取频道消息。"); return; }
    state.scanRequested = true;
    try {
      await mutation(async () => {
        await post("/api/channel-scan", { older });
      });
    } finally { state.scanRequested = false; render(); }
  }

  async function scanJoinedChannels() {
    if (isBusy() || !state.configLoaded) return;
    if (state.configDirty) { setError("action", "请先保存设置，再获取账号频道。"); return; }
    if (!state.apiConfigured || !state.apiIdConfigured) { goSettings("telegram_api_id"); return; }
    state.joinedScanRequested = true;
    closeChannelPicker(false);
    try {
      await mutation(async () => {
        await post("/api/telegram-channels-scan", {});
      });
    } finally { state.joinedScanRequested = false; render(); }
  }

  function clearChannelView() {
    rememberChannelView();
    closeResourceInspector(false);
    state.restoredScope = "";
    if ($("channel-preview-dialog").open) $("channel-preview-dialog").close();
    state.channelRevision++;
    state.catalogSelection.clear();
    state.previewErrors.clear();
    state.previewRequested.clear();
    state.catalog = null;
    state.catalogModels.clear();
    for (const row of state.catalogRows.values()) row.remove();
    state.catalogRows.clear();
    $("channel-search").value = "";
    $("channel-transfer-filter").value = "all";
    $("channel-format").value = "all";
    $("channel-sort").value = "latest";
  }

  async function scanTopics(key) {
    if (isBusy() || !key) return;
    if (state.configDirty) { setError("action", "请先保存设置，再获取话题。"); return; }
    state.topicScanRequested = key;
    try {
      await mutation(async () => { await post("/api/channel-topics-scan", { key }); });
    } finally { state.topicScanRequested = ""; render(); }
  }

  async function selectChannel(key, topicId = 0) {
    if (isBusy() || !key || !savedChannels().some((row) => row.key === key)) return;
    if (state.configDirty) { setError("action", "请先保存设置，再切换频道。"); return; }
    closeChannelPicker();
    await mutation(async () => {
      const result = await post("/api/channels/select", topicId ? { key, topic_id: topicId } : { key });
      clearChannelView();
      await loadConfig();
      const topic = result.channel?.topics?.find((row) => row.topic_id === topicId)
        || savedChannels().find((row) => row.key === key)?.topics?.find((row) => row.topic_id === topicId);
      notice(`已切换到 ${result.channel?.name || `@${key}`}${topic ? ` / ${topic.title}` : ""}`);
    });
  }

  function openChannelEditor(mode = "add", row = null) {
    if (channelDirectoryBusy()) return;
    state.channelEditorReturnFocus = document.activeElement;
    state.channelEditorMode = mode;
    state.channelEditorKey = row?.key || "";
    text("channel-editor-title", mode === "edit" ? "编辑频道" : "添加频道");
    $("channel-editor-name").value = row?.name || "";
    $("channel-editor-url").value = row?.url || "";
    $("channel-editor-url").disabled = mode === "edit";
    text("channel-editor-hint", mode === "edit" ? "频道链接不可修改；如需更换，请添加新的频道。" : "仅支持公开频道链接。");
    $("channel-editor-error").hidden = true;
    $("channel-editor-dialog").showModal();
    $("channel-editor-name").focus();
  }

  function closeChannelEditor() {
    if ($("channel-editor-dialog").open) $("channel-editor-dialog").close();
  }

  async function saveChannelEditor() {
    const name = $("channel-editor-name").value.trim();
    const url = $("channel-editor-url").value.trim();
    const valid = /^https?:\/\/t\.me\/[A-Za-z0-9_+\-]+\/?$/i.test(url);
    if (state.channelEditorMode === "add" && !valid) {
      text("channel-editor-error", "请填写有效的 Telegram 公开频道链接。");
      $("channel-editor-error").hidden = false;
      $("channel-editor-url").focus();
      return;
    }
    if (state.channelEditorMode === "edit" && !name) {
      text("channel-editor-error", "频道名称不能为空。");
      $("channel-editor-error").hidden = false;
      $("channel-editor-name").focus();
      return;
    }
    await mutation(async () => {
      if (state.channelEditorMode === "add") {
        const result = await post("/api/channels", { url, name });
        notice(`已保存 ${name || `@${result.channel.key}`}`);
      } else {
        await post("/api/channels/rename", { key: state.channelEditorKey, name });
        notice("频道名称已更新");
      }
      closeChannelEditor();
    });
    if (!$("channel-editor-dialog").open && state.channelEditorReturnFocus?.isConnected) {
      state.channelEditorReturnFocus.focus({ preventScroll: true });
    }
  }

  async function removeChannel(key) {
    if (channelDirectoryBusy()) return;
    const row = (state.channels?.channels || []).find((item) => item.key === key);
    if (!row || !window.confirm(`确定移除“${row.name}”吗？已下载任务和消息缓存不会删除。`)) return;
    await mutation(async () => {
      await post("/api/channels/remove", { key });
      notice("频道已从列表移除");
    });
  }

  async function downloadChannelMessages(ids, autoUpload = false) {
    if (!canLoadChannelMedia() || !ids.length) return;
    if (state.configDirty) { setError("action", "请先保存设置，再下载频道文件。"); return; }
    if (ids.length > 40) { setError("action", "当前一次最多提交 40 个文件，请分批选择模型组。"); return; }
    const skipped = autoUpload ? state.catalog.messages.filter((item) =>
      ids.includes(item.message_id) && (isBundle(item) || item.model_part_index != null)).length : 0;
    const batches = [];
    for (let offset = 0; offset < ids.length; offset += 20) batches.push(ids.slice(offset, offset + 20));
    await mutation(async () => {
      for (const batch of batches) {
        await post("/api/channel-download", { ids: batch, auto_upload_after_download: autoUpload });
      }
      notice(skipped ? `已提交 ${ids.length} 个文件，${skipped} 个分卷或疑似分包仅下载，请整组核对后手动上传`
        : `已提交 ${ids.length} 个文件${autoUpload ? "下载并上传" : "仅下载"}任务`);
    });
  }

  async function stopPageTask() {
    if (!taskBelongsToPage() || $("stop").disabled) return;
    const task = { task_id: $("stop").dataset.taskId, action: $("stop").dataset.action };
    await mutation(async () => {
      await post("/api/stop", task);
      notice("已请求停止指定任务，等待任务响应");
    });
  }

  async function copy(value, label) {
    try { if (!navigator.clipboard) throw new Error("当前环境不支持剪贴板"); await navigator.clipboard.writeText(value); notice(`${label}已复制`); }
    catch (error) { setError("action", `复制失败：${error.message}`); }
  }

  async function exportDownloadDiagnostics() {
    const button = $("export-download-diagnostics");
    button.disabled = true;
    try {
      const response = await fetch("/api/download-diagnostics/export", { credentials: "same-origin", cache: "no-store" });
      if (!response.ok || !response.headers.get("Content-Type")?.startsWith("application/zip")) {
        throw new Error("诊断文件读取失败，请刷新页面后重试");
      }
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement("a");
      link.href = url;
      link.download = "telegram-download-diagnostics.zip";
      link.hidden = true;
      document.body.append(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 30000);
      notice("下载诊断已生成");
    } catch (error) {
      setError("action", `导出下载诊断失败：${redact(error.message)}`);
    } finally {
      button.disabled = false;
    }
  }

  document.addEventListener("click", (event) => {
    if (state.pickerOpen && !event.target.closest("#channel-picker")) closeChannelPicker(false);
    const nav = event.target.closest("a[data-view], button[data-view]");
    if (nav && !event.ctrlKey && !event.metaKey && !event.shiftKey && event.button === 0) { event.preventDefault(); setView(nav.dataset.view); return; }
    const settings = event.target.closest("[data-go-settings]");
    if (settings) { goSettings(settings.dataset.goSettings); return; }
    const management = event.target.closest("[data-channel-management]");
    if (management) {
      const key = management.dataset.channelKey;
      const row = (state.channels?.channels || []).find((item) => item.key === key);
      if (management.dataset.channelManagement === "select") void selectChannel(key, Number(management.dataset.topicId) || 0);
      if (management.dataset.channelManagement === "topics") {
        if (state.expandedTopics.has(key)) state.expandedTopics.delete(key);
        else {
          state.expandedTopics.add(key);
          if (!row?.topics_scanned_at && !(row?.topics || []).length) void scanTopics(key);
        }
        renderChannels();
      }
      if (management.dataset.channelManagement === "refresh-topics") void scanTopics(key);
      if (management.dataset.channelManagement === "edit") openChannelEditor("edit", row);
      if (management.dataset.channelManagement === "remove") void removeChannel(key);
      return;
    }
    const channel = event.target.closest("[data-channel]");
    if (channel) { state.filters.download.chat = channel.dataset.channel; state.filters.download.status = "all"; state.filters.download.query = ""; setView("download"); return; }
    const tab = event.target.closest("[data-filter]");
    if (tab) { state.filters[state.view].status = tab.dataset.filter; renderList(); return; }
    const retry = event.target.closest("[data-retry]");
    if (retry) {
      const actions = { workbench: refreshWorkbench, logs: refreshLogs, catalog: refreshCatalog, channels: refreshChannels, config: loadConfig, "browser-info": refreshBrowserInfo, images: () => {
        state.brokenImages.clear(); setError("images", "");
        $("preview-strip").dataset.gallery = "";
        renderList();
        renderCatalog();
      }, "joined-channels": refreshJoinedChannels };
      void actions[retry.dataset.retry]?.(); return;
    }
    const dismiss = event.target.closest("[data-dismiss-error]");
    if (dismiss) setError(dismiss.dataset.dismissError, "");
  });

  $("task-list").addEventListener("click", (event) => {
    const button = event.target.closest("[data-task-action]");
    if (!button) return;
    const id = button.closest("[data-task-id]").dataset.taskId;
    const task = state.tasks.get(id);
    if (button.dataset.taskAction === "inspect") inspect(id, button);
    if (button.dataset.taskAction === "retry") void retryTask(task);
    if (button.dataset.taskAction === "link" && task?.upload_status === "link_pending") void uploadTasks([task]);
    if (button.dataset.taskAction === "delete-cloud") void deleteCloudTask(task);
    if (button.dataset.taskAction === "remove-record") void removeRecord(task);
  });
  $("task-list").addEventListener("change", (event) => {
    if (!event.target.matches(".task-checkbox")) return;
    const id = event.target.closest("[data-task-id]").dataset.taskId;
    if (event.target.checked) state.selected.add(id); else state.selected.delete(id);
    event.target.closest(".task").classList.toggle("checked", event.target.checked);
    renderSelection();
  });
  $("channel-message-list").addEventListener("click", (event) => {
    const button = event.target.closest("[data-channel-action]");
    if (!button) return;
    const message = state.catalog?.messages.find((item) => item.message_id === Number(button.closest("[data-message-id]")?.dataset.messageId));
    if (!message) return;
    if (button.dataset.channelAction === "preview") openChannelPreview(message, button);
    if (button.dataset.channelAction === "inspect") openResourceInspector(message, button);
    if (["download", "download-upload"].includes(button.dataset.channelAction) && locallyDownloadableMessage(message)) {
      const ids = relatedDownloadableMessages(message).map((item) => item.message_id);
      void downloadChannelMessages(ids, button.dataset.channelAction === "download-upload");
    }
    if (button.dataset.channelAction === "task") {
      const task = catalogTransfer(message).task;
      if (task) { state.active = String(task.id); setView("download"); }
    }
  });
  $("channel-preview-close").addEventListener("click", () => $("channel-preview-dialog").close());
  $("channel-preview-dialog").addEventListener("click", (event) => {
    if (event.target === $("channel-preview-dialog")) $("channel-preview-dialog").close();
  });
  $("channel-preview-dialog").addEventListener("close", () => {
    cancelImageLoad($("channel-preview-image"));
    $("channel-preview-image").removeAttribute("src");
    delete $("channel-preview-image").dataset.sourceUrl;
    if (state.previewReturnFocus?.isConnected) state.previewReturnFocus.focus({ preventScroll: true });
    state.previewReturnFocus = null;
    state.previewMessageId = null;
    state.previewPhotoId = null;
    $("channel-preview-strip").replaceChildren();
  });
  $("channel-preview-original").addEventListener("click", () => {
    if (state.previewMessageId) void loadChannelFullImage(state.previewMessageId, true, state.previewPhotoId);
  });
  $("channel-preview-retry").addEventListener("click", () => {
    if (state.previewMessageId) void loadChannelFullImage(state.previewMessageId, false, state.previewPhotoId);
  });
  $("channel-preview-strip").addEventListener("click", (event) => {
    const button = event.target.closest("[data-photo-index]");
    if (button) selectChannelPhoto(Number(button.dataset.photoIndex));
  });
  function stepChannelPhoto(step) {
    const message = state.catalog?.messages.find((row) => row.message_id === state.previewMessageId);
    if (message) selectChannelPhoto(channelPreviewImages(message).findIndex((item) => item.message_id === state.previewPhotoId) + step);
  }
  $("channel-preview-prev").addEventListener("click", () => stepChannelPhoto(-1));
  $("channel-preview-next").addEventListener("click", () => stepChannelPhoto(1));
  $("channel-preview-dialog").addEventListener("keydown", (event) => {
    if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
      event.preventDefault();
      event.stopPropagation();
      stepChannelPhoto(event.key === "ArrowLeft" ? -1 : 1);
    }
  });
  $("channel-zoom-in").addEventListener("click", () => {
    state.previewZoom = Math.min(3, state.previewZoom + .5); updatePreviewZoom();
  });
  $("channel-zoom-out").addEventListener("click", () => {
    state.previewZoom = Math.max(1, state.previewZoom - .5); updatePreviewZoom();
  });
  $("channel-message-list").addEventListener("change", (event) => {
    if (!event.target.matches(".channel-checkbox")) return;
    const group = state.catalogGroups.get(event.target.closest("[data-catalog-key]")?.dataset.catalogKey);
    if (group) selectChannelMessages(group.matches, event.target.checked);
  });
  $("channel-select-all").addEventListener("change", () => {
    selectChannelMessages(visibleChannelMessages(), $("channel-select-all").checked);
  });
  $("channel-search").addEventListener("input", renderCatalog);
  $("channel-transfer-filter").addEventListener("change", renderCatalog);
  $("channel-format").addEventListener("change", renderCatalog);
  $("channel-sort").addEventListener("change", renderCatalog);
  $("channel-group-mode").addEventListener("change", () => {
    try { localStorage.setItem("catalog-group-mode", $("channel-group-mode").value); } catch { /* Storage may be disabled. */ }
    renderCatalog();
  });
  try { $("channel-group-mode").value = localStorage.getItem("catalog-group-mode") === "file" ? "file" : "model"; } catch { /* Use model grouping. */ }
  $("channel-status-tabs").addEventListener("click", (event) => {
    const button = event.target.closest("[data-catalog-filter]");
    if (!button) return;
    $("channel-transfer-filter").value = button.dataset.catalogFilter;
    renderCatalog();
  });
  for (const mode of ["grid", "list"]) $("channel-" + mode + "-mode").addEventListener("click", () => {
    state.catalogMode = mode;
    try { localStorage.setItem("catalog-mode", mode); } catch { /* Storage may be disabled. */ }
    renderCatalog();
  });
  try { state.catalogMode = localStorage.getItem("catalog-mode") === "list" ? "list" : "grid"; } catch { /* Use the default view. */ }
  $("channel-clear-selection").addEventListener("click", () => { state.catalogSelection.clear(); renderCatalog(); });
  $("sidebar-source-search").addEventListener("input", renderSidebarSources);
  $("sidebar-source-list").addEventListener("click", (event) => {
    const expand = event.target.closest("[data-source-expand]");
    if (expand) {
      state.sidebarTopics.set(expand.dataset.sourceExpand, expand.getAttribute("aria-expanded") !== "true");
      renderSidebarSources();
    }
    const scan = event.target.closest("[data-source-scan]");
    if (scan) void scanTopics(scan.dataset.sourceScan);
    const select = event.target.closest("[data-source-select]");
    if (select) {
      const key = select.dataset.sourceSelect;
      const topic = Number(select.dataset.sourceTopic) || 0;
      if (selectedChannel()?.key === key && (!topic || selectedTopic()?.topic_id === topic)) setView("messages");
      else void (async () => {
        await selectChannel(key, topic);
        if (selectedChannel()?.key === key && (!topic || selectedTopic()?.topic_id === topic)) setView("messages");
      })();
    }
  });
  $("resource-close").addEventListener("click", () => closeResourceInspector());
  $("resource-review").addEventListener("click", async (event) => {
    const file = event.target.closest("[data-review-file]");
    if (file) {
      state.resourceId = Number(file.dataset.reviewFile);
      state.resourceSelection.clear();
      renderCatalog();
      return;
    }
    const decision = event.target.closest("[data-review]")?.dataset.review;
    const message = state.catalog?.messages.find((item) => item.message_id === state.resourceId);
    const key = message?.model_review_key;
    if (!decision || !key || isBusy()) return;
    const channel = state.catalog.channel;
    const files = state.catalog.messages.filter((item) => item.model_review_key === key);
    await mutation(async () => {
      const result = await post("/api/channel-parts", { channel, key, decision });
      if (state.catalog?.channel !== channel) return;
      for (const item of files) state.catalogSelection.delete(item.message_id);
      if (state.resourceId === message.message_id) {
        state.resourceSelection.clear();
        if (decision === "together") {
          for (const item of files.filter(locallyDownloadableMessage)) state.resourceSelection.add(item.message_id);
        }
      }
      notice(result.message);
    });
    if (state.resourceId === message.message_id && state.catalog?.channel === channel) {
      ($("resource-review").querySelector("[data-review]:not([hidden]):enabled") || $("resource-close")).focus({ preventScroll: true });
    }
  });
  for (const id of ["resource-picture", "resource-zoom"]) $(id).addEventListener("click", (event) => {
    const message = state.catalog?.messages.find((row) => row.message_id === state.resourceId);
    if (message) openChannelPreview(modelCover([message, ...modelMembers(message)]), event.currentTarget);
  });
  $("resource-versions").addEventListener("change", (event) => {
    if (!event.target.matches(".resource-version-check")) return;
    const message = state.catalog?.messages.find((item) => item.message_id === state.resourceId);
    const id = Number(event.target.closest("[data-version-id]").dataset.versionId);
    const files = modelVersions(modelMembers(message)).find((items) => items[0].message_id === id) || [];
    for (const item of files.filter(locallyDownloadableMessage)) {
      if (event.target.checked) state.resourceSelection.add(item.message_id);
      else state.resourceSelection.delete(item.message_id);
    }
    renderResourceInspector();
  });
  $("resource-versions").addEventListener("click", (event) => {
    const button = event.target.closest("[data-model-action]");
    if (!button) return;
    const action = button.dataset.modelAction;
    const fileId = Number(button.closest("[data-message-id]")?.dataset.messageId);
    const file = state.catalog?.messages.find((item) => item.message_id === fileId);
    if (action === "inspect-file" && file) { state.resourceId = fileId; renderCatalog(); }
    if (action === "file-download" && file && locallyDownloadableMessage(file)) void downloadChannelMessages([fileId]);
    if (action === "version-download") {
      const message = state.catalog?.messages.find((item) => item.message_id === state.resourceId);
      const versionId = Number(button.closest("[data-version-id]").dataset.versionId);
      const files = modelVersions(modelMembers(message)).find((items) => items[0].message_id === versionId) || [];
      void downloadChannelMessages(files.filter(locallyDownloadableMessage).map((item) => item.message_id));
    }
  });
  $("resource-copy-id").addEventListener("click", () => { if (state.resourceId) void copy(String(state.resourceId), "消息 ID"); });
  $("resource-task").addEventListener("click", () => {
    const message = state.catalog?.messages.find((row) => row.message_id === state.resourceId);
    const task = message && catalogTransfer(message).task;
    if (task) { state.active = String(task.id); setView("download"); }
  });
  for (const [id, upload] of [["resource-download", false], ["resource-download-upload", true]]) $(id).addEventListener("click", () => {
    const message = state.catalog?.messages.find((row) => row.message_id === state.resourceId);
    if (!message) return;
    const members = modelMembers(message);
    const versionPicker = members.length > 1 || members.some((item) => item.model_part_index != null);
    const files = versionPicker ? members.filter((item) => state.resourceSelection.has(item.message_id) && locallyDownloadableMessage(item)) : relatedDownloadableMessages(message);
    const ids = files.map((row) => row.message_id);
    void downloadChannelMessages(ids, upload);
  });
  document.addEventListener("keydown", (event) => {
    if ($("resource-inspector").hidden || $("channel-preview-dialog").open) return;
    if (event.key === "Escape") { event.preventDefault(); closeResourceInspector(); }
    if (event.key === "Tab" && matchMedia("(max-width: 1100px)").matches && $("resource-inspector").contains(document.activeElement)) {
      const controls = [...$("resource-inspector").querySelectorAll("button:not(:disabled), input:not(:disabled), a[href]")].filter((el) => el.getClientRects().length);
      const first = controls[0], last = controls.at(-1);
      if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last?.focus(); }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus(); }
    }
  });
  function downloadSelectedChannelMessages(autoUpload) {
    const selected = (state.catalog?.messages || []).filter((message) => state.catalogSelection.has(message.message_id) && downloadableMessage(message));
    void downloadChannelMessages(selected.map((message) => message.message_id), autoUpload);
  }
  $("channel-download-selected").addEventListener("click", () => downloadSelectedChannelMessages(false));
  $("channel-download-upload-selected").addEventListener("click", () => downloadSelectedChannelMessages(true));
  $("channel-load-older").addEventListener("click", () => void scanChannel(true));
  $("channel-empty-action").addEventListener("click", () => void scanChannel());
  $("select-all").addEventListener("change", () => {
    for (const task of filteredTasks().filter((task) => !task.remote_device)) { if ($("select-all").checked) state.selected.add(String(task.id)); else state.selected.delete(String(task.id)); }
    renderList();
  });
  $("clear-selection").addEventListener("click", () => { state.selected.clear(); renderList(); });
  $("task-search").addEventListener("input", () => { state.filters[state.view].query = $("task-search").value; renderList(); });
  $("channel-filter").addEventListener("change", () => { state.filters[state.view].chat = $("channel-filter").value; renderList(); });
  $("clear-filters").addEventListener("click", () => {
    state.filters[state.view] = { query: "", status: "all", chat: "" }; $("task-search").value = ""; $("channel-filter").value = ""; renderList();
  });
  $("preview-strip").addEventListener("click", (event) => {
    const button = event.target.closest("[data-image-index]");
    if (button) { state.images.set(state.active, Number(button.dataset.imageIndex)); renderInspector(); }
  });
  $("close-inspector").addEventListener("click", closeInspector);
  document.addEventListener("keydown", (event) => {
    if (!$("inspector").classList.contains("mobile-open")) return;
    if (event.key === "Escape") { event.preventDefault(); closeInspector(); }
    if (event.key === "Tab") {
      const controls = [...$("inspector").querySelectorAll("a[href], button:not(:disabled), [tabindex='0']")].filter((element) => element.getClientRects().length);
      const first = controls[0]; const last = controls[controls.length - 1];
      if (event.shiftKey && (document.activeElement === first || document.activeElement === $("inspector"))) { event.preventDefault(); last?.focus(); }
      else if (!event.shiftKey && (document.activeElement === last || document.activeElement === $("inspector"))) { event.preventDefault(); first?.focus(); }
    }
  });
  matchMedia("(max-width: 900px)").addEventListener("change", closeInspector);
  $("refresh").addEventListener("click", () => void refreshAll());
  $("refresh-logs").addEventListener("click", () => void refreshLogs());
  $("reload-config").addEventListener("click", () => { if (!state.configLoaded) void loadConfig(); });
  $("download").addEventListener("click", () => void configuredAction(
    "/api/download", "download", "已请求扫描并下载", { auto_upload_after_download: false }));
  $("download-upload").addEventListener("click", () => void configuredAction(
    "/api/download", "download", "已请求扫描下载并上传", { auto_upload_after_download: true }));
  $("scan-channel").addEventListener("click", () => void scanChannel());
  $("channel-select").addEventListener("click", () => state.pickerOpen ? closeChannelPicker() : openChannelPicker());
  $("channel-topic-select").addEventListener("change", (event) => {
    if (selectedChannel()) void selectChannel(selectedChannel().key, Number(event.target.value));
  });
  $("refresh-channel-topics").addEventListener("click", () => {
    if (selectedChannel()) void scanTopics(selectedChannel().key);
  });
  $("source_channel_url").addEventListener("change", () => {
    $("source_topic_id").value = "0";
    renderSourceOptions();
  });
  $("channel-select").addEventListener("keydown", (event) => {
    if (["ArrowDown", "ArrowUp"].includes(event.key)) { event.preventDefault(); openChannelPicker(); }
  });
  $("channel-picker-search").addEventListener("input", () => {
    state.pickerFocusKey = "";
    renderChannelOptions();
  });
  $("channel-picker-search").addEventListener("keydown", (event) => {
    const rows = filteredChannelOptions();
    const index = rows.findIndex((row) => row.key === state.pickerFocusKey);
    if (["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) {
      event.preventDefault();
      const next = event.key === "Home" ? 0 : event.key === "End" ? rows.length - 1
        : event.key === "ArrowDown" ? Math.min(rows.length - 1, index + 1) : Math.max(0, index - 1);
      state.pickerFocusKey = rows[next]?.key || "";
      highlightChannelOption(true);
    } else if (event.key === "Enter") {
      event.preventDefault();
      if (state.pickerFocusKey) void selectChannel(state.pickerFocusKey);
    } else if (event.key === "Escape") {
      event.preventDefault();
      closeChannelPicker();
    }
  });
  $("channel-options").addEventListener("click", (event) => {
    const option = event.target.closest("[data-channel-option]");
    if (option) void selectChannel(option.dataset.channelKey);
  });
  $("channel-picker").addEventListener("focusout", () => {
    requestAnimationFrame(() => {
      if (state.pickerOpen && !$("channel-picker").contains(document.activeElement)) closeChannelPicker(false);
    });
  });
  document.addEventListener("error", (event) => {
    if (event.target instanceof HTMLImageElement && event.target.closest(".channel-avatar")) {
      const source = event.target.getAttribute("src");
      if (source) state.failedAvatars.add(source);
      renderChannelSwitcher();
      renderSidebarSources();
      if (state.view === "channels" || (state.view === "messages" && state.channelManagerOpen)) renderChannels();
    }
  }, true);
  $("add-channel").addEventListener("click", () => openChannelEditor());
  $("channel-add-section").addEventListener("click", () => openChannelEditor());
  $("scan-joined-channels").addEventListener("click", () => void scanJoinedChannels());
  $("channel-editor-close").addEventListener("click", closeChannelEditor);
  $("channel-editor-cancel").addEventListener("click", closeChannelEditor);
  $("channel-editor-form").addEventListener("submit", (event) => { event.preventDefault(); if (!channelDirectoryBusy()) void saveChannelEditor(); });
  $("upload").addEventListener("click", () => void uploadTasks(selectedUploadTasks()));
  $("open-naming").addEventListener("click", openNaming);
  $("naming-close").addEventListener("click", () => $("naming-dialog").close());
  $("naming-select-all").addEventListener("change", (event) => {
    state.namingSelected = event.target.checked ? new Set(state.namingRows.keys()) : new Set();
    renderNaming();
  });
  $("naming-generate").addEventListener("click", () => void namingAction("generate"));
  $("naming-save").addEventListener("click", () => void namingAction("save"));
  $("naming-apply").addEventListener("click", () => void namingAction("apply"));
  $("retry-link").addEventListener("click", () => { if (activeTask()?.upload_status === "link_pending") void uploadTasks([activeTask()]); });
  $("retry-task").addEventListener("click", () => void retryTask(activeTask()));
  $("delete-cloud-task").addEventListener("click", () => void deleteCloudTask(activeTask()));
  $("remove-record-task").addEventListener("click", () => void removeRecord(activeTask()));
  $("stop").addEventListener("click", () => void stopPageTask());
  $("open-downloads").addEventListener("click", () => void mutation(async () => { await post("/api/open-downloads"); notice("已请求打开下载目录"); }));
  $("open-task").addEventListener("click", () => {
    const task = activeTask();
    if (task) void mutation(async () => { await post("/api/open-task", { id: task.id }); notice("已请求打开本地目录"); });
  });
  $("copy-share").addEventListener("click", () => { const url = externalURL(activeTask()?.share_url); if (url) void copy(url, "分享链接"); });
  $("copy-logs").addEventListener("click", () => { if (state.logs) void copy(state.logs.join("\n"), "日志"); });
  $("export-download-diagnostics").addEventListener("click", () => void exportDownloadDiagnostics());
  $("activity").addEventListener("click", () => { setView("history"); requestAnimationFrame(() => $("logs-section").scrollIntoView({ block: "start" })); });
  $("edit-channel").addEventListener("click", () => goSettings());
  $("log-search").addEventListener("input", renderLogs);
  $("follow-logs").addEventListener("change", () => { if ($("follow-logs").checked) $("logs").scrollTop = $("logs").scrollHeight; });
  $("logs").addEventListener("scroll", () => {
    if ($("logs").scrollTop + $("logs").clientHeight < $("logs").scrollHeight - 20) $("follow-logs").checked = false;
  });
  $("config-form").addEventListener("input", (event) => {
    state.dirtyFields.add(event.target.id); state.formRevision++; text("config-dirty", "未保存更改");
    if (event.target.id.startsWith("data_server_")) {
      $("data-db-check-result").hidden = true;
      text("data-db-check-result", "");
    }
  });
  $("upload_provider").addEventListener("change", markRequired);
  $("browser-choice")?.addEventListener("change", () => {
    updateBrowserChoice();
    markRequired();
  });
  $("browser_executable_path").addEventListener("input", () => {
    clearBrowserError();
    updateBrowserInfoVisibility();
  });
  $("browser-detect")?.addEventListener("click", async () => {
    const button = $("browser-detect");
    const originalConfig = state.config;
    button.disabled = true;
    text("browser-hint", "正在识别本机浏览器…");
    try {
      const config = await request("/api/config");
      if (state.config !== originalConfig) { updateBrowserChoice(); return; }
      const edited = browserEdited();
      loadBrowserChoices(config, edited);
      if (!edited) state.config.browser_executable_path = config.browser_executable_path;
      showBrowser(config);
      markRequired();
    } catch (error) {
      text("browser-hint", `检测失败，请重试：${redact(error.message)}`);
    } finally {
      button.disabled = false;
    }
  });
  for (const id of ["telegram_ghelper_profile", "telegram_api_proxy_url"]) {
    $(id).addEventListener("input", () => {
      ghelperCheckRevision++;
      $("ghelper-check").disabled = false;
      text("ghelper-status", "配置已修改，尚未检测");
    });
  }
  $("ghelper-check").addEventListener("click", async () => {
    if ($("ghelper-check").disabled) return;
    const revision = ++ghelperCheckRevision;
    $("ghelper-check").disabled = true;
    text("ghelper-status", "正在检测浏览器和本地 Telegram 代理…");
    try {
      const result = await request("/api/telegram-proxy-check", { method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ telegram_ghelper_profile: $("telegram_ghelper_profile").value.trim(),
          telegram_api_proxy_url: $("telegram_api_proxy_url").value.trim() }) }, 35000);
      if (revision === ghelperCheckRevision) {
        const routes = Object.entries(result.routes || {}).map(([key, route]) =>
          `${key === "browser" ? "浏览器" : "本地"}：${route.connected ? `可用 ${route.elapsed_ms} ms` : route.message}`);
        text("ghelper-status", [result.message, ...routes].join(" · "));
      }
    } catch (error) {
      if (revision === ghelperCheckRevision) text("ghelper-status", error.message);
    } finally {
      if (revision === ghelperCheckRevision) $("ghelper-check").disabled = false;
    }
  });
  $("quark-folder-browse").addEventListener("click", openQuarkFolders);
  for (const id of ["quark-folder-close", "quark-folder-cancel"]) $(id).addEventListener("click", () => $("quark-folder-dialog").close());
  $("quark-folder-dialog").addEventListener("close", () => {
    quarkFolders.revision++; quarkFolders.cookie = ""; quarkFolders.loading = false;
    $("quark-folder-browse").focus();
  });
  $("quark-folder-crumbs").addEventListener("click", (event) => {
    const button = event.target.closest("[data-folder-level]");
    if (button) void loadQuarkFolders(quarkFolders.trail.slice(0, Number(button.dataset.folderLevel) + 1));
  });
  $("quark-folder-list").addEventListener("click", (event) => {
    const button = event.target.closest("[data-folder-index]");
    if (!button || quarkFolders.loading) return;
    const entry = quarkFolders.items[Number(button.dataset.folderIndex)];
    if (entry) void loadQuarkFolders([...quarkFolders.trail, entry]);
  });
  $("quark-folder-up").addEventListener("click", () => void loadQuarkFolders(quarkFolders.trail.slice(0, -1)));
  $("quark-folder-refresh").addEventListener("click", () => void loadQuarkFolders(quarkFolders.trail));
  $("quark-folder-more").addEventListener("click", () => void loadQuarkFolders(quarkFolders.trail, quarkFolders.nextPage));
  $("quark-folder-retry").addEventListener("click", () => void loadQuarkFolders(quarkFolders.trail, quarkFolders.page));
  $("quark-folder-use").addEventListener("click", () => {
    if (!quarkFolders.ready || quarkFolders.loading) return;
    $("quark_api_parent_fid").value = quarkFolders.trail.at(-1).fid;
    $("quark_api_folder_path").value = quarkFolderPath();
    $("quark_api_folder_path").dispatchEvent(new Event("input", { bubbles: true }));
    $("quark-folder-dialog").close();
    notice("上传目标目录已选择，尚未保存");
  });
  $("quark_api_parent_fid").addEventListener("input", () => {
    $("quark_api_folder_path").value = "";
    $("quark_api_folder_path").placeholder = $("quark_api_parent_fid").value.trim() === "0" ? "根目录" : "未记录目录名称";
  });
  $("telegram_download_engine").addEventListener("change", markRequired);
  $("tdlib-login").addEventListener("click", () => {
    tdlibActionError = "";
    tdlibStatusError = "";
    $("tdlib-dialog").showModal();
    renderTdlibStatus({ ...tdlibStatus, state: "loading", authorized: false, auth_pending: false, error: "" });
    void refreshTdlibStatus();
  });
  $("tdlib-save-config").addEventListener("click", () => void saveTdlibConfig());
  $("tdlib-close").addEventListener("click", () => $("tdlib-dialog").close());
  $("tdlib-dialog").addEventListener("close", () => {
    clearTimeout(tdlibPollTimer);
    $("tdlib-auth-value").value = "";
    $("tdlib-qr-image").removeAttribute("src");
  });
  $("tdlib-qr-login").addEventListener("click", () => void beginTdlibLogin("qr"));
  $("tdlib-phone-login").addEventListener("click", () => void beginTdlibLogin("phone"));
  $("tdlib-auth-form").addEventListener("submit", (event) => {
    event.preventDefault();
    if (!$("tdlib-auth-value").value || $("tdlib-auth-submit").disabled || tdlibLoginBlocker()) return;
    tdlibActionError = "";
    const value = $("tdlib-auth-value").value;
    $("tdlib-auth-value").value = "";
    $("tdlib-auth-submit").disabled = true;
    void (async () => {
      try {
        renderTdlibStatus(await post("/api/tdlib/auth", { field: tdlibAuthState, value }));
        await refreshTdlibStatus();
      } catch (error) {
        tdlibActionError = error.message;
        renderTdlibStatus(tdlibStatus);
      } finally { $("tdlib-auth-submit").disabled = tdlibAuthPending; }
    })();
  });
  $("data_server_enabled").addEventListener("change", markRequired);
  async function refreshCloudConfig({ connected }) {
    if (!await loadConfig({ preserveForm: true })) throw new Error("云端设置已保存，但读取失败，请刷新后重试");
    $("data_server_enabled").checked = state.config.data_server_enabled;
    state.dirtyFields.delete("data_server_enabled");
    // Disconnect saves only the switch. Keep any draft URL, password and other settings.
    if (connected) {
      for (const id of ["data_server_backend", "data_server_url", "data_server_workspace"]) {
        $(id).value = state.config[id];
        state.dirtyFields.delete(id);
      }
      $("data_server_token").value = state.dataTokenConfigured ? savedHashMask : "";
      $("data_server_token").setAttribute("aria-label", state.dataTokenConfigured ? "同步密码，已保存并隐藏" : "同步密码");
      state.dirtyFields.delete("data_server_token");
    }
    text("config-dirty", state.configDirty ? "未保存更改" : "");
    markRequired();
  }
  $("data-cloud-connect").addEventListener("click", () => {
    if (isBusy() || !state.configLoaded || !validateCloud()) return;
    const token = $("data_server_token").value.trim();
    const payload = { url: $("data_server_url").value.trim().replace(/\/$/, "") };
    if (token && !(state.dataTokenConfigured && token === savedHashMask)) payload.token = token;
    void mutation(async () => {
      $("data-db-check-result").hidden = false;
      $("data-db-check-result").setAttribute("aria-busy", "true");
      text("data-db-check-result", "正在验证同步密码…");
      try {
        const result = await post("/api/data-connect", payload);
        await refreshCloudConfig({ connected: true });
        text("data-db-check-result", result.message); notice(result.message);
      } catch (error) {
        text("data-db-check-result", error.message);
        throw error;
      } finally { $("data-db-check-result").setAttribute("aria-busy", "false"); }
    }).then(() => $("data-cloud-connect").focus());
  });
  $("data-cloud-disconnect").addEventListener("click", () => {
    if (isBusy() || !state.configLoaded) return;
    void mutation(async () => {
      await post("/api/config", { data_server_enabled: false });
      await refreshCloudConfig({ connected: false });
      $("data-db-check-result").hidden = false;
      text("data-db-check-result", "已关闭云端同步，继续在本机使用");
      notice("已关闭云端同步，继续在本机使用");
    }).then(() => $("data-cloud-connect").focus());
  });
  $("data_server_backend").addEventListener("change", () => {
    const backend = $("data_server_backend").value;
    const port = $("data_server_db_port");
    if (backend === "mysql" && port.value === "5432") port.value = "3306";
    else if (backend === "postgresql" && port.value === "3306") port.value = "5432";
    markRequired();
  });
  $("data-db-check").addEventListener("click", () => {
    if (state.pending || !state.configLoaded) return;
    if (state.configDirty) {
      const message = "请先保存云端同步设置，再测试连接";
      $("data-db-check-result").hidden = false;
      text("data-db-check-result", message);
      setError("action", message); return;
    }
    const target = $("data_server_backend").value === "http" ? "云端服务" : "数据库";
    void mutation(async () => {
      $("data-db-check").disabled = true;
      $("data-db-check-result").hidden = false;
      $("data-db-check-result").setAttribute("aria-busy", "true");
      text("data-db-check-result", `正在测试${target}连接…`);
      try {
        const result = await post("/api/data-check");
        if (typeof result?.message !== "string" || !result.message.trim()) throw new Error("连接检查未返回结果，请重试");
        text("data-db-check-result", result.message); notice(result.message);
      } catch (error) {
        text("data-db-check-result", error.message);
        throw error;
      } finally {
        $("data-db-check").disabled = false;
        $("data-db-check-result").setAttribute("aria-busy", "false");
      }
    });
  });
  for (const [id, choice] of [["data-sync-now", null], ["data-sync-server", "server"], ["data-sync-local", "local"]]) {
    $(id).addEventListener("click", () => {
      if (state.configDirty) { setError("action", "请先保存云端同步设置"); return; }
      if (choice && !confirm(choice === "server" ? "用服务器版本替换所有冲突记录？" : "用本机版本覆盖所有冲突记录？")) return;
      void mutation(async () => { await post("/api/data-sync", choice ? {resolve: choice} : {}); notice("已请求同步"); });
    });
  }
  $("telegram_api_hash").addEventListener("focus", () => {
    if (state.apiConfigured && $("telegram_api_hash").value === savedHashMask) $("telegram_api_hash").select();
  });
  $("config-form").addEventListener("submit", (event) => {
    event.preventDefault();
    if (isBusy() || !state.configLoaded || !validate()) return;
    void mutation(async () => { if (await saveConfig()) notice("配置已保存"); });
  });
  $("browser-check").addEventListener("click", () => void configuredAction("/api/browser-check", "browser", "已请求检查浏览器"));
  window.TelegramLogin.init({ request, post, notice, refresh: refreshAll });
  $("telegram-login").addEventListener("click", () => {
    if (state.pending || !state.workbenchOK || state.data?.running || !state.configLoaded || !validate("telegram")) return;
    void (async () => {
      state.pending = true;
      render();
      try {
        if (state.configDirty && !await saveConfig()) return;
        await window.TelegramLogin.open();
      } catch (error) { setError("action", error.message); }
      finally { state.pending = false; render(); }
    })();
  });
  $("quark-login").addEventListener("click", () => void configuredAction("/api/quark-login", "quark", "已请求打开夸克网页登录"));
  $("quark-api-login").addEventListener("click", () => void startQuarkAPILogin());
  $("quark-logout").addEventListener("click", () => void logoutQuark());
  $("quark-cli-login").addEventListener("click", () => void configuredAction("/api/quark-cli-login", "quark-cli", "已请求打开夸克 CLI 登录"));
  $("quark-cli-check").addEventListener("click", () => void configuredAction("/api/quark-cli-check", "quark-cli", "已请求检查夸克 CLI 授权"));
  $("quark-api-check").addEventListener("click", () => void configuredAction("/api/quark-api-check", "quark-api", "已请求检查夸克 API 登录及目标目录"));
  window.addEventListener("popstate", () => setView(new URLSearchParams(location.search).get("view"), false));
  if (window.desktopApp?.updates && $("desktop-settings")) {
    $("desktop-settings").hidden = false;
    $("desktop-updates").addEventListener("click", () => {
      void window.desktopApp.updates().catch(() => setError("action", "无法打开应用更新，请重新启动后重试"));
    });
  }
  window.addEventListener("beforeunload", (event) => { if (state.configDirty || window.ProductDrafts?.hasUnsaved()) { event.preventDefault(); event.returnValue = ""; } });
  document.addEventListener("visibilitychange", () => { if (!document.hidden) void refreshAll(); });

  window.ProductDrafts?.init({
    request, post, notice, copy, getTasks: allTasks, isBusy, refreshWorkbench,
    requireSavedBrowser: () => {
      if (browserEdited() && browserPath() !== state.config?.browser_executable_path) {
        throw new Error("浏览器选择有变更，请先在设置中保存配置。");
      }
    },
    templateSaved: (value) => { if (state.config) Object.assign(state.config, value); }
  });
  icons();
  if (!window.lucide) setError("icons", "本地图标库加载失败：/static/lucide.js");
  setView(new URLSearchParams(location.search).get("view"), false);
  void loadConfig();
  void poll();

  const settingsNav = document.getElementById("settings-section-nav");
  if (settingsNav) {
    settingsNav.addEventListener("click", (event) => {
      const btn = event.target.closest(".settings-nav-btn");
      if (!btn) return;
      const targetId = btn.dataset.settingsTarget;
      const target = targetId ? document.getElementById(targetId) : null;
      settingsNav.querySelectorAll(".settings-nav-btn").forEach((b) => b.classList.toggle("active", b === btn));
      if (target) target.scrollIntoView({ behavior: "smooth", block: "start" });
    });
  }

  function setChannelManagerOpen(open) {
    state.channelManagerOpen = Boolean(open);
    const sec = $("channels-section");
    if (sec) sec.hidden = !(state.view === "messages" && state.channelManagerOpen);
    renderHeader();
    if (state.channelManagerOpen) renderChannels();
  }
  $("toggle-channel-manager")?.addEventListener("click", () => setChannelManagerOpen(!state.channelManagerOpen));
  $("close-channel-manager")?.addEventListener("click", () => setChannelManagerOpen(false));

  // Tech cursor-tracking spotlight for cards & metrics (GPU-lightweight CSS var update)
  document.addEventListener("pointermove", (event) => {
    const card = event.target && event.target.closest ? event.target.closest(".channel-message, .metric, .task") : null;
    if (!card) return;
    const rect = card.getBoundingClientRect();
    card.style.setProperty("--mx", `${Math.round(event.clientX - rect.left)}px`);
    card.style.setProperty("--my", `${Math.round(event.clientY - rect.top)}px`);
  }, { passive: true });
})();
