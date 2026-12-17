// ошибки страницы собираем для самопроверки и диагностики
window.__errs = [];
function reportErr(msg) {
  window.__errs.push(msg);
  if (window.pywebview) fetch("/api/log", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ msg }) }).catch(() => {});
}
addEventListener("error", (e) => reportErr(`${e.message} @ ${e.filename}:${e.lineno}`));
addEventListener("unhandledrejection", (e) => reportErr(String(e.reason && e.reason.stack || e.reason)));
"use strict";
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const state = {
  doc: null, zoom: 1, zoomMode: "fit", tool: "select", tab: "all", ver: 0,
  tabs: [], // открытые документы (вкладки): у каждого свой масштаб, прокрутка, поиск и признак «изменён»
  cache: {}, // ключ `${вид}:${страница}` -> данные (сбрасывается при каждом изменении документа)
  editing: null, handle: null, dirty: false, place: null, pendingTool: null,
  sel: null, // выделенный текст {page, a, b}
  annSel: null, // выбранный комментарий {page, xref}
  panel: "", search: { q: "", hits: [], cur: -1 },
  orgSel: new Set(), orgAnchor: null,
  author: localStorage.getItem("pdfstudio.author") || "",
};

// ---------- значки ----------
const sv = (p) => `<svg viewBox="0 0 16 16">${p}</svg>`;
const S = 'fill="none" stroke="currentColor" stroke-width="1.4"';
const ICON = {
  select: sv(`<path d="M3 2l9 6-4 1 2.5 4.5-1.6.9L6.4 10 3 13z" fill="currentColor"/>`),
  hand: sv(`<path d="M5 8V3.5a1 1 0 012 0V7M7 7V2.5a1 1 0 012 0V7M9 7V3.5a1 1 0 012 0V8.5M11 6.5a1 1 0 012 0V10c0 2.5-2 4.5-4.5 4.5S5 13 4 11.5L2.5 9a1 1 0 011.6-1.2L5 9" ${S}/>`),
  edittext: sv(`<rect x="2" y="2" width="12" height="12" rx="1.5" ${S}/><rect x="5" y="5" width="6" height="6" fill="currentColor"/>`),
  addtext: sv(`<path d="M3 3h10M8 3v10M6 13h4" stroke="currentColor" stroke-width="1.6" fill="none"/>`),
  redact: sv(`<rect x="2" y="5" width="12" height="6" fill="currentColor"/><path d="M2 3h6M2 13h9" ${S}/>`),
  headerfooter: sv(`<rect x="3" y="1.5" width="10" height="13" rx="1" ${S}/><path d="M5 4h6M7 12h2" ${S}/>`),
  crop: sv(`<path d="M4 1v11h11M1 4h11v11" ${S}/>`),
  docx: sv(`<rect x="2.5" y="1.5" width="11" height="13" rx="1" ${S}/><path d="M5 5l1 6 2-4 2 4 1-6" ${S}/>`),
  xlsx: sv(`<rect x="2.5" y="1.5" width="11" height="13" rx="1" ${S}/><path d="M5.5 5l5 6M10.5 5l-5 6" ${S}/>`),
  pptx: sv(`<rect x="2.5" y="1.5" width="11" height="13" rx="1" ${S}/><path d="M6 11V5h2.5a1.8 1.8 0 010 3.6H6" ${S}/>`),
  txt: sv(`<rect x="2.5" y="1.5" width="11" height="13" rx="1" ${S}/><path d="M5 5h6M5 8h6M5 11h4" ${S}/>`),
  images: sv(`<rect x="1.5" y="3" width="13" height="10" rx="1" ${S}/><path d="M3 11l3.5-4 2.5 3 1.5-1.5L13 11" ${S}/><circle cx="11" cy="6" r="1" fill="currentColor"/>`),
  erase: sv(`<path d="M9.5 2.5l4 4-6.5 6.5H3.5L2 11.5z" ${S}/><path d="M6 6l4 4" ${S}/>`),
  image: sv(`<rect x="2" y="3" width="12" height="10" rx="1" ${S}/><circle cx="6" cy="6.5" r="1.3" fill="currentColor"/><path d="M3 12l3.5-3.5 2.5 2.5 2-2 2 2" ${S}/>`),
  organize: sv(`<rect x="2" y="3" width="12" height="10" rx="1" ${S}/><path d="M2 8h12M8 3v10" stroke="currentColor" stroke-width="1.2"/>`),
  merge: sv(`<path d="M2 5h9l-2.5-2.5M14 11H5l2.5 2.5" ${S}/>`),
  office: sv(`<rect x="2" y="2" width="12" height="12" rx="1" ${S}/><path d="M5 6h6M5 8.5h6M5 11h4" stroke="currentColor" stroke-width="1.2"/>`),
  note: sv(`<path d="M2 3h12v8H7l-3 3v-3H2z" fill="currentColor"/>`),
  highlight: sv(`<path d="M10 2l4 4-6 6H4V8z" ${S}/><path d="M2 14h12" stroke="#f5d742" stroke-width="2.2"/>`),
  underline: sv(`<path d="M4.5 2v5a3.5 3.5 0 007 0V2" ${S}/><path d="M3 14h10" stroke="currentColor" stroke-width="1.6"/>`),
  strike: sv(`<path d="M11.5 4.5C11 3 9.7 2.3 8 2.3c-2 0-3.3 1-3.3 2.5 0 3.5 6.8 2 6.8 5.6 0 1.6-1.5 2.8-3.5 2.8-1.9 0-3.3-.8-3.8-2.3" ${S}/><path d="M2 8h12" stroke="currentColor" stroke-width="1.4"/>`),
  freetext: sv(`<rect x="1.5" y="2.5" width="13" height="11" rx="1" ${S} stroke-dasharray="2 1.5"/><path d="M5 5.5h6M8 5.5v6" stroke="currentColor" stroke-width="1.5"/>`),
  ink: sv(`<path d="M2 12c2-4 3-7 4.5-7S6 12 8 12s2-3 3-3 1 3 3 3" ${S}/>`),
  rect: sv(`<rect x="2.5" y="3.5" width="11" height="9" ${S}/>`),
  ellipse: sv(`<ellipse cx="8" cy="8" rx="6" ry="4.5" ${S}/>`),
  line: sv(`<path d="M2.5 13.5l11-11" ${S}/>`),
  arrow: sv(`<path d="M2.5 13.5L12 4M7 3.5h5.5V9" ${S}/>`),
  stamp: sv(`<path d="M6 2h4v4l1.5 2h-7L6 6zM2.5 9.5h11v2.5h-11zM3.5 14h9" ${S}/>`),
  sign: sv(`<path d="M2 12c2-4 3-7 4.5-7S6 12 8 12s2-3 3-3 1 3 3 3" ${S}/><path d="M2 14.5h12" stroke="currentColor" stroke-width="1"/>`),
  comment: sv(`<path d="M2 3h12v8H7l-3 3v-3H2z" fill="currentColor"/>`),
  protect: sv(`<circle cx="8" cy="4.5" r="2.5" ${S}/><path d="M8 7v6M8 10.5h2.5M8 13h2" ${S}/>`),
  compress: sv(`<path d="M2 4.5l6-2 6 2v7l-6 2-6-2z" fill="none" stroke="currentColor" stroke-width="1.3"/>`),
  watermark: sv(`<path d="M8 2l5 6-5 6-5-6z" ${S}/>`),
  png: sv(`<rect x="2" y="3" width="12" height="10" rx="1" ${S}/><path d="M3 12l4-4 3 3 2-2 2 2" ${S}/>`),
  ocr: sv(`<path d="M2 5V2.5h2.5M11.5 2.5H14V5M14 11v2.5h-2.5M4.5 13.5H2V11" ${S}/><path d="M5 6h6M5 8h6M5 10h4" stroke="currentColor" stroke-width="1.2"/>`),
  extract: sv(`<rect x="2" y="2" width="8" height="10" rx="1" ${S}/><path d="M9 9h5.5M12 6.5L14.5 9 12 11.5" ${S}/>`),
  split: sv(`<rect x="2" y="2" width="5" height="12" rx="1" ${S}/><rect x="9" y="2" width="5" height="12" rx="1" ${S}/>`),
  print: sv(`<path d="M4 6V2h8v4M4 12H2.5V6.5h11V12H12M4 9.5h8V14H4z" fill="none" stroke="currentColor" stroke-width="1.3"/>`),
  props: sv(`<circle cx="8" cy="8" r="6.5" ${S}/><path d="M8 7v4.5M8 4.5v.5" stroke="currentColor" stroke-width="1.6"/>`),
  forms: sv(`<rect x="2" y="3" width="12" height="4" rx="1" ${S}/><rect x="2" y="9" width="4" height="4" rx=".5" ${S}/><path d="M3 11l1 1 1.5-2" ${S}/>`),
};

// ---------- инструменты ----------
const TOOLS = {
  select: { label: "Выделение текста", mode: true, tip: "Выделяйте текст мышью. Двойной щелчок по тексту — исправить. Щелчок по комментарию — выбрать." },
  hand: { label: "Рука (прокрутка)", mode: true, tip: "Перетаскивайте страницу мышью." },
  edittext: { label: "Редактировать текст", mode: true, tip: "Дважды щёлкните по тексту, чтобы исправить. Enter — сохранить, Esc — отмена." },
  addtext: { label: "Добавить текст", mode: true, tip: "Щёлкните по странице там, где нужен текст." },
  redact: { label: "Скрыть (чёрная плашка)", mode: true, tip: "Обведите мышью то, что нужно скрыть: текст и картинка под плашкой удаляются из файла навсегда." },
  headerfooter: { label: "Номера страниц и колонтитулы", act: () => headerFooterDlg() },
  crop: { label: "Обрезать страницы", act: () => cropDlg() },
  docx: { label: "PDF → Word (DOCX)", act: () => exportOffice("docx") },
  xlsx: { label: "PDF → Excel (XLSX)", act: () => exportOffice("xlsx") },
  pptx: { label: "PDF → PowerPoint (PPTX)", act: () => exportOffice("pptx") },
  txt: { label: "PDF → текст (TXT)", act: () => exportTxt() },
  images: { label: "Картинки → PDF", act: () => $("#fImgs").click(), noDoc: true },
  erase: { label: "Стереть область", mode: true, tip: "Обведите мышью область — она закрасится цветом фона." },
  image: { label: "Вставить изображение", act: () => $("#fImg").click() },
  organize: { label: "Систематизация страниц", mode: true, tip: "Выделяйте страницы щелчком (Ctrl, Shift — несколько), перетаскивайте для смены порядка." },
  merge: { label: "Объединение PDF", act: () => $("#fMerge").click() },
  office: { label: "Word, Excel, PowerPoint → PDF", act: () => $("#fOffice").click(), noDoc: true },
  comment: { label: "Добавление комментариев", alias: "note" },
  note: { label: "Заметка", mode: true, tip: "Щёлкните по странице, чтобы оставить заметку." },
  highlight: { label: "Выделить маркером", mode: true, tip: "Проведите по тексту мышью — он подсветится." },
  underline: { label: "Подчеркнуть", mode: true, tip: "Проведите по тексту мышью — он будет подчёркнут." },
  strike: { label: "Зачеркнуть", mode: true, tip: "Проведите по тексту мышью — он будет зачёркнут." },
  freetext: { label: "Текстовое поле", mode: true, tip: "Обведите область (или щёлкните) и напишите текст." },
  ink: { label: "Рисование", mode: true, tip: "Рисуйте мышью от руки." },
  rect: { label: "Прямоугольник", mode: true, tip: "Обведите мышью область." },
  ellipse: { label: "Овал", mode: true, tip: "Обведите мышью область." },
  line: { label: "Линия", mode: true, tip: "Проведите линию мышью." },
  arrow: { label: "Стрелка", mode: true, tip: "Проведите стрелку мышью (от начала к острию)." },
  stamp: { label: "Штамп", act: () => stampDlg() },
  sign: { label: "Подпись", act: () => signDlg() },
  forms: { label: "Заполнить форму", alias: "select" },
  protect: { label: "Защита паролем", act: () => protectDlg() },
  compress: { label: "Сжатие PDF", act: () => compressDlg() },
  watermark: { label: "Водяной знак", act: () => watermarkDlg() },
  png: { label: "PDF → картинки PNG", act: () => exportPng() },
  ocr: { label: "Распознать текст (OCR)", act: () => ocrLayer() },
  extract: { label: "Извлечь страницы", act: () => { setTool("organize"); toast("Выделите страницы и нажмите «Извлечь»"); } },
  split: { label: "Разделить PDF", act: () => splitDlg() },
  print: { label: "Печать", act: () => printDoc() },
  props: { label: "Свойства документа", act: () => openPanel("props") },
};
const TABS = {
  all: { title: "Все инструменты", sections: [
    ["Работа с PDF", ["edittext", "organize", "merge", "office", "comment", "protect", "compress"]],
    ["Ещё", ["forms", "sign", "stamp", "redact", "ocr", "docx", "xlsx", "pptx", "images", "headerfooter", "crop", "extract", "split", "watermark", "print"]]] },
  edit: { title: "Редактировать", sections: [
    ["Текст и изображения", ["edittext", "addtext", "erase", "redact", "image"]],
    ["Комментарии", ["note", "highlight", "underline", "strike", "freetext"]],
    ["Рисование", ["ink", "rect", "ellipse", "line", "arrow"]],
    ["Страницы", ["organize", "headerfooter", "crop", "watermark"]]] },
  convert: { title: "Преобразовать", sections: [["Из PDF", ["docx", "xlsx", "pptx", "txt", "png"]], ["В PDF", ["office", "images"]], ["Обработка", ["ocr", "compress"]], ["Файлы", ["merge", "extract", "split"]]] },
  sign: { title: "Электронное подписание", sections: [["Заполнить и подписать", ["forms", "sign", "stamp", "addtext"]], ["Защита", ["protect", "redact"]]] },
};
const QUICK = ["select", "hand", "|", "note", "highlight", "underline", "strike", "freetext", "|", "ink", "rect", "ellipse", "arrow", "line", "|", "edittext", "addtext", "erase"];
const SWATCHES = ["#e0262f", "#f08c00", "#f5d742", "#2fb344", "#1b7fe6", "#7b3fe4", "#000000"];
const TEXT_TOOLS = new Set(["select", "highlight", "underline", "strike"]);

function renderToolList() {
  const t = TABS[state.tab];
  $("#sideTitle").textContent = t.title;
  const active = (id) => state.doc && (TOOLS[id].mode ? state.tool === id : TOOLS[id].alias === state.tool && id !== "forms");
  $("#toolList").innerHTML = t.sections.map(([name, ids]) =>
    `<div class="sect">${esc(name)}</div>` + ids.map((id) =>
      `<button class="tool-item${active(id) ? " active" : ""}" data-tool="${id}"><span class="ic">${ICON[id] || ""}</span>${esc(TOOLS[id].label)}</button>`).join("")).join("");
  $$("#tabs .tab").forEach((b) => b.classList.toggle("active", b.dataset.tab === state.tab));
  $("#quick").innerHTML = QUICK.map((id) => id === "|" ? "<hr>" :
    `<button data-tool="${id}" title="${esc(TOOLS[id].label)}" class="${state.tool === id ? "active" : ""}">${ICON[id]}</button>`).join("");
}

function useTool(id) {
  let t = TOOLS[id];
  if (!t) return;
  if (t.alias) { id = t.alias; t = TOOLS[id]; }
  if (!state.doc && !t.noDoc) {
    state.pendingTool = id;
    openDialog();
    return;
  }
  if (t.mode) setTool(id);
  else t.act();
}

function setTool(t) {
  if (!TOOLS[t] || !TOOLS[t].mode) return;
  const wasOrganize = state.tool === "organize";
  state.tool = t;
  cancelEdit();
  clearSel();
  selectAnnot(null);
  if (t !== "stamp" && t !== "image" && t !== "sign") state.place = null;
  document.body.className = document.body.className.replace(/\btool-\w+/g, "").trim() + " tool-" + t;
  $("#toolTip").textContent = state.doc ? TOOLS[t].tip || "" : "";
  renderToolList();
  if (!state.doc) return;
  if (t === "organize") renderGrid();
  else if (wasOrganize) renderAll();
  else $$(".page-wrap").forEach((w) => { if (w.dataset.ver) drawLayer(+w.dataset.page); });
}

function setPlaceMode(place, tip) {
  state.place = place;
  state.tool = "place";
  cancelEdit();
  clearSel();
  document.body.className = document.body.className.replace(/\btool-\w+/g, "").trim() + " tool-" + (place.kind === "stamp" ? "stamp" : "image");
  $("#toolTip").textContent = tip;
  renderToolList();
  $$(".page-wrap").forEach((w) => { if (w.dataset.ver) drawLayer(+w.dataset.page); });
}

// ---------- утилиты ----------
function toast(msg, err = false, ms) {
  const t = $("#toast");
  t.textContent = msg;
  t.className = "show" + (err ? " err" : "");
  clearTimeout(toast.tm);
  toast.tm = setTimeout(() => (t.className = ""), ms || (err ? 5000 : 2600));
}

