/* Product editing owns its form state; background polling never replaces unsaved input. */
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const escape = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const icon = (v) => `<i data-lucide="${v}" aria-hidden="true"></i>`;
  const labels = { editing: "待完善", ready: "待推送", saving: "保存中", saved: "已保存", attention: "需处理", pending: "结果待确认" };
  const linkLabels = { normal: "有效期内", expiring: "即将到期", expired: "已到期", invalid: "来源异常", unknown: "待核对" };
  const fields = ["title", "price", "stock", "category", "format", "variant", "description"];
  const templateFields = { shop: "shop_name", price: "default_price", stock: "default_stock", category: "default_category",
    format: "default_format", variant: "default_variant", description: "default_description", url: "publish_url", target: "save_target" };
  let api;
  const state = { rows: [], template: {}, templateIssues: {}, selected: new Set(), filter: "all", active: "", form: null,
    dirty: false, pending: false, request: null, image: 0, error: "", fetched: false, shop: {}, review: null, confirmation: null,
    categoryLookup: null, categories: {}, products: {}, picker: null, templateReturn: null,
    templates: [], shareDays: null, imports: null, bulk: null, currentPreset: null };
  const icons = () => window.lucide?.createIcons();
  function markup(id, value) {
    const el = $(id);
    if (el.dataset.markup !== value) { el.innerHTML = value; el.dataset.markup = value; icons(); }
  }
  function note(id, value) {
    if ($(id).textContent !== value) $(id).textContent = value;
    $(id).hidden = !value;
  }
  function focusField(el) {
    el.focus({ preventScroll: true });
    el.scrollIntoView({ block: "center" });
  }
  function safeURL(value, local = false) {
    if (local) return /^\/api\/(?:product-drafts\/[a-f0-9]{24}\/images\/\d+|synced-image\/[a-f0-9]{64}\.(?:jpg|png|webp|gif))$/.test(value || "") ? value : "";
    try { const u = new URL(value); return u.protocol === "https:" && !u.username && !u.password ? u.href : ""; } catch { return ""; }
  }
  const activeRow = () => state.rows.find((r) => r.id === state.active);
  const warehouse = () => state.template.qianniu_save_target === "warehouse";
  const titleUnits = (title, inStock) => Array.from(title.trim()).reduce((n, c) =>
    n + (inStock && c.codePointAt(0) >= 128 ? 2 : 1), 0);
  const storedInWarehouse = (row) => row.save_target === "warehouse" || row.confirmed_by === "warehouse_receipt";
  const queueStatus = (row) => {
    if (row.remote_device) return "remote";
    if (row.status === "ready" && row.delivery && !row.delivery.url) return "attention";
    if (row.status === "ready" && (!row.shop_name || row.shop_name !== destination().shop
      || Object.keys(state.templateIssues).length || titleUnits(row.title, warehouse()) > 60)) return "editing";
    return row.status;
  };
  const statusLabel = (row) => row.status === "saved" && storedInWarehouse(row) ? "已入仓"
    : labels[row.remote_device ? row.status : queueStatus(row)] || row.status;
  const matchesFilter = (row, filter) => filter === "all" || queueStatus(row) === filter
    || (filter === "attention" && queueStatus(row) === "pending");
  const destination = () => ({ target: state.template.qianniu_save_target, shop: state.template.qianniu_shop_name?.trim(),
    url: state.template.qianniu_publish_url });
  const readonly = () => !state.form || state.form.remote_device || ["saving", "saved", "pending"].includes(state.form.status) || Boolean(state.form.remote_url);
  const busy = () => state.pending || api.isBusy();
  function visibleRows() {
    const query = $("draft-search").value.trim().toLocaleLowerCase();
    const status = $("draft-delivery-filter").value;
    return state.rows.filter((r) => (!query || `${r.title} ${r.filename} ${r.message_id} ${r.shop_name} ${r.warehouse_item_id || ""} ${r.warehouse_candidate_id || ""} ${(r.versions || []).map((v) => `${v.filename} ${v.message_id}`).join(" ")}`.toLocaleLowerCase().includes(query))
      && (!status || (!r.remote_device && r.delivery?.state === status))
      && matchesFilter(r, state.filter));
  }
  function editorValues() {
    const output = {};
    for (const f of fields) output[f] = f === "stock" ? Number($(`draft-${f}`).value) : $(`draft-${f}`).value.trim();
    output.image_indices = [...state.form.image_indices];
    return output;
  }
  function editorIssues(units) {
    const row = state.form;
    const shop = destination().shop;
    const issues = [];
    if (!shop || !row.shop_name || row.shop_name !== shop) {
      if (row.shop_name && row.shop_name !== shop) {
        issues.push(["dt-shop", `模板店铺须与「${row.shop_name}」一致`, "核对店铺"]);
      } else if (state.shop.stage === "detected") {
        issues.push(["dt-shop-candidate", "店铺已识别，尚未确认", "确认店铺"]);
      } else if (state.shop.stage === "expired") {
        issues.push(["dt-shop-detect", "店铺识别已过期", "重新识别店铺"]);
      } else {
        issues.push(["dt-shop", shop ? "草稿尚未绑定模板店铺" : "本机未绑定店铺", "绑定店铺"]);
      }
    }
    const values = editorValues();
    if (units > 60) issues.push(["draft-title", "标题过长", "缩短标题"]);
    for (const [field, label] of [["title", "商品标题"], ["price", "商品价格"], ["stock", "库存数量"], ["category", "商品类目"], ["description", "商品详情"]]) {
      if (values[field] && $(`draft-${field}`).validity.valid) continue;
      const useDefault = field === "category" && state.template.qianniu_default_category?.trim();
      issues.push([`draft-${field}`, label, useDefault ? "使用模板类目" : `填写${label}`]);
    }
    if (!values.image_indices.length) issues.push(row.images?.length
      ? ["draft-image-list", "商品图片", "选择主图"] : ["", "关联素材无可用图片，请核对素材", ""]);
    for (const [field, label] of Object.entries(state.templateIssues)) {
      issues.push([`dt-${field}`, label, "配置发布模板"]);
    }
    const link = activeRow()?.delivery;
    if (link && !link.url) issues.push([link.renewable ? "draft-renew" : "", link.reason, link.renewable ? "核对交付" : ""]);
    return issues;
  }
  function setForm(row) {
    state.active = row?.id || "";
    state.form = row ? structuredClone(row) : null;
    state.dirty = false;
    state.image = row?.image_indices?.[0] ?? 0;
    for (const f of fields) $(`draft-${f}`).value = row?.[f] ?? "";
  }
  async function choose(id) {
    if (state.active === id) return;
    await saveLocal();
    setForm(state.rows.find((r) => r.id === id));
    render();
  }
  async function refresh() {
    if (state.request) return state.request;
    state.request = (async () => {
      try {
        const data = await api.request("/api/drafts");
        if (!Array.isArray(data.drafts) || !data.template) throw new Error("商品草稿接口返回格式无效");
        state.rows = data.drafts;
        state.template = data.template;
        state.templates = data.templates || [];
        state.shareDays = data.share_days;
        state.templateIssues = data.template_issues || {};
        state.shop = data.qianniu_shop || {};
        state.categories = data.qianniu_categories || {};
        state.products = data.qianniu_products || {};
        state.fetched = true;
        state.error = data.template_error || "";
        for (const id of state.selected) if (!state.rows.some((r) => r.id === id && !r.remote_device && !["saving", "saved", "pending"].includes(r.status))) state.selected.delete(id);
        const row = activeRow();
        if (!state.form) setForm(row || state.rows[0]);
        else if (!state.dirty && row && row.revision !== state.form.revision) setForm(row);
      } catch (error) { state.error = error.message; }
      finally { render(); }
    })();
    try { await state.request; } finally { state.request = null; }
  }
  async function saveLocal() {
    if (!state.form || !state.dirty) return;
    if (readonly()) throw new Error("该草稿已提交千牛，不能修改本地资料");
    if (!$("draft-editor-form").reportValidity()) throw new Error("请检查商品资料的格式");
    await api.post("/api/drafts/save", { id: state.active, revision: state.form.revision, values: editorValues() });
    state.dirty = false;
    if (state.request) await state.request;
    await refresh();
  }
  async function perform(operation, errorId = "draft-error") {
    if (state.pending) return;
    state.pending = true; note(errorId, "");
    try {
      // Let saveLocal validate the form before render temporarily disables its fields.
      const pending = operation();
      render();
      await pending;
    }
    catch (error) { note(errorId, error.message.replace(/^\/api\/[^：:\s]+[:：]\s*/, "")); }
    finally {
      if (state.request) await state.request;
      await refresh();
      state.pending = false;
      render();
      restoreTemplateFocus();
    }
  }
  async function preflight(ids) {
    if (!ids.length || ids.length > 20) throw new Error("每批可推送 1 至 20 件商品，请调整选择范围");
    api.requireSavedBrowser();
    const target = destination();
    await saveLocal();
    const rows = ids.map((id) => state.rows.find((r) => r.id === id));
    if (rows.some((r) => !r || r.remote_device || ["saving", "saved", "pending"].includes(r.status))) throw new Error("请选择尚未提交千牛的本机资料");
    const report = await api.post("/api/drafts/preflight", { destination: target, entries: rows.map((r) => ({ id: r.id, revision: r.revision })) });
    const entries = report.items.filter((r) => !r.error).map(({ id, revision }) => ({ id, revision }));
    state.review = { destination: report.destination, entries };
    const inStock = report.destination.target === "warehouse";
    $("draft-preflight-shop").textContent = `${report.destination.shop} · ${inStock ? "淘宝仓库（未上架）" : "千牛草稿箱"}`;
    $("draft-preflight-summary").textContent = `${entries.length} 件通过，${report.items.length - entries.length} 件需处理。${inStock ? "每件创建一个未上架商品，规格备注不会生成多规格选项。" : "仅保存草稿。"}未通过的资料保留在本地。`;
    markup("draft-preflight-list", report.items.map((r) => `<div class="draft-review-row"><div><strong>${escape(r.title)}</strong><small class="${r.error ? "issue" : ""}">${escape(r.error || `¥${r.price} · 库存 ${r.stock} · 主图 ${r.images} 张`)}</small>${(r.duplicates || []).map((m) => `<small class="issue">请核对：${escape(matchLabel(m))}</small>`).join("")}</div><span class="draft-row-status${r.error ? " attention" : ""}">${r.error ? "需处理" : "通过"}</span></div>`).join(""));
    $("draft-preflight-submit").textContent = entries.length ? `${inStock ? "推送到仓库" : "保存到草稿箱"}（${entries.length}）` : "暂无可推送商品";
    note("draft-preflight-error", "");
    $("draft-preflight-dialog").showModal();
  }
  async function publish() {
    const review = state.review;
    if (!review?.entries.length || api.isBusy()) throw new Error("请等待当前任务完成后重新检查");
    await api.post("/api/drafts/publish", review);
    $("draft-preflight-dialog").close();
    api.notice(review.destination.target === "warehouse" ? "已开始推送到淘宝仓库（未上架）" : "已开始保存千牛草稿");
    await api.refreshWorkbench();
  }
  function renderEditor() {
    const row = state.form;
    $("draft-editor-empty").hidden = Boolean(row);
    $("draft-editor-form").hidden = !row;
    if (!row) return;
    const latest = activeRow();
    const conflict = state.dirty && latest && latest.revision !== row.revision;
    $("draft-identity").textContent = `${row.shop_name || "待绑定店铺"} · ${row.warehouse_item_id ? `商品 ${row.warehouse_item_id}` : row.id.slice(0, 8)}${row.preset ? ` · ${row.preset.name}` : ""}`;
    $("draft-status").textContent = row.remote_device ? `${statusLabel(row)} · 其他设备只读` : statusLabel(latest || row);
    $("draft-status").className = `badge ${["pending", "attention", "editing"].includes(queueStatus(latest || row)) ? "amber" : ""}`;
    const inStock = ["saving", "pending", "saved"].includes(row.status) ? storedInWarehouse(row) : warehouse();
    const versions = latest?.versions || [];
    $("draft-source-file").textContent = versions.length > 1 ? `包含 ${versions.length} 个版本` : row.filename;
    markup("draft-versions", versions.length > 1 ? versions.map((v) =>
      `<div><strong>${escape(v.variant)}</strong><small>${escape(v.filename)}</small></div>`).join("") : "");
    $("draft-source-message").textContent = row.message_id > 0 ? `${row.chat} · 消息 #${row.message_id}` : "本地素材";
    $("draft-shop").textContent = `目标店铺：${row.shop_name || "尚未绑定"}`;
    const link = latest?.delivery || {};
    const url = !row.remote_device && safeURL(link.url);
    const expiry = link.expires_at ? ` · ${new Date(link.expires_at).toLocaleString("zh-CN")}` : "";
    $("draft-delivery-status").textContent = (link.reason || "有效期待核对") + expiry;
    $("draft-delivery-status").classList.toggle("issue", link.state !== "normal");
    $("draft-delivery-link").hidden = !url;
    if (url) $("draft-delivery-link").href = url; else $("draft-delivery-link").removeAttribute("href");
    $("draft-copy").disabled = !url || busy() || conflict || !visibleRows().some((item) => item.id === row.id);
    $("draft-copy").title = `复制「${row.title}」的文件清单及链接 · ${link.reason || "待核对"}`;
    $("draft-renew").hidden = row.remote_device || !link.renewable;
    $("draft-renew").disabled = busy() || conflict || ["saving", "pending"].includes(row.status);
    $("draft-renew").textContent = versions.length > 1 && !url ? "生成统一链接" : "更新交付链接";
    $("draft-delivery-note").textContent = url ? "有效期按生成记录计算，交付前可打开链接核对。" : "暂不可交付，导出资料不含分享链接。";
    const units = titleUnits($("draft-title").value, inStock);
    $("draft-title-count").textContent = `${inStock ? "中文计 2 · " : ""}${units} / 60`;
    $("draft-title-count").classList.toggle("incomplete", units > 60);
    for (const f of fields) $(`draft-${f}`).disabled = readonly() || state.pending;
    const images = row.images || [];
    const current = images.find((image) => image.index === state.image);
    const hero = $("draft-hero-image");
    const imageURL = safeURL(current?.url, true);
    if (hero.getAttribute("src") !== imageURL) { if (imageURL) hero.src = imageURL; else hero.removeAttribute("src"); }
    hero.hidden = !imageURL;
    $("draft-hero").disabled = !imageURL;
    $("draft-hero").classList.toggle("has-image", Boolean(imageURL));
    $("draft-image-count").textContent = `已选 ${row.image_indices.length} / ${images.length}`;
    markup("draft-image-list", images.map((image) => {
      const selected = row.image_indices.indexOf(image.index);
      return `<div class="draft-thumbnail${image.index === state.image ? " active" : ""}"><button type="button" data-draft-photo="${image.index}" title="查看第 ${image.index + 1} 张" aria-label="查看第 ${image.index + 1} 张"><img src="${escape(safeURL(image.url, true))}" alt="商品图 ${image.index + 1}" loading="lazy"></button><label><input type="checkbox" data-draft-image="${image.index}" ${selected >= 0 ? "checked" : ""} ${readonly() || state.pending ? "disabled" : ""}>${selected === 0 ? "主图" : selected > 0 ? selected + 1 : "选用"}</label></div>`;
    }).join(""));
    $("draft-set-cover").disabled = readonly() || state.pending || !images.length || row.image_indices[0] === state.image;
    const issues = readonly() ? [] : editorIssues(units);
    const next = issues.find(([field]) => field);
    const stages = ["上传夸克", "整理资料", "填写千牛", inStock ? "保存仓库" : "草稿保存"];
    const complete = readonly() ? !(row.missing || []).length : !issues.length;
    markup("draft-stages", stages.map((label, i) => `<li class="${i === 0 || i === 1 && complete || row.status === "saved" ? "done" : i === 2 && row.status === "saving" ? "current" : ""}"><span>${i + 1}</span>${label}</li>`).join(""));
    note("draft-validation", readonly() || conflict ? "" : issues.length
      ? `推送前需处理：${issues.map(([, label]) => label).join("、")}` : "商品资料已就绪，可检查后推送");
    $("draft-validation").classList.toggle("incomplete", Boolean(issues.length));
    note("draft-record-error", latest?.error || "");
    const receipt = inStock ? `已存入淘宝仓库（未上架）${row.warehouse_item_id ? ` · 商品 ID ${row.warehouse_item_id}` : ""}` : "千牛保存已确认";
    $("draft-receipt").textContent = row.saved_at ? `${receipt}${row.confirmed_by === "manual" ? " · 人工核对" : ""} · ${new Date(row.saved_at).toLocaleString("zh-CN")}` :
      row.warehouse_candidate_id ? `待核对商品 ID：${row.warehouse_candidate_id}（尚未确认入仓）` : row.manual_retry ? "请手动推送这条资料" : "";
    note("draft-save-note", conflict ? "资料已变化，请重新读取后编辑" : state.dirty ? "有未保存的修改" : row.remote_device ? "其他设备的草稿，仅可在原设备编辑和推送" : "资料已保存至工作台");
    $("draft-reload").hidden = !conflict;
    $("draft-save-local").disabled = readonly() || state.pending || conflict || !state.dirty;
    note("draft-next", conflict ? "" : next?.[2] || "");
    $("draft-next").disabled = state.pending || (next?.[0].startsWith("dt-") && busy());
    $("draft-next").dataset.field = next?.[0] || "";
    $("draft-publish").hidden = Boolean(issues.length) || readonly() || conflict;
    $("draft-publish").disabled = $("draft-publish").hidden || busy();
    $("draft-export").href = row.remote_device ? "" : `/api/product-drafts/${row.id}/export`;
    $("draft-export").hidden = row.remote_device;
    $("draft-export").setAttribute("download", "product-draft.zip");
    $("draft-remote").hidden = !safeURL(row.remote_url);
    if (safeURL(row.remote_url)) $("draft-remote").href = safeURL(row.remote_url); else $("draft-remote").removeAttribute("href");
    $("draft-confirm").hidden = row.remote_device || row.status !== "pending";
    $("draft-confirm").disabled = busy();
  }
  function renderShop() {
    const shop = state.shop;
    const messages = {
      starting: "正在打开千牛",
      waiting: "等待在千牛窗口中完成登录",
      loading: "正在加载千牛页面",
      recognizing: `正在识别店铺${Number.isFinite(shop.remaining_seconds) ? `（剩余 ${shop.remaining_seconds} 秒）` : ""}`,
      detected: "已识别店铺，请在 15 分钟内点击「确认使用」完成绑定",
      expired: "识别结果已过期，请重新识别或手动填写店铺名称",
      confirmed: "店铺已确认并保存",
      cancelled: "店铺识别已停止",
      failed: shop.error || "店铺识别未完成"
    };
    const summary = messages[shop.stage] || (state.template.qianniu_shop_name ? `当前店铺：${state.template.qianniu_shop_name}` : "尚未识别店铺");
    note("dt-shop-status", shop.stage === "confirmed" ? `${summary}，其他修改请点击「保存模板」` : summary);
    note("draft-shop-settings-status", summary);
    const available = shop.stage === "detected" && shop.candidates?.length;
    $("dt-shop-result").hidden = !available;
    if (available) {
      const ticket = shop.ticket + JSON.stringify(shop.candidates);
      if ($("dt-shop-candidate").dataset.ticket !== ticket) {
        $("dt-shop-candidate").innerHTML = shop.candidates.map((row, index) =>
          `<option value="${index}">${escape(row.name)}${row.shop_id ? ` · ${escape(row.shop_id)}` : ""}</option>`).join("");
        $("dt-shop-candidate").dataset.ticket = ticket;
      }
    }
    for (const id of ["draft-login", "dt-shop-detect", "draft-login-settings", "dt-shop-use"]) $(id).disabled = busy();
    $("dt-save").disabled = busy();
  }
  function categorySource(prefix) {
    return prefix === "dt"
      ? { target: $("dt-target").value, shop: $("dt-shop").value.trim(), url: $("dt-url").value.trim(),
          controls: $("dt-selectors").value }
      : { ...destination(), controls: JSON.stringify(state.template.qianniu_form_selectors || {}),
          draft: state.active, shopName: state.form?.shop_name };
  }
  function renderCategories(prefix) {
    const input = `${prefix}-category`;
    const hidden = prefix === "draft" ? readonly() : !$("draft-template-dialog").open;
    $(`${input}-read`).hidden = hidden;
    $(`${input}-read`).disabled = busy();
    let lookup = state.categoryLookup;
    if (lookup?.prefix !== prefix) lookup = null;
    if (lookup && (hidden || lookup.scope !== JSON.stringify(categorySource(prefix)))) {
      lookup = state.categoryLookup = null;
    }
    const result = lookup && lookup.task === state.categories.task_id ? state.categories : null;
    const ready = result?.stage === "ready" && result.items?.length;
    $(`${input}-choices`).hidden = !ready;
    $(`${input}-apply`).disabled = state.pending || !ready;
    note(`${input}-status`, !lookup ? "" : !result && !state.pending ? "读取任务已变化，请重新读取" : result?.error || (ready
      ? `已读取 ${result.items.length} 个类目，请核对后填入` : "正在从淘宝页面读取类目…"));
    if (ready) {
      const list = $(`${input}-list`);
      if (list.dataset.task !== lookup.task) {
        list.replaceChildren(...result.items.map((item) => new Option(item, item)));
        list.dataset.task = lookup.task;
      }
    }
  }
  function productScope() {
    return JSON.stringify([$("dt-shop").value.trim(), $("dt-target").value, $("dt-url").value,
      $("dt-category").value, destination().shop]);
  }
  function productSelection() {
    const p = state.picker;
    if (!p || !$("draft-template-dialog").open || p.scope !== productScope()) return {};
    const list = p.task && p.task === state.products.task_id ? state.products : null;
    if (list?.stage !== "ready" || list.shop !== p.shop || list.page !== p.page) return { list };
    const item = list.items.find((row) => row.id === p.id);
    const check = item && p.check && p.check === state.categories.task_id &&
      state.categories.source === p.task && state.categories.item_id === p.id ? state.categories : null;
    const verified = check?.stage === "ready" && check.items?.length === 1 && check.items[0] && safeURL(check.url);
    return { list, items: list.items, item, check, verified };
  }
  function renderProducts() {
    $("dt-products-open").disabled = busy();
    const p = state.picker;
    if (!p || !$("dt-products-dialog").open) return;
    const { list, items, item, check, verified } = productSelection();
    const loading = !p.task && state.pending || ["reading", "waiting"].includes(list?.stage);
    const verifying = item && (!p.check && state.pending || check?.stage === "reading");
    const blocked = busy() || loading || verifying;
    const query = $("dt-products-search").value.trim().toLocaleLowerCase();
    const rows = (items || []).filter((row) => `${row.title} ${row.id}`.toLocaleLowerCase().includes(query));
    $("dt-products-shop").textContent = p.shop;
    $("dt-products-stop").hidden = !(loading || verifying);
    $("dt-products-stop").disabled = state.pending || p.stopping;
    $("dt-products-refresh").hidden = !$("dt-products-stop").hidden;
    $("dt-products-refresh").disabled = Boolean(blocked);
    $("dt-products-pages").hidden = !items;
    $("dt-products-prev").disabled = blocked || p.page <= 1;
    $("dt-products-next").disabled = blocked || !list?.has_more;
    $("dt-products-page").textContent = `第 ${p.page} 页`;
    const changed = (p.task && !list || p.check && !check) && !state.pending;
    const message = state.error || list?.error || check?.error ||
      (changed ? "读取结果已变化，请重新读取" : p.stopping && (loading || verifying) ? "正在停止…"
        : list?.stage === "waiting" ? "请在打开的千牛窗口完成登录，登录后会继续读取。"
        : loading ? "正在读取店铺商品…" : verifying ? "正在核对复制页的店铺、商品 ID 和类目…"
        : !items ? "" : !items.length ? "本页暂无商品，可返回模板手动填写复制页链接。"
        : !rows.length ? "本页没有匹配的商品，请更换关键词或翻页。"
        : `本页 ${items.length} 件商品${query ? `，匹配 ${rows.length} 件` : ""}`);
    note("dt-products-status", message);
    markup("dt-products-list", rows.map((row) =>
      `<button type="button" data-product-id="${escape(row.id)}"><span>${escape(row.title)}<small>商品 ID：${escape(row.id)}</small></span>核对</button>`).join(""));
    for (const button of $("dt-products-list").children) {
      button.setAttribute("aria-pressed", String(button.dataset.productId === p.id));
      button.setAttribute("aria-disabled", String(Boolean(blocked)));
    }
    $("dt-products-preview").hidden = !verified;
    $("dt-products-apply").disabled = blocked || !verified || Boolean(state.error);
    if (verified) {
      $("dt-product-title").textContent = `${item.title} · ID ${item.id}`;
      $("dt-product-category").textContent = `已核对类目：${check.items[0]}`;
    }
  }
  async function loadProducts(page) {
    api.requireSavedBrowser();
    const p = state.picker;
    if (!p || p.scope !== productScope()) throw new Error("目标店铺已变化，请返回模板后重试");
    Object.assign(p, { page, task: "", check: "", id: "", stopping: false });
    $("dt-products-search").value = "";
    $("dt-products-search").focus();
    const result = await api.post("/api/qianniu/products", { shop: p.shop, page });
    p.task = result.task_id;
    await api.refreshWorkbench();
  }
  function openProducts() {
    const shop = $("dt-shop").value.trim();
    if (!shop) {
      note("dt-error", "请先登录并确认店铺，或填写目标店铺名称。");
      focusField($("dt-shop-detect"));
      return;
    }
    if ($("dt-target").value !== "warehouse" || busy() || !$("draft-template-dialog").open) return;
    note("dt-error", "");
    state.categoryLookup = null;
    state.picker = { shop, scope: productScope(), page: 1 };
    $("dt-products-dialog").showModal();
    void perform(() => loadProducts(1), "dt-products-error");
  }
  function initProductPicker() {
    $("dt-products-open").addEventListener("click", openProducts);
    $("dt-products-dialog").addEventListener("close", () => {
      state.picker = null;
      markup("dt-products-list", "");
      if ($("draft-template-dialog").open && document.activeElement !== $("dt-category")) {
        ($("dt-products-open").disabled ? $("dt-url") : $("dt-products-open")).focus({ preventScroll: true });
      }
    });
    $("dt-products-search").addEventListener("input", renderProducts);
    for (const [name, offset] of [["prev", -1], ["next", 1], ["refresh", 0]]) {
      $(`dt-products-${name}`).addEventListener("click", () =>
        void perform(() => loadProducts(state.picker.page + offset), "dt-products-error"));
    }
    $("dt-products-list").addEventListener("click", (event) => {
      const button = event.target.closest("[data-product-id]");
      if (!button || button.getAttribute("aria-disabled") === "true") return;
      const p = state.picker;
      void perform(async () => {
        api.requireSavedBrowser();
        Object.assign(p, { id: button.dataset.productId, check: "", stopping: false });
        const result = await api.post("/api/qianniu/product-template", { task_id: p.task, shop: p.shop, item_id: p.id });
        p.check = result.task_id;
        await api.refreshWorkbench();
      }, "dt-products-error");
    });
    $("dt-products-stop").addEventListener("click", () => void perform(async () => {
      const p = state.picker;
      await api.post("/api/stop", { task_id: p.check || p.task, action: p.check ? "qianniu/product-template" : "qianniu/products" });
      p.stopping = true;
      await api.refreshWorkbench();
    }, "dt-products-error"));
    $("dt-products-apply").addEventListener("click", () => {
      const { verified, item, check } = productSelection();
      if (!verified || busy() || state.error) return;
      $("dt-url").value = check.url;
      $("dt-category").value = check.items[0];
      for (const id of ["dt-url", "dt-category"]) $(id).dispatchEvent(new Event("input", { bubbles: true }));
      note("dt-product-note", `已选「${item.title}」· ID ${item.id}，请保存模板。`);
      $("dt-products-dialog").close();
      focusField($("dt-category"));
    });
  }
  function templateSelectors() {
    let selectors;
    try { selectors = JSON.parse($("dt-selectors").value || "{}"); } catch { throw new Error("页面控件须为有效 JSON"); }
    if (!selectors || Array.isArray(selectors) || typeof selectors !== "object") throw new Error("页面控件须为 JSON 对象");
    return selectors;
  }
  async function readCategories(prefix) {
    api.requireSavedBrowser();
    const source = categorySource(prefix);
    const { shop, target, url } = source;
    const selectors = {};
    let field, message;
    if (!shop || (prefix === "draft" && source.shopName !== shop)) {
      field = "dt-shop";
      message = "请先确认店铺，并核对草稿与模板的目标店铺一致。";
    } else if (!url) {
      field = "dt-url";
      if (target === "warehouse") field = "dt-products-open";
      message = target === "warehouse" ? "请先从店铺选择同类目商品，或粘贴复制商品页链接。" : "请先填写商品发布页链接。";
    } else if (target === "draft") {
      const controls = prefix === "dt" ? templateSelectors() : state.template.qianniu_form_selectors;
      if (!controls?.shop || !controls.category) {
        field = "dt-selectors";
        message = "千牛草稿箱需要配置店铺和类目下拉框（shop、category）。也可以手动填写类目。";
      } else Object.assign(selectors, { shop: controls.shop, category: controls.category });
    }
    if (field) {
      if (prefix === "draft") await openTemplate();
      if (field === "dt-selectors") $(field).closest("details").open = true;
      note("dt-error", message);
      focusField($(field));
      return;
    }
    state.categoryLookup = null;
    const result = await api.post("/api/qianniu/categories", { target, shop, url, selectors });
    state.categoryLookup = { prefix, scope: JSON.stringify(source), task: result.task_id };
    await api.refreshWorkbench();
  }
  function rowMarkup(row) {
    const status = row.delivery?.state;
    const image = row.images?.find((im) => im.index === row.image_indices[0]) || row.images?.[0];
    const unavailable = row.remote_device || ["saving", "saved", "pending"].includes(row.status);
    const text = row.warehouse_item_id ? `商品 ${row.warehouse_item_id}` : `#${row.message_id || "本地"}`;
    return `<div class="draft-row${row.id === state.active ? " active" : ""}">
      <input type="checkbox" data-draft-select="${escape(row.id)}" aria-label="选择 ${escape(row.title)}"
        ${state.selected.has(row.id) ? "checked" : ""} ${unavailable ? "disabled" : ""}>
      <button class="draft-row-open" type="button" data-draft-open="${escape(row.id)}">
        ${image ? `<img src="${escape(safeURL(image.url, true))}" alt="" loading="lazy">` : `<span class="draft-row-placeholder">${icon("image")}</span>`}
        <span class="draft-row-copy"><strong>${escape(row.title || row.filename)}</strong>
          <small>${escape(row.shop_name || "待绑定店铺")} · ${escape(text)}${row.versions?.length > 1 ? ` · ${row.versions.length} 个版本` : ""}</small>
          <span class="draft-row-status ${["attention", "pending", "editing"].includes(queueStatus(row)) ? "attention" : ""}">${row.remote_device ? "其他设备 · 只读" : escape(statusLabel(row))}</span>
          ${!row.remote_device && status && status !== "normal" ? `<span class="draft-link-state ${escape(status)}">${escape(row.delivery.reason)}</span>` : ""}
        </span>${icon("chevron-right")}
      </button></div>`;
  }
  function render() {
    if (!api) return;
    const shown = document.body.dataset.view === "drafts";
    $("product-drafts-section").hidden = !shown;
    $("draft-open-template").hidden = !shown;
    $("draft-import").hidden = !shown;
    $("nav-drafts").textContent = state.fetched ? state.rows.length : "—";
    renderShop();
    renderProducts();
    renderCategories("dt");
    renderCategories("draft");
    markup("draft-publish", `${icon("notebook-pen")}${warehouse() ? "检查并推送到仓库" : "检查并保存草稿"}`);
    markup("draft-publish-selected", `${icon("notebook-pen")}${warehouse() ? "批量检查并入仓" : "批量检查草稿"}`);
    $("draft-preflight-submit").disabled = busy() || !state.review?.entries.length;
    $("draft-confirm-submit").disabled = busy();
    for (const id of ["dt-store", "dt-delete", "db-submit"]) $(id).disabled = busy() || (id === "dt-delete" && !state.currentPreset);
    for (const el of document.querySelectorAll("#draft-bulk-form input, #draft-bulk-form select, #draft-bulk-form textarea, #draft-import-review input, #draft-import-review select")) {
      el.disabled = state.pending;
    }
    if (!shown) return;
    $("draft-auto-create").checked = state.template.qianniu_auto_create_draft === true;
    $("draft-auto-create").disabled = busy() || !state.fetched;
    $("draft-auto-summary").textContent = state.template.qianniu_auto_save_draft ? `夸克上传完成 → 整理资料 → ${warehouse() ? "保存千牛仓库" : "保存千牛草稿"}` : "夸克上传完成后整理商品资料";
    if (state.error) note("draft-error", state.error);
    markup("draft-tabs", [["all", "全部"], ["editing", "待完善"], ["ready", "待推送"], ["saving", "保存中"], ["saved", "已保存"], ["attention", "需处理"], ["remote", "其他设备"]].filter(([status]) => status !== "remote" || state.rows.some((r) => r.remote_device)).map(([status, title]) => {
      const count = state.rows.filter((r) => matchesFilter(r, status)).length;
      return `<button type="button" data-draft-filter="${status}" aria-pressed="${state.filter === status}">${title}<span>${count}</span></button>`;
    }).join(""));
    const filter = $("draft-delivery-filter").value;
    markup("draft-delivery-filter", `<option value="">交付管理 · 全部链接</option>` + Object.entries(linkLabels).map(([value, name]) =>
      `<option value="${value}">${name}（${state.rows.filter((r) => !r.remote_device && r.delivery?.state === value).length}）</option>`).join(""));
    $("draft-delivery-filter").value = filter;
    const rows = visibleRows();
    markup("draft-list", rows.map(rowMarkup).join(""));
    $("draft-list-count").textContent = `${rows.length} 条`;
    $("draft-list-empty").hidden = Boolean(rows.length);
    $("draft-selection-count").textContent = `已选 ${state.selected.size}`;
    $("draft-bulk").disabled = busy() || !state.selected.size || state.selected.size > 100;
    const selectable = rows.filter((r) => !r.remote_device && !["saving", "saved", "pending"].includes(r.status));
    $("draft-select-all").checked = Boolean(selectable.length) && selectable.every((r) => state.selected.has(r.id));
    $("draft-select-all").indeterminate = selectable.some((r) => state.selected.has(r.id)) && !$("draft-select-all").checked;
    $("draft-publish-selected").disabled = busy() || state.selected.size === 0;
    $("draft-import").disabled = busy() || !state.fetched;
    $("draft-open-template").disabled = state.pending || !state.fetched;
    renderEditor();
  }
  function renderTarget() {
    const inStock = $("dt-target").value === "warehouse";
    $("dt-product-source").hidden = !inStock;
    note("dt-product-note", "选择同类目的单规格商品，自动获取链接和类目。");
    $("dt-selectors").closest("details").hidden = inStock;
    $("dt-url-label").textContent = inStock ? "淘宝复制商品页链接" : "千牛商品发布页面";
    $("dt-target-help").textContent = inStock
      ? "也可在千牛点击“复制商品”，粘贴新页面的完整地址。推送时只放入仓库，不上架。"
      : "填写实际发布页面链接。读取类目需要店铺和类目下拉框；保存草稿还需配置其他控件和成功提示。";
  }
  function renderConfirmation() {
    const absent = $("draft-confirm-result").value === "absent";
    const input = $("draft-confirm-url");
    const inStock = storedInWarehouse(state.confirmation);
    input.closest("label").hidden = absent;
    input.disabled = absent;
    input.type = inStock ? "text" : "url";
    input.value = inStock ? state.confirmation.warehouse_candidate_id || "" : "";
    input.readOnly = Boolean(input.value);
    $("draft-confirm-label").textContent = inStock ? "淘宝商品 ID（核对未上架的仓库商品）" : "千牛中的草稿页面地址";
    $("draft-confirm-checked").checked = false;
    $("draft-confirm-description").textContent = absent ? "已核对店铺，确认没有创建、没有仍在处理的提交。恢复后需手动推送。"
      : inStock ? "已在目标店铺核对商品 ID、标题及未上架状态" : "已核对店铺、商品标题和草稿内容";
    $("draft-confirm-submit").textContent = absent ? "恢复编辑" : "记录核对结果";
    note("draft-confirm-error", "");
  }
  async function openTemplate() {
    const trigger = document.activeElement;
    await refresh();
    if (!state.fetched || state.error) throw new Error(state.error || "发布模板尚未读取");
    for (const [id, key] of Object.entries(templateFields)) $(`dt-${id}`).value = state.template[`qianniu_${key}`] ?? (id === "target" ? "draft" : "");
    $("dt-auto-create").checked = Boolean(state.template.qianniu_auto_create_draft);
    $("dt-auto-save").checked = Boolean(state.template.qianniu_auto_save_draft);
    $("dt-selectors").value = JSON.stringify(state.template.qianniu_form_selectors || {}, null, 2);
    $("dt-library").open = false;
    resetLibrary();
    renderTarget();
    note("dt-error", "");
    state.templateReturn = trigger;
    $("draft-template-dialog").showModal();
    renderShop();
  }
  function restoreTemplateFocus() {
    if (state.pending || !state.templateReturn || $("draft-template-dialog").open) return;
    const trigger = state.templateReturn;
    state.templateReturn = null;
    if (document.activeElement === document.body || $("draft-template-dialog").contains(document.activeElement)) {
      const fallback = $("draft-next").hidden ? $("draft-publish") : $("draft-next");
      (trigger.hidden || trigger.disabled ? fallback : trigger).focus({ preventScroll: true });
    }
  }
  async function handleNext() {
    let field = $("draft-next").dataset.field;
    if (!field || readonly() || state.pending) return;
    if (field.startsWith("dt-")) {
      await perform(openTemplate);
      if (!$("draft-template-dialog").open) return;
      if (field === "dt-shop-candidate" && $("dt-shop-result").hidden) field = "dt-shop-detect";
      if (field === "dt-url" && $("dt-target").value === "warehouse") field = "dt-products-open";
      if (field === "dt-selectors") {
        const details = $(field).closest("details");
        if (details.hidden) field = "dt-url";
        else details.open = true;
      }
    }
    if (field === "draft-category" && !$(field).value.trim() && state.form.shop_name === destination().shop
        && state.template.qianniu_default_category?.trim()) {
      $(field).value = state.template.qianniu_default_category.trim();
      $(field).dispatchEvent(new Event("input", { bubbles: true }));
    }
    focusField(field === "draft-image-list" ? $(field).querySelector("[data-draft-image]") : $(field));
  }
  function showBinding(result) {
    api.notice(result.bound_drafts ? `${result.message}，已绑定 ${result.bound_drafts} 条本机草稿` : result.message);
  }
  function templateOptions(selected = "") {
    return state.templates.map((p) => `<option value="${escape(p.id)}" ${p.id === selected ? "selected" : ""}>${escape(p.name)}${p.id === selected ? " · 推荐" : ""}</option>`).join("");
  }
  const rules = { name: "name", prefix: "prefix", suffix: "suffix", channel: "channel", "match-format": "format", keyword: "keyword" };
  function loadPreset(preset) {
    state.currentPreset = preset ? structuredClone(preset) : null;
    for (const [id, key] of Object.entries(rules)) $(`dt-${id}`).value = preset?.[key] ?? "";
    if (preset) {
      for (const [id, key] of Object.entries(templateFields)) {
        if (id !== "shop") $(`dt-${id}`).value = preset.values[`qianniu_${key}`] ?? "";
      }
      state.categoryLookup = null;
      renderTarget();
      renderCategories("dt");
    }
    $("dt-delete").disabled = busy() || !preset;
    note("dt-library-note", preset ? "已载入，可修改后更新或切换当前发布位置。" : "");
  }
  function resetLibrary(id = "") {
    markup("dt-library-list", `<option value="">新模板 · 使用下方资料</option>${templateOptions()}`);
    $("dt-library-list").value = id;
    loadPreset(state.templates.find((p) => p.id === id));
  }
  async function storePreset(remove) {
    const preset = state.currentPreset;
    if (remove && (!preset || !window.confirm(`从模板库删除「${preset.name}」？已有商品资料会保留。`))) return;
    const body = { id: preset?.id || "", revision: preset?.revision || 0, shop: $("dt-shop").value.trim() };
    if (remove) body.delete = true;
    else {
      if (!$("draft-template-form").reportValidity()) return;
      body.values = {};
      for (const [id, key] of Object.entries(rules)) body[key] = $(`dt-${id}`).value;
      for (const [id, key] of Object.entries(templateFields)) {
        if (id !== "shop") body.values[`qianniu_${key}`] = id === "stock" ? Number($(`dt-${id}`).value) : $(`dt-${id}`).value.trim();
      }
    }
    const result = await api.post("/api/drafts/templates", body);
    if (state.request) await state.request;
    await refresh();
    resetLibrary(remove ? "" : result.id);
    note("dt-library-note", result.message);
  }
  const changeLabels = { title: "标题", price: "价格", stock: "库存", category: "类目", description: "详情",
    variant: "规格", format: "格式", preset: "发布位置" };
  function resetBulk() {
    state.bulk = null;
    markup("db-preview", "");
    note("db-error", "");
    $("db-submit").textContent = "预览修改";
  }
  function entry(row) { return { id: row.id, revision: row.revision }; }
  async function bulkEdit() {
    if (state.bulk) {
      const result = await api.post("/api/drafts/bulk", state.bulk);
      $("draft-bulk-dialog").close();
      api.notice(result.message);
      return;
    }
    const values = {};
    for (const key of ["price", "stock", "category", "description"]) {
      const v = $(`db-${key}`).value.trim();
      if (v) values[key] = key === "stock" ? Number(v) : v;
    }
    const body = { values, entries: state.rows.filter((row) => state.selected.has(row.id)).map(entry),
      template: $("db-template").value, prefix: $("db-prefix").value, suffix: $("db-suffix").value,
      fill: $("db-fill").checked, rebuild: $("db-rebuild").checked };
    const result = await api.post("/api/drafts/bulk", body);
    const changed = result.items.filter((r) => Object.keys(r.changes).length);
    if (!changed.length) throw new Error("没有要修改的字段。修改已有值请取消“仅填空白”。");
    state.bulk = { ...body, preview: result.preview };
    const describe = (v) => escape(v?.name ? `${v.name} · ${v.url || "未设置链接"}` : (v ?? "") || "空白");
    markup("db-preview", changed.map((r) => `<section><strong>${escape(r.title)}</strong>${Object.entries(r.changes).map(
      ([key, [a, b]]) => `<p>${changeLabels[key]}：${describe(a)} → ${describe(b)}</p>`).join("")}</section>`).join(""));
    $("db-submit").textContent = `确认修改 ${changed.length} 件`;
    $("db-preview").scrollIntoView({ block: "start" });
  }
  function matchLabel(m) {
    return `${m.title} · ${m.item_id ? `商品 ${m.item_id}` : labels[m.status]} · ${m.reasons.join("、")}`;
  }
  async function renew(row, append = []) {
    const term = state.shareDays === 0 ? "长期有效" : `${state.shareDays} 天`;
    if (!window.confirm(`为「${row.title}」${append.length ? "追加版本并" : ""}生成${term}的交付链接？\n将核对原文件，成功后替换工作台交付内容。已发给买家的旧链接不会自动替换。`)) return;
    await api.post("/api/drafts/renew", { ...entry(row), ...(append.length ? { append } : {}) });
    $("draft-import-dialog").close();
    api.notice("正在核对夸克文件并生成分享");
    await api.refreshWorkbench();
  }
  function importPhase(review) {
    $("draft-import-list").hidden = review;
    $("draft-import-review").hidden = !review;
    $("draft-import-back").hidden = !review;
    $("draft-import-group").disabled = review;
    $("draft-import-confirm").textContent = review ? "确认整理" : "检查分组和重复";
    if (!review) {
      state.imports = null;
      note("draft-import-error", "");
      const count = $("draft-import-list").childElementCount;
      $("draft-import-note").textContent = count ? `可添加 ${count} 个素材，勾选后检查重复和推荐模板。` : "暂无已上传并取得分享链接的本机素材";
    }
    $("draft-import-list").parentElement.scrollTop = 0;
  }
  async function reviewImport() {
    const ids = [...$("draft-import-list").querySelectorAll("input:checked")].map((el) => el.value);
    if (!ids.length) throw new Error("请选择素材");
    await saveLocal();
    const mode = $("draft-import-group").checked ? "group" : "separate";
    const { items } = await api.post("/api/drafts/review", { ids, mode });
    state.imports = { items, mode, ids, shop: destination().shop, templates: state.templates };
    $("draft-import-note").textContent = `${ids.length} 个文件 → ${items.length} 件商品。疑似重复默认跳过。多版本商品整理后请生成统一链接。`;
    markup("draft-import-review", "");
    markup("draft-import-review", items.map((r, i) => `<section>
      <label class="draft-check"><input type="checkbox" data-include="${i}" ${r.duplicates.length || r.review ? "" : "checked"}>${escape(r.title)} · ${escape(r.versions)}</label>
      <small>${r.files.map(escape).join("<br>")}</small>
      ${r.review ? `<p class="issue">可能属于分包，请先在频道核对完整性。</p>` : ""}
      ${r.duplicates.map((m, j) => `<div class="draft-duplicate"><small>${escape(matchLabel(m))}</small>
        <button type="button" class="text-button" data-match="${i}:${j}">查看已有商品</button>
        ${!m.remote && !["pending", "saving"].includes(m.status) && m.reasons.includes("同模型其他版本") && !m.reasons.includes("同一素材") ? `<button type="button" class="text-button" data-append="${i}:${j}">追加版本并更新分享</button>` : ""}</div>`).join("")}
      ${r.duplicates.length ? "<small>如需独立整理请勾选。完全相同的素材组合会复用已有商品。</small>" : ""}
      <select aria-label="选择发布模板" data-import-template="${i}"><option value="">当前默认资料</option>${templateOptions(r.recommended)}</select>
      </section>`).join(""));
    importPhase(true);
    $("draft-import-review").querySelector("input")?.focus({ preventScroll: true });
  }
  async function confirmImport() {
    if (!state.imports) return reviewImport();
    const { items, mode, ids, shop, templates } = state.imports;
    const panel = $("draft-import-review");
    const choices = items.map((item, i) => {
      if (!panel.querySelector(`[data-include="${i}"]`).checked) return { ids: item.ids, skip: true };
      const template = panel.querySelector(`[data-import-template="${i}"]`).value;
      return { ids: item.ids, template, revision: templates.find((p) => p.id === template)?.revision };
    });
    if (choices.every((r) => r.skip)) throw new Error("请勾选要整理的商品，或查看已有商品");
    const result = await api.post("/api/drafts/create", { ids, mode, shop, choices });
    $("draft-import-dialog").close();
    if (state.request) await state.request;
    await refresh();
    state.filter = "all"; $("draft-delivery-filter").value = ""; $("draft-search").value = "";
    setForm(state.rows.find((r) => r.id === result.ids[0]));
    api.notice(result.message);
  }
  function init(bridge) {
    api = bridge;
    initProductPicker();
    $("dt-library-list").addEventListener("change", () => loadPreset(state.templates.find((p) => p.id === $("dt-library-list").value)));
    for (const id of ["dt-store", "dt-delete"]) $(id).addEventListener("click", () => void perform(() => storePreset(id === "dt-delete"), "dt-library-note"));
    $("draft-delivery-filter").addEventListener("change", render);
    $("draft-copy").addEventListener("click", () => void perform(async () => {
      await saveLocal();
      const result = await api.post("/api/drafts/delivery", entry(activeRow()));
      await api.copy(result.text, "交付内容");
    }));
    $("draft-renew").addEventListener("click", () => void perform(async () => {
      await saveLocal();
      await renew(activeRow());
    }));
    $("draft-bulk").addEventListener("click", () => void perform(async () => {
      await saveLocal();
      $("draft-bulk-form").reset();
      resetBulk();
      markup("db-template", `<option value="">不套用模板</option><option value="default">当前默认资料</option>${templateOptions()}`);
      $("db-template").value = "";
      $("draft-bulk-title").textContent = `批量编辑 · ${state.selected.size} 件商品`;
      $("draft-bulk-dialog").showModal();
    }));
    $("draft-bulk-form").addEventListener("input", resetBulk);
    $("draft-bulk-form").addEventListener("submit", (e) => { e.preventDefault(); void perform(bulkEdit, "db-error"); });
    $("draft-template-dialog").addEventListener("close", () => {
      $("dt-products-dialog").close();
      renderCategories("dt");
      restoreTemplateFocus();
    });
    $("dt-target").addEventListener("change", renderTarget);
    for (const id of ["dt-shop", "dt-url", "dt-category"]) $(id).addEventListener("input", renderTarget);
    for (const id of ["dt-target", "dt-url", "dt-shop", "dt-selectors"]) {
      $(id).addEventListener("input", () => renderCategories("dt"));
    }
    for (const prefix of ["draft", "dt"]) {
      const input = `${prefix}-category`;
      $(`${input}-read`).addEventListener("click", () => void perform(() => readCategories(prefix), `${prefix}-error`));
      $(`${input}-apply`).addEventListener("click", () => {
        renderCategories(prefix);
        if ($(`${input}-choices`).hidden) return;
        $(input).value = $(`${input}-list`).value;
        $(input).dispatchEvent(new Event("input", { bubbles: true }));
        state.categoryLookup = null;
        renderCategories(prefix);
        focusField($(input));
      });
    }
    for (const f of fields) $(`draft-${f}`).addEventListener("input", () => { state.dirty = true; renderEditor(); });
    $("draft-editor-form").addEventListener("submit", (event) => {
      event.preventDefault(); void perform(async () => { await saveLocal(); api.notice("商品资料已保存"); });
    });
    $("draft-search").addEventListener("input", render);
    $("draft-tabs").addEventListener("click", (event) => { const b = event.target.closest("[data-draft-filter]"); if (b) { state.filter = b.dataset.draftFilter; render(); } });
    $("draft-list").addEventListener("click", (event) => {
      const button = event.target.closest("[data-draft-open]");
      if (button) void perform(() => choose(button.dataset.draftOpen));
    });
    $("draft-list").addEventListener("change", (event) => {
      const id = event.target.dataset.draftSelect;
      if (id) { if (event.target.checked) state.selected.add(id); else state.selected.delete(id); render(); }
    });
    $("draft-select-all").addEventListener("change", () => {
      for (const r of visibleRows().filter((r) => !r.remote_device && !["saving", "saved", "pending"].includes(r.status))) {
        if ($("draft-select-all").checked) state.selected.add(r.id); else state.selected.delete(r.id);
      }
      render();
    });
    $("draft-image-list").addEventListener("click", (event) => { const b = event.target.closest("[data-draft-photo]"); if (b) { state.image = Number(b.dataset.draftPhoto); renderEditor(); } });
    $("draft-image-list").addEventListener("change", (event) => {
      if (!event.target.matches("[data-draft-image]") || readonly()) return;
      const index = Number(event.target.dataset.draftImage);
      if (event.target.checked && state.form.image_indices.length >= 5) { event.target.checked = false; note("draft-error", "商品主图最多选择 5 张"); return; }
      state.form.image_indices = event.target.checked ? [...state.form.image_indices, index] : state.form.image_indices.filter((i) => i !== index);
      state.dirty = true; renderEditor();
    });
    $("draft-set-cover").addEventListener("click", () => {
      state.form.image_indices = [state.image, ...state.form.image_indices.filter((i) => i !== state.image)].slice(0, 5);
      state.dirty = true; renderEditor();
    });
    $("draft-hero").addEventListener("click", () => {
      $("draft-large-image").src = $("draft-hero-image").src; $("draft-image-dialog").showModal();
    });
    for (const b of document.querySelectorAll("[data-draft-close]")) b.addEventListener("click", () => b.closest("dialog").close());
    $("draft-reload").addEventListener("click", () => { setForm(activeRow()); renderEditor(); });
    $("draft-next").addEventListener("click", handleNext);
    $("draft-publish").addEventListener("click", () => void perform(() => preflight([state.active])));
    $("draft-publish-selected").addEventListener("click", () => void perform(() => preflight([...state.selected])));
    $("draft-preflight-submit").addEventListener("click", () => void perform(publish, "draft-preflight-error"));
    $("draft-preflight-dialog").addEventListener("close", () => { state.review = null; });
    for (const id of ["draft-open-template", "draft-settings-template"]) $(id).addEventListener("click", () => void perform(openTemplate));
    const login = async () => {
      if (api.isBusy()) throw new Error("请等待当前任务结束");
      api.requireSavedBrowser();
      const selectors = templateSelectors();
      await api.post("/api/qianniu/login", { url: $("dt-url").value.trim(), shop_selector: selectors.shop || "" });
      api.notice("已启动千牛登录与店铺识别");
      await api.refreshWorkbench();
    };
    $("draft-login-settings").addEventListener("click", () => void perform(async () => { await openTemplate(); await login(); }, "dt-error"));
    for (const id of ["draft-login", "dt-shop-detect"]) $(id).addEventListener("click", () => void perform(login, "dt-error"));
    $("dt-shop-use").addEventListener("click", async () => {
      let confirmed = "";
      await perform(async () => {
        const selection = { ticket: state.shop.ticket, index: Number($("dt-shop-candidate").value) };
        if (!state.form?.shop_name) await saveLocal();
        const result = await api.post("/api/qianniu/shop/confirm", selection);
        confirmed = $("dt-shop").value = result.shop_name;
        renderTarget();
        api.templateSaved({ qianniu_shop_name: result.shop_name });
        showBinding(result);
      }, "dt-error");
      if (!confirmed || !$("draft-template-dialog").open || $("dt-shop").value !== confirmed) return;
      if ($("dt-target").value === "warehouse" && !$("dt-url").value.trim()) openProducts();
      else $("dt-category").focus();
    });
    $("draft-template-form").addEventListener("submit", (event) => {
      event.preventDefault();
      const shop = $("dt-shop").value.trim();
      const candidate = state.shop.candidates?.[Number($("dt-shop-candidate").value)];
      if (state.shop.stage === "detected" && candidate && (!shop || (shop === destination().shop && shop !== candidate.name))) {
        note("dt-error", "识别到的店铺尚未绑定。请先点击「确认使用」，或手动填写目标店铺。");
        focusField($("dt-shop-use"));
        return;
      }
      void perform(async () => {
        const value = {};
        for (const [id, key] of Object.entries(templateFields)) value[`qianniu_${key}`] = id === "stock" ? Number($(`dt-${id}`).value) : $(`dt-${id}`).value.trim();
        value.qianniu_auto_create_draft = $("dt-auto-create").checked;
        value.qianniu_auto_save_draft = $("dt-auto-save").checked;
        value.qianniu_form_selectors = templateSelectors();
        if (shop && !state.form?.shop_name) await saveLocal();
        const result = await api.post("/api/drafts/template", value);
        api.templateSaved(value); $("draft-template-dialog").close(); showBinding(result);
      }, "dt-error");
    });
    $("dt-auto-save").addEventListener("change", () => { if ($("dt-auto-save").checked) $("dt-auto-create").checked = true; });
    $("dt-auto-create").addEventListener("change", () => { if (!$("dt-auto-create").checked) $("dt-auto-save").checked = false; });
    $("draft-auto-create").addEventListener("change", () => {
      const checked = $("draft-auto-create").checked;
      state.template.qianniu_auto_create_draft = checked;
      if (!checked) state.template.qianniu_auto_save_draft = false;
      void perform(async () => {
        await api.post("/api/drafts/template", { qianniu_auto_create_draft: checked, ...(!checked ? { qianniu_auto_save_draft: false } : {}) });
        api.notice(checked ? "已开启上传后整理资料" : "已关闭自动草稿");
      });
    });
    $("draft-import").addEventListener("click", () => {
      const tasks = api.getTasks().filter((t) => !t.remote_device && !t.record_removed_at && t.upload_status === "completed" && t.share_url && ["quark_api", "quark_browser", "quark_cli"].includes(t.upload_provider));
      markup("draft-import-list", tasks.map((task) => `<label class="draft-import-row"><input type="checkbox" value="${escape(task.id)}"><span><strong>${escape(task.remote_filename || task.filename)}</strong><small>${escape(task.chat || "本地素材")} · #${escape(task.message_id || "本地")}</small></span></label>`).join(""));
      for (const input of $("draft-import-list").querySelectorAll("input")) input.checked = false;
      importPhase(false);
      $("draft-import-confirm").disabled = !tasks.length; note("draft-import-error", ""); $("draft-import-dialog").showModal();
    });
    $("draft-import-back").addEventListener("click", () => importPhase(false));
    $("draft-import-confirm").addEventListener("click", () => void perform(confirmImport, "draft-import-error"));
    $("draft-import-review").addEventListener("click", (event) => {
      const b = event.target.closest("[data-match],[data-append]");
      if (!b || !state.imports) return;
      const [i, j] = (b.dataset.match || b.dataset.append).split(":").map(Number);
      const item = state.imports.items[i], match = item.duplicates[j];
      void perform(async () => {
        if (b.dataset.append) return renew(match, item.ids);
        await choose(match.id);
        $("draft-import-dialog").close();
        state.filter = "all"; $("draft-delivery-filter").value = ""; $("draft-search").value = "";
      }, "draft-import-error");
    });
    $("draft-confirm").addEventListener("click", () => {
      state.confirmation = structuredClone(state.form);
      $("draft-confirm-context").textContent = `${state.form.shop_name} · ${state.form.title}`;
      $("draft-confirm-result").value = "saved";
      renderConfirmation();
      $("draft-confirm-dialog").showModal();
    });
    $("draft-confirm-result").addEventListener("change", renderConfirmation);
    $("draft-confirm-form").addEventListener("submit", (event) => {
      event.preventDefault();
      void perform(async () => {
        const { id, revision } = state.confirmation;
        const absent = $("draft-confirm-result").value === "absent";
        const checked = $("draft-confirm-checked").checked;
        const field = storedInWarehouse(state.confirmation) ? "item_id" : "remote_url";
        const result = absent
          ? await api.post("/api/drafts/reopen", { id, revision, confirmed_absent: checked })
          : await api.post("/api/drafts/confirm", { id, revision, confirm: checked, [field]: $("draft-confirm-url").value.trim() });
        $("draft-confirm-dialog").close(); api.notice(result.message);
      }, "draft-confirm-error");
    });
    $("draft-hero-image").addEventListener("error", () => note("draft-error", "商品图片读取失败，请检查本地缓存或数据库同步状态"));
  }
  window.ProductDrafts = { init, refresh, render, hasUnsaved: () => state.dirty || $("draft-bulk-dialog").open
    || $("draft-template-dialog").open || $("draft-import-dialog").open };
})();
