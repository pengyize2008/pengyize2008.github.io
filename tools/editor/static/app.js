(function () {
  "use strict";

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const enc = encodeURIComponent;
  const NON_CC_NOTICE_TEXT = "本文不适用知识共享（CC）协议。著作权归作者所有，具体授权条件以文末标明的许可协议为准；未获该协议许可或作者书面同意，不得转载、摘编或以其他方式使用。";
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));

  const state = {
    view: "list",
    posts: [],
    categories: [],
    licenses: [],
    types: [],
    editingId: null,
    selectedCategories: new Set(),
    coverRaw: "",
    coverUpload: null,
    coverRemoved: false,
    coverPreviewUrl: "",
    saving: false,
    dirty: false,
    lastPublish: null,
    pollTimer: null,
    pollCount: 0,
    statusData: null,
    toastTimer: null,
    previewTimer: null,
    filter: null,
  };

  // ---------------------------------------------------------------------
  // Helpers
  // ---------------------------------------------------------------------
  async function api(path, { method = "GET", body } = {}) {
    const opts = { method, headers: {} };
    if (body !== undefined) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body);
    }
    let res;
    try {
      res = await fetch(path, opts);
    } catch (e) {
      throw new Error("连接不上编辑器服务");
    }
    let data = null;
    try { data = await res.json(); } catch (e) { /* ignore */ }
    if (!res.ok) {
      throw new Error((data && data.error) || `请求失败（${res.status}）`);
    }
    return data;
  }

  function toast(msg, kind = "", ms = 3200) {
    const el = $("#toast");
    el.textContent = msg;
    el.className = "toast" + (kind ? " " + kind : "");
    el.hidden = false;
    clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(() => { el.hidden = true; }, ms);
  }

  function todayStr() {
    const d = new Date();
    const p = (n) => String(n).padStart(2, "0");
    return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
  }

  function toDatetimeLocal(raw) {
    if (!raw) return "";
    const s = String(raw);
    if (/^\d{4}-\d{2}-\d{2}$/.test(s)) return s + "T00:00";
    const d = new Date(s);
    if (isNaN(d.getTime())) {
      const m = s.match(/^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2})/);
      return m ? `${m[1]}T${m[2]}` : "";
    }
    const p = (n) => String(n).padStart(2, "0");
    return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`;
  }

  function localDateTimeToIso(v) {
    if (!v) return "";
    const d = new Date(v);
    if (isNaN(d.getTime())) return "";
    const p = (n) => String(n).padStart(2, "0");
    const off = -d.getTimezoneOffset();
    const sign = off >= 0 ? "+" : "-";
    const ah = Math.floor(Math.abs(off) / 60);
    const am = Math.abs(off) % 60;
    return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}:00${sign}${p(ah)}:${p(am)}`;
  }

  function defaultScheduleTime() {
    const d = new Date(Date.now() + 60 * 60 * 1000);
    d.setMinutes(0, 0, 0);
    if (d.getTime() <= Date.now()) d.setHours(d.getHours() + 1);
    return toDatetimeLocal(d.toISOString());
  }

  function formatScheduled(raw) {
    if (!raw) return "";
    const s = String(raw);
    if (/^\d{4}-\d{2}-\d{2}$/.test(s)) return s;
    const d = new Date(s);
    if (isNaN(d.getTime())) return s;
    const p = (n) => String(n).padStart(2, "0");
    return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
  }

  function updateScheduleUI() {
    const on = $("#fSchedule").checked;
    $("#scheduleBox").hidden = !on;
    $("#fDate").disabled = on;
    if (on) {
      const t = $("#fScheduleTime").value;
      if (t) $("#fDate").value = t.slice(0, 10);
    }
  }

  function setView(view) {
    state.view = view;
    $$("#view-list, #view-editor, #view-categories").forEach((v) => {
      v.hidden = v.id !== "view-" + view;
    });
    $$("#main-menu li[data-view]").forEach((li) => {
      li.classList.toggle("current", li.dataset.view === view);
    });
    document.body.classList.toggle("article-page", view === "editor" || view === "categories");
  }

  function confirmLeave() {
    if (state.view === "editor" && state.dirty) {
      return confirm("放弃未保存的修改？");
    }
    return true;
  }

  // ---------------------------------------------------------------------
  // Bootstrap data
  // ---------------------------------------------------------------------
  async function loadBootstrap() {
    const data = await api("/api/bootstrap");
    state.posts = data.posts || [];
    state.categories = data.categories || [];
    state.licenses = data.licenses || [];
    state.types = data.types || [];
    fillLicenseSelect();
    renderList();
    renderCategories();
    renderSidebarWidgets();
    if (state.view === "editor") {
      renderCategoryPicker();
    }
  }

  function fillLicenseSelect() {
    const sel = $("#fLicense");
    const current = sel.value;
    sel.innerHTML = "";
    const ph = document.createElement("option");
    ph.value = "";
    ph.textContent = "选择协议";
    sel.appendChild(ph);
    const groups = new Map();
    for (const lic of state.licenses) {
      if (!groups.has(lic.group)) groups.set(lic.group, []);
      groups.get(lic.group).push(lic);
    }
    for (const [group, items] of groups) {
      const og = document.createElement("optgroup");
      og.label = group;
      for (const it of items) {
        const o = document.createElement("option");
        o.value = it.key;
        o.textContent = it.label;
        og.appendChild(o);
      }
      sel.appendChild(og);
    }
    if (current) sel.value = current;
  }

  // ---------------------------------------------------------------------
  // Article list (Stack .article-list markup)
  // ---------------------------------------------------------------------
  function iconHtml(name) {
    const tpl = document.getElementById("tpl-" + name);
    return tpl ? tpl.innerHTML : "";
  }

  function fnv32a(str) {
    const bytes = new TextEncoder().encode(String(str));
    let h = 0x811c9dc5;
    for (const b of bytes) {
      h ^= b;
      h = Math.imul(h, 0x01000193) >>> 0;
    }
    return h >>> 0;
  }

  function categoryStyle(name) {
    const hue = fnv32a(name) % 360;
    return `background-color:hsl(${hue}, 60%, 84%);color:hsl(${hue}, 60%, 15%)`;
  }

  function formatDateCN(raw) {
    const m = String(raw || "").match(/^(\d{4})-(\d{1,2})-(\d{1,2})/);
    if (!m) return String(raw || "");
    const d = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
    const wd = ["星期日", "星期一", "星期二", "星期三", "星期四", "星期五", "星期六"][d.getDay()];
    return `${d.getFullYear()}年${d.getMonth() + 1}月${d.getDate()}日${wd}`;
  }

  function filterLabel(f) {
    if (!f) return "";
    if (f.kind === "cat") return "分类：" + f.value;
    if (f.kind === "tag") return "标签：#" + f.value;
    if (f.kind === "year") return "年份：" + f.value;
    return f.value;
  }

  function renderSidebarWidgets() {
    const years = {};
    for (const p of state.posts) {
      const y = String(p.date || "").slice(0, 4);
      if (y) years[y] = (years[y] || 0) + 1;
    }
    const yearHtml = Object.entries(years)
      .sort((a, b) => b[0].localeCompare(a[0]))
      .map(([y, c]) => `<div class="archives-year"><a href="#list" data-filter-year="${esc(y)}"><span class="year">${esc(y)}</span> <span class="count">${c}</span></a></div>`)
      .join("");
    const wh = $("#widgetArchives");
    if (wh) wh.innerHTML = yearHtml;

    const cats = state.categories.filter((c) => c.count > 0).slice(0, 12);
    const wc = $("#widgetCategories");
    if (wc) wc.innerHTML = cats.map((c) => `<a href="#list" data-filter-cat="${enc(c.name)}">${esc(c.name)}</a>`).join("");

    const tagCounts = {};
    for (const p of state.posts) {
      for (const t of (p.tags || [])) tagCounts[t] = (tagCounts[t] || 0) + 1;
    }
    const tags = Object.entries(tagCounts).sort((a, b) => b[1] - a[1]).slice(0, 12);
    const wt = $("#widgetTags");
    if (wt) wt.innerHTML = tags.map(([t]) => `<a href="#list" data-filter-tag="${enc(t)}">${esc(t)}</a>`).join("");
  }

  function renderList() {
    const q = (($("#sidebarSearchInput") && $("#sidebarSearchInput").value) || "").trim().toLowerCase();
    const f = state.filter;
    const posts = state.posts.filter((p) => {
      if (f) {
        if (f.kind === "cat" && !(p.categories || []).includes(f.value)) return false;
        if (f.kind === "tag" && !(p.tags || []).includes(f.value)) return false;
        if (f.kind === "year" && String(p.date || "").slice(0, 4) !== f.value) return false;
      }
      if (q) {
        const hay = [p.title || "", ...(p.categories || []), ...(p.tags || [])].join(" ").toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
    const notice = $("#listNotice");
    if (notice) {
      if (f) {
        notice.hidden = false;
        notice.innerHTML = `<span>${esc(filterLabel(f))}</span><button type="button" class="editor-link-btn" id="clearFilterBtn">清除</button>`;
      } else {
        notice.hidden = true;
        notice.innerHTML = "";
      }
    }
    $("#postEmpty").hidden = posts.length > 0;
    $("#postList").innerHTML = posts.map((p) => {
      const cats = (p.categories || []).map((c) => `<a href="#list" data-filter-cat="${enc(c)}" style="${categoryStyle(c)}">${esc(c)}</a>`).join("");
      const sched = p.scheduled
        ? ` 定时 ${esc(formatScheduled(p.scheduled_for || p.publish_date))}`
        : "";
      return `
        <article class="editor-article-item" data-edit="${enc(p.id)}" tabindex="0" role="link" aria-label="编辑：${esc(p.title)}">
          <header class="article-header">
            <div class="article-details">
              ${cats ? `<header class="article-category">${cats}</header>` : ""}
              <div class="article-title-wrapper">
                <h2 class="article-title"><a href="#edit" data-edit="${enc(p.id)}" tabindex="-1">${esc(p.title)}</a></h2>
                ${p.description ? `<h3 class="article-subtitle">${esc(p.description)}</h3>` : ""}
              </div>
              <footer class="article-meta">
                <div class="inline-meta">
                  ${iconHtml("date")}
                  <time class="article-time--published">${esc(formatDateCN(p.date))}</time>
                  ${iconHtml("clock")}
                  <time class="article-time--reading">${esc(p.type_label)}${sched}</time>
                </div>
              </footer>
              <div class="editor-post-actions">
                <button type="button" class="editor-post-btn danger" data-delete="${enc(p.id)}">删除</button>
              </div>
            </div>
          </header>
        </article>`;
    }).join("");
  }

  function applyFilter(kind, value) {
    if (!confirmLeave()) return;
    state.dirty = false;
    state.filter = { kind, value };
    setView("list");
    renderList();
  }

  // ---------------------------------------------------------------------
  // Editor
  // ---------------------------------------------------------------------
  async function openEditor(id) {
    let post = null;
    if (id) {
      try {
        const data = await api("/api/post?id=" + enc(id));
        post = data.post;
      } catch (e) {
        toast(e.message, "err");
        return;
      }
    }
    state.editingId = post ? post.id : null;
    state.saving = false;
    state.lastType = post ? post.type : "diary";
    state.coverUpload = null;
    state.coverRemoved = false;
    state.coverRaw = post ? (post.image || "") : "";
    state.coverPreviewUrl = post ? (post.cover_url || "") : "";
    state.selectedCategories = new Set(post ? (post.categories || []) : ["日记"]);
    if (post && state.selectedCategories.size === 0) state.selectedCategories.add("日记");

    $("#fTitle").value = post ? post.title : "";
    $("#fDescription").value = post ? post.description : "";
    $("#fDate").value = post ? post.date : todayStr();
    $("#fSchedule").checked = !!(post && post.scheduled);
    $("#fScheduleTime").value = (post && post.scheduled)
      ? toDatetimeLocal(post.publish_date || post.scheduled_for || "")
      : "";
    updateScheduleUI();
    $("#fType").value = post ? post.type : "diary";
    $("#fTags").value = post ? (post.tags || []).join(", ") : "";
    $("#fLicense").value = (post && post.license_key) ? post.license_key : "";
    $("#fContent").value = post ? (post.content || "") : "";
    $("#editorHeading").textContent = post ? "编辑文章" : "写文章";
    $("#savePostBtn").textContent = post ? "保存" : "发布";
    $("#savePostBtn").disabled = false;
    $("#catCreateBox").hidden = true;
    $("#newCatInline").value = "";
    renderCategoryPicker();
    renderCoverUI();
    renderPreview();
    state.dirty = false;
    setView("editor");
    $("#fTitle").focus();
  }

  function renderCategoryPicker() {
    const names = new Set(state.categories.map((c) => c.name));
    state.selectedCategories.forEach((n) => names.add(n));
    const preferred = ["日记", "随笔"];
    const arr = Array.from(names).sort((a, b) => {
      const ia = preferred.indexOf(a), ib = preferred.indexOf(b);
      if (ia !== -1 || ib !== -1) return (ia === -1 ? 99 : ia) - (ib === -1 ? 99 : ib);
      return a.localeCompare(b, "zh-CN");
    });
    $("#catPicker").innerHTML = arr.map((name) => {
      const active = state.selectedCategories.has(name) ? " active" : "";
      return `<button type="button" class="chip${active}" data-cat="${enc(name)}">${esc(name)}</button>`;
    }).join("");
  }

  function toggleCategory(name) {
    if (state.selectedCategories.has(name)) state.selectedCategories.delete(name);
    else state.selectedCategories.add(name);
    renderCategoryPicker();
    state.dirty = true;
  }

  async function createCategory(name, { selectInEditor = false } = {}) {
    name = (name || "").trim();
    if (!name) throw new Error("填写分类名称");
    const res = await api("/api/categories", { method: "POST", body: { name } });
    state.categories = res.categories || [];
    if (state.view === "editor") {
      if (selectInEditor) state.selectedCategories.add(res.name);
      renderCategoryPicker();
    }
    renderCategories();
    handlePublish(res.publish);
    return res;
  }

  async function removeCategory(name) {
    if (!confirm(`删除分类「${name}」？`)) return;
    try {
      const res = await api("/api/categories?name=" + enc(name), { method: "DELETE" });
      state.categories = res.categories || [];
      renderCategories();
      handlePublish(res.publish);
    } catch (e) {
      toast(e.message, "err", 5000);
    }
  }

  function renderCategories() {
    $("#catList").innerHTML = state.categories.map((c) => {
      const canDelete = c.count === 0;
      return `
        <div class="cat-row">
          <div>
            <span class="cat-name">${esc(c.name)}</span>
            <span class="cat-count">${c.count} 篇文章</span>
          </div>
          <div class="cat-actions">
            <button type="button" class="btn small danger" data-del-cat="${enc(c.name)}" ${canDelete ? "" : 'disabled title="有文章的分类不能删除"'} >删除</button>
          </div>
        </div>`;
    }).join("") || `<div class="editor-empty">还没有分类</div>`;
  }

  // Cover image UI ---------------------------------------------------------
  function renderCoverUI() {
    const preview = state.coverPreviewUrl;
    const wrap = $("#coverPreviewWrap");
    if (preview) {
      $("#coverPreview").src = preview;
      wrap.hidden = false;
    } else {
      $("#coverPreview").removeAttribute("src");
      wrap.hidden = true;
    }
    $("#coverRemoveBtn").hidden = !preview;
    if (state.coverUpload) {
      $("#coverName").textContent = "已上传";
    } else if (state.coverRemoved) {
      $("#coverName").textContent = "将移除";
    } else if (state.coverRaw) {
      $("#coverName").textContent = state.coverRaw;
    } else {
      $("#coverName").textContent = "";
    }
  }

  function guessFilename(file) {
    let name = file.name || "";
    if (!name || !/\.[a-z0-9]+$/i.test(name)) {
      const map = {
        "image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif",
        "image/webp": ".webp", "image/svg+xml": ".svg", "image/bmp": ".bmp",
      };
      name = "image-" + Date.now() + (map[file.type] || ".png");
    }
    return name;
  }

  function fileToBase64(file) {
    return new Promise((resolve, reject) => {
      const r = new FileReader();
      r.onload = () => {
        const s = String(r.result || "");
        resolve(s.includes(",") ? s.split(",", 2)[1] : s);
      };
      r.onerror = () => reject(new Error("读取图片失败"));
      r.readAsDataURL(file);
    });
  }

  async function uploadFile(file) {
    const data = await fileToBase64(file);
    const res = await api("/api/upload", {
      method: "POST",
      body: { filename: guessFilename(file), data },
    });
    return res.url;
  }

  async function handleCoverFile(file) {
    if (!file) return;
    if (!file.type.startsWith("image/")) {
      toast("选图片文件", "err");
      return;
    }
    $("#coverName").textContent = "上传中…";
    try {
      const url = await uploadFile(file);
      state.coverUpload = url;
      state.coverRemoved = false;
      state.coverPreviewUrl = url;
      state.dirty = true;
      renderCoverUI();
    } catch (e) {
      renderCoverUI();
      toast("上传失败：" + e.message, "err", 5000);
    }
  }

  async function uploadAndInsertImages(files) {
    const images = Array.from(files || []).filter((f) => f.type.startsWith("image/"));
    if (!images.length) return;
    for (const file of images) {
      try {
        const url = await uploadFile(file);
        insertText(`\n![图片](${url})\n`);
      } catch (e) {
        toast("上传失败：" + e.message, "err", 5000);
      }
    }
  }

  // Markdown editor --------------------------------------------------------
  function renderPreview() {
    const md = $("#fContent").value || "";
    const html = (window.marked && window.marked.parse)
      ? window.marked.parse(md, { gfm: true, breaks: true })
      : esc(md).replace(/\n/g, "<br>");
    const el = $("#mdPreview");
    const licKey = $("#fLicense") ? $("#fLicense").value : "";
    const lic = state.licenses.find((l) => l.key === licKey);
    const notice = (lic && lic.non_cc)
      ? `<div class="non-cc-notice"><p>${NON_CC_NOTICE_TEXT}</p></div>`
      : "";
    el.innerHTML = notice + html;
    if (state.editingId) {
      const base = "/api/media?id=" + enc(state.editingId) + "&name=";
      el.querySelectorAll("img").forEach((img) => {
        const raw = img.getAttribute("src") || "";
        if (raw && !/^(?:https?:|data:|\/)/i.test(raw)) {
          img.setAttribute("src", base + enc(raw));
        }
      });
    }
    el.querySelectorAll("a").forEach((a) => {
      a.target = "_blank";
      a.rel = "noopener";
    });
  }

  function schedulePreview() {
    clearTimeout(state.previewTimer);
    state.previewTimer = setTimeout(renderPreview, 120);
  }

  function insertText(text) {
    const ta = $("#fContent");
    const start = ta.selectionStart ?? ta.value.length;
    const end = ta.selectionEnd ?? start;
    ta.value = ta.value.slice(0, start) + text + ta.value.slice(end);
    const pos = start + text.length;
    ta.focus();
    ta.setSelectionRange(pos, pos);
    ta.dispatchEvent(new Event("input", { bubbles: true }));
  }

  function wrapSelection(before, after, placeholder) {
    const ta = $("#fContent");
    const start = ta.selectionStart ?? ta.value.length;
    const end = ta.selectionEnd ?? start;
    const sel = ta.value.slice(start, end) || placeholder || "";
    const text = before + sel + after;
    ta.value = ta.value.slice(0, start) + text + ta.value.slice(end);
    const newStart = start + before.length;
    ta.focus();
    ta.setSelectionRange(newStart, newStart + sel.length);
    ta.dispatchEvent(new Event("input", { bubbles: true }));
  }

  function prefixLines(prefix) {
    const ta = $("#fContent");
    const val = ta.value;
    const start = ta.selectionStart ?? 0;
    const end = ta.selectionEnd ?? start;
    const lineStart = val.lastIndexOf("\n", Math.max(0, start - 1)) + 1;
    let lineEnd = val.indexOf("\n", end);
    if (lineEnd === -1) lineEnd = val.length;
    const block = val.slice(lineStart, lineEnd);
    const newBlock = block.split("\n").map((l) => prefix + l).join("\n");
    ta.value = val.slice(0, lineStart) + newBlock + val.slice(lineEnd);
    const delta = newBlock.length - block.length;
    ta.focus();
    ta.setSelectionRange(start + delta, end + delta);
    ta.dispatchEvent(new Event("input", { bubbles: true }));
  }

  function applyMarkdown(type) {
    switch (type) {
      case "heading": prefixLines("## "); break;
      case "bold": wrapSelection("**", "**", "加粗文字"); break;
      case "italic": wrapSelection("*", "*", "斜体文字"); break;
      case "quote": prefixLines("> "); break;
      case "ul": prefixLines("- "); break;
      case "ol": prefixLines("1. "); break;
      case "code": wrapSelection("\n```\n", "\n```\n", "在这里写代码"); break;
      case "link": wrapSelection("[", "](https://)", "链接文字"); break;
      case "image":
        $("#hiddenImagePicker").click();
        break;
    }
  }

  async function savePost() {
    if (state.saving) return;
    const title = $("#fTitle").value.trim();
    if (!title) { toast("填写标题", "err"); $("#fTitle").focus(); return; }
    const scheduleEnabled = $("#fSchedule").checked;
    let date = $("#fDate").value;
    let publishAt = "";
    if (scheduleEnabled) {
      const sval = $("#fScheduleTime").value;
      if (!sval) { toast("选发布时间", "err"); $("#fScheduleTime").focus(); return; }
      const sdt = new Date(sval);
      if (isNaN(sdt.getTime()) || sdt.getTime() <= Date.now()) {
        toast("发布时间要晚于现在", "err");
        $("#fScheduleTime").focus();
        return;
      }
      publishAt = localDateTimeToIso(sval);
      date = sval.slice(0, 10);
    } else if (!date) {
      toast("选日期", "err"); $("#fDate").focus(); return;
    }
    if (state.selectedCategories.size === 0) {
      toast("选一个分类", "err");
      return;
    }
    const license = $("#fLicense").value;
    if (!license) {
      toast("选协议", "err");
      $("#fLicense").focus();
      return;
    }
    const payload = {
      id: state.editingId || "",
      title,
      description: $("#fDescription").value.trim(),
      date,
      type: $("#fType").value,
      categories: Array.from(state.selectedCategories),
      tags: parseTags($("#fTags").value),
      license,
      content: $("#fContent").value,
      image: state.coverUpload ? state.coverRaw : (state.coverRemoved ? "" : state.coverRaw),
      cover_upload: state.coverUpload || null,
      schedule_enabled: scheduleEnabled,
      publish_at: publishAt,
    };
    const btn = $("#savePostBtn");
    state.saving = true;
    btn.disabled = true;
    btn.textContent = "保存中…";
    try {
      const data = await api("/api/posts", { method: "POST", body: payload });
      state.dirty = false;
      const changed = !(data.publish && data.publish.changed === false);
      const isScheduled = !!(data.post && data.post.scheduled);
      if (!changed) {
        toast("没有变化");
      } else if (isScheduled) {
        toast("定时发布已设置", "ok");
      } else {
        toast(data.created ? "已发布" : "已保存", "ok");
      }
      await loadBootstrap();
      setView("list");
      renderList();
      if (changed) {
        handlePublish(data.publish, {
          title: data.post.title,
          url: data.live_url,
          scheduled: isScheduled,
          scheduled_for: data.post.scheduled_for || data.post.publish_date || "",
        });
      }
    } catch (e) {
      toast(e.message, "err", 7000);
    } finally {
      state.saving = false;
      btn.disabled = false;
      btn.textContent = state.editingId ? "保存" : "发布";
    }
  }

  function parseTags(raw) {
    const seen = new Set();
    const out = [];
    String(raw || "").split(/[,，\n]/).forEach((s) => {
      const v = s.trim();
      if (v && !seen.has(v)) { seen.add(v); out.push(v); }
    });
    return out;
  }

  async function deletePost(id) {
    const post = state.posts.find((p) => p.id === id);
    const title = post ? post.title : id;
    if (!confirm(`删除「${title}」？`)) return;
    try {
      const data = await api("/api/posts?id=" + enc(id), { method: "DELETE" });
      toast("已删除", "ok");
      await loadBootstrap();
      setView("list");
      renderList();
      handlePublish(data.publish, { title: null, url: null });
    } catch (e) {
      toast(e.message, "err", 7000);
    }
  }

  // ---------------------------------------------------------------------
  // Publish status
  // ---------------------------------------------------------------------
  function setHeaderStatus(kind) {
    const btn = $("#statusBtn");
    btn.classList.toggle("fail", kind === "fail");
    $("#statusText").textContent = kind === "fail" ? "发布失败" : "发布状态";
  }

  function updateHeaderFromData(data) {
    const failed = data.action && data.action.status === "completed" && data.action.conclusion !== "success";
    setHeaderStatus(failed ? "fail" : "");
  }

  async function fetchStatus({ withLive = false } = {}) {
    const params = new URLSearchParams();
    if (state.lastPublish && state.lastPublish.sha) params.set("sha", state.lastPublish.sha);
    if (state.lastPublish && state.lastPublish.url) params.set("url", state.lastPublish.url);
    if (state.lastPublish && state.lastPublish.title) params.set("title", state.lastPublish.title);
    if (withLive) params.set("live", "1");
    const data = await api("/api/status?" + params.toString());
    state.statusData = data;
    return data;
  }

  function statusBadge(data) {
    const action = data.action;
    if (!action) {
      if (data.action_error) return `<span class="badge fail">查询失败</span>`;
      return "暂无构建记录";
    }
    if (action.status !== "completed") {
      return esc(action.status === "queued" ? "排队中" : "构建中");
    }
    if (action.conclusion === "success") return "部署成功";
    return `<span class="badge fail">部署失败（${esc(action.conclusion || "unknown")}）</span>`;
  }

  function renderStatus(data) {
    if (!data) return;
    const c = data.commit;
    const a = data.action;
    const parts = [];
    if (state.lastPublish && state.lastPublish.scheduled) {
      parts.push(`<div class="status-block">
        <h3>定时发布</h3>
        <div class="status-line">${esc(formatScheduled(state.lastPublish.scheduled_for))}</div>
      </div>`);
    }
    parts.push(`<div class="status-block">
      <h3>提交</h3>
      ${c ? `
        <div class="status-line"><code>${esc(c.short_sha || c.sha || "")}</code> ${esc(c.subject || "")}</div>
        <div class="status-line muted">${esc(c.time || "")}</div>
      ` : `<div class="muted">暂无</div>`}
    </div>`);
    let actionHtml = `<div class="status-block"><h3>构建</h3>`;
    if (data.action_error) {
      actionHtml += `<div class="status-line"><span class="badge fail">查询失败</span></div>
        <div class="status-line muted">${esc(data.action_error)}</div>`;
    } else if (!a) {
      actionHtml += `<div class="status-line">${statusBadge(data)}</div>
        <div class="status-line muted">稍后刷新</div>`;
    } else {
      actionHtml += `<div class="status-line">${statusBadge(data)} ${a.run_number ? `运行 #${esc(a.run_number)}` : ""}</div>
        <div class="status-line muted">${esc(a.display_title || "")}</div>`;
      if (a.html_url) {
        actionHtml += `<div class="status-line"><a href="${esc(a.html_url)}" target="_blank" rel="noopener">查看构建</a></div>`;
      }
    }
    actionHtml += `</div>`;
    parts.push(actionHtml);
    if (data.live) {
      let liveHtml = "未检查";
      if (data.live.checked && data.live.ok) liveHtml = "已生效";
      else if (data.live.checked && !data.live.ok) liveHtml = `<span class="badge fail">未生效</span>`;
      parts.push(`<div class="status-block">
        <h3>网站</h3>
        <div class="status-line">${liveHtml}</div>
        <div class="status-line"><a href="${esc(data.site_url || "https://pengyize.xn--0iv.gay/")}" target="_blank" rel="noopener">打开网站</a></div>
      </div>`);
    }
    $("#statusBody").innerHTML = parts.join("");
  }

  function renderStatusIfOpen(data) {
    if (!$("#statusModal").hidden) renderStatus(data);
  }

  async function refreshStatusPanel() {
    try {
      let data = await fetchStatus({ withLive: false });
      if (data.action && data.action.status === "completed" && data.action.conclusion === "success"
          && state.lastPublish && state.lastPublish.url
          && !state.lastPublish.scheduled) {
        data = await fetchStatus({ withLive: true });
      }
      updateHeaderFromData(data);
      renderStatus(data);
    } catch (e) {
      $("#statusBody").innerHTML = `<div class="badge fail">查询失败</div><p>${esc(e.message)}</p>`;
    }
  }

  function openStatusModal() {
    $("#statusModal").hidden = false;
    $("#statusBody").innerHTML = `<div class="muted">查询中…</div>`;
    refreshStatusPanel();
  }

  function handlePublish(publish, {
    title = null, url = null,
    scheduled = false, scheduled_for = "",
  } = {}) {
    state.lastPublish = {
      publish,
      title,
      url,
      scheduled: !!scheduled,
      scheduled_for: scheduled_for || "",
      sha: publish && publish.sha ? publish.sha : null,
    };
    startPolling();
  }

  function startPolling() {
    clearTimeout(state.pollTimer);
    state.pollCount = 0;
    pollStatus();
  }

  function schedulePoll(ms) {
    clearTimeout(state.pollTimer);
    state.pollTimer = setTimeout(pollStatus, ms);
  }

  async function pollStatus() {
    if (!state.lastPublish) return;
    state.pollCount += 1;
    if (state.pollCount > 40) return;
    try {
      let data = await fetchStatus({ withLive: false });
      if (data.action && data.action.status === "completed") {
        if (data.action.conclusion === "success") {
          if (state.lastPublish.scheduled) {
            updateHeaderFromData(data);
            renderStatusIfOpen(data);
            return;
          }
          if (state.lastPublish.url) {
            data = await fetchStatus({ withLive: true });
            updateHeaderFromData(data);
            renderStatusIfOpen(data);
            if (data.live && data.live.checked && data.live.ok) return;
            if (data.live && data.live.checked && !data.live.ok && state.pollCount < 20) {
              schedulePoll(4000);
              return;
            }
            if (!(data.live && data.live.checked) && state.pollCount < 12) {
              schedulePoll(5000);
              return;
            }
            return;
          }
          updateHeaderFromData(data);
          renderStatusIfOpen(data);
          return;
        }
        updateHeaderFromData(data);
        renderStatusIfOpen(data);
        return;
      }
      updateHeaderFromData(data);
      renderStatusIfOpen(data);
      schedulePoll(4000);
    } catch (e) {
      if (state.pollCount < 20) schedulePoll(5000);
    }
  }

  // ---------------------------------------------------------------------
  // Event binding
  // ---------------------------------------------------------------------
  function bind() {
    $("#main-menu").addEventListener("click", (e) => {
      const item = e.target.closest("li[data-view]");
      if (!item) return;
      e.preventDefault();
      const view = item.dataset.view;
      if (view === "editor") {
        if (!confirmLeave()) return;
        openEditor(null);
      } else if (view === "categories") {
        if (!confirmLeave()) return;
        state.dirty = false;
        setView("categories");
        renderCategories();
      } else {
        if (!confirmLeave()) return;
        state.dirty = false;
        state.filter = null;
        if ($("#sidebarSearchInput")) $("#sidebarSearchInput").value = "";
        setView("list");
        renderList();
      }
      document.body.classList.remove("show-menu");
    });

    const sidebarSearch = $("#sidebarSearchInput");
    if (sidebarSearch) {
      sidebarSearch.addEventListener("input", () => {
        if (state.view === "list") renderList();
      });
    }
    const sidebarSearchForm = $("#sidebarSearchForm");
    if (sidebarSearchForm) {
      sidebarSearchForm.addEventListener("submit", (e) => {
        e.preventDefault();
        if (!confirmLeave()) return;
        state.dirty = false;
        state.filter = null;
        setView("list");
        renderList();
        document.body.classList.remove("show-menu");
      });
    }

    const filterClick = (e) => {
      const link = e.target.closest("[data-filter-cat],[data-filter-tag],[data-filter-year]");
      if (!link) return false;
      e.preventDefault();
      if (link.dataset.filterCat !== undefined) applyFilter("cat", decodeURIComponent(link.dataset.filterCat));
      else if (link.dataset.filterTag !== undefined) applyFilter("tag", decodeURIComponent(link.dataset.filterTag));
      else applyFilter("year", link.dataset.filterYear);
      return true;
    };
    const rightSidebar = $("#rightSidebar");
    if (rightSidebar) rightSidebar.addEventListener("click", filterClick);
    const listNotice = $("#listNotice");
    if (listNotice) {
      listNotice.addEventListener("click", (e) => {
        if (e.target.closest("#clearFilterBtn")) {
          state.filter = null;
          renderList();
        }
      });
    }

    $("#postList").addEventListener("click", (e) => {
      if (filterClick(e)) return;
      const delBtn = e.target.closest("[data-delete]");
      if (delBtn) {
        e.preventDefault();
        deletePost(decodeURIComponent(delBtn.dataset.delete));
        return;
      }
      const row = e.target.closest(".editor-article-item");
      if (!row) return;
      e.preventDefault();
      openEditor(decodeURIComponent(row.dataset.edit));
    });
    $("#postList").addEventListener("keydown", (e) => {
      if (e.key !== "Enter" && e.key !== " ") return;
      const row = e.target.closest(".editor-article-item");
      if (!row || e.target !== row) return;
      e.preventDefault();
      openEditor(decodeURIComponent(row.dataset.edit));
    });

    $("#cancelEditBtn").addEventListener("click", () => {
      if (!confirmLeave()) return;
      state.dirty = false;
      setView("list");
      renderList();
    });

    $("#savePostBtn").addEventListener("click", savePost);

    $("#mdToolbar").addEventListener("click", (e) => {
      const btn = e.target.closest("button[data-md]");
      if (btn) applyMarkdown(btn.dataset.md);
    });

    $("#catPicker").addEventListener("click", (e) => {
      const chip = e.target.closest("[data-cat]");
      if (chip) toggleCategory(decodeURIComponent(chip.dataset.cat));
    });

    $("#showNewCatBtn").addEventListener("click", () => {
      $("#catCreateBox").hidden = false;
      $("#newCatInline").focus();
    });
    $("#cancelNewCat").addEventListener("click", () => {
      $("#catCreateBox").hidden = true;
      $("#newCatInline").value = "";
    });
    async function inlineCreate() {
      const name = $("#newCatInline").value.trim();
      if (!name) { toast("填分类名称", "err"); return; }
      try {
        await createCategory(name, { selectInEditor: true });
        $("#catCreateBox").hidden = true;
        $("#newCatInline").value = "";
        state.dirty = true;
      } catch (e) {
        toast(e.message, "err", 5000);
      }
    }
    $("#confirmNewCat").addEventListener("click", inlineCreate);
    $("#newCatInline").addEventListener("keydown", (e) => {
      if (e.key === "Enter") { e.preventDefault(); inlineCreate(); }
      if (e.key === "Escape") { $("#catCreateBox").hidden = true; }
    });

    $("#createCatBtn").addEventListener("click", async () => {
      const input = $("#newCatName");
      const name = input.value.trim();
      if (!name) { toast("填分类名称", "err"); return; }
      try {
        await createCategory(name);
        input.value = "";
      } catch (e) {
        toast(e.message, "err", 5000);
      }
    });
    $("#newCatName").addEventListener("keydown", (e) => {
      if (e.key === "Enter") $("#createCatBtn").click();
    });
    $("#catList").addEventListener("click", (e) => {
      const btn = e.target.closest("[data-del-cat]");
      if (btn && !btn.disabled) removeCategory(decodeURIComponent(btn.dataset.delCat));
    });

    $("#coverPickBtn").addEventListener("click", () => $("#coverFile").click());
    $("#coverFile").addEventListener("change", () => {
      const f = $("#coverFile").files[0];
      $("#coverFile").value = "";
      handleCoverFile(f);
    });
    $("#coverRemoveBtn").addEventListener("click", () => {
      state.coverUpload = null;
      state.coverRemoved = true;
      state.coverPreviewUrl = "";
      state.dirty = true;
      renderCoverUI();
    });

    $("#hiddenImagePicker").addEventListener("change", () => {
      const files = $("#hiddenImagePicker").files;
      $("#hiddenImagePicker").value = "";
      uploadAndInsertImages(files);
    });

    const content = $("#fContent");
    content.addEventListener("input", () => {
      state.dirty = true;
      schedulePreview();
    });
    content.addEventListener("paste", (e) => {
      const files = e.clipboardData && e.clipboardData.files;
      if (files && files.length) {
        const images = Array.from(files).filter((f) => f.type.startsWith("image/"));
        if (images.length) {
          e.preventDefault();
          uploadAndInsertImages(images);
        }
      }
    });
    content.addEventListener("dragover", (e) => { e.preventDefault(); });
    content.addEventListener("drop", (e) => {
      if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length) {
        e.preventDefault();
        uploadAndInsertImages(e.dataTransfer.files);
      }
    });

    $("#view-editor").addEventListener("input", (e) => {
      if (e.target.id === "fContent") return;
      state.dirty = true;
    });
    $("#view-editor").addEventListener("change", (e) => {
      state.dirty = true;
      if (e.target.id === "fLicense") renderPreview();
    });
    $("#fType").addEventListener("change", () => {
      if (state.editingId) return;
      const oldType = state.lastType || "diary";
      const newType = $("#fType").value;
      const oldDefault = oldType === "diary" ? "日记" : "随笔";
      const newDefault = newType === "diary" ? "日记" : "随笔";
      if (state.selectedCategories.size === 1 && state.selectedCategories.has(oldDefault)) {
        state.selectedCategories.delete(oldDefault);
        state.selectedCategories.add(newDefault);
      }
      state.lastType = newType;
      renderCategoryPicker();
      state.dirty = true;
    });
    $("#fSchedule").addEventListener("change", () => {
      if ($("#fSchedule").checked && !$("#fScheduleTime").value) {
        $("#fScheduleTime").value = defaultScheduleTime();
      }
      updateScheduleUI();
      state.dirty = true;
    });
    $("#fScheduleTime").addEventListener("input", () => {
      if ($("#fSchedule").checked) {
        const t = $("#fScheduleTime").value;
        if (t) $("#fDate").value = t.slice(0, 10);
      }
      state.dirty = true;
    });

    $("#statusBtn").addEventListener("click", (e) => {
      e.preventDefault();
      openStatusModal();
    });
    $("#refreshStatusBtn").addEventListener("click", refreshStatusPanel);
    $("#shutdownBtn").addEventListener("click", async () => {
      if (!confirm("停止服务？")) return;
      clearTimeout(state.pollTimer);
      try { await api("/api/shutdown", { method: "POST", body: {} }); } catch (e) { /* ignore */ }
      document.body.innerHTML = '<div style="padding:80px 24px;text-align:center;font-family:inherit;color:#5b6472;">'
        + '<h2 style="color:#1f2430;">服务已停止</h2>'
        + '<p>关闭页面即可。下次双击桌面「写文章」重新打开。</p></div>';
    });
    $("#statusModal").addEventListener("click", (e) => {
      if (e.target.closest("[data-close]")) $("#statusModal").hidden = true;
    });

    document.addEventListener("keydown", (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
        if (state.view === "editor") {
          e.preventDefault();
          savePost();
        }
      }
    });

    window.addEventListener("beforeunload", (e) => {
      if (state.view === "editor" && state.dirty) {
        e.preventDefault();
        e.returnValue = "";
      }
    });
  }

  async function init() {
    bind();
    try {
      await loadBootstrap();
    } catch (e) {
      toast("加载失败，请刷新重试", "err", 6000);
      return;
    }
    // optional deep links, handy for bookmarks and quick testing
    const hash = (location.hash || "").replace(/^#/, "");
    if (hash === "new") {
      openEditor(null);
    } else if (hash === "categories") {
      setView("categories");
      renderCategories();
    }
    // silently fetch latest deploy status for the header pill
    try {
      const data = await fetchStatus({ withLive: false });
      updateHeaderFromData(data);
    } catch (e) { /* ignore */ }
  }

  document.addEventListener("DOMContentLoaded", init);
})();