async function api(path, opts = {}) {
  const o = { ...opts };
  if (o.json) {
    o.method = o.method || "POST";
    o.headers = { "Content-Type": "application/json" };
    o.body = JSON.stringify(o.json);
    delete o.json;
  }
  const r = await fetch(path, o);
  const ct = r.headers.get("content-type") || "";
  if (!r.ok) {
    const data = ct.includes("json") ? await r.json() : null;
    throw Object.assign(new Error((data && data.error) || r.statusText), { data });
  }
  return ct.includes("json") ? r.json() : r;
}

async function cached(kind, i, url) {
  const key = `${kind}:${i}:${state.ver}`;
  if (!(key in state.cache)) state.cache[key] = api(url).catch((e) => { delete state.cache[key]; throw e; });
  return state.cache[key];
}
const getText = (i) => cached("text", i, `/api/${state.doc.id}/text/${i}`);
const getLines = (i) => cached("words", i, `/api/${state.doc.id}/words/${i}`);
const getAnnots = (i) => cached("annots", i, `/api/${state.doc.id}/annots/${i}`);
const getLinks = (i) => cached("links", i, `/api/${state.doc.id}/links/${i}`);
const getFields = (i) => cached("fields", i, `/api/${state.doc.id}/fields/${i}`);

function styleVals() {
  return { size: parseFloat($("#sSize").value) || 12, color: $("#sColor").value, bold: $("#sBold").checked, font: $("#sFont").value };
}
function drawVals() {
  return { color: $("#dColor").value, width: +$("#dWidth").value, author: state.author || "S.B.STUDIO" };
}
const fmtMB = (n) => (n / 1048576 >= 1 ? (n / 1048576).toFixed(2) + " МБ" : Math.max(1, Math.round(n / 1024)) + " КБ");
const pageOf = (el) => +el.closest(".page-wrap").dataset.page;
const layerOf = (i) => $(`.page-wrap[data-page="${i}"] .layer`);

function updateChrome() {
  const has = !!state.doc;
  document.body.classList.toggle("has-doc", has);
  $$("[data-need-doc]").forEach((b) => (b.disabled = !has));
  $("#docName").innerHTML = has ? esc(state.doc.name) + (state.dirty ? '<span class="dirty" title="Есть несохранённые изменения">●</span>' : "") : "";
  $("#docName").title = has ? state.doc.name : "";
  $$('[data-act="save"]').forEach((b) => (b.disabled = !has || !state.dirty));
  $$('[data-act="undo"]').forEach((b) => (b.disabled = !has || !state.doc.canUndo));
  $$('[data-act="redo"]').forEach((b) => (b.disabled = !has || !state.doc.canRedo));
  document.title = has ? `${state.dirty ? "● " : ""}${state.doc.name} — S.B.STUDIO` : "S.B.STUDIO";
  DESK()?.set_title(document.title);
  DESK()?.set_dirty(anyDirty());
  renderDocTabs();
  const zs = $("#zoomSel");
  if (["fit", "page"].includes(state.zoomMode)) zs.value = state.zoomMode;
  else if ([...zs.options].some((o) => o.value == state.zoom && o.value !== "custom")) zs.value = String(state.zoom);
  else { const c = zs.querySelector('[value="custom"]'); c.textContent = Math.round(state.zoom * 100) + "%"; zs.value = "custom"; }
  if (has) $("#pageTotal").textContent = "/ " + state.doc.pages.length;
  updatePageInfo();
}

function setDirty(v) { state.dirty = v; updateChrome(); }

// ---------- вкладки документов ----------
function tabOf(id) { return state.tabs.find((t) => t.id === id); }
function anyDirty() { return !!state.dirty || state.tabs.some((t) => (!state.doc || t.id !== state.doc.id) && t.dirty); }
function ctxSave() {
  const t = state.doc && tabOf(state.doc.id);
  if (!t) return;
  Object.assign(t, { doc: state.doc, handle: state.handle, path: state.path, dirty: state.dirty, zoom: state.zoom,
    zoomMode: state.zoomMode, scroll: $("#viewer").scrollTop, search: state.search });
}
function renderDocTabs() {
  const bar = $("#docTabs");
  if (!bar) return;
  bar.hidden = !state.tabs.length;
  bar.innerHTML = state.tabs.map((t) => {
    const cur = state.doc && t.id === state.doc.id;
    const name = cur ? state.doc.name : t.doc.name, dirty = cur ? state.dirty : t.dirty;
    return `<div class="dtab${cur ? " active" : ""}" data-id="${t.id}" title="${esc(name)}"><span class="n">${esc(name)}</span>` +
      `${dirty ? '<span class="dirty">●</span>' : ""}<button class="x" data-close="${t.id}" title="Закрыть (Ctrl+W)">×</button></div>`;
  }).join("") + `<button class="dtab add" data-act="open" title="Открыть ещё PDF (Ctrl+O)">+</button>`;
}
function switchTab(id) {
  if (!state.doc || state.doc.id === id) return;
  const t = tabOf(id);
  if (!t) return;
  cancelEdit();
  ctxSave();
  restoreTab(t);
}
function restoreTab(t) {
  Object.assign(state, { doc: t.doc, handle: t.handle, path: t.path, dirty: t.dirty, zoom: t.zoom, zoomMode: t.zoomMode, search: t.search });
  state.cache = {};
  state.ver++;
  state.orgSel.clear();
  state.annSel = null;
  clearSel();
  if (state.tool === "place") setTool("select");
  renderAll();
  $("#viewer").scrollTop = t.scroll || 0;
  if (state.panel) openPanel(state.panel);
  refreshCommentCount();
  updateChrome();
}
async function closeTab(id) {
  if (state.doc && state.doc.id !== id) switchTab(id);
  await closeDoc();
}
function nextTab(d) {
  if (state.tabs.length < 2 || !state.doc) return;
  const k = state.tabs.findIndex((t) => t.id === state.doc.id);
  switchTab(state.tabs[(k + d + state.tabs.length) % state.tabs.length].id);
}

// ---------- диалоги ----------
function dialog(html, { ok = "OK", cancel = "Отмена", onOpen, validate, wide } = {}) {
  const dlg = $("#dlg"), form = $("#dlgForm");
  dlg.style.maxWidth = wide ? "640px" : "";
  // «OK» первой в разметке — Enter в поле срабатывает как OK; на экране она справа
  form.innerHTML = html + `<div class="err" id="dlgErr"></div><div class="actions">
    <button class="btn primary" value="ok" id="dlgOk">${esc(ok)}</button>
    ${cancel ? `<button class="btn ghost" value="cancel" formnovalidate>${esc(cancel)}</button>` : ""}</div>`;
  return new Promise((resolve) => {
    const onSubmit = (e) => {
      if (e.submitter && e.submitter.value === "ok" && validate) {
        const err = validate(form);
        if (err) { e.preventDefault(); $("#dlgErr").textContent = err; }
      }
    };
    form.addEventListener("submit", onSubmit);
    dlg.addEventListener("close", function h() {
      dlg.removeEventListener("close", h);
      form.removeEventListener("submit", onSubmit);
      resolve(dlg.returnValue === "ok" ? form : null);
    });
    dlg.returnValue = "";
    dlg.showModal();
    if (onOpen) onOpen(form);
  });
}

/** Окно «да/нет» в стиле редактора (вместо серого confirm браузера). */
async function askYes(title, text = "", ok = "Да", cancel = "Отмена") {
  return !!(await dialog(`<h3>${esc(title)}</h3>${text ? `<p>${esc(text)}</p>` : ""}`, { ok, cancel }));
}
// окно программы закрывают при несохранённых изменениях — спрашиваем здесь, ответ передаём программе
async function askCloseApp() {
  if (window.__closing) return;
  window.__closing = true;
  try {
    if (await askYes("Есть несохранённые изменения", "Закрыть программу без сохранения?", "Закрыть без сохранения")) {
      await window.pywebview.api.close_app();
    }
  } finally { window.__closing = false; }
}
window.askCloseApp = askCloseApp;
const askDiscard = (what) => !state.dirty || askYes("Есть несохранённые изменения", `Они пропадут. ${what}`, "Продолжить без сохранения");

// ---------- настольное приложение (окно S.B.STUDIO) ----------
// В окне приложения есть мост к Python: системные окна «Открыть» и «Сохранить», запись файлов на диск.
const DESK = () => (window.pywebview && window.pywebview.api) || null;
const SAVE_TYPES = { pdf: "PDF (*.pdf)", docx: "Документ Word (*.docx)", xlsx: "Книга Excel (*.xlsx)", pptx: "Презентация PowerPoint (*.pptx)", txt: "Текст (*.txt)", zip: "Архив ZIP (*.zip)", png: "Картинка PNG (*.png)" };
async function deskSaveDialog(name) {
  const ext = (name.split(".").pop() || "").toLowerCase();
  return DESK().save_dialog(name, SAVE_TYPES[ext] || "Все файлы (*.*)");
}
async function openPath(path, password = null) {
  try {
    toast("Открываю…");
    if (OFFICE_RE.test(path)) toast("Конвертирую в PDF…", false, 120000);
    const r = await api("/api/open-path", { json: { path, password } });
    loadDoc(r);
    if (r.converted) setDirty(true);
    toast("Открыт: " + state.doc.name + (r.via ? " (" + r.via + ")" : ""));
  } catch (e) {
    if (!e.data?.needPassword) return toast(e.message, true);
    $("#toast").className = "";
    const name = path.split(/[\\/]/).pop();
    const f = await dialog(`<h3>Документ защищён паролем</h3><p>«${esc(name)}»${password ? ' — <span style="color:#ff7b7b">неверный пароль, попробуйте ещё раз</span>' : ""}</p>
      <div class="row"><label>Пароль</label><input type="password" name="p" autocomplete="current-password" required></div>`, {
      ok: "Открыть", onOpen: (form) => form.p.focus(),
    });
    if (f) openPath(path, f.p.value);
  }
}

// ---------- открытие / сохранение / печать ----------
const OFFICE_RE = /\.(docx?|docm|dotx?|dotm|rtf|odt|txt|xlsx?|xlsm|xltx?|xltm|ods|csv|pptx?|pptm|ppsx?|ppsm|potx?|potm|odp)$/i;
const PDF_TYPES = [
  { description: "PDF и Office", accept: { "application/pdf": [".pdf"], "application/octet-stream": [".docx", ".doc", ".rtf", ".odt", ".xlsx", ".xls", ".ods", ".csv", ".pptx", ".ppt", ".odp", ".txt"] } },
];

async function openDialog() {
  // можно выбрать сразу несколько файлов — каждый откроется в своей вкладке
  if (DESK()) {
    let paths = await DESK().open_dialog();
    if (!paths) return;
    if (!Array.isArray(paths)) paths = [paths];
    for (const p of paths) await openPath(p);
    return;
  }
  if (window.showOpenFilePicker) {
    try {
      const hs = await window.showOpenFilePicker({ types: PDF_TYPES, id: "pdfstudio", multiple: true });
      for (const h of hs) await openFile(await h.getFile(), h);
      return;
    } catch (e) {
      if (e.name === "AbortError") return;
    }
  }
  $("#fOpen").click();
}

async function openFile(file, handle = null, password = null) {
  if (!file) return;
  const fd = new FormData();
  fd.append("file", file);
  if (password) fd.append("password", password);
  try {
    toast("Открываю…");
    if (OFFICE_RE.test(file.name)) toast("Конвертирую в PDF…", false, 120000);
    const r = await api("/api/open", { method: "POST", body: fd });
    loadDoc(r, r.converted ? null : handle);
    if (r.converted) { setDirty(true); return toast("Открыт: " + state.doc.name + (r.via ? " (" + r.via + ")" : "")); }
    toast("Открыт: " + state.doc.name + (password ? " (пароль снят на время работы — при сохранении его можно поставить снова: «Защита паролем»)" : ""), false, password ? 6000 : 0);
  } catch (e) {
    if (!e.data?.needPassword) return toast(e.message, true);
    $("#toast").className = "";
    const f = await dialog(`<h3>Документ защищён паролем</h3><p>«${esc(file.name)}»${password ? ' — <span style="color:#ff7b7b">неверный пароль, попробуйте ещё раз</span>' : ""}</p>
      <div class="row"><label>Пароль</label><input type="password" name="p" autocomplete="current-password" required></div>`, {
      ok: "Открыть", onOpen: (form) => form.p.focus(),
    });
    if (f) openFile(file, handle, f.p.value);
  }
}

function loadDoc(info, handle = null) {
  // документ открывается в новой вкладке, уже открытые остаются
  ctxSave();
  if (!tabOf(info.id)) state.tabs.push({ id: info.id, doc: info });
  state.doc = info;
  state.handle = handle;
  state.path = info.path || null;  // настольный режим: где лежит файл на диске
  state.cache = {};
  state.dirty = false;
  state.search = { q: "", hits: [], cur: -1 };
  state.orgSel.clear();
  state.zoomMode = "fit";
  state.zoom = fitZoom();
  const t = state.pendingTool;
  state.pendingTool = null;
  if (t && TOOLS[t].mode) setTool(t);
  else if (state.tool === "organize" || state.tool === "place") setTool("select");
  else setTool(state.tool);
  renderAll();
  $("#viewer").scrollTop = 0;
  if (state.panel) openPanel(state.panel);
  refreshCommentCount();
  if (t && !TOOLS[t].mode) TOOLS[t].act();
}

function fitZoom() {
  const maxW = Math.max(...state.doc.pages.map((p) => p.w));
  const spread = document.body.classList.contains("spread");
  const avail = $("#viewer").clientWidth - 70 - (spread ? 40 : 0);
  return Math.max(0.25, Math.min(3, Math.floor((avail / (spread ? maxW * 2 : maxW)) * 100) / 100));
}
function pageZoom() {
  const v = $("#viewer");
  const p = state.doc.pages[curPage()] || state.doc.pages[0];
  return Math.max(0.25, Math.min(Math.floor(((v.clientWidth - 70) / p.w) * 100) / 100, Math.floor(((v.clientHeight - 44) / p.h) * 100) / 100));
}

async function pdfBlob(password) {
  const r = await api(`/api/${state.doc.id}/export`, { json: password ? { password } : {} });
  return r.blob();
}

async function writeHandle(handle, blob) {
  if (handle.queryPermission && (await handle.queryPermission({ mode: "readwrite" })) !== "granted") {
    if ((await handle.requestPermission({ mode: "readwrite" })) !== "granted") throw new Error("Нет разрешения на запись в файл");
  }
  const w = await handle.createWritable();
  await w.write(blob);
  await w.close();
}

function download(blob, name) {
  if (DESK()) {
    saveBlobAs(blob, name).then((r) => toast("Сохранено: " + r.name)).catch((e) => e.name !== "AbortError" && toast(e.message, true));
    return;
  }
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 4000);
}

async function save() {
  if (!state.doc) return;
  if (DESK()) {
    if (!state.path) return saveAs();
    try {
      const r = await api(`/api/${state.doc.id}/save-path`, { json: { path: state.path } });
      setDirty(false);
      toast("Сохранено: " + r.name);
    } catch (e) { toast(e.message, true); }
    return;
  }
  if (!state.handle) return saveAs();
  try {
    await writeHandle(state.handle, await pdfBlob());
    setDirty(false);
    toast("Сохранено: " + state.handle.name);
  } catch (e) {
    if (e.name !== "AbortError") toast(e.message, true);
  }
}

async function saveBlobAs(blob, name, { asDoc = false } = {}) {
  if (DESK()) {
    const path = await deskSaveDialog(name);
    if (!path) throw Object.assign(new Error("cancel"), { name: "AbortError" });
    return api(`/api/write-file?path=${encodeURIComponent(path)}`, { method: "POST", body: blob }).then((r) => ({ handle: null, name: r.name }));
  }
  if (window.showSaveFilePicker) {
    const h = await window.showSaveFilePicker({ suggestedName: name, types: PDF_TYPES, id: "pdfstudio" });
    await writeHandle(h, blob);
    return { handle: h, name: h.name };
  }
  const f = await dialog(`<h3>Сохранить как</h3>
    <div class="row"><label>Имя файла</label><input type="text" name="n" value="${esc(name)}" required></div>
    <p class="dim">Файл попадёт в папку загрузок браузера.</p>`, { ok: "Сохранить" });
  if (!f) throw Object.assign(new Error("cancel"), { name: "AbortError" });
  name = f.n.value.trim() || name;
  if (!/\.pdf$/i.test(name)) name += ".pdf";
  download(blob, name);
  return { handle: null, name };
}

async function saveAs({ password = null, suggested = null } = {}) {
  if (!state.doc) return;
  if (DESK()) {
    try {
      const path = await deskSaveDialog(suggested || state.doc.name);
      if (!path) return;
      const r = await api(`/api/${state.doc.id}/save-path`, { json: { path, password } });
      if (!password) { state.path = r.path; state.doc.name = r.name; setDirty(false); }
      toast("Сохранено: " + r.name);
    } catch (e) { toast(e.message, true); }
    return;
  }
  try {
    const r = await saveBlobAs(await pdfBlob(password), suggested || state.doc.name);
    if (!password) { state.handle = r.handle; state.doc.name = r.name; setDirty(false); }
    toast("Сохранено: " + r.name);
  } catch (e) {
    if (e.name !== "AbortError") toast(e.message, true);
  }
}

async function printDoc() {
  if (!state.doc) return;
  if (DESK()) return printDlg();
  try {
    toast("Готовлю к печати…");
    const url = URL.createObjectURL(await pdfBlob());
    const fr = $("#printFrame");
    fr.onload = () => {
      try { fr.contentWindow.focus(); fr.contentWindow.print(); }
      catch { window.open(url, "_blank"); }
    };
    fr.src = url;
  } catch (e) {
    toast(e.message, true);
  }
}

// окно печати как в Acrobat: принтер, копии, страницы, «по размеру листа»
async function printDlg() {
  let printers = [];
  try { printers = (await api("/api/printers")).printers || []; } catch {}
  const n = state.doc.pages.length, cur = curPage() + 1;
  const last = localStorage.getItem("printer");
  const pick = printers.find((p) => p.name === last) || printers.find((p) => p.default) || printers[0];
  const opts = printers.map((p) => `<option value="${esc(p.name)}"${pick && p.name === pick.name ? " selected" : ""}>${esc(p.name)}${p.default ? " (по умолчанию)" : ""}</option>`).join("");
  const f = await dialog(`<h3>Печать</h3>
    ${printers.length ? `<div class="row"><label>Принтер</label><select name="pr" style="flex:1;min-width:0">${opts}</select>
      <button type="button" class="btn ghost" id="prProps" title="Бумага, двусторонняя печать, цвет">Свойства</button></div>`
      : `<p class="err" style="display:block">Система не нашла ни одного принтера. Добавьте принтер в настройках системы или нажмите «Системная печать».</p>`}
    <div class="row"><label>Страницы</label>
      <label style="width:auto"><input type="radio" name="pm" value="all" checked> все (${n})</label>
      <label style="width:auto;margin-left:10px"><input type="radio" name="pm" value="cur"> текущая (${cur})</label>
      <label style="width:auto;margin-left:10px"><input type="radio" name="pm" value="rng"> </label>
      <input type="text" name="p" placeholder="1-3,5" style="width:90px"></div>
    <div class="row"><label>Копий</label><input type="number" name="c" value="1" min="1" max="999" style="width:80px"></div>
    <div class="row"><label>Масштаб</label><label style="width:auto"><input type="checkbox" name="fit" checked> по размеру листа</label></div>
    <p class="dim"><a href="#" id="prSys">Системная печать…</a> — открыть документ в программе просмотра системы.</p>`, {
    ok: "Печать", cancel: "Отмена", wide: true,
    onOpen: (form) => {
      form.p.addEventListener("focus", () => { form.pm.value = "rng"; });
      const props = form.querySelector("#prProps");
      if (props) props.onclick = () => api("/api/printer-props", { json: { name: form.pr.value } }).catch(() => {});
      form.querySelector("#prSys").onclick = async (e) => {
        e.preventDefault(); $("#dlg").close();
        try { await api(`/api/${state.doc.id}/print`, { json: {} });
          toast("Документ открыт в программе просмотра — печать там через Ctrl+P.", false, 6000); }
        catch (err) { toast(err.message, true); }
      };
    },
    validate: (form) => {
      if (!printers.length) return "Нет принтера — используйте «Системная печать».";
      if (form.pm.value === "rng") { try { if (!(parsePages(form.p.value, n) || []).length) return "Укажите страницы, например 1-3,5"; } catch (e) { return e.message; } }
    },
  });
  if (!f) return;
  const pages = f.pm.value === "cur" ? [cur - 1] : f.pm.value === "rng" ? parsePages(f.p.value, n) : null;
  localStorage.setItem("printer", f.pr.value);
  toast("Отправляю на принтер…", false, 60000);
  try {
    const r = await api(`/api/${state.doc.id}/print`, { json: { printer: f.pr.value, pages, copies: +f.c.value || 1, fit: f.fit.checked } });
    toast(`Отправлено на «${f.pr.value}»${r.pages ? `: ${r.pages} стр.` : ""}`);
  } catch (e) { toast(e.message, true); }
}

async function closeDoc() {
  if (!state.doc) return;
  if (!(await askDiscard("Закрыть документ?"))) return;
  cancelEdit();
  const id = state.doc.id, k = state.tabs.findIndex((t) => t.id === id);
  fetch(`/api/${id}/close`, { method: "POST" }).catch(() => {});
  state.tabs = state.tabs.filter((t) => t.id !== id);
  if (state.tabs.length) return restoreTab(state.tabs[Math.min(k, state.tabs.length - 1)]);
  state.doc = null;
  state.handle = null;
  state.dirty = false;
  $("#pages").innerHTML = "";
  $("#grid").innerHTML = "";
  openPanel("");
  clearSel();
  updateChrome();
  renderToolList();
  $("#toolTip").textContent = "";
}

async function mergeFiles(files, after = null) {
  if (!files.length) return;
  try {
    let info;
    for (const f of files) {
      const fd = new FormData();
      fd.append("file", f);
      if (after !== null) fd.append("after", after);
      info = await api(`/api/${state.doc.id}/merge`, { method: "POST", body: fd });
      if (after !== null) after += info.pages.length - state.doc.pages.length;
    }
    apply(info);
    toast(after !== null ? "Страницы вставлены" : files.length > 1 ? `Добавлено файлов: ${files.length}` : "Страницы добавлены в конец");
  } catch (e) {
    toast(e.message, true);
  }
}

async function officeFile(file) {
  if (!file) return;
  const fd = new FormData();
  fd.append("file", file);
  try {
    toast("Конвертирую в PDF…", false, 120000);
    const r = await api("/api/office", { method: "POST", body: fd });
    loadDoc(r);
    setDirty(true);
    toast("Готово: " + state.doc.name + (r.via ? " (" + r.via + ")" : ""));
  } catch (e) {
    toast(e.message, true);
  }
}

function pagesField(label = "Страницы") {
  return `<div class="row"><label>${label}</label><input type="text" name="p" placeholder="все (или 1-3,5)"></div>`;
}
const pagesValid = (form) => { try { parsePages(form.p.value, state.doc.pages.length); } catch (e) { return e.message; } };

async function headerFooterDlg() {
  const cell = (n, v = "") => `<input type="text" name="${n}" value="${esc(v)}" style="width:100%">`;
  const f = await dialog(`<h3>Номера страниц и колонтитулы</h3>
    <p class="dim">Подстановки: <b>{n}</b> — номер страницы, <b>{total}</b> — всего страниц, <b>{date}</b> — сегодняшняя дата, <b>{file}</b> — имя файла.</p>
    <table class="hf"><tr><th></th><th>Слева</th><th>По центру</th><th>Справа</th></tr>
      <tr><th>Верх</th><td>${cell("hl")}</td><td>${cell("hc")}</td><td>${cell("hr")}</td></tr>
      <tr><th>Низ</th><td>${cell("fl")}</td><td>${cell("fc", "Страница {n} из {total}")}</td><td>${cell("fr")}</td></tr></table>
    <div class="row"><label>Размер, pt</label><input type="number" name="s" value="10" min="5" max="40" style="width:70px">
      <label style="width:auto;margin-left:14px">Отступ, мм</label><input type="number" name="m" value="10" min="2" max="60" style="width:70px">
      <label style="width:auto;margin-left:14px">Цвет</label><input type="color" name="c" value="#000000"></div>
    <div class="row"><label>Начать с номера</label><input type="number" name="st" value="1" min="0" style="width:70px"></div>
    ${pagesField()}`, { ok: "Добавить", wide: true, validate: pagesValid });
  if (!f) return;
  try {
    apply(await api(`/api/${state.doc.id}/headerfooter`, { json: {
      header: { left: f.hl.value, center: f.hc.value, right: f.hr.value },
      footer: { left: f.fl.value, center: f.fc.value, right: f.fr.value },
      size: +f.s.value, margin: f.m.value * 72 / 25.4, color: f.c.value, start: +f.st.value,
      pages: parsePages(f.p.value, state.doc.pages.length),
    } }));
    toast("Колонтитулы добавлены");
  } catch (e) { toast(e.message, true); }
}

async function cropDlg() {
  const cur = curPage() + 1;
  const f = await dialog(`<h3>Обрезать страницы</h3>
    <p class="dim">Сколько срезать с каждого края (в миллиметрах). Отменить можно через Ctrl+Z.</p>
    <div class="row"><label>Сверху</label><input type="number" name="t" value="10" min="0" style="width:80px">
      <label style="width:auto;margin-left:14px">Снизу</label><input type="number" name="b" value="10" min="0" style="width:80px"></div>
    <div class="row"><label>Слева</label><input type="number" name="l" value="10" min="0" style="width:80px">
      <label style="width:auto;margin-left:14px">Справа</label><input type="number" name="r" value="10" min="0" style="width:80px"></div>
    <div class="row"><label>Страницы</label><input type="text" name="p" value="${cur}" placeholder="все (или 1-3,5)"></div>`,
    { ok: "Обрезать", validate: pagesValid });
  if (!f) return;
  const mm = (v) => (+v || 0) * 72 / 25.4;
  try {
    apply(await api(`/api/${state.doc.id}/crop`, { json: {
      top: mm(f.t.value), bottom: mm(f.b.value), left: mm(f.l.value), right: mm(f.r.value),
      pages: parsePages(f.p.value, state.doc.pages.length),
    } }));
    toast("Страницы обрезаны");
  } catch (e) { toast(e.message, true); }
}

async function fetchDownload(url, msg) {
  try {
    toast(msg, false, 120000);
    const r = await fetch(url);
    if (!r.ok) { const d = await r.json().catch(() => null); throw new Error(d?.error || r.statusText); }
    const cd = r.headers.get("Content-Disposition") || "";
    const name = decodeURIComponent(cd.match(/filename\*=UTF-8''([^;]+)/i)?.[1] || cd.match(/filename="?([^";]+)/i)?.[1] || "file");
    download(await r.blob(), name);
    toast("Готово: " + name);
  } catch (e) { toast(e.message, true); }
}
function exportOffice(fmt) {
  const name = { docx: "Word", xlsx: "Excel", pptx: "PowerPoint" }[fmt];
  const scans = state.doc.pages.filter((p) => p.scan).length;
  fetchDownload(`/api/${state.doc.id}/export/${fmt}`, scans ? `Преобразую в ${name}… Сканы распознаются, это может занять до минуты.` : `Преобразую в ${name}…`);
}
function exportTxt() { fetchDownload(`/api/${state.doc.id}/text.txt`, "Собираю текст…"); }

async function imagesToPdf(files) {
  if (!files.length) return;
  if (!(await askDiscard("Создать новый документ из картинок?"))) return;
  const fd = new FormData();
  for (const f of files) fd.append("file", f);
  try {
    toast("Собираю PDF из картинок…");
    loadDoc(await api("/api/images", { method: "POST", body: fd }));
    setDirty(true);
    toast(`Готово: ${files.length} стр. Сохраните файл (Ctrl+S).`);
  } catch (e) { toast(e.message, true); }
}

function exportPng() {
  fetchDownload(`/api/${state.doc.id}/png.zip?dpi=150`, "Готовлю картинки страниц…");
}

async function ocrLayer() {
  const scans = state.doc.pages.filter((p) => p.scan).length;
  if (!scans) return toast("В документе нет сканов — текст и так можно искать и копировать.");
  try {
    toast(`Распознаю текст на сканах (${scans} стр.)…`, false, 120000);
    const r = await api(`/api/${state.doc.id}/ocr-layer`, { json: {} });
    apply(r);
    toast(r.pagesDone ? `Готово: распознано слов — ${r.words}. После сохранения текст можно искать и копировать в любой программе.` : "Текст уже распознан.", false, 6000);
  } catch (e) {
    toast(e.message, true);
  }
}

// ---------- отрисовка страниц ----------
function apply(info, onlyPage = null) {
  const samePages = state.doc && state.doc.pages.length === info.pages.length &&
    info.pages.every((p, i) => p.w === state.doc.pages[i].w && p.h === state.doc.pages[i].h);
  state.doc = { ...info, name: state.doc ? state.doc.name : info.name };
  state.cache = {};
  state.ver++;
  state.dirty = true;
  clearSel();
  state.annSel = null;
  if (state.search.q) state.search.stale = true;
  updateChrome();
  refreshCommentCount();
  if (state.panel && state.panel !== "search") renderPanel();
  if (state.tool === "organize") return renderGrid();
  if (onlyPage !== null && samePages) refreshPage(onlyPage);
  else if (samePages) $$(".page-wrap").forEach((w) => refreshPage(+w.dataset.page));
  else renderAll();
}

let observer;
function renderAll() {
  cancelEdit();
  updateChrome();
  if (state.tool === "organize") return renderGrid();
  const box = $("#pages");
  box.innerHTML = "";
  if (observer) observer.disconnect();
  observer = new IntersectionObserver((ents) => {
    for (const e of ents) if (e.isIntersecting) loadPage(+e.target.dataset.page);
  }, { root: $("#viewer"), rootMargin: "800px" });
  state.doc.pages.forEach((p, i) => {
    const wrap = document.createElement("section");
    wrap.className = "page-wrap";
    wrap.dataset.page = i;
    wrap.dataset.doc = state.doc.id;
    wrap.innerHTML = `<div class="page-num">${i + 1}</div>
      <div class="page" style="width:${p.w * state.zoom}px;height:${p.h * state.zoom}px"><img alt="" draggable="false"><div class="layer"></div></div>`;
    box.appendChild(wrap);
    observer.observe(wrap);
  });
}

function loadPage(i) {
  const wrap = $(`.page-wrap[data-page="${i}"]`);
  if (!wrap || wrap.dataset.ver == state.ver) return;
  refreshPage(i);
}

async function refreshPage(i) {
  const wrap = $(`.page-wrap[data-page="${i}"]`);
  if (!wrap || !state.doc || i >= state.doc.pages.length || wrap.dataset.doc !== state.doc.id) return;
  wrap.dataset.ver = state.ver;
  const p = state.doc.pages[i];
  const pg = $(".page", wrap);
  pg.style.width = p.w * state.zoom + "px";
  pg.style.height = p.h * state.zoom + "px";
  const dpr = window.devicePixelRatio || 1;
  const img = $("img", pg);
  const src = `/api/${state.doc.id}/page/${i}.png?zoom=${(state.zoom * dpr).toFixed(2)}&v=${state.ver}`;
  // новая картинка подменяет старую только после загрузки — без мигания
  const pre = new Image();
  pre.onload = () => { if (wrap.dataset.ver == state.ver) img.src = src; };
  pre.src = src;
  await drawLayer(i);
}

function box(cls, r, z = state.zoom, pad = 0) {
  const d = document.createElement("div");
  d.className = cls;
  Object.assign(d.style, { left: r[0] * z - pad + "px", top: r[1] * z - pad + "px", width: (r[2] - r[0]) * z + 2 * pad + "px", height: (r[3] - r[1]) * z + 2 * pad + "px" });
  return d;
}

async function drawLayer(i) {
  const wrap = $(`.page-wrap[data-page="${i}"]`);
  if (!wrap || !state.doc || wrap.dataset.doc !== state.doc.id) return;
  const doc = state.doc, gone = () => state.doc !== doc || !wrap.isConnected; // вкладку переключили/закрыли
  const layer = $(".layer", wrap), pg = $(".page", wrap);
  const ver = state.ver, tool = state.tool;
  const keep = state.editing && layer.contains(state.editing.els[0]) ? state.editing.els : [];
  const z = state.zoom;
  const frag = document.createDocumentFragment();
  try {
    if (tool === "edittext") {
      if (state.doc.pages[i].scan && !state.cache[`words:${i}:${ver}`]) pg.classList.add("busy");
      const res = await getLines(i);
      if (gone()) return;
      pg.classList.remove("busy");
      if (ver !== state.ver || tool !== state.tool) return;
      if (res.ocrMissing) {
        const b = document.createElement("div");
        b.className = "badge";
        b.textContent = "Скан: для правки нужен Tesseract";
        frag.appendChild(b);
      }
      res.items.forEach((it, k) => {
        const d = box("span", it.bbox, z, 1);
        d.title = "Дважды щёлкните, чтобы исправить";
        d.dataset.k = k;
        frag.appendChild(d);
      });
    }
    if (tool === "select" || tool === "hand") {
      const [links, fields] = await Promise.all([getLinks(i), getFields(i)]);
      if (gone()) return;
      if (ver !== state.ver || tool !== state.tool) return;
      links.forEach((l) => {
        const d = box("lnk", l.rect);
        d.title = l.uri ? l.uri : `Перейти на страницу ${l.page + 1}`;
        d.dataset.uri = l.uri || "";
        d.dataset.goto = l.page ?? "";
        frag.appendChild(d);
      });
      fields.forEach((f) => frag.appendChild(fieldEl(f, i)));
    }
    if (tool !== "organize") {
      const anns = await getAnnots(i);
      if (gone()) return;
      if (ver !== state.ver || tool !== state.tool) return;
      if (tool === "select" || tool === "hand" || tool === "note") {
        anns.forEach((a) => {
          const d = box("ann" + (state.annSel && state.annSel.page === i && state.annSel.xref === a.xref ? " on" : ""), a.bbox, z, 2);
          d.dataset.xref = a.xref;
          d.title = a.label + (a.text ? ": " + a.text.slice(0, 120) : "");
          frag.appendChild(d);
        });
      }
    }
    // результаты поиска
    state.search.hits.forEach((h, k) => {
      if (h.page === i) frag.appendChild(box("hit" + (k === state.search.cur ? " cur" : ""), h.rect, z, 1));
    });
  } catch (e) {
    pg.classList.remove("busy");
    toast(e.message, true);
  }
  if (ver !== state.ver) return;
  layer.innerHTML = "";
  layer.appendChild(frag);
  keep.forEach((e) => layer.appendChild(e));
  if (state.sel && state.sel.page === i) drawSel();
}

function curPage() {
  const v = $("#viewer"), mid = v.scrollTop + v.clientHeight / 3;
  let cur = 0;
  for (const w of $$(".page-wrap")) if (w.offsetTop <= mid) cur = +w.dataset.page;
  return cur;
}
function updatePageInfo() {
  if (!state.doc) return;
  if (document.activeElement !== $("#pageNum")) $("#pageNum").value = state.tool === "organize" ? "" : curPage() + 1;
  if (state.panel === "thumbs") $$(".th").forEach((t) => t.classList.toggle("on", +t.dataset.page === curPage()));
}
function goPage(i, rect = null) {
  if (!state.doc) return;
  i = Math.max(0, Math.min(state.doc.pages.length - 1, i));
  if (state.tool === "organize") setTool("select");
  const w = $(`.page-wrap[data-page="${i}"]`);
  if (!w) return;
  const v = $("#viewer");
  v.scrollTop = w.offsetTop - 14 + (rect ? Math.max(0, rect[1] * state.zoom - v.clientHeight / 3) : 0);
  updatePageInfo();
}
$("#viewer").addEventListener("scroll", () => { cancelAnimationFrame(updatePageInfo.raf); updatePageInfo.raf = requestAnimationFrame(updatePageInfo); });
$("#pageNum").addEventListener("keydown", (e) => {
  e.stopPropagation();
  if (e.key === "Enter") { const n = parseInt(e.target.value, 10); if (n) goPage(n - 1); e.target.blur(); }
});

// ---------- поля форм ----------
function fieldEl(f, i) {
  const z = state.zoom;
  const [x0, y0, x1, y1] = f.rect;
  let el;
  if (f.type === "CheckBox" || f.type === "RadioButton") {
    el = document.createElement("input");
    el.type = "checkbox";
    el.checked = !!f.checked;
    el.onchange = () => setField(i, f, el.checked);
  } else if (f.type === "ComboBox" || f.type === "ListBox") {
    el = document.createElement("select");
    el.innerHTML = (f.options || []).map((o) => `<option${o === f.value ? " selected" : ""}>${esc(o)}</option>`).join("");
    el.onchange = () => setField(i, f, el.value);
  } else if (f.type === "Text") {
    el = document.createElement(f.multiline ? "textarea" : "input");
    el.value = f.value || "";
    el.style.fontSize = (f.size || Math.min(12, (y1 - y0) * 0.7)) * z + "px";
    const commitF = () => { if (el.value !== (f.value || "")) setField(i, f, el.value); };
    el.onchange = commitF;
    el.onkeydown = (e) => { e.stopPropagation(); if (e.key === "Enter" && !f.multiline) el.blur(); };
  } else {
    return document.createComment("field");
  }
  el.className = "fld";
  el.disabled = f.readonly;
  el.title = f.label || f.name;
  Object.assign(el.style, { left: x0 * z + "px", top: y0 * z + "px", width: (x1 - x0) * z + "px", height: (y1 - y0) * z + "px" });
  if (f.type === "CheckBox" || f.type === "RadioButton") Object.assign(el.style, { margin: 0 });
  el.addEventListener("mousedown", (e) => e.stopPropagation());
  return el;
}
async function setField(i, f, value) {
  try {
    apply(await api(`/api/${state.doc.id}/field`, { json: { page: i, xref: f.xref, value } }), i);
  } catch (e) { toast(e.message, true); }
}

// ---------- выделение текста ----------
function clearSel() {
  state.sel = null;
  $$(".tsel").forEach((e) => e.remove());
  $("#selPop").classList.remove("show");
  const px = document.getElementById("selProxy");
  if (px) {
    const ds = window.getSelection();
    if (ds && ds.anchorNode && px.contains(ds.anchorNode)) ds.removeAllRanges();
    px.textContent = "";
  }
}

// Выделенный в PDF текст держим и как обычное выделение страницы (невидимый блок):
// тогда Ctrl+C / Cmd+C и меню «Правка → Копировать» работают системным способом —
// и в Windows, и в macOS (там Cmd+C перехватывает меню окна), и в Linux.
function syncDomSel() {
  const t = selText();
  let px = document.getElementById("selProxy");
  if (!px) {
    px = document.createElement("div");
    px.id = "selProxy";
    px.setAttribute("aria-hidden", "true");
    Object.assign(px.style, { position: "fixed", left: "-10000px", top: "0", whiteSpace: "pre", userSelect: "text", webkitUserSelect: "text", opacity: "0" });
    document.body.appendChild(px);
  }
  px.textContent = t;
  const ds = window.getSelection();
  if (!ds) return;
  const act = document.activeElement;
  if (act && act.matches && act.matches("input, textarea, select, [contenteditable]")) act.blur();
  ds.removeAllRanges();
  if (!t) return;
  const r = document.createRange();
  r.selectNodeContents(px);
  ds.addRange(r);
}
document.addEventListener("copy", (e) => {
  if (e.target.closest && e.target.closest("input, textarea, [contenteditable]")) return;
  const t = selText();
  if (!t) return;
  e.clipboardData.setData("text/plain", t);
  e.preventDefault();
  $("#selPop").classList.remove("show");
  toast(`Скопировано: ${t.length > 60 ? t.slice(0, 60) + "…" : t}`);
});

function nearestWord(words, x, y, strict) {
  let best = -1, bd = Infinity;
  words.forEach((w, k) => {
    const dx = x < w[0] ? w[0] - x : x > w[2] ? x - w[2] : 0;
    const dy = y < w[1] ? w[1] - y : y > w[3] ? y - w[3] : 0;
    const d = dx + dy * 3;
    if (d < bd) { bd = d; best = k; }
  });
  return strict && bd > 8 ? -1 : best;
}

function selRects() {
  const s = state.sel;
  if (!s || !s.words) return [];
  const a = Math.min(s.a, s.b), b = Math.max(s.a, s.b);
  const lines = new Map();
  for (let k = a; k <= b; k++) {
    const w = s.words[k];
    const key = w[6] !== undefined ? `${w[5]}:${w[6]}` : w[5];  // на сканах — по ячейкам, без пустых промежутков
    const r = lines.get(key);
    if (!r) lines.set(key, [...w.slice(0, 4)]);
    else { r[0] = Math.min(r[0], w[0]); r[1] = Math.min(r[1], w[1]); r[2] = Math.max(r[2], w[2]); r[3] = Math.max(r[3], w[3]); }
  }
  return [...lines.values()];
}
function selText() {
  const s = state.sel;
  if (!s || !s.words) return "";
  const a = Math.min(s.a, s.b), b = Math.max(s.a, s.b);
  let out = "", line = null, frag;
  for (let k = a; k <= b; k++) {
    const w = s.words[k];
    if (line !== null) out += w[5] !== line ? "\n" : w[6] !== undefined && w[6] !== frag ? "\t" : " ";
    frag = w[6];
    out += w[4];
    line = w[5];
  }
  return out;
}
function drawSel() {
  $$(".tsel").forEach((e) => e.remove());
  const s = state.sel;
  if (!s) return;
  const layer = layerOf(s.page);
  if (!layer) return;
  selRects().forEach((r) => layer.appendChild(box("tsel", r, state.zoom, 1)));
}
function showSelPop(x, y) {
  const p = $("#selPop");
  p.innerHTML = `<button data-sp="copy">Копировать</button><button data-sp="highlight">Выделить</button>
    <button data-sp="underline">Подчеркнуть</button><button data-sp="strike">Зачеркнуть</button><button data-sp="note">Комментарий</button>`;
  p.classList.add("show");
  const r = p.getBoundingClientRect();
  p.style.left = Math.max(4, Math.min(innerWidth - r.width - 4, x - r.width / 2)) + "px";
  p.style.top = Math.max(4, y - r.height - 10) + "px";
}
$("#selPop").addEventListener("mousedown", (e) => e.preventDefault());
$("#selPop").addEventListener("click", async (e) => {
  const b = e.target.closest("[data-sp]");
  if (!b || !state.sel) return;
  const k = b.dataset.sp;
  if (k === "copy") return copySel();
  const page = state.sel.page, rects = selRects(), text = selText();
  if (k === "note") {
    const f = await dialog(`<h3>Комментарий к тексту</h3><p class="dim">«${esc(text.slice(0, 120))}»</p>
      <textarea class="in" name="t" style="width:100%;height:90px" required></textarea>`, { ok: "Добавить" });
    if (!f) return;
    clearSel();
    return commit("annot", { page, type: "highlight", rects, color: "#f5d742", text: f.t.value, author: drawVals().author }, page);
  }
  clearSel();
  const color = k === "highlight" ? "#f5d742" : k === "underline" ? "#1b7fe6" : "#e0262f";
  await commit("annot", { page, type: k, rects, color, author: drawVals().author }, page);
});
async function copySel() {
  const t = selText();
  if (!t) return;
  syncDomSel();
  let ok = false;
  try { ok = document.execCommand("copy"); } catch { ok = false; }  // сработает обработчик «copy» выше
  if (ok) return;
  try { await navigator.clipboard.writeText(t); }
  catch { return toast("Не удалось скопировать: нет доступа к буферу обмена", true); }
  $("#selPop").classList.remove("show");
  toast(`Скопировано: ${t.length > 60 ? t.slice(0, 60) + "…" : t}`);
}
async function selectAllText() {
  if (!state.doc) return;
  if (!TEXT_TOOLS.has(state.tool)) setTool("select");
  const i = curPage();
  const res = await getText(i);
  if (!res.words.length) return toast("На странице нет текста", true);
  state.sel = { page: i, words: res.words, a: 0, b: res.words.length - 1 };
  drawSel();
  syncDomSel();
}

async function startTextSel(e, layer) {
  const i = pageOf(layer);
  const [x, y] = layerPoint(e, layer).map((v, k) => (k < 2 ? v / state.zoom : v));
  clearSel();
  let res;
  try { res = await getText(i); } catch (err) { return toast(err.message, true); }
  const words = res.words;
  const a = words.length ? nearestWord(words, x, y, true) : -1;
  const tool = state.tool;
  let moved = false, lastE = e;
  const sx = e.clientX, sy = e.clientY;
  let rect = null;
  const sel = document.createElement("div");
  const move = (ev) => {
    lastE = ev;
    if (Math.abs(ev.clientX - sx) + Math.abs(ev.clientY - sy) > 3) moved = true;
    if (!moved) return;
    const [px, py] = layerPoint(ev, layer);
    if (a >= 0) {
      const b = nearestWord(words, px / state.zoom, py / state.zoom, false);
      state.sel = { page: i, words, a, b };
      drawSel();
    } else if (tool === "highlight") {
      // область без текста (скан без OCR, картинка) — выделяем прямоугольником
      const [x0, y0] = layerPoint(e, layer);
      rect = [Math.min(x0, px), Math.min(y0, py), Math.max(x0, px), Math.max(y0, py)];
      sel.className = "sel";
      Object.assign(sel.style, { left: rect[0] + "px", top: rect[1] + "px", width: rect[2] - rect[0] + "px", height: rect[3] - rect[1] + "px" });
      if (!sel.parentNode) layer.appendChild(sel);
    }
  };
  const up = async () => {
    window.removeEventListener("mousemove", move);
    window.removeEventListener("mouseup", up);
    sel.remove();
    if (tool === "highlight" && rect && rect[2] - rect[0] > 4) {
      return commit("annot", { page: i, type: "highlight", bbox: rect.map((v) => v / state.zoom), color: markColor("highlight"), author: drawVals().author }, i);
    }
    if (!state.sel) return;
    if (tool === "select") { syncDomSel(); showSelPop(lastE.clientX, Math.min(lastE.clientY, sy)); }
    else {
      const rects = selRects();
      clearSel();
      await commit("annot", { page: i, type: tool, rects, color: markColor(tool), author: drawVals().author }, i);
    }
  };
  window.addEventListener("mousemove", move);
  window.addEventListener("mouseup", up);
}
function markColor(t) {
  const c = $("#dColor").value;
  if (markColor.user) return c;
  return t === "highlight" ? "#f5d742" : t === "underline" ? "#1b7fe6" : "#e0262f";
}

// ---------- правка текста ----------
function cancelEdit() {
  if (state.editing) {
    state.editing.els.forEach((e) => e.remove());
    state.editing = null;
  }
  $$(".ghost-sig").forEach((e) => e.remove());
}

const FONT_CSS = {
  serif: "'Liberation Serif', 'Times New Roman', 'DejaVu Serif', serif",
  sans: "'Liberation Sans', Arial, 'DejaVu Sans', sans-serif",
  mono: "'Liberation Mono', 'Courier New', 'DejaVu Sans Mono', monospace",
};

function openEditor(layer, { left, top, width, text, sizePt, color, bold, font, onCommit, hintText }) {
  cancelEdit();
  const z = state.zoom;
  const ta = document.createElement("textarea");
  ta.className = "editor";
  ta.value = text;
  ta.spellcheck = false;
  Object.assign(ta.style, {
    left: left + "px", top: top + "px", fontSize: sizePt * z + "px", color,
    fontWeight: bold ? "700" : "400", fontFamily: FONT_CSS[font] || FONT_CSS.serif,
  });
  if (width) Object.assign(ta.style, { whiteSpace: "pre-wrap" });
  const hint = document.createElement("div");
  hint.className = "editor-hint";
  hint.textContent = hintText || "Enter — сохранить · Shift+Enter — новая строка · Esc — отмена";
  hint.style.left = left + "px";
  hint.style.top = top + "px";
  layer.append(ta, hint);
  const fit = () => {
    ta.style.height = "0";
    if (width) ta.style.width = width + "px";
    else { ta.style.width = "0"; ta.style.width = Math.max(40, ta.scrollWidth + 6) + "px"; }
    ta.style.height = ta.scrollHeight + "px";
  };
  fit();
  ta.addEventListener("input", fit);
  ta.addEventListener("keydown", async (e) => {
    e.stopPropagation();
    if (e.key === "Escape") { e.preventDefault(); cancelEdit(); }
    else if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      const v = ta.value;
      cancelEdit();
      await onCommit(v);
    }
  });
  ta.addEventListener("mousedown", (e) => e.stopPropagation());
  ta.addEventListener("dblclick", (e) => e.stopPropagation());
  state.editing = { els: [ta, hint] };
  ta.focus();
  ta.select();
}

async function commit(path, body, page) {
  const pg = page !== undefined ? $(`.page-wrap[data-page="${page}"] .page`) : null;
  try {
    pg?.classList.add("busy");
    const r = await api(`/api/${state.doc.id}/${path}`, { json: body });
    apply(r, page ?? null);
    if (r.warning) toast(r.warning + ". Сократите текст или отмените правку (Ctrl+Z).", false, 5000);
    return r;
  } catch (e) {
    toast(e.message, true);
    if (page !== undefined) refreshPage(page);
  } finally {
    pg?.classList.remove("busy");
  }
}

function editItem(i, it) {
  const layer = layerOf(i);
  const z = state.zoom;
  const font = it.kind.replace("-bold", "");
  $("#sSize").value = it.size;
  $("#sColor").value = it.color || "#000000";
  $("#sBold").checked = !!it.bold;
  $("#sFont").value = FONT_CSS[font] ? font : "serif";
  const before = styleVals();
  openEditor(layer, {
    left: it.bbox[0] * z - 3, top: it.bbox[1] * z - 3, text: it.text, sizePt: it.size,
    color: it.color || "#000", bold: it.bold, font,
    onCommit: async (v) => {
      const s = styleVals();
      const styleChanged = JSON.stringify(s) !== JSON.stringify(before);
      if (v === it.text && !styleChanged) return;
      await commit("edit", {
        page: i, bbox: it.bbox, origin: it.origin, pdfOrigin: it.pdfOrigin, text: v, words: styleChanged ? null : it.words, wrapped: !!it.wrapped,
        size: s.size, bold: s.bold, font: s.font === font && it.font !== "ocr" ? it.font : s.font,
        color: it.color || s.color !== before.color ? s.color : null,
      }, i);
    },
  });
}

async function editAt(e, layer) {
  const i = pageOf(layer);
  const [x, y] = layerPoint(e, layer).map((v, k) => (k < 2 ? v / state.zoom : v));
  const lp = layer.closest(".page");
  if (state.doc.pages[i].scan) lp.classList.add("busy");
  let res;
  try { res = await getLines(i); } catch (err) { return toast(err.message, true); } finally { lp.classList.remove("busy"); }
  // ближайший фрагмент: короткие числа в ячейках («1», «5») занимают пару пикселей — попасть точно трудно
  const reach = Math.max(3, 10 / state.zoom);
  let it = null, best = Infinity;
  for (const c of res.items) {
    const dx = Math.max(c.bbox[0] - x, 0, x - c.bbox[2]);
    const dy = Math.max(c.bbox[1] - y, 0, y - c.bbox[3]);
    const d = Math.hypot(dx, dy * 1.5);
    if (d < best) { best = d; it = c; }
  }
  if (it && best <= reach) { clearSel(); editItem(i, it); }
}

function layerPoint(e, layer) {
  const r = layer.getBoundingClientRect();
  return [e.clientX - r.left, e.clientY - r.top, r];
}

function addTextAt(e, layer) {
  const i = pageOf(layer);
  const [x, y] = layerPoint(e, layer);
  const s = styleVals();
  openEditor(layer, {
    left: x, top: y, text: "", sizePt: s.size, color: s.color, bold: s.bold, font: s.font,
    onCommit: async (v) => {
      if (!v.trim()) return;
      await commit("insert", { page: i, x: x / state.zoom, y: y / state.zoom, text: v, ...styleVals() }, i);
    },
  });
}

// ---------- рисование и фигуры ----------
function dragRect(e, layer, done, { cls = "sel", minSize = 3 } = {}) {
  const [x0, y0, r] = layerPoint(e, layer);
  const sel = document.createElement("div");
  sel.className = cls;
  layer.appendChild(sel);
  let bx = null;
  const move = (ev) => {
    const x1 = Math.min(Math.max(ev.clientX - r.left, 0), r.width), y1 = Math.min(Math.max(ev.clientY - r.top, 0), r.height);
    bx = [Math.min(x0, x1), Math.min(y0, y1), Math.max(x0, x1), Math.max(y0, y1)];
    Object.assign(sel.style, { left: bx[0] + "px", top: bx[1] + "px", width: bx[2] - bx[0] + "px", height: bx[3] - bx[1] + "px" });
  };
  const up = () => {
    window.removeEventListener("mousemove", move);
    window.removeEventListener("mouseup", up);
    sel.remove();
    if (bx && bx[2] - bx[0] >= minSize && bx[3] - bx[1] >= minSize) done(bx.map((v) => v / state.zoom));
    else done(null, [x0 / state.zoom, y0 / state.zoom]);
  };
  window.addEventListener("mousemove", move);
  window.addEventListener("mouseup", up);
}

function svgOverlay(layer) {
  const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  s.setAttribute("class", "draw");
  layer.appendChild(s);
  return s;
}

function drawShape(e, layer) {
  const i = pageOf(layer);
  const t = state.tool;
  const d = drawVals();
  const z = state.zoom;
  const svg = svgOverlay(layer);
  const [x0, y0, r] = layerPoint(e, layer);
  const pts = [[x0, y0]];
  const NS = "http://www.w3.org/2000/svg";
  const el = document.createElementNS(NS, t === "ink" ? "polyline" : t === "rect" ? "rect" : t === "ellipse" ? "ellipse" : "line");
  Object.entries({ fill: "none", stroke: d.color, "stroke-width": d.width * z, "stroke-linecap": "round", "stroke-linejoin": "round" }).forEach(([k, v]) => el.setAttribute(k, v));
  svg.appendChild(el);
  let p1 = [x0, y0];
  const move = (ev) => {
    const x = Math.min(Math.max(ev.clientX - r.left, 0), r.width), y = Math.min(Math.max(ev.clientY - r.top, 0), r.height);
    p1 = [x, y];
    if (t === "ink") { pts.push([x, y]); el.setAttribute("points", pts.map((p) => p.join(",")).join(" ")); }
    else if (t === "rect") { el.setAttribute("x", Math.min(x0, x)); el.setAttribute("y", Math.min(y0, y)); el.setAttribute("width", Math.abs(x - x0)); el.setAttribute("height", Math.abs(y - y0)); }
    else if (t === "ellipse") { el.setAttribute("cx", (x0 + x) / 2); el.setAttribute("cy", (y0 + y) / 2); el.setAttribute("rx", Math.abs(x - x0) / 2); el.setAttribute("ry", Math.abs(y - y0) / 2); }
    else { el.setAttribute("x1", x0); el.setAttribute("y1", y0); el.setAttribute("x2", x); el.setAttribute("y2", y); }
  };
  const up = async () => {
    window.removeEventListener("mousemove", move);
    window.removeEventListener("mouseup", up);
    const k = (v) => v / z;
    const body = { page: i, type: t, color: d.color, width: d.width, author: d.author };
    if (t === "ink") {
      if (pts.length < 2) return svg.remove();
      body.paths = [pts.map((p) => p.map(k))];
    } else if (t === "rect" || t === "ellipse") {
      if (Math.abs(p1[0] - x0) < 4 || Math.abs(p1[1] - y0) < 4) return svg.remove();
      body.bbox = [Math.min(x0, p1[0]), Math.min(y0, p1[1]), Math.max(x0, p1[0]), Math.max(y0, p1[1])].map(k);
    } else {
      if (Math.hypot(p1[0] - x0, p1[1] - y0) < 6) return svg.remove();
      body.p1 = [x0, y0].map(k);
      body.p2 = p1.map(k);
    }
    await commit("annot", body, i);
    svg.remove();
  };
  window.addEventListener("mousemove", move);
  window.addEventListener("mouseup", up);
}

function freeTextAt(e, layer) {
  const i = pageOf(layer);
  dragRect(e, layer, (bbox, pt) => {
    const s = styleVals();
    if (!bbox) bbox = [pt[0], pt[1], pt[0] + 200, pt[1] + s.size * 2.4];
    const z = state.zoom;
    const frame = box("ftbox", bbox);
    layer.appendChild(frame);
    openEditor(layer, {
      left: bbox[0] * z, top: bbox[1] * z, width: (bbox[2] - bbox[0]) * z, text: "", sizePt: s.size, color: s.color, bold: s.bold, font: s.font,
      onCommit: async (v) => {
        frame.remove();
        if (!v.trim()) return;
        const lines = v.split("\n").length;
        const st = styleVals();
        const h = Math.max(bbox[3] - bbox[1], lines * st.size * 1.35 + 6);
        await commit("annot", { page: i, type: "freetext", bbox: [bbox[0], bbox[1], bbox[2], bbox[1] + h], text: v, size: st.size, color: st.color, font: st.font, border: true, author: drawVals().author }, i);
      },
    });
    state.editing.els.push(frame);
  }, { cls: "ftbox", minSize: 12 });
}

// ---------- комментарии ----------
function notePopup(layer, x, y, html, wire) {
  cancelEdit();
  const pop = document.createElement("div");
  pop.className = "note-pop";
  pop.style.left = Math.max(0, Math.min(x, layer.clientWidth - 250)) + "px";
  pop.style.top = y + 8 + "px";
  pop.innerHTML = html;
  ["mousedown", "dblclick", "click"].forEach((ev) => pop.addEventListener(ev, (e) => e.stopPropagation()));
  layer.appendChild(pop);
  state.editing = { els: [pop] };
  wire(pop);
}

function addNote(e, layer) {
  const i = pageOf(layer);
  const [x, y] = layerPoint(e, layer);
  notePopup(layer, x, y, `<div class="who">${esc(drawVals().author)}</div><textarea class="in" placeholder="Текст заметки"></textarea>
    <div class="r"><button class="btn ghost" data-c="no">Отмена</button><button class="btn primary" data-c="ok">Добавить</button></div>`, (pop) => {
    const ta = $("textarea", pop);
    ta.focus();
    const ok = async () => {
      const text = ta.value.trim();
      cancelEdit();
      if (text) await commit("annot", { page: i, type: "note", x: x / state.zoom, y: y / state.zoom, text, color: $("#dColor").value, author: drawVals().author }, i);
    };
    $('[data-c="ok"]', pop).onclick = ok;
    $('[data-c="no"]', pop).onclick = cancelEdit;
    ta.addEventListener("keydown", (ev) => {
      ev.stopPropagation();
      if (ev.key === "Escape") cancelEdit();
      if (ev.key === "Enter" && (ev.ctrlKey || ev.metaKey)) ok();
    });
  });
}

async function selectAnnot(sel, { popup = false } = {}) {
  state.annSel = sel;
  $$(".ann.on").forEach((e) => e.classList.remove("on"));
  $$(".cm.on").forEach((e) => e.classList.remove("on"));
  if (!sel) return;
  const el = $(`.page-wrap[data-page="${sel.page}"] .ann[data-xref="${sel.xref}"]`);
  el?.classList.add("on");
  $(`.cm[data-xref="${sel.xref}"][data-page="${sel.page}"]`)?.classList.add("on");
  if (popup && el) {
    const a = (await getAnnots(sel.page)).find((a) => a.xref === sel.xref);
    if (!a) return;
    const layer = layerOf(sel.page);
    const editable = ["Text", "FreeText", "Highlight", "Underline", "StrikeOut", "Squiggly", "Square", "Circle", "Ink", "Line", "Stamp"].includes(a.type);
    notePopup(layer, parseFloat(el.style.left), parseFloat(el.style.top) + parseFloat(el.style.height), `
      <div class="who">${esc(a.label)} · ${esc(a.author || "—")}</div>
      ${editable ? `<textarea class="in" placeholder="Текст комментария">${esc(a.text)}</textarea>` : ""}
      <div class="r"><button class="btn ghost" data-c="del">Удалить</button><button class="btn ghost" data-c="no">Закрыть</button>${editable ? '<button class="btn primary" data-c="ok">Сохранить</button>' : ""}</div>`, (pop) => {
      $('[data-c="no"]', pop).onclick = cancelEdit;
      $('[data-c="del"]', pop).onclick = () => { cancelEdit(); deleteAnnot(sel.page, sel.xref); };
      const ok = $('[data-c="ok"]', pop);
      if (ok) ok.onclick = async () => {
        const v = $("textarea", pop).value;
        cancelEdit();
        if (v !== a.text) await commit("annot-update", { page: sel.page, xref: sel.xref, text: v }, sel.page);
      };
      $("textarea", pop)?.addEventListener("keydown", (ev) => { ev.stopPropagation(); if (ev.key === "Escape") cancelEdit(); });
    });
  }
}

async function deleteAnnot(page, xref) {
  state.annSel = null;
  await commit("annot-delete", { page, xref }, page);
}

function annotMouseDown(e, el) {
  const layer = el.closest(".layer");
  const i = pageOf(layer);
  const xref = +el.dataset.xref;
  const sel = { page: i, xref };
  const already = state.annSel && state.annSel.page === i && state.annSel.xref === xref;
  selectAnnot(sel);
  const sx = e.clientX, sy = e.clientY;
  const l0 = parseFloat(el.style.left), t0 = parseFloat(el.style.top);
  let moved = false;
  const move = (ev) => {
    const dx = ev.clientX - sx, dy = ev.clientY - sy;
    if (Math.abs(dx) + Math.abs(dy) > 4) moved = true;
    if (moved) { el.style.left = l0 + dx + "px"; el.style.top = t0 + dy + "px"; }
  };
  const up = async (ev) => {
    window.removeEventListener("mousemove", move);
    window.removeEventListener("mouseup", up);
    if (moved) {
      const a = (await getAnnots(i)).find((a) => a.xref === xref);
      if (a && ["Highlight", "Underline", "StrikeOut", "Squiggly"].includes(a.type)) {
        el.style.left = l0 + "px"; el.style.top = t0 + "px";
        return toast("Выделение текста привязано к тексту — его не двигают. Удалите и выделите заново.");
      }
      await commit("annot-update", { page: i, xref, dx: (ev.clientX - sx) / state.zoom, dy: (ev.clientY - sy) / state.zoom }, i);
      state.annSel = sel;
    } else if (already || e.detail >= 2) {
      selectAnnot(sel, { popup: true });
    } else {
      const a = (await getAnnots(i)).find((a) => a.xref === xref);
      if (a && a.type === "Text") selectAnnot(sel, { popup: true });
    }
  };
  window.addEventListener("mousemove", move);
  window.addEventListener("mouseup", up);
}

async function refreshCommentCount() {
  if (!state.doc) return ($("#cmtCount").textContent = "");
  try {
    const all = await cached("allannots", 0, `/api/${state.doc.id}/annots`);
    $("#cmtCount").textContent = all.length || "";
  } catch { /* ignore */ }
}

// ---------- размещение подписи / штампа / картинки ----------
function placeAt(e, layer) {
  const pl = state.place;
  if (!pl) return;
  const i = pageOf(layer);
  const [x, y] = layerPoint(e, layer);
  const z = state.zoom, w = pl.w, h = w / pl.aspect;
  const bbox = [x / z - w / 2, y / z - h / 2, x / z + w / 2, y / z + h / 2];
  const req = pl.kind === "stamp"
    ? commit("annot", { page: i, type: "stamp", bbox, png: pl.url, author: drawVals().author }, i)
    : commit("image", { page: i, bbox, png: pl.url }, i);
  // один щелчок — одна подпись/штамп/картинка: иначе, пока страница перерисовывается,
  // повторные щелчки ставят лишние копии. Ещё одну — снова через инструмент.
  $(".ghost-sig")?.remove();
  setTool("select");
  req.then((r) => r && toast({ image: "Изображение вставлено.", sign: "Подпись поставлена.", stamp: "Штамп поставлен." }[pl.kind] || "Готово.", false, 2500));
}
function moveGhost(e) {
  if (state.tool !== "place" || !state.place) return;
  const layer = e.target.closest(".layer");
  let g = $(".ghost-sig");
  if (!layer) return g && g.remove();
  if (!g || g.parentNode !== layer) {
    g && g.remove();
    g = document.createElement("img");
    g.className = "ghost-sig";
    g.src = state.place.url;
    layer.appendChild(g);
  }
  const [x, y] = layerPoint(e, layer);
  const w = state.place.w * state.zoom;
  const h = w / state.place.aspect;
  Object.assign(g.style, { width: w + "px", height: h + "px", left: x - w / 2 + "px", top: y - h / 2 + "px" });
}

async function imageFile(file) {
  if (!file) return;
  const url = await new Promise((res) => { const fr = new FileReader(); fr.onload = () => res(fr.result); fr.readAsDataURL(file); });
  const img = new Image();
  img.src = url;
  await img.decode();
  // JPEG/WebP пересохраняем в PNG через canvas (сервер ждёт PNG/JPEG)
  let data = url;
  if (!/^data:image\/(png|jpeg)/.test(url)) {
    const c = document.createElement("canvas");
    c.width = img.width; c.height = img.height;
    c.getContext("2d").drawImage(img, 0, 0);
    data = c.toDataURL("image/png");
  }
  const w = Math.min(img.width * 0.75, 300);
  setPlaceMode({ kind: "image", url: data, w, aspect: img.width / img.height }, "Щёлкните по странице, куда вставить изображение.");
}

// ---------- обработка мыши на страницах ----------
const pages = $("#pages");
pages.addEventListener("mousedown", (e) => {
  if (!state.doc || e.button !== 0) return;
  if (e.target.closest(".editor, .note-pop, .fld")) return;
  const layer = e.target.closest(".layer");
  if (!layer) { cancelEdit(); clearSel(); return; }
  const i = pageOf(layer);
  const ann = e.target.closest(".ann");
  const lnk = e.target.closest(".lnk");
  $("#selPop").classList.remove("show");
  if (state.editing) cancelEdit();
  switch (state.tool) {
    case "select":
      if (ann) { e.preventDefault(); clearSel(); return annotMouseDown(e, ann); }
      if (lnk) { e.preventDefault(); return followLink(lnk); }
      selectAnnot(null);
      e.preventDefault();
      startTextSel(e, layer);
      break;
    case "hand":
      if (ann) { e.preventDefault(); return annotMouseDown(e, ann); }
      if (lnk) { e.preventDefault(); return followLink(lnk); }
      break;
    case "note":
      e.preventDefault();
      if (ann) return annotMouseDown(e, ann);
      addNote(e, layer);
      break;
    case "highlight": case "underline": case "strike":
      e.preventDefault(); startTextSel(e, layer); break;
    case "edittext": if (!e.target.closest(".span")) clearSel(); break;
    case "addtext": e.preventDefault(); addTextAt(e, layer); break;
    case "freetext": e.preventDefault(); freeTextAt(e, layer); break;
    case "ink": case "rect": case "ellipse": case "line": case "arrow": e.preventDefault(); drawShape(e, layer); break;
    case "place": e.preventDefault(); placeAt(e, layer); break;
    case "erase": e.preventDefault(); dragRect(e, layer, (bbox) => bbox && commit("erase", { page: i, bbox }, i)); break;
    case "redact": e.preventDefault(); dragRect(e, layer, (bbox) => bbox && commit("redact", { page: i, bbox }, i)); break;
  }
});
pages.addEventListener("dblclick", (e) => {
  if (e.target.closest(".editor, .note-pop, .fld, .ann")) return;
  const span = e.target.closest(".span");
  if (span && state.tool === "edittext") { e.preventDefault(); return editSpan(span); }
  const layer = e.target.closest(".layer");
  if (layer && state.tool === "edittext") { e.preventDefault(); return editMissed(e, layer); }
  if (layer && state.tool === "select") { e.preventDefault(); clearSel(); editAt(e, layer); }
});
// строка скана, которую распознавание страницы пропустило: распознаём только её по месту щелчка
async function editMissed(e, layer) {
  const i = pageOf(layer);
  if (!state.doc.pages[i].scan) return;
  const [x, y] = layerPoint(e, layer);
  const pg = layer.closest(".page"), doc = state.doc;
  pg.classList.add("busy");
  let r;
  try {
    r = await api(`/api/${doc.id}/ocr-at`, { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ page: i, x: x / state.zoom, y: y / state.zoom }) });
  } catch (err) { return toast(err.message, true); } finally { pg.classList.remove("busy"); }
  if (state.doc !== doc) return;
  if (!r.item) return toast("Здесь не нашлось текста для правки.");
  delete state.cache[`words:${i}:${state.ver}`];
  await drawLayer(i);
  editItem(i, r.item);
}
async function editSpan(span) {
  const i = pageOf(span);
  const res = await getLines(i);
  editItem(i, res.items[+span.dataset.k]);
}
pages.addEventListener("mousemove", moveGhost);

async function followLink(el) {
  if (el.dataset.goto !== "") return goPage(+el.dataset.goto);
  const uri = el.dataset.uri;
  if (uri && (await askYes("Открыть ссылку в браузере?", uri, "Открыть"))) window.open(uri, "_blank", "noopener");
}

// рука: перетаскивание страницы
$("#viewer").addEventListener("mousedown", (e) => {
  if (state.tool !== "hand" || e.button !== 0 || e.target.closest(".ann, .lnk, .fld, .note-pop")) return;
  const v = $("#viewer"), sx = e.clientX, sy = e.clientY, l = v.scrollLeft, t = v.scrollTop;
  document.body.classList.add("panning");
  e.preventDefault();
  const move = (ev) => { v.scrollLeft = l - (ev.clientX - sx); v.scrollTop = t - (ev.clientY - sy); };
  const up = () => { document.body.classList.remove("panning"); window.removeEventListener("mousemove", move); window.removeEventListener("mouseup", up); };
  window.addEventListener("mousemove", move);
  window.addEventListener("mouseup", up);
});
// Ctrl + колесо — масштаб
$("#viewer").addEventListener("wheel", (e) => {
  if (!e.ctrlKey || !state.doc) return;
  e.preventDefault();
  setZoom(state.zoom * (e.deltaY < 0 ? 1.1 : 1 / 1.1));
}, { passive: false });

// ---------- систематизация страниц ----------
function renderGrid() {
  cancelEdit();
  updateChrome();
  const n = state.doc.pages.length;
  const sel = [...state.orgSel].filter((p) => p < n);
  state.orgSel = new Set(sel);
  const k = sel.length;
  $("#orgBar").innerHTML = `
    <button class="btn ghost" data-org="rotl" ${k ? "" : "disabled"} title="Повернуть выбранные влево">⟲ Влево</button>
    <button class="btn ghost" data-org="rotr" ${k ? "" : "disabled"} title="Повернуть выбранные вправо">⟳ Вправо</button>
    <button class="btn ghost" data-org="del" ${k && k < n ? "" : "disabled"}>Удалить</button>
    <button class="btn ghost" data-org="extract" ${k ? "" : "disabled"}>Извлечь в PDF…</button>
    <button class="btn ghost" data-org="insert">Вставить из файла…</button>
    <button class="btn ghost" data-org="blank">Пустая страница</button>
    <button class="btn ghost" data-org="split">Разделить…</button>
    <span class="cnt">${k ? `Выбрано: ${k} из ${n}` : `Страниц: ${n}`} · <a href="#" data-org="all" style="color:var(--logo)">выбрать все</a></span>`;
  const dpr = window.devicePixelRatio || 1;
  $("#grid").innerHTML = state.doc.pages.map((p, i) => {
    const z = Math.min(150 / p.w, 190 / p.h) * dpr;
    return `<div class="thumb${state.orgSel.has(i) ? " sel" : ""}" data-page="${i}">
      <div class="tp"><img src="/api/${state.doc.id}/page/${i}.png?zoom=${z.toFixed(3)}&v=${state.ver}" alt=""></div>
      <div class="n">${i + 1}${p.scan ? " · скан" : ""}</div>
      <div class="ops">
        <button class="ib" data-op="rotate" data-a="-90" title="Повернуть влево">⟲</button>
        <button class="ib" data-op="rotate" data-a="90" title="Повернуть вправо">⟳</button>
        <button class="ib" data-op="blank" title="Вставить пустую страницу после">＋</button>
        <button class="ib" data-op="open" title="Открыть страницу">↗</button>
        <button class="ib" data-op="delete" title="Удалить" ${n === 1 ? "disabled" : ""}>✕</button>
      </div></div>`;
  }).join("") + `<button class="grid-add" data-tool="merge"><span style="font-size:28px">＋</span>Добавить PDF в конец</button>`;
}

let dragFrom = null; // для перетаскивания файлов в окно: идёт ли перестановка страниц
const grid = $("#grid");
let suppressClick = false;
grid.addEventListener("mousedown", (e) => {
  const t = e.target.closest(".thumb");
  if (!t || e.button !== 0 || e.target.closest("[data-op]")) return;
  e.preventDefault();
  const from = +t.dataset.page, sx = e.clientX, sy = e.clientY;
  let ghost = null, target = null;
  const move = (ev) => {
    if (!ghost && Math.hypot(ev.clientX - sx, ev.clientY - sy) < 8) return;
    if (!ghost) {
      dragFrom = from;
      t.classList.add("dragging");
      ghost = $("img", t).cloneNode();
      Object.assign(ghost.style, { position: "fixed", pointerEvents: "none", zIndex: 99, width: "90px", maxHeight: "120px", opacity: ".85", boxShadow: "0 6px 20px rgba(0,0,0,.6)" });
      document.body.appendChild(ghost);
    }
    ghost.style.left = ev.clientX + 8 + "px";
    ghost.style.top = ev.clientY + 8 + "px";
    $$(".thumb").forEach((x) => x.classList.remove("drop-before", "drop-after"));
    const over = document.elementFromPoint(ev.clientX, ev.clientY)?.closest(".thumb");
    target = null;
    if (over) {
      const r = over.getBoundingClientRect();
      const before = ev.clientX < r.left + r.width / 2;
      over.classList.add(before ? "drop-before" : "drop-after");
      target = +over.dataset.page + (before ? 0 : 1);
    }
  };
  const up = async () => {
    window.removeEventListener("mousemove", move);
    window.removeEventListener("mouseup", up);
    $$(".thumb").forEach((x) => x.classList.remove("dragging", "drop-before", "drop-after"));
    if (!ghost) return;
    ghost.remove();
    dragFrom = null;
    suppressClick = true;
    setTimeout(() => (suppressClick = false), 50);
    if (target === null) return;
    const order = state.doc.pages.map((_, i) => i);
    order.splice(from, 1);
    let to = target > from ? target - 1 : target;
    order.splice(to, 0, from);
    if (order.every((v, i) => v === i)) return;
    state.orgSel = new Set([to]);
    try { apply(await api(`/api/${state.doc.id}/reorder`, { json: { order } })); toast(`Страница ${from + 1} перемещена на место ${to + 1}`); } catch (err) { toast(err.message, true); }
  };
  window.addEventListener("mousemove", move);
  window.addEventListener("mouseup", up);
});
grid.addEventListener("click", async (e) => {
  if (suppressClick) return;
  const b = e.target.closest("[data-op]");
  const th = e.target.closest(".thumb");
  if (!b) {
    if (!th) return;
    const i = +th.dataset.page;
    if (e.shiftKey && state.orgAnchor !== null) {
      const [a, c] = [Math.min(state.orgAnchor, i), Math.max(state.orgAnchor, i)];
      if (!e.ctrlKey) state.orgSel.clear();
      for (let p = a; p <= c; p++) state.orgSel.add(p);
    } else if (e.ctrlKey || e.metaKey) {
      state.orgSel.has(i) ? state.orgSel.delete(i) : state.orgSel.add(i);
      state.orgAnchor = i;
    } else {
      state.orgSel = new Set([i]);
      state.orgAnchor = i;
    }
    return renderGrid();
  }
  const i = +th.dataset.page;
  const op = b.dataset.op;
  if (op === "open") {
    setTool("select");
    setTimeout(() => goPage(i), 60);
    return;
  }
  if (op === "delete" && !(await askYes(`Удалить страницу ${i + 1}?`, "Отменить можно через Ctrl+Z.", "Удалить"))) return;
  try { apply(await api(`/api/${state.doc.id}/page-op`, { json: { op, page: i, angle: +(b.dataset.a || 90) } })); } catch (err) { toast(err.message, true); }
});
grid.addEventListener("dblclick", (e) => {
  const th = e.target.closest(".thumb");
  if (th && !e.target.closest("[data-op]")) { const i = +th.dataset.page; setTool("select"); setTimeout(() => goPage(i), 60); }
});
$("#orgBar").addEventListener("click", async (e) => {
  const b = e.target.closest("[data-org]");
  if (!b || b.disabled) return;
  e.preventDefault();
  const pages = [...state.orgSel].sort((a, b) => a - b);
  const op = b.dataset.org;
  try {
    if (op === "all") { state.orgSel = new Set(state.doc.pages.map((_, i) => i)); return renderGrid(); }
    if (op === "rotl" || op === "rotr") return apply(await api(`/api/${state.doc.id}/page-op`, { json: { op: "rotate", pages, angle: op === "rotl" ? -90 : 90 } }));
    if (op === "del") {
      if (!(await askYes(`Удалить страниц: ${pages.length}?`, "Отменить можно через Ctrl+Z.", "Удалить"))) return;
      state.orgSel.clear();
      return apply(await api(`/api/${state.doc.id}/page-op`, { json: { op: "delete", pages } }));
    }
    if (op === "blank") return apply(await api(`/api/${state.doc.id}/page-op`, { json: { op: "blank", pages: pages.length ? [pages[pages.length - 1]] : [state.doc.pages.length - 1] } }));
    if (op === "insert") { $("#fInsert").dataset.after = pages.length ? pages[pages.length - 1] : state.doc.pages.length - 1; return $("#fInsert").click(); }
    if (op === "split") return splitDlg();
    if (op === "extract") {
      const blob = await (await api(`/api/${state.doc.id}/extract`, { json: { pages } })).blob();
      const stem = state.doc.name.replace(/\.pdf$/i, "");
      const r = await saveBlobAs(blob, `${stem}-стр-${pages.map((p) => p + 1).join(",").slice(0, 40)}.pdf`);
      toast("Сохранено: " + r.name);
    }
  } catch (err) {
    if (err.name !== "AbortError") toast(err.message, true);
  }
});

// ---------- правая панель ----------
function openPanel(name) {
  if (name && name === state.panel && document.body.classList.contains("rp-open") && name !== "search") name = "";
  state.panel = name;
  if (name && state.doc && innerWidth < 1250) document.body.classList.add("side-hidden");
  document.body.classList.toggle("rp-open", !!name && !!state.doc);
  $$("#rail button").forEach((b) => b.classList.toggle("active", b.dataset.act === "panel:" + name));
  if (name && state.doc) renderPanel();
  refit();
}
function refit() {
  if (!state.doc) return;
  requestAnimationFrame(() => {
    if (state.zoomMode === "fit" && Math.abs(fitZoom() - state.zoom) > 0.01) setZoom(fitZoom(), "fit");
    else if (state.zoomMode === "page" && Math.abs(pageZoom() - state.zoom) > 0.01) setZoom(pageZoom(), "page");
  });
}

async function renderPanel() {
  const p = state.panel, body = $("#rpBody");
  const titles = { search: "Поиск", thumbs: "Миниатюры", bookmarks: "Закладки", comments: "Комментарии", props: "Свойства документа" };
  $("#rpTitle").textContent = titles[p] || "";
  if (!state.doc) return;
  if (p === "search") {
    if (!$("#sq")) {
      body.innerHTML = `<input type="text" id="sq" placeholder="Найти в документе" autocomplete="off">
        <div class="rp-sub" id="sInfo">Введите слово и нажмите Enter</div><div id="sRes"></div>`;
      $("#sq").addEventListener("keydown", (e) => {
        e.stopPropagation();
        if (e.key === "Enter") { e.shiftKey ? stepHit(-1) : $("#sq").value.trim() === state.search.q && !state.search.stale ? stepHit(1) : runSearch($("#sq").value); }
        if (e.key === "Escape") { $("#sq").blur(); }
      });
    }
    $("#sq").value = state.search.q;
    $("#sq").focus();
    $("#sq").select();
    renderHits();
  } else if (p === "thumbs") {
    const dpr = window.devicePixelRatio || 1;
    body.innerHTML = `<div class="thumbs">${state.doc.pages.map((pg, i) => {
      const z = Math.min(150 / pg.w, 190 / pg.h) * dpr;
      return `<div class="th${i === curPage() ? " on" : ""}" data-page="${i}"><img loading="lazy" src="/api/${state.doc.id}/page/${i}.png?zoom=${z.toFixed(3)}&v=${state.ver}" alt=""><span>${i + 1}</span></div>`;
    }).join("")}</div>`;
  } else if (p === "bookmarks") {
    const toc = await api(`/api/${state.doc.id}/toc`);
    body.innerHTML = `<button class="btn ghost" id="bmAdd" style="width:100%">＋ Закладка на текущую страницу</button>
      <div class="rp-sub">${toc.length ? "Щёлкните, чтобы перейти. Двойной щелчок — переименовать." : "В документе нет закладок."}</div>
      ${toc.map(([lvl, t, pg], k) => `<div class="bm" data-k="${k}" style="padding-left:${6 + (lvl - 1) * 14}px">
        <span class="t" title="${esc(t)}">${esc(t)}</span><span class="p">${pg}</span><button class="del" data-k="${k}" title="Удалить">✕</button></div>`).join("")}`;
    body._toc = toc;
  } else if (p === "comments") {
    const all = await cached("allannots", 0, `/api/${state.doc.id}/annots`);
    let last = -1;
    body.innerHTML = `<label class="rp-sub" style="display:block">Ваше имя для комментариев</label>
      <input type="text" id="authorIn" value="${esc(state.author)}" placeholder="S.B.STUDIO">
      <div class="rp-sub">${all.length ? `Комментариев: ${all.length}` : "Комментариев нет. Выберите «Заметку», «Выделить маркером» или другой инструмент слева и щёлкните по странице."}</div>
      ${all.map((a) => {
        const head = a.page !== last ? `<div class="pgroup">Страница ${a.page + 1}</div>` : "";
        last = a.page;
        return head + `<div class="cm" data-page="${a.page}" data-xref="${a.xref}">
          <div class="h"><span class="dot" style="background:${esc(a.color)}"></span>${esc(a.label)}<span class="a">${esc(a.author || "")}</span></div>
          <div class="b">${esc(a.text)}</div>
          <div class="ops"><button data-cm="go">Показать</button><button data-cm="edit">Изменить</button><button data-cm="del">Удалить</button></div></div>`;
      }).join("")}`;
    $("#authorIn").addEventListener("change", (e) => { state.author = e.target.value.trim(); localStorage.setItem("pdfstudio.author", state.author); });
    $("#authorIn").addEventListener("keydown", (e) => e.stopPropagation());
  } else if (p === "props") {
    const m = await api(`/api/${state.doc.id}/meta`);
    body.innerHTML = `<table class="props">
      <tr><td>Файл</td><td>${esc(state.doc.name)}</td></tr>
      <tr><td>Размер</td><td>${fmtMB(m.size)}</td></tr>
      <tr><td>Страниц</td><td>${m.pages}${m.scans ? ` (сканов: ${m.scans})` : ""}</td></tr>
      <tr><td>Формат листа</td><td>${esc(m.pageSize)}</td></tr>
      <tr><td>Версия</td><td>${esc(m.format)}</td></tr>
      <tr><td>Создан в</td><td>${esc(m.creator || "—")}</td></tr>
      <tr><td>PDF-движок</td><td>${esc(m.producer || "—")}</td></tr>
      <tr><td>Поля форм</td><td>${m.fields}</td></tr>
      <tr><td>Комментарии</td><td>${m.annots}</td></tr></table>
      <form class="props-form" id="metaForm">
        <label>Название</label><input type="text" name="title" value="${esc(m.title)}">
        <label>Автор</label><input type="text" name="author" value="${esc(m.author)}">
        <label>Тема</label><input type="text" name="subject" value="${esc(m.subject)}">
        <label>Ключевые слова</label><input type="text" name="keywords" value="${esc(m.keywords)}">
        <button class="btn primary" type="submit">Применить</button></form>`;
    $("#metaForm").addEventListener("keydown", (e) => e.stopPropagation());
    $("#metaForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const f = e.target;
      try {
        apply(await api(`/api/${state.doc.id}/meta`, { json: { title: f.title.value, author: f.author.value, subject: f.subject.value, keywords: f.keywords.value } }));
        toast("Свойства изменены. Сохраните файл.");
      } catch (err) { toast(err.message, true); }
    });
  }
}

$("#rpBody").addEventListener("click", async (e) => {
  const th = e.target.closest(".th");
  if (th) return goPage(+th.dataset.page);
  const res = e.target.closest(".res");
  if (res) { state.search.cur = +res.dataset.k; return showHit(); }
  if (e.target.id === "bmAdd") return addBookmark();
  const del = e.target.closest(".bm .del");
  if (del) {
    const toc = $("#rpBody")._toc.slice();
    toc.splice(+del.dataset.k, 1);
    return saveToc(toc);
  }
  const bm = e.target.closest(".bm");
  if (bm) return goPage($("#rpBody")._toc[+bm.dataset.k][2] - 1);
  const cm = e.target.closest(".cm");
  if (cm) {
    const page = +cm.dataset.page, xref = +cm.dataset.xref;
    const act = e.target.closest("[data-cm]")?.dataset.cm;
    if (act === "del") return deleteAnnot(page, xref);
    if (!["select", "hand", "note"].includes(state.tool)) setTool("select");
    const a = (await cached("allannots", 0, `/api/${state.doc.id}/annots`)).find((x) => x.page === page && x.xref === xref);
    goPage(page, a && a.bbox);
    await drawLayer(page);
    selectAnnot({ page, xref }, { popup: act === "edit" });
  }
});
$("#rpBody").addEventListener("dblclick", async (e) => {
  const bm = e.target.closest(".bm");
  if (!bm) return;
  const toc = $("#rpBody")._toc.slice();
  const k = +bm.dataset.k;
  const name = await askText("Переименовать закладку", toc[k][1]);
  if (!name) return;
  toc[k] = [toc[k][0], name.trim(), toc[k][2]];
  saveToc(toc);
});
async function askText(title, value = "", label = "Название") {
  const f = await dialog(`<h3>${esc(title)}</h3><div class="row"><label>${esc(label)}</label><input type="text" name="v" value="${esc(value)}" required></div>`, {
    onOpen: (form) => { form.v.focus(); form.v.select(); form.v.addEventListener("keydown", (e) => e.stopPropagation()); },
  });
  return f ? f.v.value.trim() : null;
}
async function addBookmark() {
  const pg = curPage() + 1;
  const name = await askText("Новая закладка", `Страница ${pg}`);
  if (!name) return;
  const toc = ($("#rpBody")._toc || []).slice();
  let k = toc.findIndex((t) => t[2] > pg);
  if (k < 0) k = toc.length;
  toc.splice(k, 0, [k > 0 ? Math.min(toc[k - 1][0], 1) : 1, name.trim(), pg]);
  saveToc(toc);
}
async function saveToc(toc) {
  // уровни должны идти без пропусков: первый — 1, каждый следующий не глубже предыдущего + 1
  let prev = 0;
  toc = toc.map(([l, t, p]) => { const lvl = Math.max(1, Math.min(l, prev + 1)); prev = lvl; return [lvl, t, p]; });
  try { apply(await api(`/api/${state.doc.id}/toc`, { json: { toc } })); renderPanel(); } catch (e) { toast(e.message, true); }
}

// ---------- поиск ----------
async function runSearch(q) {
  q = q.trim();
  state.search = { q, hits: [], cur: -1 };
  if (!q) { renderHits(); redrawHits(); return; }
  $("#sInfo").textContent = state.doc.pages.some((p) => p.scan) ? "Ищу… (сканы распознаются, это может занять время)" : "Ищу…";
  try {
    const hits = await api(`/api/${state.doc.id}/search?q=${encodeURIComponent(q)}`);
    state.search = { q, hits, cur: hits.length ? 0 : -1 };
    renderHits();
    redrawHits();
    if (hits.length) showHit();
  } catch (e) { toast(e.message, true); }
}
function renderHits() {
  const s = state.search;
  if (!$("#sRes")) return;
  $("#sInfo").textContent = !s.q ? "Введите слово и нажмите Enter" : s.hits.length ? `Найдено: ${s.hits.length}. Enter — следующее, Shift+Enter — предыдущее.` : "Ничего не найдено";
  $("#sRes").innerHTML = s.hits.slice(0, 300).map((h, k) =>
    `<div class="res${k === s.cur ? " on" : ""}" data-k="${k}"><div class="pg">Страница ${h.page + 1}</div>${markHits(h.context, s.q)}</div>`).join("");
}
// Найденное ищем в исходном тексте и экранируем каждый кусок отдельно. Если подсвечивать уже
// экранированный текст, запрос «lt» или «amp» попадает внутрь &lt; и &amp; и ломает их.
function markHits(text, q) {
  if (!q) return esc(text);
  const re = new RegExp("(" + q.replace(/[.*+?^${}()|[\]\\]/g, "\\$&") + ")", "ig");
  return String(text ?? "").split(re).map((part, i) => i % 2 ? `<mark>${esc(part)}</mark>` : esc(part)).join("");
}
function redrawHits() { $$(".page-wrap").forEach((w) => { if (w.dataset.ver) drawLayer(+w.dataset.page); }); }
function stepHit(d) {
  const s = state.search;
  if (!s.hits.length) return;
  s.cur = (s.cur + d + s.hits.length) % s.hits.length;
  showHit();
}
function showHit() {
  const s = state.search;
  const h = s.hits[s.cur];
  if (!h) return;
  goPage(h.page, h.rect);
  $$(".hit.cur").forEach((e) => e.classList.remove("cur"));
  redrawHits();
  $$(".res").forEach((r) => r.classList.toggle("on", +r.dataset.k === s.cur));
  $(`.res[data-k="${s.cur}"]`)?.scrollIntoView({ block: "nearest" });
}

// ---------- диалоги инструментов ----------
function parsePages(s, n) {
  s = s.trim().toLowerCase();
  if (!s || s === "все") return null;
  const out = new Set();
  for (const part of s.split(/[,;\s]+/)) {
    const m = part.match(/^(\d+)(?:-(\d+))?$/);
    if (!m) throw new Error("Страницы: напишите, например, 1-3,5");
    const a = +m[1], b = m[2] ? +m[2] : a;
    for (let p = Math.min(a, b); p <= Math.max(a, b); p++) if (p >= 1 && p <= n) out.add(p - 1);
  }
  return [...out];
}

async function watermarkDlg() {
  const f = await dialog(`<h3>Водяной знак</h3>
    <div class="row"><label>Текст</label><input type="text" name="t" value="КОПИЯ" required></div>
    <div class="row"><label>Размер, pt</label><input type="number" name="s" value="0" min="0" max="400" style="width:80px"><span class="dim">0 — подобрать</span></div>
    <div class="row"><label>Прозрачность</label><input type="range" name="o" min="5" max="100" value="15"><span id="wmO">15%</span></div>
    <div class="row"><label>Угол</label><input type="number" name="a" value="45" min="-180" max="180" style="width:80px">°</div>
    <div class="row"><label>Цвет</label><input type="color" name="c" value="#888888"></div>
    <div class="row"><label>Страницы</label><input type="text" name="p" placeholder="все (или 1-3,5)"></div>`, {
    ok: "Наложить",
    onOpen: (form) => form.o.addEventListener("input", () => ($("#wmO").textContent = form.o.value + "%")),
    validate: (form) => { try { parsePages(form.p.value, state.doc.pages.length); } catch (e) { return e.message; } },
  });
  if (!f) return;
  try {
    apply(await api(`/api/${state.doc.id}/watermark`, { json: {
      text: f.t.value, size: +f.s.value, opacity: f.o.value / 100, angle: +f.a.value, color: f.c.value,
      pages: parsePages(f.p.value, state.doc.pages.length),
    } }));
    toast("Водяной знак наложен");
  } catch (e) { toast(e.message, true); }
}

async function compressDlg() {
  const f = await dialog(`<h3>Сжатие PDF</h3>
    <p>Большие картинки внутри файла пережимаются, лишнее удаляется. Текст не меняется.</p>
    <div class="row"><label>Степень</label><select name="l">
      <option value="low">Слабое — лучшее качество (200 dpi)</option>
      <option value="medium" selected>Среднее — для почты (150 dpi)</option>
      <option value="high">Сильное — минимальный размер (100 dpi)</option></select></div>`, { ok: "Сжать" });
  if (!f) return;
  try {
    toast("Сжимаю…", false, 60000);
    const r = await api(`/api/${state.doc.id}/compress`, { json: { level: f.l.value } });
    apply(r);
    const pct = Math.round((1 - r.after / r.before) * 100);
    toast(`Размер: ${fmtMB(r.before)} → ${fmtMB(r.after)}${pct > 0 ? ` (−${pct}%)` : ""}. Сохраните файл.`, false, 6000);
  } catch (e) { toast(e.message, true); }
}

async function protectDlg() {
  const f = await dialog(`<h3>Защита паролем</h3>
    <p>Будет сохранена копия, которую можно открыть только по паролю (шифрование AES-256).</p>
    <div class="row"><label>Пароль</label><input type="password" name="p1" autocomplete="new-password" required></div>
    <div class="row"><label>Ещё раз</label><input type="password" name="p2" autocomplete="new-password" required></div>`, {
    ok: "Сохранить с паролем",
    validate: (form) => {
      if (form.p1.value.length < 4) return "Пароль — не короче 4 символов";
      if (form.p1.value !== form.p2.value) return "Пароли не совпадают";
    },
  });
  if (!f) return;
  const stem = state.doc.name.replace(/\.pdf$/i, "");
  await saveAs({ password: f.p1.value, suggested: stem + "-защищён.pdf" });
}

async function splitDlg() {
  const n = state.doc.pages.length;
  const f = await dialog(`<h3>Разделить PDF</h3>
    <p>Документ будет разбит на отдельные файлы (архив zip). Сейчас страниц: ${n}.</p>
    <div class="row"><label>Страниц в файле</label><input type="number" name="e" value="1" min="1" max="${n}" style="width:90px"></div>`, { ok: "Разделить" });
  if (!f) return;
  try {
    const blob = await (await api(`/api/${state.doc.id}/split`, { json: { every: +f.e.value || 1 } })).blob();
    download(blob, state.doc.name.replace(/\.pdf$/i, "") + "-части.zip");
    toast("Архив с частями скачан");
  } catch (e) { toast(e.message, true); }
}

// подпись
async function signDlg() {
  const f = await dialog(`<h3>Подпись</h3>
    <p>Распишитесь мышью в белом поле или загрузите картинку с подписью.</p>
    <canvas id="sigPad" width="460" height="170"></canvas>
    <div class="row"><button type="button" class="btn ghost" id="sigClear">Очистить</button>
      <button type="button" class="btn ghost" id="sigLoad">Загрузить картинку…</button>
      <label style="width:auto;margin-left:auto">Цвет</label><input type="color" id="sigColor" value="#1a2a8a"></div>
    <div class="row"><label>Ширина на листе</label><input type="range" name="w" min="40" max="300" value="130"><span id="sigW">130 pt</span></div>`, {
    ok: "Поставить на страницу",
    onOpen: (form) => wireSigPad(form),
    validate: () => (sigPad.empty ? "Распишитесь или загрузите картинку" : null),
  });
  if (!f) return;
  const url = trimCanvas(sigPad.canvas);
  const img = new Image();
  img.src = url;
  await img.decode();
  setPlaceMode({ kind: "sign", url, w: +f.w.value, aspect: img.width / img.height }, "Щёлкните по странице, куда поставить подпись. Esc — отмена.");
}

const sigPad = { canvas: null, empty: true };
function wireSigPad(form) {
  const c = $("#sigPad");
  const ctx = c.getContext("2d");
  sigPad.canvas = c;
  sigPad.empty = true;
  let drawing = false;
  const pos = (e) => { const r = c.getBoundingClientRect(); return [(e.clientX - r.left) * c.width / r.width, (e.clientY - r.top) * c.height / r.height]; };
  c.onpointerdown = (e) => {
    drawing = true; c.setPointerCapture(e.pointerId);
    ctx.strokeStyle = $("#sigColor").value; ctx.lineWidth = 2.6; ctx.lineCap = ctx.lineJoin = "round";
    ctx.beginPath(); ctx.moveTo(...pos(e)); sigPad.empty = false;
  };
  c.onpointermove = (e) => { if (drawing) { ctx.lineTo(...pos(e)); ctx.stroke(); } };
  c.onpointerup = () => (drawing = false);
  $("#sigClear").onclick = () => { ctx.clearRect(0, 0, c.width, c.height); sigPad.empty = true; };
  $("#sigLoad").onclick = () => $("#fSigImg").click();
  $("#fSigImg").onchange = async (e) => {
    const file = e.target.files[0];
    e.target.value = "";
    if (!file) return;
    const img = new Image();
    img.src = URL.createObjectURL(file);
    await img.decode();
    ctx.clearRect(0, 0, c.width, c.height);
    const k = Math.min(c.width / img.width, c.height / img.height);
    ctx.drawImage(img, (c.width - img.width * k) / 2, (c.height - img.height * k) / 2, img.width * k, img.height * k);
    const d = ctx.getImageData(0, 0, c.width, c.height);
    for (let p = 0; p < d.data.length; p += 4) if (d.data[p] > 225 && d.data[p + 1] > 225 && d.data[p + 2] > 225) d.data[p + 3] = 0;
    ctx.putImageData(d, 0, 0);
    sigPad.empty = false;
  };
  form.w.addEventListener("input", () => ($("#sigW").textContent = form.w.value + " pt"));
}

function trimCanvas(c) {
  const ctx = c.getContext("2d");
  const d = ctx.getImageData(0, 0, c.width, c.height).data;
  let x0 = c.width, y0 = c.height, x1 = 0, y1 = 0;
  for (let y = 0; y < c.height; y++) for (let x = 0; x < c.width; x++) {
    if (d[(y * c.width + x) * 4 + 3] > 10) { x0 = Math.min(x0, x); y0 = Math.min(y0, y); x1 = Math.max(x1, x); y1 = Math.max(y1, y); }
  }
  if (x1 <= x0) return c.toDataURL("image/png");
  const pad = 4, w = x1 - x0 + 1 + pad * 2, h = y1 - y0 + 1 + pad * 2;
  const t = document.createElement("canvas");
  t.width = w * 2; t.height = h * 2;
  const tc = t.getContext("2d");
  tc.imageSmoothingQuality = "high";
  tc.drawImage(c, x0 - pad, y0 - pad, w, h, 0, 0, w * 2, h * 2);
  return t.toDataURL("image/png");
}

// штамп
const STAMPS = [
  ["УТВЕРЖДЕНО", "#1f7a3a"], ["СОГЛАСОВАНО", "#1b5fbf"], ["КОПИЯ ВЕРНА", "#1b5fbf"], ["ОПЛАЧЕНО", "#1f7a3a"],
  ["ПОЛУЧЕНО", "#1b5fbf"], ["ОТКЛОНЕНО", "#c4232f"], ["ЧЕРНОВИК", "#c4232f"], ["КОНФИДЕНЦИАЛЬНО", "#c4232f"],
];
function makeStamp(text, color, sub) {
  const c = document.createElement("canvas");
  const ctx = c.getContext("2d");
  const fs = 44, pad = 22;
  ctx.font = `700 ${fs}px 'Liberation Sans', Arial, sans-serif`;
  const tw = ctx.measureText(text).width;
  ctx.font = `600 22px 'Liberation Sans', Arial, sans-serif`;
  const sw = sub ? ctx.measureText(sub).width : 0;
  c.width = Math.ceil(Math.max(tw, sw) + pad * 2);
  c.height = sub ? 112 : 84;
  ctx.strokeStyle = ctx.fillStyle = color;
  ctx.lineWidth = 5;
  const r = 14, w = c.width - 6, h = c.height - 6;
  ctx.beginPath();
  ctx.roundRect ? ctx.roundRect(3, 3, w, h, r) : ctx.rect(3, 3, w, h);
  ctx.stroke();
  ctx.lineWidth = 1.5;
  ctx.beginPath();
  ctx.roundRect ? ctx.roundRect(10, 10, w - 14, h - 14, r - 5) : ctx.rect(10, 10, w - 14, h - 14);
  ctx.stroke();
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.font = `700 ${fs}px 'Liberation Sans', Arial, sans-serif`;
  ctx.fillText(text, c.width / 2, sub ? 46 : c.height / 2 + 2);
  if (sub) { ctx.font = `600 22px 'Liberation Sans', Arial, sans-serif`; ctx.fillText(sub, c.width / 2, 84); }
  return c.toDataURL("image/png");
}
async function stampDlg() {
  const today = new Date().toLocaleDateString("ru-RU");
  let pick = 0;
  const f = await dialog(`<h3>Штамп</h3>
    <div class="stamp-grid" id="stGrid"></div>
    <div class="row"><label>Свой текст</label><input type="text" name="t" placeholder="например, К ОПЛАТЕ"></div>
    <div class="row"><label>Цвет</label><input type="color" name="c" value="#c4232f"></div>
    <div class="row"><label>Вторая строка</label><select name="d"><option value="date">Дата: ${today}</option><option value="">Нет</option><option value="author">Имя и дата</option></select></div>
    <div class="row"><label>Ширина на листе</label><input type="range" name="w" min="60" max="300" value="150"><span id="stW">150 pt</span></div>`, {
    ok: "Поставить на страницу", wide: true,
    onOpen: (form) => {
      const g = $("#stGrid");
      g.innerHTML = STAMPS.map(([t, c], k) => `<button type="button" data-k="${k}" class="${k === 0 ? "on" : ""}"><img src="${makeStamp(t, c)}" alt="${t}"></button>`).join("");
      g.onclick = (e) => { const b = e.target.closest("button"); if (!b) return; pick = +b.dataset.k; $$("button", g).forEach((x) => x.classList.toggle("on", x === b)); form.t.value = ""; };
      form.w.addEventListener("input", () => ($("#stW").textContent = form.w.value + " pt"));
      form.t.addEventListener("keydown", (e) => e.stopPropagation());
    },
  });
  if (!f) return;
  const custom = f.t.value.trim();
  const [text, color] = custom ? [custom.toUpperCase(), f.c.value] : STAMPS[pick];
  const sub = f.d.value === "date" ? today : f.d.value === "author" ? `${state.author || "S.B.STUDIO"}, ${today}` : "";
  const url = makeStamp(text, color, sub);
  const img = new Image();
  img.src = url;
  await img.decode();
  setPlaceMode({ kind: "stamp", url, w: +f.w.value, aspect: img.width / img.height }, "Щёлкните по странице, куда поставить штамп. Esc — отмена.");
}

function keysDlg() {
  dialog(`<h3>Горячие клавиши</h3><table>
    <tr><td>Ctrl+O / Ctrl+S / Ctrl+Shift+S</td><td>Открыть / сохранить / сохранить как</td></tr>
    <tr><td>Ctrl+P</td><td>Печать</td></tr><tr><td>Ctrl+F</td><td>Поиск</td></tr>
    <tr><td>Ctrl+Z / Ctrl+Y</td><td>Отменить / повторить</td></tr>
    <tr><td>Ctrl+C / Ctrl+A</td><td>Копировать выделенный текст / выделить всё на странице</td></tr>
    <tr><td>Ctrl+= / Ctrl+− / колесо с Ctrl</td><td>Масштаб</td></tr>
    <tr><td>Ctrl+0 / Ctrl+1 / Ctrl+2</td><td>Страница целиком / 100% / по ширине</td></tr>
    <tr><td>PgUp / PgDn, Home / End</td><td>Предыдущая / следующая, первая / последняя страница</td></tr>
    <tr><td>V / H</td><td>Выделение текста / рука</td></tr>
    <tr><td>E / T / R</td><td>Править текст / добавить текст / стереть область</td></tr>
    <tr><td>Delete</td><td>Удалить выбранный комментарий</td></tr>
    <tr><td>Esc</td><td>Отмена, снять выделение</td></tr></table>`, { ok: "Закрыть", cancel: null });
}
function aboutDlg() {
  dialog(`<h3>S.B.STUDIO</h3><p>Локальный редактор PDF. Файлы не покидают компьютер: всё обрабатывается программой на этом же компьютере.</p>
    <p>Просмотр, поиск, копирование текста, правка текста (в том числе на сканах), комментарии и рисование, формы, подпись и штампы, страницы, объединение и разделение, водяной знак, пароль, сжатие, распознавание текста, Office → PDF.</p>
    <p class="dim">Распознавание сканов: ${state.doc ? (state.doc.ocr ? "включено" : "нужен Tesseract") : "—"}</p>`, { ok: "Закрыть", cancel: null });
}

// ---------- масштаб, отмена ----------
function setZoom(z, mode = null) {
  if (!state.doc) return;
  const v = $("#viewer");
  const cp = curPage();
  const w = $(`.page-wrap[data-page="${cp}"]`);
  const within = w ? (v.scrollTop - w.offsetTop) / state.zoom : 0;
  state.zoomMode = mode || "custom";
  state.zoom = Math.min(4, Math.max(0.25, Math.round(z * 100) / 100));
  state.ver++;
  state.cache = {};
  renderAll();
  const w2 = $(`.page-wrap[data-page="${cp}"]`);
  if (w2) v.scrollTop = w2.offsetTop + within * state.zoom;
}
$("#zoomSel").addEventListener("change", (e) => {
  const v = e.target.value;
  if (v === "fit") setZoom(fitZoom(), "fit");
  else if (v === "page") setZoom(pageZoom(), "page");
  else if (v !== "custom") setZoom(+v);
});

async function undoRedo(kind) {
  if (!state.doc) return;
  cancelEdit();
  try { apply(await api(`/api/${state.doc.id}/${kind}`, { method: "POST" })); } catch (e) { toast(e.message, true); }
}

// после выбора шрифта/размера/цвета фокус возвращаем документу — иначе клавиши уходят в поле
$("#ctxbar").addEventListener("change", (e) => { if (e.target.matches("select, input[type=checkbox], input[type=color]")) e.target.blur(); });
if (/Mac/.test(navigator.platform)) {
  $$('#ctxbar [data-act="undo"]').forEach((b) => (b.title = "Отменить (⌘Z или Ctrl+Z)"));
  $$('#ctxbar [data-act="redo"]').forEach((b) => (b.title = "Повторить (⇧⌘Z, ⌘Y или Ctrl+Y)"));
}

// ---------- меню, кнопки, клавиши ----------
const ACTS = {
  open: openDialog, save, saveAs: () => saveAs(), print: printDoc, close: closeDoc,
  undo: () => undoRedo("undo"), redo: () => undoRedo("redo"),
  copy: copySel, selectAll: selectAllText, find: () => openPanel("search"),
  zoomIn: () => setZoom(state.zoom * 1.15), zoomOut: () => setZoom(state.zoom / 1.15),
  zoomFit: () => setZoom(fitZoom(), "fit"), zoomPage: () => setZoom(pageZoom(), "page"), zoom100: () => setZoom(1),
  prevPage: () => goPage(curPage() - 1), nextPage: () => goPage(curPage() + 1),
  props: () => openPanel("props"),
  spread: () => { document.body.classList.toggle("spread"); localStorage.setItem("spread", document.body.classList.contains("spread") ? "1" : ""); if (state.doc) setZoom(state.zoomMode === "page" ? pageZoom() : fitZoom(), state.zoomMode === "page" ? "page" : "fit"); },
  sidebar: () => { document.body.classList.toggle("side-hidden"); refit(); }, keys: keysDlg, about: aboutDlg,
  logs: () => DESK()?.open_log_folder(),
};

function closeMenus() { $$(".menu.open").forEach((m) => m.classList.remove("open")); }
$("#menubar").addEventListener("click", (e) => {
  const head = e.target.closest(".menu > span");
  if (head) {
    const m = head.parentNode, was = m.classList.contains("open");
    closeMenus();
    if (!was) m.classList.add("open");
  }
});
$("#menubar").addEventListener("mouseover", (e) => {
  const m = e.target.closest(".menu");
  if (m && $(".menu.open") && !m.classList.contains("open")) { closeMenus(); m.classList.add("open"); }
});
document.addEventListener("mousedown", (e) => {
  if (!e.target.closest("#menubar")) closeMenus();
  if (!e.target.closest("#selPop, .layer")) $("#selPop").classList.remove("show");
});

document.addEventListener("click", (e) => {
  const b = e.target.closest("button[data-act], button[data-tool], button[data-tab]");
  if (!b || b.disabled || b.closest("#rpBody")) return;
  if (b.closest(".drop")) closeMenus();
  const act = b.dataset.act;
  if (act && act.startsWith("panel:")) openPanel(act.slice(6));
  else if (act) ACTS[act]?.();
  else if (b.dataset.tool) useTool(b.dataset.tool);
  else if (b.dataset.tab) { state.tab = b.dataset.tab; renderToolList(); }
});

// цвета для рисования
$("#swatches").innerHTML = SWATCHES.map((c) => `<button class="sw" data-c="${c}" style="background:${c}" title="${c}"></button>`).join("");
$("#swatches").addEventListener("click", (e) => {
  const b = e.target.closest(".sw");
  if (!b) return;
  $("#dColor").value = b.dataset.c;
  markColor.user = true;
  $$(".sw").forEach((s) => s.classList.toggle("on", s === b));
});
$("#dColor").addEventListener("input", () => { markColor.user = true; $$(".sw").forEach((s) => s.classList.remove("on")); });

$("#fOpen").addEventListener("change", async (e) => {
  const files = [...e.target.files];
  e.target.value = "";
  for (const f of files) await openFile(f);
});
$("#docTabs").addEventListener("mousedown", (e) => {
  const tab = e.target.closest(".dtab[data-id]");
  if (!tab) return;
  if (e.button === 1) { e.preventDefault(); return closeTab(tab.dataset.id); }  // колесо мыши — закрыть
  if (e.button === 0 && !e.target.closest("[data-close]")) switchTab(tab.dataset.id);
});
$("#docTabs").addEventListener("click", (e) => {
  const x = e.target.closest("[data-close]");
  if (x) { e.stopPropagation(); closeTab(x.dataset.close); }
});
$("#fMerge").addEventListener("change", (e) => { mergeFiles([...e.target.files]); e.target.value = ""; });
$("#fInsert").addEventListener("change", (e) => { mergeFiles([...e.target.files], +e.target.dataset.after); e.target.value = ""; });
$("#fOffice").addEventListener("change", async (e) => { const fs = [...e.target.files]; e.target.value = ""; for (const f of fs) await officeFile(f); });
$("#fImgs").addEventListener("change", (e) => { imagesToPdf([...e.target.files]); e.target.value = ""; });
if (localStorage.getItem("spread")) document.body.classList.add("spread");
$("#fImg").addEventListener("change", (e) => { imageFile(e.target.files[0]); e.target.value = ""; });

document.addEventListener("keydown", (e) => {
  if ($("#dlg").open) return;
  const k = e.key.toLowerCase(), mod = e.ctrlKey || e.metaKey;
  // поля оформления сверху (шрифт, размер, «Ж», цвет) не должны «съедать» Ctrl+Z / Ctrl+Y и другие клавиши
  const inField = e.target.matches?.("input, textarea, select") && !e.target.closest?.("#ctxbar");
  if (mod && (k === "o" || k === "щ")) { e.preventDefault(); return openDialog(); }
  if (mod && (k === "s" || k === "ы")) { e.preventDefault(); return e.shiftKey ? saveAs() : save(); }
  if (!state.doc) return;
  if (mod && (k === "p" || k === "з")) { e.preventDefault(); return printDoc(); }
  if (mod && (k === "f" || k === "а")) { e.preventDefault(); return openPanel("search"); }
  if (mod && (k === "d" || k === "в")) { e.preventDefault(); return openPanel("props"); }
  if (mod && (k === "w" || k === "ц")) { e.preventDefault(); return closeDoc(); }
  if (e.ctrlKey && k === "tab") { e.preventDefault(); return nextTab(e.shiftKey ? -1 : 1); }
  if (mod && k === "pagedown") { e.preventDefault(); return nextTab(1); }
  if (mod && k === "pageup") { e.preventDefault(); return nextTab(-1); }
  if (mod && (k === "=" || k === "+")) { e.preventDefault(); return ACTS.zoomIn(); }
  if (mod && k === "-") { e.preventDefault(); return ACTS.zoomOut(); }
  if (mod && k === "0") { e.preventDefault(); return ACTS.zoomPage(); }
  if (mod && k === "1") { e.preventDefault(); return ACTS.zoom100(); }
  if (mod && k === "2") { e.preventDefault(); return ACTS.zoomFit(); }
  if (k === "f3") { e.preventDefault(); return stepHit(e.shiftKey ? -1 : 1); }
  if (inField) return;
  if (mod && (k === "c" || k === "с") && state.sel) { syncDomSel(); return; }  // дальше — системное «копировать»
  if (mod && (k === "a" || k === "ф")) { e.preventDefault(); return selectAllText(); }
  if (mod && (k === "z" || k === "я")) { e.preventDefault(); return undoRedo(e.shiftKey ? "redo" : "undo"); }
  if (mod && (k === "y" || k === "н")) { e.preventDefault(); return undoRedo("redo"); }
  if (mod || e.altKey) return;
  if (k === "pagedown") { e.preventDefault(); return goPage(curPage() + 1); }
  if (k === "pageup") { e.preventDefault(); return goPage(curPage() - 1); }
  if (k === "home") { e.preventDefault(); return goPage(0); }
  if (k === "end") { e.preventDefault(); return goPage(state.doc.pages.length - 1); }
  if ((k === "delete" || k === "backspace") && state.annSel) { e.preventDefault(); return deleteAnnot(state.annSel.page, state.annSel.xref); }
  if (k === "escape") {
    cancelEdit(); clearSel(); selectAnnot(null);
    if (state.search.hits.length && state.panel !== "search") { state.search = { q: "", hits: [], cur: -1 }; redrawHits(); }
    if (state.tool === "place") setTool("select");
    return;
  }
  const map = { v: "select", м: "select", h: "hand", р: "hand", e: "edittext", у: "edittext", t: "addtext", е: "addtext", r: "erase", к: "erase" };
  if (map[k]) setTool(map[k]);
});

// перетаскивание файлов в окно
const viewer = $("#viewer");
viewer.addEventListener("dragover", (e) => { if (dragFrom === null && e.dataTransfer.types.includes("Files")) { e.preventDefault(); viewer.classList.add("drag"); } });
viewer.addEventListener("dragleave", () => viewer.classList.remove("drag"));
viewer.addEventListener("drop", async (e) => {
  if (dragFrom !== null || !e.dataTransfer.files.length) return;
  e.preventDefault();
  viewer.classList.remove("drag");
  const files = [...e.dataTransfer.files];
  const pdfs = files.filter((f) => /pdf$/i.test(f.type) || /\.pdf$/i.test(f.name));
  const office = files.filter((f) => OFFICE_RE.test(f.name));
  const img = files.find((f) => /^image\//.test(f.type));
  if (!pdfs.length && office.length) { for (const f of office) await (f.pywebviewFullPath ? openPath(f.pywebviewFullPath) : officeFile(f)); return; }
  if (!pdfs.length && img && state.doc) return imageFile(img);
  if (!pdfs.length && img) return imagesToPdf(files.filter((f) => /^image\//.test(f.type)));
  if (!pdfs.length) return toast("Это не PDF", true);
  const openAll = async () => { for (const f of pdfs) await (f.pywebviewFullPath ? openPath(f.pywebviewFullPath) : openFile(f)); };
  if (!state.doc) return openAll();
  if (await askYes("Что сделать с файлом?", pdfs.map((f) => f.name).join(", "), "Добавить в конец документа", "Открыть во вкладках")) mergeFiles(pdfs);
  else openAll();
});

window.addEventListener("beforeunload", (e) => { if (anyDirty()) e.preventDefault(); });
let resizeTm;
window.addEventListener("resize", () => {
  clearTimeout(resizeTm);
  resizeTm = setTimeout(() => {
    if (state.doc && state.zoomMode === "fit") setZoom(fitZoom(), "fit");
    else if (state.doc && state.zoomMode === "page") setZoom(pageZoom(), "page");
  }, 250);
});

renderToolList();
setTool("select");
updateChrome();

// Файл, переданный приложению при запуске («Открыть с помощью S.B.STUDIO», двойной щелчок по PDF)
(async () => {
  const id = new URLSearchParams(location.search).get("doc");
  if (id) {
    history.replaceState(null, "", "/");
    try { loadDoc(await api(`/api/${id}/info`)); } catch (e) { toast(e.message, true); }
  }
  // настольная версия: автосохранение черновика и восстановление после сбоя
  let env = {};
  try { env = await (await fetch("/api/env")).json(); } catch (e) { return; }
  if (!env.desktop) return;
  document.body.classList.add("desktop");
  setInterval(() => fetch("/api/autosave", { method: "POST" }).catch(() => {}), 60000);
  if (!id && env.recovery && env.recovery.length) offerRecovery(env.recovery);
})();

async function offerRecovery(items) {
  const when = (t) => new Date(t * 1000).toLocaleString("ru-RU", { day: "numeric", month: "long", hour: "2-digit", minute: "2-digit" });
  const f = await dialog(`<h3>Восстановление документов</h3>
    <p>Программа была закрыта аварийно. Остались несохранённые изменения:</p>
    <select name="key" size="${Math.min(items.length, 6)}" style="width:100%">
      ${items.map((r, i) => `<option value="${esc(r.key)}"${i ? "" : " selected"}>${esc(r.name)} — ${when(r.time)}</option>`).join("")}
    </select>
    <p class="muted">Восстановленный документ нужно сохранить («Сохранить» или «Сохранить как»).</p>
    <label><input type="checkbox" name="drop"> Не восстанавливать, удалить черновики</label>`,
    { ok: "Продолжить", cancel: "Позже" });
  if (!f) return;
  if (f.drop.checked) {
    for (const r of items) await api("/api/recover", { json: { key: r.key, discard: true } }).catch(() => {});
    toast("Черновики удалены");
    return;
  }
  try {
    loadDoc(await api("/api/recover", { json: { key: f.key.value } }));
    setDirty(true);
    toast("Документ восстановлен — сохраните его");
  } catch (e) { toast(e.message, true); }
}
