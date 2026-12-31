"use strict";
// 所有學生內容一律用 textContent／文字節點輸出，不用 innerHTML。
let token = document.querySelector('meta[name="token"]').content;
const $ = (s) => document.querySelector(s);
// overview=全部作業的摘要；view=目前作業；table=整體檢視資料；work=目前作品
const S = { picks: {}, focused: "", focusQ: null, editing: false, mode: "all", table: null, open: "", limit: 40,
  page: "grade", batch: "", overview: null, view: null, code: "", work: null, rubrics: [], edits: null,
  stamp: "", workKey: "", pageNo: 0, loading: false };
// 「先不看機器人分數」：預設關，依作業記住
S.hide = false;
const blindKey = () => `blind:${S.batch}`;
const seenKey = (code) => `seen:${S.batch}:${code}`;
const covered = (w) => S.hide && w.has_work && !w.confirmed && w.teacher_total === null;
const onlySaved = (w) => w.only_saved || (w.problems || []).some((p) => p.startsWith("只有存檔"));
const WORKSHEETS = ["g5-L05-fri", "g5-L05", "g5-L06"];
const EXAMPLE = "跟 Claude 說：幫我評 502 班的查證報告";
// 切換動態在 motion-ui.js；沒載到就全部略過
const UI = window.MotionUI || new Proxy({}, { get: () => () => undefined });

function h(tag, props, ...kids) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else if (k === "class") node.className = v;
    else if (k === "style") for (const [name, val] of Object.entries(v)) node.style.setProperty(name, val);  // CSP 不准 style 屬性
    else if (k === "value" || k === "checked" || k === "disabled" || k === "open") node[k] = v;
    else node.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat(Infinity)) {
    if (kid === null || kid === undefined || kid === false || kid === "") continue;
    node.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  return node;
}

const SVG = "http://www.w3.org/2000/svg";
function icon(name, cls) {
  const svg = document.createElementNS(SVG, "svg");
  svg.setAttribute("class", cls || "ico");
  svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS(SVG, "use");
  use.setAttribute("href", "#i-" + name);
  svg.append(use);
  return svg;
}

// 圖示自己就是資訊時，給它名稱和滑鼠提示
function labelled(svg, text) {
  const title = document.createElementNS(SVG, "title");
  title.textContent = text;
  svg.append(title);
  svg.removeAttribute("aria-hidden");
  return svg;
}

const sign = (cls) => h("p", { class: "sign" + (cls ? " " + cls : "") }, "made by 資訊老師黃博胤");
const qs = (o) => new URLSearchParams(o).toString();

// 程式內部的用詞換成老師看得懂的
const WORDS = [[/批次/g, "作業"], [/規準/g, "評分標準"], [/Firebase/gi, "學習單資料庫"], [/原始分/g, "加總"], [/代號/g, "編號"], [/JSON/g, "檔案"], [/權杖/g, "通行碼"]];
const plain = (t) => WORDS.reduce((s, [re, to]) => s.replace(re, to), String(t));

let sayTimer;
function say(text, isError) {
  const box = $("#msg");
  clearTimeout(sayTimer);
  box.textContent = text ? plain(text) : "";
  box.hidden = !text;
  box.className = isError ? "error" : "";
  if (text && text !== "處理中…") sayTimer = setTimeout(() => say(""), isError ? 8000 : 4000);
}

// 程式重開過、頁面過期時，自己換新的再送一次（沒儲存的改動不會掉）
async function send(path, opt, retried) {
  const res = await fetch(path, Object.assign({}, opt, { headers: Object.assign({ "X-Token": token }, opt.headers) }));
  if (res.status === 403 && !retried) {
    const page = await (await fetch("/")).text();
    token = new DOMParser().parseFromString(page, "text/html").querySelector('meta[name="token"]').content;
    return send(path, opt, true);
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || "連線失敗");
  return data;
}

const call = (path, body) => send(path, body === undefined ? {}
  : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

async function run(fn) {
  say("處理中…");
  try { say(await fn()); } catch (e) { say(e.message, true); }
}

// 按鈕動作：執行中停用，錯誤顯示在下方
function action(label, fn, props) {
  const btn = h("button", Object.assign({ type: "button", class: "btn" }, props), label);
  btn.addEventListener("click", async (e) => {
    e.stopPropagation();
    if (btn.disabled) return;
    btn.disabled = true;
    await run(fn);
    btn.disabled = false;
  });
  return btn;
}

const button = (label, onclick, props) => h("button", Object.assign({ type: "button", class: "btn", onclick }, props), label);

function ask(title, lines, okText, cancelText = "取消") {
  return new Promise((resolve) => {
    const modal = $("#modal");
    const before = document.activeElement;
    say("");
    const done = (v) => { UI.leaveDialog(modal); modal.hidden = true; modal.replaceChildren(); if (before && before.focus) before.focus(); resolve(v); };
    const ok = h("button", { class: "primary", type: "button", onclick: () => done(true) }, okText || "確定");
    modal.replaceChildren(h("div", { class: "pop", role: "dialog", "aria-modal": "true", "aria-label": title }, h("h2", null, title),
      h("div", { class: "lines" + (lines.every((l) => Array.isArray(l)) ? "" : " text") },
        lines.map((l) => h("div", null, Array.isArray(l) ? l.map((x) => h("span", null, x)) : l))),
      h("div", { class: "foot" }, cancelText ? h("button", { type: "button", class: "btn", id: "cancel", onclick: () => done(false) }, cancelText) : null, ok)));
    modal.hidden = false;
    UI.appear(modal, 0);
    UI.enter(modal.firstElementChild);
    ok.focus();
  });
}

// ---------- 使用流程 ----------

const HELP = [
  "平常要改作業、看成績：開「啟動老師介面.bat」，黑色視窗不要關。",
  "1. 名單（學期初一次）：首頁右上「學生名單」，按「匯入名單」（Excel 等檔案）或「從成績系統讀名單」。可以逐筆改，按 × 刪除。",
  "2. 請 Claude 評分：跟 Claude 說要評哪一班、哪一份作業，例如「幫我評 502 班的火山報告」。看到「交給 Claude」可以直接按：會開新對話、文字先填好，按送出才開始。",
  "3. 看結果、做決定：點班級，再選作業。標成「要你決定」的先處理，同樣原因的可以按「一起決定」。",
  "4. 評分標準：在作業頁按「評分標準」。沒問題按「確認評分標準」；要改就改完按「儲存並要求重評」，再按「交給 Claude」。",
  "5. 確認分數：核對後按「確認」。要送評分平台，從右上「⋯」選「送到評分平台」，再到教師端按「匯入」。",
  "6. 學期成績：首頁「學期成績」，點進去直接看，上面可切換「平常、定期」或「單一」。「平常、定期」分第一、二、三次評量，可加入作業或平時考、填定期分數，先填一次學校規定的平常比例。「單一」直接看或填最終成績。",
  "7. 填進成績系統：成績系統先打開「輸入階段成績」畫面，在學期成績頁按「填入成績系統」，看過「原值 → 新值」再確認。填完自己到成績系統核對，按「儲存成績」。",
  "注意：「單一成績」會蓋過系統算出的學期成績。",
  "注意：換班級或階段時，成績系統很可能就自動存檔上傳。按「填入成績系統」前和填完後，都先核對再切換。",
];
const helpButton = () => h("button", { type: "button", class: "icon-btn help-btn", title: "使用流程", "aria-label": "使用流程", onclick: () => ask("使用流程", HELP, "知道了", "") }, "？");

// 換人、換頁前自己存起來，不問
async function leave() {
  if (!dirty()) return true;
  try { await saveAll(); return true; } catch (e) { say(e.message, true); return false; }
}

const STATE_TEXT = { "待老師確認": "可以確認", "有待確認": "要你決定", "畫面待放行": "畫面要先看過", "需重評": "要重評", "待評": "還沒評", "處理中": "處理中", "未繳": "沒交" };
const stateText = (label) => STATE_TEXT[label] || plain(label);
const who = (w) => `${w.class_name} ${w.seat}號 ${w.name}`;
const kind = () => S.view && S.view.batch.kind;
const manyClasses = () => new Set(S.view.works.map((w) => w.class_name)).size > 1;

// ---------- 一屏放下 ----------

// 視窗夠大就不靠捲動：先縮列高，再分欄，最後才分頁。小視窗（高倍縮放）照舊可以捲
const oneScreen = () => window.innerWidth >= 1200 && window.innerHeight >= 600;

// n 列放進 height：回傳欄數、每欄幾列、列高
function fit(n, height, min, max, cols) {
  if (!oneScreen()) return { cols: 1, per: Math.max(1, n), rh: max };
  for (let k = 1; k <= cols; k += 1) {
    const per = Math.max(1, Math.ceil(n / k));
    const rh = Math.floor(height / per);
    if (rh >= min) return { cols: k, per, rh: Math.min(rh, max) };
  }
  return { cols, per: Math.max(1, Math.floor(height / min)), rh: min };
}

const chunk = (list, per) => Array.from({ length: Math.ceil(list.length / per) }, (_, i) => list.slice(i * per, (i + 1) * per));

// 放不下的量分頁；一頁就裝得下時不出現
const pages = {};
function paged(key, total, size, redraw, what) {
  const last = Math.max(0, Math.ceil(total / size) - 1);
  const at = Math.min(pages[key] || 0, last);
  const turn = (d) => () => { pages[key] = at + d; redraw(); };
  return { from: at * size, to: Math.min(total, (at + 1) * size),
    node: last ? h("span", { class: "pager" },
      h("button", { type: "button", class: "icon-btn", "aria-label": `上一頁${what}`, disabled: at === 0, onclick: turn(-1) }, icon("chevron-left")),
      h("span", null, `${what} ${at * size + 1}–${Math.min(total, (at + 1) * size)}／${total}`),
      h("button", { type: "button", class: "icon-btn", "aria-label": `下一頁${what}`, disabled: at === last, onclick: turn(1) }, icon("chevron-right"))) : null };
}

let resized;
window.addEventListener("resize", () => {
  clearTimeout(resized);
  resized = setTimeout(() => {
    const at = document.activeElement;
    if (S.overview && !(at && at.matches("input, textarea, select"))) render();
  }, 150);
});

// ---------- 選單 ----------

function closeMenu() {
  const box = $("#menu");
  if (!box.firstChild) return false;
  UI.leaveMenu(box.firstChild, box.firstChild.classList.contains("books") ? "top left" : "top right");
  box.replaceChildren();
  document.querySelectorAll("#toolbar .is-pressed").forEach((n) => { n.classList.remove("is-pressed"); n.setAttribute("aria-expanded", "false"); n.focus(); });
  return true;
}

function openMenu(trigger, cls, entries) {
  if (closeMenu()) return;
  const item = (e) => {
    if (e === null) return h("hr");
    if (typeof e === "string") return h("span", { class: "cap" }, e);
    return h("button", { type: "button", role: "menuitem", "aria-current": e.current ? "true" : null, 
      onclick: () => { closeMenu(); e.run(); } }, e.icon ? icon(e.icon) : null, h("span", null, e.label),
    e.review ? h("em", null, String(e.review)) : null, e.current || e.checked ? icon("check") : null);
  };
  $("#menu").replaceChildren(h("div", { class: "pop menu " + cls, role: "menu" }, entries.map(item)));
  UI.enter($("#menu").firstElementChild, cls === "books" ? "top left" : "top right");
  trigger.classList.add("is-pressed");
  trigger.setAttribute("aria-expanded", "true");
  const first = $("#menu button");
  if (first) first.focus();
}

document.addEventListener("click", (e) => {
  if (!e.target.closest("#menu") && !e.target.closest("[aria-haspopup]")) closeMenu();
  if (S.open && !e.target.closest(".td.ask")) { S.open = ""; if (S.page === "grade" && S.mode === "all") drawTable(); }
}, true);

function mainMenu(trigger) {
  const entries = [];
  if (S.view) {
    if (S.overview.platform) entries.push({ icon: "send", label: "送到評分平台", run: () => run(toPlatform) });
    entries.push({ icon: "sheet", label: "匯出成績表和回饋單", run: () => run(exportFiles) });
    entries.push(null);
    entries.push({ icon: "git-compare-arrows", label: "和我的分數比較", run: () => go("compare") });
    entries.push({ icon: "eye-off", label: "先不看機器人分數", checked: S.hide, run: () => setBlind(!S.hide) });
    entries.push({ icon: "list-checks", label: "評分標準", run: () => go("rubric") });
  }
  entries.push({ icon: "sheet", label: "加權總分", run: () => go("semester") });
  entries.push({ icon: "settings", label: "設定", run: () => go("settings") });
  openMenu(trigger, "", entries);
}

const todo = (b) => (b.counts ? b.counts.check + b.counts.ok + b.counts.wait : 0);

// 只列同一班的作業；要換班回上一層
function bookMenu(trigger, cls) {
  openMenu(trigger, "books", booksOf(cls).map((b) => ({ label: bookName(b, cls), current: b.id === S.batch, review: b.review, run: () => go("grade", b.id) })));
}

// ---------- 網址與畫面切換 ----------

const PAGES = { compare: "和我的分數比較", rubric: "評分標準", settings: "設定" };

// #/B-XXXXXX/all＝整體；#/B-XXXXXX/W-XXXXXX＝單一（停在那位學生）
function readHash() {
  const [, a = "", b = ""] = location.hash.split("/");
  if (a === "settings") return { page: "settings", batch: S.batch };
  if (a === "semester") return { page: "semester", batch: S.batch, cls: b };
  if (a === "roster") return { page: "roster", batch: "" };
  if (a === "forms") return { page: "forms", batch: "" };
  if (a === "gradebook") return { page: "gradebook", batch: "", cls: b && decodeURIComponent(b) };
  if (a === "report") return { page: "report", batch: "", cls: b && decodeURIComponent(b) };
  if (a === "class" && b) return { page: "class", batch: "", cls: decodeURIComponent(b) };
  if (!/^B-[A-Z0-9]+$/.test(a)) return { page: "home", batch: "" };
  if (PAGES[b]) return { page: b, batch: a };
  if (/^W-[A-Z0-9]+$/.test(b)) return { page: "grade", batch: a, mode: "one", code: b };
  return { page: "grade", batch: a, mode: "all", code: "" };
}

function hashOf(page, batch) {
  if (page === "settings") return "#/settings";
  if (page === "semester") return "#/semester/" + S.semClass;
  if (page === "roster") return "#/roster";
  if (page === "forms") return "#/forms";
  if (page === "gradebook") return "#/gradebook/" + encodeURIComponent(S.cls || "");
  if (page === "report") return "#/report/" + encodeURIComponent(S.cls || "");
  if (page === "class") return "#/class/" + encodeURIComponent(S.cls);
  if (page === "home" || !batch) return "#/";
  if (page !== "grade") return `#/${batch}/${page}`;
  return `#/${batch}/${S.mode === "one" && S.code ? S.code : "all"}`;
}

// 網址跟著畫面走：自動挑的用取代，老師點的才留一筆上一頁
function syncHash(push) {
  shown = hashOf(S.page, S.batch);
  if (location.hash !== shown) history[push ? "pushState" : "replaceState"](null, "", shown);
}

function go(page, batch) {
  const other = batch !== undefined && batch !== S.batch;
  const next = other && page === "grade" ? `#/${batch}/${S.mode === "all" ? "all" : ""}` : hashOf(page, batch === undefined ? S.batch : batch);
  if (location.hash === next) return route();
  location.hash = next;
  return undefined;
}

// 切換整體／單一，停在同一位學生
async function setMode(mode, code) {
  if (!(await leave())) return;
  S.edits = null;
  say("");
  const from = viewRect(code || S.code);
  const turn = (S.turn || 0) + 1;  // 整體／單一連按時，只讓最後一次畫
  S.turn = turn;
  if (code) S.code = code;
  S.work = null;
  S.entering = mode === "one";
  S.mode = mode;
  S.page = "grade";
  S.workKey = "";
  S.open = "";
  try {
    if (mode === "all") S.table = null;
    skeleton();
    if (mode === "one") UI.view(from, viewRect(), true);  // 骨架一出來就展開，不等資料
    await loadView();
    if (turn !== S.turn) return;
    if (mode === "one" && !S.view.works.some((w) => w.code === S.code)) S.code = (queue()[0] || {}).code || "";
    syncHash(true);
    await render();
    if (mode === "all") UI.view(viewRect(S.code), from, false);
  } catch (e) { say(e.message, true); }
}

// 整體檢視看的是那一列，單一檢視看的是作品區
const viewRect = (code) => UI.rect($("#main .desk") || $(`#main .tbody .tr[data-code="${CSS.escape(code || "")}"]`));

let shown = "#/";
async function route() {
  const to = readHash();
  closeMenu();
  if (location.hash !== shown && !(await leave())) {
    history.replaceState(null, "", shown);
    return;
  }
  S.edits = null;
  say("");
  const was = $("#main").className;
  const from = viewRect(S.code);
  try {
    if (to.mode) S.mode = to.mode;
    if (!S.view && to.page === "grade") skeleton();
    // 清單要幾秒：手上有就先用，資料有變時輪詢會自己更新
    if (!S.overview || (to.batch && !S.overview.batches.some((b) => b.id === to.batch))) S.overview = await call("/api/overview");
    if (to.page === "class") {
      if (!S.overview) S.overview = await call("/api/overview");
      S.cls = to.cls;
      const book = firstBook(to.cls);
      if (book) { S.mode = to.mode = "all"; Object.assign(to, { page: "grade", batch: book.id, code: "" }); } else to.page = "home";
    }
    if (["home", "roster", "forms", "report", "gradebook"].includes(to.page)) {  // 這幾頁只用清單，不讀任何一份作業
      Object.assign(S, { page: to.page, batch: "", code: "", work: null, view: null, table: null, open: "", cls: to.cls || S.cls });
      syncHash(false);
      const main = $("#main");
      if (main.dataset.page !== to.page) {  // 資料要幾秒才到：先換掉舊畫面，免得按到上一頁的卡片
        drawHeader();
        formPage(main, "", [h("p", { class: "dim", role: "status" }, "讀取中…")]);
      }
      await render();
      return;
    }
    let batch = to.batch;
    if (!batch || !S.overview.batches.some((b) => b.id === batch)) batch = defaultBatch();
    if (batch !== S.batch) {
      S.batch = batch;
      S.code = "";
      S.work = null;
      S.view = null;
      S.table = null;
      S.open = "";
      S.limit = 40;
      sessionStorage.setItem("batch", batch);
      if (to.page === "grade") skeleton();
    }
    S.page = to.page;
    if (to.page === "semester") S.semClass = to.cls || S.semClass;
    if (to.code && to.code !== S.code) { S.code = to.code; S.work = null; }
    await loadView();
    if (S.mode === "one" && !to.code && S.view) S.code = S.view.works.some((w) => w.code === S.code) ? S.code : (queue()[0] || {}).code || "";
    syncHash(false);
    await render();
    const now = $("#main").className;
    if (was === "over" && now === "single") UI.view(from, viewRect(), true);  // 上一頁／下一頁
    else if (was === "single" && now === "over") UI.view(viewRect(S.code), from, false);
    if (kind() === "video" && S.page === "grade") {  // 抓檔角色下載的影片在這裡塗抹姓名
      const r = await call("/api/process", { batch: S.batch });
      if (r.done) await reload();
    }
  } catch (e) { say(e.message, true); }
}

function defaultBatch() {
  const list = S.overview.batches;
  if (list.some((b) => b.id === S.batch)) return S.batch;
  const last = sessionStorage.getItem("batch");
  if (list.some((b) => b.id === last)) return last;
  return (list.find(todo) || list[0] || {}).id || "";
}

async function loadView() {
  S.view = S.batch ? await call("/api/batch?" + qs({ batch: S.batch })) : null;
  S.table = S.view && S.mode === "all" ? await call("/api/table?" + qs({ batch: S.batch })) : null;
  S.hide = localStorage.getItem(blindKey()) === "1";
}

// ---------- 工具列 ----------

// ---------- 班級 → 作業 ----------

const goClass = (cls) => { S.cls = cls; location.hash = cls ? "#/class/" + encodeURIComponent(cls) : "#/"; };
// 進班級先開最需要處理的那一份
const firstBook = (cls) => [...booksOf(cls)].sort((a, b) => b.review - a.review || !todo(a) - !todo(b))[0];
const classOf = (b) => (b.classes.includes(S.cls) ? S.cls : b.classes[0]);

function booksNav() {
  const current = S.overview.batches.find((b) => b.id === S.batch);
  if (!current) return null;
  const cls = classOf(current);
  const groups = new Map();
  for (const b of booksOf(cls)) {
    if (!groups.has(b.category)) groups.set(b.category, []);
    groups.get(b.category).push(b);
  }
  return h("nav", { class: "booknav", "aria-label": "作業" }, [...groups].sort((a, b) => (a[0] === "其他") - (b[0] === "其他") || a[0].localeCompare(b[0], "zh-Hant"))
    .map(([category, books]) => [h("h2", { class: "cap" }, category), books.map((b) => h("button", { type: "button", "data-batch": b.id,
      "aria-current": b.id === S.batch ? "page" : null, onclick: () => go("grade", b.id) },
    h("span", null, bookName(b, cls)), b.review ? h("em", { class: "pill", title: `${b.review} 人要你決定` }, String(b.review)) : todo(b) ? null : icon("check")))]));
}
const booksOf = (cls) => S.overview.batches.filter((b) => b.classes.includes(cls));
const bookName = (b, cls) => b.title.replace(`（${cls}）`, "");
const pill = (n) => h("em", { class: "pill" }, `${n} 人要你決定`);

// 右側欄：這個年級有哪些作業、各用哪份評分標準。設定一次，Claude 照表做
async function planDrawer(grade, gradeName) {
  const d = await call("/api/plan?" + qs({ grade }));
  const old = document.querySelector(".drawer-back");
  const at = old ? old.querySelector(".drawer").scrollTop : 0;
  if (old) old.remove();
  const shut = () => { back.remove(); document.removeEventListener("keydown", esc); };
  const esc = (e) => { if (e.key === "Escape") shut(); };
  const save = (body) => run(async () => { await call("/api/plan", Object.assign({ grade }, body)); await planDrawer(grade, gradeName); return "已儲存"; });
  const pick = (now, label) => {
    const sel = h("select", { "aria-label": label }, h("option", { value: "" }, "還沒指定"), d.rubrics.map((r) => h("option", { value: r.id }, r.title)));
    sel.value = now || "";
    return sel;
  };
  const page = paged("plan", d.rows.length, oneScreen() ? Math.max(4, Math.floor((window.innerHeight - 250) / 45)) : d.rows.length || 1,
    () => run(async () => { await planDrawer(grade, gradeName); return ""; }), "作業");
  const rows = d.rows.slice(page.from, page.to).map((r) => {
    const sel = pick(r.rubric_id, `${r.title} 的評分標準`);
    sel.addEventListener("change", () => save({ title: r.title, rubric_id: sel.value }));
    const used = d.rubrics.find((x) => x.id === r.rubric_id);
    return h("tr", null,
      h("th", { scope: "row" }, r.title),
      h("td", null, h("div", { class: "plan-pick" }, sel,
        used ? button("看標準", () => ask(used.title, used.items.map((i) => [i.title, `${i.points} 分`]), "知道了", ""), { class: "link" }) : null,
        r.batch ? button("修改標準", () => { shut(); location.hash = `#/${r.batch}/rubric`; }, { class: "link" }) : null)),
      h("td", null, r.classes.length ? `${r.classes.length} / ${d.classes.length} 班` : "還沒抓"),
      h("td", null, !r.planned ? "先選評分標準" : r.batch ? "已在表上" : button("拿掉", () => save({ title: r.title, remove: true }))));
  });
  const name = h("input", { "aria-label": "新作業名稱", placeholder: "新作業名稱，例如 第八週 海報" });
  const fresh = pick("", "新作業的評分標準");
  const sentence = `照${gradeName}作業表，抓作品並評分`;
  const back = h("div", { class: "drawer-back", onclick: (e) => { if (e.target === back) shut(); } },
    h("aside", { class: "drawer", role: "dialog", "aria-modal": "true", "aria-label": `${gradeName}的作業` },
      h("div", { class: "drawer-top" }, h("h2", null, `${gradeName}的作業`), button("關閉", shut)),
      h("p", { class: "legend" }, "設定好之後，把這句話交給 Claude：", h("b", null, sentence), " ", toClaude(sentence), " ", action("複製", () => copy(sentence))),
      h("div", { class: "sheet" }, h("table", { class: "plan" }, h("thead", null, h("tr", null, ["作業", "評分標準", "已抓班級", "作業表"].map((t) => h("th", null, t)))),
        h("tbody", null, rows.length ? rows : h("tr", null, h("td", { colspan: "4" }, "還沒有作業"))))),
      page.node,
      h("div", { class: "gb-bar" }, name, fresh, button("新增作業", () => save({ title: name.value, rubric_id: fresh.value })))));
  document.body.append(back);
  document.addEventListener("keydown", esc);
  back.querySelector(".drawer").scrollTop = at;
  return "";
}

function homeParts() {
  const grades = new Map();
  for (const cls of [...new Set(S.overview.batches.flatMap((b) => b.classes))].sort()) {
    const grade = /^\d{3}$/.test(cls) ? "一二三四五六"[cls[0] - 1] + "年級" : "其他";
    if (!grades.has(grade)) grades.set(grade, []);
    grades.get(grade).push(cls);
  }
  const most = Math.max(1, ...[...grades.values()].map((c) => c.length));
  return [...grades].map(([grade, classes]) => h("section", null, h("h2", { class: "cap grade-head" }, grade,
    /^\d/.test(classes[0]) ? button("檢視作業", () => run(() => planDrawer(classes[0][0], grade))) : null), h("div", { class: "classes", style: { "--k": String(most) } }, classes.map((cls) => {
    const books = booksOf(cls);
    // 算作業份數；大量匯入時人數會大到沒意義。一份只算在最需要處理的那一類
    const n = { check: 0, ok: 0, wait: 0 };
    for (const b of books) {
      const c = b.counts || {};
      const key = b.review ? "check" : c.ok ? "ok" : c.wait ? "wait" : "";
      if (key) n[key] += 1;
    }
    // 卡片中段：最需要處理的幾份作業名稱（矮畫面只放一份）
    const next = [...books].sort((a, b) => b.review - a.review || !(a.counts && a.counts.ok) - !(b.counts && b.counts.ok)).slice(0, 3);
    return h("button", { type: "button", class: "klass", onclick: () => goClass(cls) },
      h("span", { class: "klass-top" }, h("b", null, cls), h("span", null, `${books.length} 份作業`)),
      h("span", { class: "klass-books" }, next.map((b) => h("span", null, bookName(b, cls)))),
      h("span", { class: "klass-state" },
        n.check ? h("em", { class: "pill" }, `${n.check} 份要你決定`) : null,
        n.ok ? h("em", { class: "pill ready" }, `${n.ok} 份可確認`) : null,
        n.wait ? h("small", null, n.wait === books.length ? "還沒開始評" : `${n.wait} 份還沒評`) : null,
        n.check || n.ok || n.wait ? null : h("small", null, "都看完了")));
  }))));
}

// ---------- 學生成績 ----------
const STATUS = [["check", "要你決定"], ["ok", "可以確認"], ["wait", "還沒評"], ["done", "已確認"], ["missing", "沒交"]];

// 班級按鈕分年級排，捲動時固定在上面
function classPick(names, now, page) {
  const grades = {};
  names.forEach((n) => (grades[n[0]] = grades[n[0]] || []).push(n));
  return h("nav", { class: "class-pick", "aria-label": "選班級" }, Object.entries(grades).map(([g, list]) => h("div", { class: "class-row" },
    h("span", null, ({ 1: "一", 2: "二", 3: "三", 4: "四", 5: "五", 6: "六" }[g] || g) + "年級"),
    h("div", { class: "chips-bar" }, list.map((n) => h("button", { type: "button", "aria-pressed": String(n === now), onclick: () => { location.hash = `#/${page}/${encodeURIComponent(n)}`; } }, n))))));
}

// 先畫上次的結果，背景再抓新的；有變才重畫
async function reportPage(main) {
  const fresh = call("/api/report").then((d) => {
    const changed = JSON.stringify(d) !== JSON.stringify(S.report);
    S.report = d;
    return changed;
  });
  if (S.report) {
    drawReport(main, S.report);
    fresh.then((changed) => { if (changed && S.page === "report") drawReport(main, S.report); }).catch((e) => say(e.message, true));
    return;
  }
  await fresh;
  if (S.page === "report") drawReport(main, S.report);
}

function drawReport(main, data) {
  const { classes } = data;
  const names = Object.keys(classes);
  if (!names.length) { emptyPage(main); return; }
  const cls = classes[S.cls] ? S.cls : names[0];
  const { books, students } = classes[cls];
  const open = (book, code) => { location.hash = `#/${book.id}/${code}`; };
  const cell = (book, c) => h("td", null, !c ? "" : c.group === "missing" ? h("span", { class: "off" }, "沒交")
    : h("button", { type: "button", class: "score " + c.group, title: Object.fromEntries(STATUS)[c.group], onclick: () => open(book, c.code) },
      c.final == null ? "—" : String(c.final)));
  // 欄頭就是作業：名稱加一個最該知道的狀態，點了打開那一份
  const bookHead = (b) => {
    const [key, text] = STATUS.find(([k]) => k !== "done" && b[k]) || ["done", "已確認"];
    const all = STATUS.filter(([k]) => b[k]).map(([k, t]) => `${t} ${b[k]} 人`).concat(b.average == null ? [] : [`已確認平均 ${b.average}`]);
    return h("th", null, h("button", { type: "button", class: "book-head", title: [b.title, ...all].join("\n"), onclick: () => go("grade", b.id) },
      h("span", { class: "sem-name" }, bookName(b, cls)), h("small", { class: "n-" + key }, b[key] ? `${text} ${b[key]}` : text)));
  };
  const footer = h("div", { class: "foot-bar" }, h("p", { class: "legend" }, "黑字已確認　灰字還沒確認　黃點要你決定"), h("span", { class: "grow" }),
    button("加權總分", () => { location.hash = "#/semester/" + cls; }));
  const area = h("div", { class: "area" });
  main.className = "page";
  main.replaceChildren(h("div", { class: "report overview fitpage", "data-cls": cls }, classPick(names, cls, "report"), area, footer, sign()));
  const head = 62;
  const shape = fit(students.length, area.clientHeight - head - 4, 24, 44, 2);
  const width = (area.clientWidth - 12 * (shape.cols - 1)) / shape.cols;
  const redraw = () => drawReport(main, data);
  const cols = paged("report:" + cls, books.length, oneScreen() ? Math.max(1, Math.floor((width - 126) / 82)) : books.length || 1, redraw, "作業");
  const shown = books.slice(cols.from, cols.to);
  const rows = paged("report-rows:" + cls, students.length, shape.per * shape.cols, redraw, "學生");
  area.replaceChildren(h("div", { class: "split", style: { "--cols": String(shape.cols), "--rh": shape.rh + "px" } },
    chunk(students.slice(rows.from, rows.to), shape.per).map((part) => h("div", { class: "sheet sem-sheet" }, h("table", { class: "sem" },
      h("thead", null, h("tr", null, h("th", { class: "sem-who" }, "座號 姓名"), shown.map(bookHead))),
      h("tbody", null, part.map((s) => h("tr", null,
        h("th", { class: "sem-who", scope: "row" }, h("span", { class: "sem-seat" }, seatText(s.seat)), s.name),
        shown.map((b) => cell(b, s.cells[b.id]))))))))));
  footer.prepend(...[cols.node, rows.node].filter(Boolean));
  S.workKey = "";
}

const saveStudent = (body, done) => run(async () => {
  try { await call("/api/roster_edit", body); } finally { await render(); }
  return done;
});
function rosterRow(cls, seat, name) {
  const change = () => saveStudent({ class_name: cls, old_seat: seat, seat: no.value, name: who.value }, "已儲存");
  const no = h("input", { class: "num", value: seat, "aria-label": "座號", onchange: change });
  const who = h("input", { value: name, "aria-label": `${seat} 號姓名`, onchange: change });
  return h("p", null, no, who, h("button", { type: "button", class: "icon-btn danger", title: "刪除", "aria-label": `刪除 ${seat} 號`, onclick: async () => {
    if (await ask(`從名單刪掉 ${cls} 班 ${seat} 號？`, ["只改名單，不會刪掉任何作品。"], "刪除")) saveStudent({ class_name: cls, old_seat: seat, name: "" }, "已刪除");
  } }, "×"));
}
function rosterAdd(cls) {
  const klass = h("input", { class: "num", value: cls, "aria-label": "班級", placeholder: "班級" });
  const no = h("input", { class: "num", "aria-label": "座號", placeholder: "座號" });
  const who = h("input", { "aria-label": "姓名", placeholder: "姓名" });
  return h("form", { class: "roster-add", onsubmit: (e) => {
    e.preventDefault();
    if (!who.value.trim()) return;
    S.rosterClass = klass.value.trim();
    saveStudent({ class_name: klass.value, seat: no.value, name: who.value }, "已加入");
  } }, klass, no, who, h("button", { type: "submit", class: "btn" }, "新增學生"));
}

// ---------- 成績計算 ----------
async function gradebookPage(main) {
  const d = await call("/api/gradebook?" + qs({ cls: S.cls || "", stage: S.stage || "" }));
  if (S.page !== "gradebook") return;
  if (!d.class_name) { emptyPage(main); return; }
  const KINDS = [["terms", "平常、定期"], ["single", "單一"]];
  S.gbKind = S.gbKind || "terms";  // 直接看成績，頁面上隨時可切換
  const single = S.gbKind === "single";
  S.cls = d.class_name;
  S.stage = d.stage;
  const change = (op, more, done = "已儲存") => run(async () => {
    try { await call("/api/gradebook", Object.assign({ op, class_name: d.class_name, stage: d.stage }, more)); } finally { await gradebookPage(main); }
    return done;
  });
  const num = (value, label, onchange, more) => h("input", Object.assign({ class: "num", inputmode: "decimal", value: value == null ? "" : String(value),
    "aria-label": label, "data-key": label, onchange: (e) => onchange(e.target.value) }, more));
  const chips = (list, now, pick) => h("div", { class: "chips-bar" }, list.map((x) => h("button", { type: "button", "aria-pressed": String(x === now), onclick: () => pick(x) }, x)));
  const show = (v) => (v == null ? "—" : String(v));
  const typed = [...d.items.filter((i) => i.kind === "quiz"), { id: "定期", title: "定期（段考）" }];

  const books = h("select", { "aria-label": "加入作業" }, h("option", { value: "" }, "加入一份作業…"), d.books.map((b) => h("option", { value: b.id }, b.title)));
  books.addEventListener("change", () => books.value && change("add_work", { item: books.value }, "已加入"));
  const quiz = h("input", { "aria-label": "平時考名稱", placeholder: "平時考名稱" });
  const column = h("select", { "aria-label": "貼到哪一欄" }, typed.map((i) => h("option", { value: i.id }, i.title)));
  column.value = "定期";
  const paste = h("textarea", { rows: 4, "aria-label": "貼上分數", placeholder: "每一列：座號 分數\n1 85\n2 92" });

  const headOf = (items) => h("tr", null, h("th", { class: "sem-who" }, "座號 姓名"),
    items.map((i) => h("th", null, h("span", { class: "gb-title", title: i.title }, i.title),
      h("span", { class: "gb-tools" }, "權重", num(i.weight, `${i.title}的權重`, (v) => change("item_weight", { item: i.id, value: v })),
        h("button", { type: "button", class: "icon-btn", title: "拿掉這一欄", "aria-label": `拿掉 ${i.title}`, onclick: async () => {
          if (await ask(`拿掉「${i.title}」？`, [i.kind === "quiz" ? "這一欄手打的分數會一起刪掉。" : "只是不列入計算，作業不受影響。"], "拿掉")) change("remove", { item: i.id }, "已拿掉");
        } }, "×")),
      i.waiting ? h("small", null, `${i.waiting} 件還沒確認`) : null)),
    h("th", { class: "gb-sum" }, "平常"), h("th", null, "定期"), h("th", { class: "gb-sum" }, d.stage + "評量"));
  const rowsOf = (list, items) => list.map((r) => h("tr", null, h("th", { class: "sem-who", scope: "row" }, h("span", { class: "sem-seat" }, seatText(r.seat)), r.name),
    items.map((i) => h("td", null, i.kind === "quiz" ? num(r.scores[i.id], `${r.seat} 號 ${i.title}`, (v) => change("score", { item: i.id, seat: r.seat, value: v })) : show(r.scores[i.id]))),
    h("td", { class: "gb-sum" }, show(r.usual)),
    h("td", null, num(r.exam, `${r.seat} 號定期`, (v) => change("score", { item: "定期", seat: r.seat, value: v }))),
    h("td", { class: "gb-sum" }, show(r.total))));
  const finalHead = h("tr", null, h("th", { class: "sem-who" }, "座號 姓名"), d.stages.map((s) => h("th", null, s + "評量")), h("th", null, "平常平均"), h("th", null, "定期平均"), h("th", { class: "gb-sum" }, "最終成績"));
  const finalRowsOf = (list) => list.map((r) => h("tr", null, h("th", { class: "sem-who", scope: "row" }, h("span", { class: "sem-seat" }, seatText(r.seat)), r.name),
    d.stages.map((s) => h("td", null, show(r.terms[s]))), h("td", null, show(r.usual_all)), h("td", null, show(r.exam_all)),
    h("td", { class: "gb-sum" }, num(r.single, `${r.seat} 號最終成績`, (v) => change("single", { seat: r.seat, value: v }),
      { placeholder: show(r.computed), title: r.single != null ? `單一成績；照公式算是 ${show(r.computed)}` : "照公式算出" }))));

  const focused = document.activeElement && document.activeElement.dataset.key;
  main.className = "page";
  const ratioBar = h("label", null, "平常占", num(d.ratio, "平常比例", (v) => change("ratio", { value: v })),
    d.ratio == null ? "％（照學校規定填了才會算）" : `％，定期占 ${Math.round((100 - d.ratio) * 10) / 10}％`);
  const target = h("select", { "aria-label": "要填哪一欄" }, ["平常", "定期"].map((x) => h("option", { value: x }, x)));
  const over = h("input", { type: "checkbox" });
  const help = single ? "算法和成績系統一樣：各次的平常先平均、定期也先平均，再乘比例。在最終成績格子打字就是「單一成績」，會直接蓋過算出來的分數。"
    : "作業只算你確認過的分數。只有平常或只有定期時，先用有的那一項算。";
  const footer = h("div", { class: "foot-bar" },
    single ? null : button("從試算表貼上分數", () => pasteDialog(column, paste, () => change("paste", { item: column.value, value: paste.value }, "已貼上"))),
    h("p", { class: "legend", title: help }, help), h("span", { class: "grow" }),
    single ? h("span", null, "單一成績") : target, h("label", null, over, "系統上已有的也覆蓋"),
    action("填入成績系統", () => fillGrades(d.class_name, d.stage, single ? "單一成績" : target.value, over.checked)));
  const kinds = h("div", { class: "chips-bar gb-kinds" }, KINDS.map(([id, label]) => h("button", { type: "button", "aria-pressed": String(id === S.gbKind), onclick: () => { S.gbKind = id; gradebookPage(main); } }, label)));
  const tools = h("div", { class: "gb-bar" }, kinds, single ? ratioBar
    : [chips(d.stages, d.stage, (s) => { S.stage = s; gradebookPage(main); }), ratioBar, h("span", { class: "grow" }), books, quiz, button("新增平時考", () => change("add_quiz", { value: quiz.value }, "已新增"))]);
  const area = h("div", { class: "area" });
  main.replaceChildren(h("div", { class: "report gradebook fitpage" }, classPick(d.classes, d.class_name, "gradebook"), tools, area, footer, sign()));
  const headHeight = single ? 40 : 84;
  const draw = () => {
    const shape = fit(d.rows.length, area.clientHeight - headHeight - 4, 21, 44, 2);
    const width = (area.clientWidth - 12 * (shape.cols - 1)) / shape.cols;
    const cols = paged("gb:" + d.class_name, d.items.length, oneScreen() ? Math.max(1, Math.floor((width - 290) / 82)) : d.items.length || 1, draw, "項目");
    const items = d.items.slice(cols.from, cols.to);
    const rows = paged("gb-rows:" + d.class_name, d.rows.length, shape.per * shape.cols, draw, "學生");
    area.replaceChildren(h("div", { class: "split", style: { "--cols": String(shape.cols), "--rh": shape.rh + "px" } },
      chunk(d.rows.slice(rows.from, rows.to), shape.per).map((part) => h("div", { class: "sheet sem-sheet gb-sheet" }, h("table", { class: "sem" },
        h("thead", null, single ? finalHead.cloneNode(true) : headOf(items)), h("tbody", null, single ? finalRowsOf(part) : rowsOf(part, items)))))));
    footer.querySelectorAll(".pager").forEach((n) => n.remove());
    footer.prepend(...[cols.node, rows.node].filter(Boolean));
  };
  draw();
  const again = focused && main.querySelector(`[data-key="${CSS.escape(focused)}"]`);
  if (again) again.focus();
  S.workKey = "";
}

// 貼分數的框收進對話框，平常不佔畫面
function pasteDialog(column, paste, send) {
  const modal = $("#modal");
  const before = document.activeElement;
  const close = () => { UI.leaveDialog(modal); modal.hidden = true; modal.replaceChildren(); if (before && before.focus) before.focus(); };
  modal.replaceChildren(h("div", { class: "pop", role: "dialog", "aria-modal": "true", "aria-label": "從試算表貼上分數" }, h("h2", null, "從試算表貼上分數"),
    h("label", null, "貼到哪一欄　", column), paste,
    h("div", { class: "foot" }, h("button", { type: "button", class: "btn", id: "cancel", onclick: close }, "取消"),
      h("button", { type: "button", class: "primary", onclick: () => { close(); send(); } }, "貼上"))));
  modal.hidden = false;
  UI.appear(modal, 0);
  UI.enter(modal.firstElementChild);
  paste.focus();
}

// 填分等於送出：先切到那一班看原值和新值，老師按了才寫
async function fillGrades(cls, stage, column, overwrite) {
  const where = column === "單一成績" ? `${cls} 班「單一成績」` : `${cls} 班「${stage}」的${column}`;
  if (!(await ask(`填 ${where}`, ["成績系統要先打開「輸入階段成績」畫面。接下來會切到這一班；畫面上若有還沒核對的分數，切換時可能就存檔。這一步只預覽，不寫分數。"], "預覽"))) return "";
  say("讀取成績系統中，請不要操作它");
  const p = await call("/api/esscore_preview", { class_name: cls, stage, column, overwrite });
  say("");
  const skipped = [p.same ? `${p.same} 人分數相同` : "", p.conflict ? `${p.conflict} 人系統已有不同分數，不會動` : "", p.missing ? `${p.missing} 個座號系統上沒有` : ""].filter(Boolean).join("；");
  if (!p.rows.length) return `沒有要填的。${skipped}`;
  const lines = p.rows.map((r) => [`${r.seat} 號`, `${r.old === "" ? "空白" : r.old} → ${r.new}`]);
  if (skipped) lines.push([skipped, ""]);
  if (column === "單一成績") lines.push(["單一成績會蓋過系統自己算的學期成績", ""]);
  lines.push(["填完要到成績系統核對，再按「儲存成績」。換班級或階段很可能就自動存檔上傳，換之前先核對。", ""]);
  if (!(await ask(`${where}：填入 ${p.rows.length} 人？`, lines, `填入 ${p.rows.length} 人`))) return "沒有填任何分數";
  say("填入中，請不要操作成績系統");
  const r = await call("/api/esscore_fill", { column, context: p.context, scores: p.scores, overwrite });
  const note = r.failed.length ? `；座號 ${r.failed.join("、")} 沒寫進去` : "";
  await ask(`填了 ${r.filled} 人${note}`, [r.reminder || "請到成績系統核對後按「儲存成績」。", r.error].filter(Boolean), "知道了", "");
  return `填了 ${r.filled} 人`;
}

async function rosterParts() {
  const { classes } = await call("/api/roster");
  const names = Object.keys(classes).sort();
  if (!names.includes(S.rosterClass)) S.rosterClass = names[0] || "";
  const file = h("input", { type: "file", accept: ".xlsx,.xlsm,.csv,.tsv,.txt,.docx,.ods", hidden: true, onchange: (e) => run(async () => {
    const f = e.target.files[0];
    if (!f) return "";
    const r = await send("/api/roster_file?" + qs({ filename: f.name }), { method: "POST", body: f });
    await render();
    return `讀到 ${r.classes} 班 ${r.students} 人` + (r.skipped ? `，${r.skipped} 列缺班級或座號沒讀進來` : "");
  }) });
  const calibrate = action("用名單校準作業", async () => {
    const r = await call("/api/calibrate", {});
    const lines = [["名單外帳號併回座號", r.merged], ["移除空的重複帳號", r.removed], ["補上名單裡有的學生", r.added],
      ["兩邊都有作品，先不動", r.conflict], ["名單裡找不到，先不動", r.unknown]].map(([a, n]) => [a, `${n} 筆`]);
    if (!(await ask(`校準 ${r.batches} 份作業`, lines, "開始校準"))) return "";
    await call("/api/calibrate", { apply: true });
    S.overview = await call("/api/overview");
    return "校準好了";
  });
  const fromGrades = action("從成績系統讀名單", async () => {
    if (!(await ask("從臺南市成績系統讀名單", ["先在成績系統打開「輸入階段成績」畫面，並把分數儲存好。會逐班切換讀取，需要幾分鐘；讀到的班整班換成系統上的名單。姓名只加密存在這台電腦。"], "開始讀"))) return "";
    say("讀取中，請不要動成績系統");
    const r = await call("/api/esscore_roster", {});
    await render();
    return `讀到 ${r.classes} 班 ${r.students} 人`;
  });
  const top = h("div", { class: "roster-tools" }, fromGrades, h("button", { type: "button", class: "primary", onclick: () => file.click() }, "匯入名單"), file,
    names.length ? calibrate : null);
  if (!names.length) return [top, h("p", { class: "dim" }, "支援 xlsx、csv、ods、docx、txt。需要班級、座號、姓名三欄。"), rosterAdd("")];
  top.append(h("span", { class: "grow" }), rosterAdd(S.rosterClass));
  return [top, h("nav", { class: "roster-classes", "aria-label": "班級" }, names.map((c) => h("button", { type: "button",
    "aria-pressed": String(c === S.rosterClass), onclick: () => { S.rosterClass = c; render(); } }, c))),
    h("section", null, h("h2", { class: "cap" }, `${S.rosterClass} 班 ${Object.keys(classes[S.rosterClass]).length} 人`),
      h("div", { class: "box roster-list" }, Object.entries(classes[S.rosterClass]).sort((a, b) => a[0] - b[0])
        .map(([seat, name]) => rosterRow(S.rosterClass, seat, name))))];
}

function levelHeader() {
  const inRoster = ["roster", "forms", "report", "gradebook"].includes(S.page);
  $("#toolbar").replaceChildren(h("div", { class: "tb-start" },
    inRoster ? h("button", { type: "button", class: "icon-btn", title: "回到班級", "aria-label": "回到班級", onclick: () => goClass("") }, icon("chevron-left")) : null,
    h("h1", { class: "switcher" }, h("span", null, S.page === "gradebook" ? "學期成績" : S.page === "report" ? "學生成績" : S.page === "forms" ? "表件格式" : inRoster ? "學生名單" : "班級"))), h("span"),
    h("div", { class: "tb-end" }, S.page === "home" ? button("學生成績", () => { location.hash = "#/report"; }) : null, S.page === "home" ? button("學期成績", () => { location.hash = "#/gradebook"; }) : null, S.page === "home" ? button("學生名單", () => { location.hash = "#/roster"; }) : null, S.page === "home" ? button("表件格式", () => { location.hash = "#/forms"; }) : null, helpButton(), h("button", { type: "button", class: "icon-btn", title: "加權總分、設定", "aria-label": "更多", "aria-haspopup": "menu",
      "aria-expanded": "false", onclick: (e) => mainMenu(e.currentTarget) }, icon("ellipsis"))));
}

function drawHeader() {
  if (S.page === "semester") { semHeader(); return; }
  if (["home", "roster", "forms", "report", "gradebook"].includes(S.page)) { levelHeader(); return; }
  const sub = S.page !== "grade";
  const current = S.overview && S.overview.batches.find((b) => b.id === S.batch);
  let start;
  if (sub) {
    start = [h("button", { type: "button", class: "icon-btn", title: "回到作品", "aria-label": "回到作品", onclick: () => go("grade") }, icon("chevron-left")),
      h("h1", { class: "switcher" }, h("span", null, PAGES[S.page]))];
  } else if (current) {
    const cls = current.classes.includes(S.cls) ? S.cls : current.classes[0];
    start = [h("button", { type: "button", class: "icon-btn", title: "回到班級", "aria-label": "回到班級", onclick: () => goClass("") }, icon("chevron-left")),
      S.mode === "all" ? h("h1", { class: "switcher wide-only" }, h("span", null, `${cls} 班`)) : null,
      h("button", { type: "button", class: "switcher" + (S.mode === "all" ? " narrow-only" : ""), title: "換一份作業", "aria-haspopup": "menu", "aria-expanded": "false",
        onclick: (e) => bookMenu(e.currentTarget, cls) }, h("span", null, `${cls}　${bookName(current, cls)}`), icon("chevron-down"))];
  }
  const views = !sub && current ? h("nav", { class: "segmented", "aria-label": "檢視方式" }, [["all", "整體"], ["one", "單一"]].map(([id, label]) => h("a", {
    href: `#/${S.batch}/${id === "all" ? "all" : S.code}`, "aria-current": S.mode === id ? "page" : null,
    onclick: (e) => { e.preventDefault(); if (S.mode !== id) setMode(id); },
  }, label))) : h("span");
  const n = !sub && S.mode === "all" && S.view ? eligible().length : 0;
  $("#toolbar").replaceChildren(h("div", { class: "tb-start" }, start), views,
    h("div", { class: "tb-end" }, S.page === "grade" && S.view && S.view.rubric_id ? button("評分標準", () => go("rubric")) : null, n ? bulkButton() : null, helpButton(),
      h("button", { type: "button", class: "icon-btn", title: "匯出、評分標準、設定", "aria-label": "更多", "aria-haspopup": "menu",
        "aria-expanded": "false", onclick: (e) => mainMenu(e.currentTarget) }, icon("ellipsis"))));
}

// 一個骨架，形狀同成品
function skeleton() {
  const main = $("#main");
  const line = (w) => h("i", { class: "sk sk-line", style: { width: w } });
  const lines = (n) => Array.from({ length: n }, (_, i) => line(`${55 + ((i * 17) % 35)}%`));
  if (S.mode === "one") {
    main.className = "single";
    main.replaceChildren(h("nav", { class: "side" }, h("div", { class: "roster" }, lines(12))),
      h("div", { class: "desk" }, h("div", { class: "paper" }, lines(10))),
      h("aside", { class: "insp" }, h("div", { class: "insp-body" }, lines(6))));
  } else {
    main.className = "over";
    main.replaceChildren(h("div", { class: "sheet", "aria-busy": "true" }, Array.from({ length: 16 }, (_, i) => h("div", { class: "sk-row" }, h("i", { class: "sk", style: { width: `${25 + ((i * 13) % 20)}%` } })))), sign());
  }
  S.workKey = "";
  S.drawn = "";
}

async function render() {
  closeMenu();
  drawHeader();
  const main = $("#main");
  main.dataset.page = S.page;
  if (S.page === "semester") { await semesterPage(main); return; }
  if (S.page === "settings") { await settingsPage(main); return; }
  if (S.page === "roster") { formPage(main, "home roster-page fitpage", await rosterParts()); return; }
  if (S.page === "forms") { formPage(main, "", formsParts((await call("/api/forms")).forms)); return; }
  if (S.page === "report") { await reportPage(main); return; }
  if (S.page === "gradebook") { await gradebookPage(main); return; }
  if (S.page === "home") {
    if (!S.overview.batches.length) emptyPage(main);
    else formPage(main, "home home-page fitpage", homeParts());
    return;
  }
  if (!S.view) { emptyPage(main); return; }
  if (S.page === "grade") {
    if (S.mode === "all") tablePage(main); else await gradePage(main);
    return;
  }
  if (S.page === "compare") formPage(main, "", compareParts());
  else {
    const here = location.hash;
    const parts = await rubricPage();
    if (location.hash === here) formPage(main, S.view.rubric_id ? "rubric-page fitpage" : "", parts);
  }
}

// ---------- 表單頁（macOS 系統設定的樣子） ----------

function formPage(main, cls, parts) {
  const top = main.className === "page" ? main.scrollTop : 0;
  main.className = "page";
  main.replaceChildren(h("div", { class: "col " + cls }, parts, sign()));
  main.scrollTop = top;
  S.workKey = "";
}

const group = (title, ...rows) => h("section", { class: "box-group" }, title ? h("h2", { class: "cap" }, title) : null, h("div", { class: "box form" }, rows));
const frow = (label, ...controls) => h("div", { class: "frow" }, typeof label === "string" ? h("span", null, label) : label,
  controls.length ? h("div", { class: "ctl" }, controls) : null);

// ---------- 空白畫面 ----------

async function copy(text) {
  try { await navigator.clipboard.writeText(text); } catch (e) { return "複製不了，請直接照著念給 Claude。"; }
  return "已複製";
}

// 開 Claude 桌面版的新對話，文字先填好，老師自己按送出。只帶班級與作業，不帶姓名
const claudeUrl = (text, skill) => "claude://code/new?q=" + encodeURIComponent(`${text}\n\n（請先看 skills/${skill}/SKILL.md，照裡面的流程做。沒有 assessor 工具時，用 .venv 的 Python 直接呼叫 assessor 套件。）`)
  + "&folder=" + encodeURIComponent(S.overview.root);
const toClaude = (text, cls = "btn", label = "交給 Claude", skill = "作品評量") => (S.overview && S.overview.root
  ? h("a", { class: cls, href: claudeUrl(text, skill), title: "開 Claude 新對話，文字先填好，按送出才開始", onclick: () => say("已請 Claude 開新對話。沒有跳出來，就用「複製」再貼上") }, label) : null);

function emptyPage(main) {
  main.className = "page";
  main.replaceChildren(h("div", { class: "empty" }, h("h2", null, EXAMPLE),
    h("div", { class: "links" }, toClaude("幫我評 502 班的查證報告", "btn solid"), action("複製這句話", () => copy("幫我評 502 班的查證報告"))),
    h("div", { class: "links" },
      action("打開收件匣資料夾", async () => { const r = await call("/api/open_folder", {}); return "已打開 " + r.folder; }, { class: "link" }),
      button("連接 Google Classroom", () => go("settings"), { class: "link" }),
      button("連接評分平台", () => go("settings"), { class: "link" })), sign()));
}

// ---------- 佇列 ----------

const GROUPS = [["check", "要你決定"], ["mine", "還沒給分"], ["draft", "只有存檔"], ["ok", "可以確認"], ["wait", "還沒評"], ["done", "已確認"], ["missing", "沒交"]];
// 只是沒按繳交的另成一組，「要你決定」只留真的要看的
const groupOf = (w) => (covered(w) ? "mine" : w.group === "check" && w.label === "待老師確認" && onlySaved(w) ? "draft" : w.group);
const queue = () => GROUPS.flatMap(([id]) => S.view.works.filter((w) => groupOf(w) === id));
const eligible = () => S.view.works.filter((w) => w.group === "ok" && !covered(w));

function score(w) {
  if (!w.has_work || covered(w)) return "";
  if (w.teacher_total !== null) return String(w.teacher_total);
  if (w.label === "待評" || w.final === null) return "";
  return String(w.final);
}

// 名單上對不到座號的帳號，程式內用「無xxxx」當代號，畫面上只說名單外
const seatText = (seat) => (/^無[0-9a-f]{4}$/.test(seat) ? "外" : seat);
const seatHint = (seat, fallback) => (seatText(seat) === seat ? fallback : "班級名單上沒有這個帳號");

function railRow(w, many) {
  const g = groupOf(w);
  const note = g === "check" && w.label !== "有待確認" ? (onlySaved(w) ? "只有存檔" : stateText(w.label)) : "";  // 給滑過提示用
  return h("button", {
    type: "button", class: "row" + (g === "check" ? " wait" : ""), "data-code": w.code,
    title: [`${w.seat} 號 ${w.name}`, many ? w.class_name : "", note].filter(Boolean).join("　"),
    "aria-current": w.code === S.code ? "true" : null, "data-done": g === "done" ? "" : null, onclick: () => openWork(w.code),
  }, h("span", { class: "seat", title: seatHint(w.seat, null) }, seatText(w.seat)), h("span", { class: "name" }, w.name), h("span", { class: "num" }, w.anchor ? h("span", { class: "anchor-mark", title: "成績錨點" }, "錨") : null, score(w)));
}

function drawRail(box) {
  const top = box.scrollTop;
  const before = UI.measure(box, "button.row");
  const many = manyClasses();
  const out = [];
  for (const [id, label] of GROUPS) {
    const works = S.view.works.filter((w) => groupOf(w) === id);
    if (!works.length) continue;
    out.push(h("div", { class: "group" + (id === "check" ? " amber" : "") }, label), ...works.map((w) => railRow(w, many)));
  }
  if (S.view.unmatched.length) {
    out.push(h("div", { class: "group", title: "把檔名改成含座號，例如 502-07，再請 Claude 讀一次" }, "認不出是誰"),
      ...S.view.unmatched.map((n) => h("div", { class: "row" }, h("span"), h("span", { class: "name", title: n }, n))));
  }
  box.replaceChildren(...out);
  box.scrollTop = top;
  const on = box.querySelector('[aria-current="true"]');
  if (on) on.scrollIntoView({ block: "nearest" });
  UI.flip(box, "button.row", before, box.clientHeight);
}

function bulkButton() {
  const n = eligible().length;
  return action(`確認 ${n} 份`, async () => {
    const list = eligible();
    if (!(await ask(`確認 ${list.length} 份的分數`, list.map((w) => [`${w.seat} ${w.name}`, score(w)]), `確認 ${list.length} 份`))) return "";
    const r = await call("/api/confirm", { batch: S.batch, works: list.map((w) => ({ code: w.code, judgement_no: w.judgement_no })) });
    await reload();
    return `已確認 ${r.done} 份` + (r.failed.length ? `，${r.failed.length} 份沒確認：${r.failed[0].reason}` : "");
  }, { class: "primary" });
}

// ---------- 兩顆分數按鈕（整體、單一共用） ----------

const RESULT = { yes: "有做到", no: "沒做到", unsure: "不確定" };

// total 只有「決定完這題就定案」時才給；否則按鈕只寫做到沒
function choice(key, total, text, pressed, onclick) {
  return h("button", { type: "button", class: "choice", title: `按 ${key}`, "aria-pressed": pressed === null ? null : String(pressed), onclick },
    total === null ? h("b", { class: "word" }, pressed ? icon("check") : null, text)
      : [h("b", null, total), h("span", null, pressed ? icon("check") : null, text)]);
}

function quoteNode({ text, mark }) {
  const at = mark ? text.indexOf(mark) : -1;
  return h("p", { class: "quote" }, at < 0 ? text : [text.slice(0, at), h("mark", null, mark), text.slice(at + mark.length)]);
}

const choiceBox = (q, buttons) => h("div", { class: "choose" + (q.options.length > 2 ? " levels" : q.options.length === 1 ? " one" : "") }, buttons);

// 只說內容像，不下判斷
const twinName = (t) => `${manyClasses() ? t.class_name + " " : ""}${t.seat} 號`;
const twinText = (list) => `和 ${list.map(twinName).join("、")}內容幾乎一樣`;

// ---------- 整體檢視 ----------

const rowNote = (r) => (covered(r) ? "還沒給分" : !r.has_work ? "沒交"
  : ["需重評", "讀不到", "畫面待放行", "待評", "處理中"].includes(r.label) && !r.confirmed ? stateText(r.label)
    : r.only_saved && !r.confirmed ? "只有存檔" : "");

// 選了之後的總分；這份還有別的要決定就不給數字
const totalAfter = (r, cell, last, points) => {
  const final = last && r.finals ? r.finals[r.total - (cell.points || 0) + points] : null;
  return final === null || final === undefined ? null : String(final);
};

const reasonText = (q) => [q.problem && q.problem !== RESULT.unsure ? (q.result === "yes" ? "機器人說有做到，但" : "") + plain(q.problem) : "",
  q.comment].filter(Boolean).join("　") || "機器人不確定";

function popover(r, column, cell) {
  const { base, questions } = cell.decide;
  const key = r.code + "/" + column.id;
  if (!questions.length) {
    return h("span", { class: "pop decide" }, h("p", null, `「${column.title}」要你打分數`),
      button("打開作品", (e) => { e.stopPropagation(); setMode("one", r.code); }));
  }
  const picked = S.picks[key] || {};
  const q = questions.find((x) => picked[x.id] === undefined) || questions[0];
  const sum = (extra) => base + questions.reduce((n, x) => n + (Object.assign({}, picked, extra)[x.id] || 0), 0);
  const last = !Object.entries(r.items).some(([id, c]) => id !== column.id && c.result === "要你決定")
    && questions.every((x) => x === q || picked[x.id] !== undefined);
  const pick = async (o) => {
    S.picks[key] = Object.assign({}, picked, { [q.id]: o.points });
    if (!questions.every((x) => S.picks[key][x.id] !== undefined)) { drawTable(); return; }
    await run(async () => {
      await call("/api/save", { batch: S.batch, code: r.code, items: [{ id: column.id, points: sum({ [q.id]: o.points }), comment: null }] });
      delete S.picks[key];
      S.open = "";
      await reload();
      const next = document.querySelector("#main .td.ask .fill");
      if (next) next.focus();
      return "已決定";
    });
  };
  // 沒有可引的文字（看圖判斷、整份離題）就給縮圖，點了看作品
  const quote = q.excerpt ? quoteNode(q.excerpt) : h("button", { type: "button", class: r.thumb ? "see thumbed" : "link see", title: "看作品",
    onclick: (e) => { e.stopPropagation(); setMode("one", r.code); } }, r.thumb ? h("img", { src: r.thumb, alt: "看作品" }) : "看作品");
  const same = q.text.replace(/嗎？$/, "") === column.title;
  return h("span", { class: "pop decide", onclick: (e) => e.stopPropagation() }, same && q.excerpt ? null : h("p", { class: "q" }, q.text), h("p", { class: "why" }, reasonText(q)), quote,
    choiceBox(q, q.options.map((o, i) => choice(i + 1, totalAfter(r, cell, last, sum({ [q.id]: o.points })), o.text,
      picked[q.id] === undefined ? null : picked[q.id] === o.points, (e) => { e.stopPropagation(); pick(o); }))));
}

function tableCell(r, column) {
  const cell = r.items[column.id];
  if (covered(r) || !cell.result) return h("span", { class: "td" });
  if (cell.result === "不適用") return h("span", { class: "td na", title: r.has_work ? "沒看到版面，不計分" : "不適用" }, "–");
  if (cell.result === "做到") return h("span", { class: "td level done", title: "做到" }, icon("check"), h("span", { class: "lv" }, "做到"));
  if (cell.result !== "要你決定") { const level = cell.result === "部分" ? "part" : "none"; return h("span", { class: "td level " + level, title: cell.result }, h("i", { class: "mk " + level }), h("span", { class: "lv" }, cell.result)); }
  const key = r.code + "/" + column.id;
  return h("span", { class: "td ask" }, h("button", {
    type: "button", class: "fill", "data-key": key, "aria-expanded": String(S.open === key),
    onclick: (e) => { e.stopPropagation(); S.open = S.open === key ? "" : key; drawTable(); },
  }, "要你決定"), S.open === key && cell.decide ? popover(r, column, cell) : null);
}

// 這一列要老師看的原因；空字串代表不用
const needs = (r) => {
  if (!r.has_work || covered(r) || r.confirmed) return "";
  if (Object.values(r.items).some((c) => c.result === "要你決定")) return "要你決定";
  return groupOf(r) === "check" ? rowNote(r) || "請看一下" : "";
};

function tableRow(r, columns, many, thumbs, draftNote) {
  const why = needs(r);
  const note = why || (r.only_saved && !draftNote ? "" : rowNote(r));
  return h("div", {
    class: "tr" + (why ? " need" : "") + (r.code === S.code ? " on" : "") + (S.open.startsWith(r.code + "/") ? " opened" : ""), role: "link", tabindex: "0", "data-code": r.code, "data-done": r.confirmed ? "" : null,
    onclick: () => setMode("one", r.code),
    onkeydown: (e) => { if (e.key === "Enter" && e.target === e.currentTarget) { e.preventDefault(); e.stopPropagation(); setMode("one", r.code); } },
  }, h("span", { class: "who" }, h("i", { title: seatHint(r.seat, many ? r.class_name : null) }, seatText(r.seat)),
    thumbs ? h("span", { class: "thumb" }, r.thumb && !covered(r) ? h("img", { src: r.thumb, alt: "", loading: "lazy" }) : null) : null,
    r.name, r.twins.length ? labelled(icon("copy", "ico twin"), twinText(r.twins)) : null,
    note ? h("small", { class: why ? "flag" : "" }, note) : null),
  columns.map((c) => tableCell(r, c)),
  h("span", { class: "total" }, score(r)),
  r.confirmed ? labelled(icon("circle-check"), "已確認") : icon("chevron-right"));
}

const askedColumn = (r, columns) => columns.find((c) => r.items[c.id].result === "要你決定");
const reasonKey = (r, columns) => {
  const why = needs(r);
  if (!why) return "";
  const column = why === "要你決定" && askedColumn(r, columns);
  return column ? `要你決定：${column.title}` : why;
};
const folded = new Set();

// 同一個問題、同樣選項的人，一次看完原句一起給
function together(column, rows) {
  const first = rows[0].items[column.id].decide.questions[0];
  const sig = (q) => q.text + q.options.map((o) => o.text).join();
  const same = rows.filter((r) => { const d = r.items[column.id].decide; return d && d.questions.length === 1 && sig(d.questions[0]) === sig(first); });
  let picked = -1;
  const count = () => boxes.filter((x) => x.checked).length;
  const update = () => {
    options.forEach((o, i) => o.setAttribute("aria-pressed", String(i === picked)));
    confirm.disabled = picked < 0 || !count();
    confirm.textContent = picked < 0 ? "先選一級" : `給 ${count()} 人「${first.options[picked].text}」`;
  };
  const boxes = same.map(() => h("input", { type: "checkbox", checked: true, onchange: () => update() }));
  const modal = $("#modal");
  const before = document.activeElement;
  const close = () => { UI.leaveDialog(modal); modal.hidden = true; modal.replaceChildren(); if (before && before.focus) before.focus(); };
  const options = first.options.map((o, i) => h("button", { type: "button", class: "level-pick", onclick: () => { picked = i; update(); } }, o.text));
  const confirm = h("button", { type: "button", class: "primary", onclick: () => run(async () => {
    const chosen = same.filter((r, i) => boxes[i].checked);
    const index = picked;
    close();
    let done = 0;
    try {
      for (const r of chosen) {
        const { base, questions } = r.items[column.id].decide;
        await call("/api/save", { batch: S.batch, code: r.code, items: [{ id: column.id, points: base + questions[0].options[index].points, comment: null }] });
        done += 1;
      }
    } finally { await reload(); }
    return `已決定 ${done} 人`;
  }) });
  modal.replaceChildren(h("div", { class: "pop batch", role: "dialog", "aria-modal": "true", "aria-label": first.text }, h("h2", null, first.text),
    h("div", { class: "lines text" }, same.map((r, i) => {
      const q = r.items[column.id].decide.questions[0];
      return h("label", null, boxes[i], h("b", null, `${seatText(r.seat)} ${r.name}`), h("span", null, q.excerpt ? quoteNode(q.excerpt)
        : h("button", { type: "button", class: "link", onclick: () => { close(); setMode("one", r.code); } }, "看作品"),
        h("small", { class: "why" }, reasonText(q))));
    })),
    h("div", { class: "level-picks" }, options),
    h("div", { class: "foot" }, h("button", { type: "button", class: "btn", id: "cancel", onclick: close }, "取消"), confirm)));
  update();
  modal.hidden = false;
  UI.appear(modal, 0);
  UI.enter(modal.firstElementChild);
  $("#cancel").focus();
}

function groupBand(key, rows, columns) {
  const id = S.batch + key;
  const column = key.startsWith("要你決定") && askedColumn(rows[0], columns);
  const many = column ? rows.filter((r) => { const d = r.items[column.id].decide; return d && d.questions.length === 1; }) : [];
  return h("div", { class: "band amber" },
    h("button", { type: "button", class: "fold", "aria-expanded": String(!folded.has(id)), onclick: () => { if (!folded.delete(id)) folded.add(id); drawTable(); } },
      icon("chevron-down"), h("b", null, `${key} ${rows.length} 人`)),
    many.length > 1 ? button("一起決定", () => together(column, many), { class: "btn act main" }) : null,
    button("逐一處理", () => setMode("one", rows[0].code), { class: "btn act" }));
}

// 列和分段標題依高度分欄；標題不會落在欄尾
function columnsOf(list, k, height, rh) {
  const tall = (e) => (e.band ? 36 : rh);
  const out = [[]];
  let used = 0;
  list.forEach((e, i) => {
    const need = tall(e) + (e.band && list[i + 1] && !list[i + 1].band ? rh : 0);
    if (used + need > height && out[out.length - 1].length) { out.push([]); used = 0; }
    out[out.length - 1].push(e);
    used += tall(e);
  });
  return out.length <= k ? out : null;
}

// 先一欄、再兩欄、列高從寬到緊；都放不下回傳 null
function tableShape(list, height) {
  for (const [k, max, min] of [[1, 34, 26], [2, 34, 23]]) {
    for (let rh = max; rh >= min; rh -= 1) {
      const cols = columnsOf(list, k, height, rh);
      if (cols) return { cols, rh };
    }
  }
  return null;
}

function drawTable() {
  const main = $("#main");
  const old = main.querySelector(".sheet");
  const { columns, rows } = S.table;
  const many = new Set(rows.map((r) => r.class_name)).size > 1;
  const before = UI.measure(old, ".tbody .tr");
  const oldPop = old && old.querySelector(".pop");
  const oldKey = oldPop && oldPop.parentElement.querySelector(".fill").dataset.key;
  if (oldPop && oldKey !== S.open) UI.leaveMenu(oldPop, "top left");
  const groups = new Map();
  for (const r of rows) {
    const key = reasonKey(r, columns);
    if (!key) continue;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(r);
  }
  const flagged = rows.filter(needs).length;
  const only = S.only && S.only.batch === S.batch && groups.has(S.only.key) ? S.only.key : "";
  // 只有存檔的占多數時，逐列標示只是雜訊：改在分段標題講一次
  const others = rows.filter((r) => !needs(r));
  const drafts = others.filter((r) => r.only_saved && !r.confirmed).length;
  const draftNote = drafts * 2 < rows.length;
  const list = [];
  for (const [key, people] of groups) {
    if (only && key !== only) continue;
    list.push({ band: () => groupBand(key, people, columns) });
    if (!folded.has(S.batch + key)) list.push(...people.map((r) => ({ row: r })));
  }
  if (!only) {
    if (flagged || !draftNote) list.push({ band: () => h("div", { class: "band" }, h("b", null, flagged ? `其他 ${others.length} 人` : "沒有要你決定的"),
      draftNote || !drafts ? null : h("span", null, `${drafts} 人只有存檔，還沒繳交`)) });
    list.push(...others.map((r) => ({ row: r })));
  }
  const chips = groups.size > 1 ? h("div", { class: "chips-bar" }, [["", "全部", rows.length], ...[...groups].map(([k, p]) => [k, k, p.length])]
    .map(([key, label, n]) => h("button", { type: "button", "aria-pressed": String(only === key), onclick: () => { S.only = { batch: S.batch, key }; drawTable(); } }, `${label} ${n}`))) : null;
  const sheet = h("div", { class: "sheet fit" });
  const foot = h("div", { class: "foot-bar" });
  const stage = [
    regrade(),
    S.hide ? h("p", { class: "banner" }, "先不看機器人分數", button("結束", () => setBlind(false), { class: "link" })) : null,
    S.view.unmatched.length ? h("p", { class: "banner", title: S.view.unmatched.join("\n") }, `有 ${S.view.unmatched.length} 個檔案認不出是誰`) : null,
    chips, sheet, foot, sign()].filter(Boolean);
  main.replaceChildren(...[booksNav(), h("div", { class: "stage" }, stage)].filter(Boolean));
  const nav = main.querySelector(".booknav");
  if (nav && nav.scrollHeight > nav.clientHeight) nav.classList.add("dense");

  const head = 58;
  const room = sheet.clientHeight - head - 4;
  let shape = oneScreen() ? tableShape(list, room) : { cols: [list], rh: 32 };
  if (!shape) {  // 兩欄也放不下（多班一起、五十人以上）：分頁
    const page = paged("table:" + S.batch, list.length, 2 * Math.max(1, Math.floor((room - 72) / 24)), drawTable, "列");
    shape = tableShape(list.slice(page.from, page.to), room) || { cols: [list.slice(page.from, page.to)], rh: 23 };
    foot.append(...[page.node].filter(Boolean));
  }
  const split = shape.cols.length > 1;
  const thumbs = !split && shape.rh >= 32 && rows.some((r) => r.thumb);
  const who = split ? 144 : 200;
  const each = ((sheet.clientWidth - 12) / shape.cols.length - who - (split ? 88 : 128)) / Math.max(1, columns.length);
  const most = Math.max(0, ...columns.map((c) => c.not_full));
  sheet.classList.toggle("split-on", split);
  sheet.classList.toggle("tight", each < 66);
  sheet.style.setProperty("--cols", String(shape.cols.length));
  sheet.replaceChildren(...shape.cols.map((part) => h("div", { class: "table", style: { "--n": String(columns.length), "--rh": shape.rh + "px" } },
    h("div", { class: "tr thead" }, h("div"), columns.map((c) => h("div", { title: c.title }, h("span", null, c.title),
      most && c.not_full === most && !S.hide ? h("small", null, `${c.not_full} 人沒完全做到`) : null))),
    h("div", { class: "tbody" }, part.map((e) => (e.band ? e.band() : tableRow(e.row, columns, many, thumbs, draftNote)))))));
  foot.append(h("span", { class: "key" }, h("span", { class: "level done" }, icon("check"), "做到"), h("span", { class: "level part" }, h("i", { class: "mk part" }), "部分"),
    h("span", { class: "level none" }, h("i", { class: "mk none" }), "沒做到"), shape.cols.length > 1 && each < 66 && flagged ? h("span", { class: "level" }, "？要你決定") : null));
  placePop();
  const pop = sheet.querySelector(".pop");
  if (pop && oldKey !== S.open) UI.enter(pop, pop.classList.contains("up") ? "bottom left" : "top left");
  else if (pop) UI.pop(pop.querySelector('.choice[aria-pressed="true"] .ico'));
  if (!split) UI.flip(sheet, ".tbody .tr", before, sheet.clientHeight);
}

// 彈出面板不要被表格邊緣切掉
function placePop() {
  const pop = $("#main .sheet .pop");
  if (!pop) return;
  const box = $("#main .sheet").getBoundingClientRect();
  if (pop.getBoundingClientRect().right > box.right - 8) pop.classList.add("end");
  if (pop.getBoundingClientRect().bottom > box.bottom - 8) {
    const cell = pop.parentElement.getBoundingClientRect();
    if (pop.offsetHeight < cell.top - box.top) pop.classList.add("up");
    else {  // 上下都放不下（低解析度、五個等級）：浮在畫面上
      const left = Math.min(cell.left, window.innerWidth - pop.offsetWidth - 8);
      pop.classList.add("float");
      pop.style.left = `${Math.max(8, left)}px`;
      pop.style.top = `${Math.max(8, Math.min(cell.bottom + 6, window.innerHeight - pop.offsetHeight - 8))}px`;
    }
  }
  const first = pop.querySelector(".choice, button");
  if (first) first.focus({ preventScroll: true });
}

function tablePage(main) {
  if (!S.table) return;
  if (main.className !== "over") main.replaceChildren();
  main.className = "over";
  S.workKey = "";
  if (!S.table.rows.length) { noWorks(main); return; }
  drawTable();
}

function noWorks(main) {
  main.className = "page";
  main.replaceChildren(h("div", { class: "empty" }, h("h2", null, EXAMPLE.replace("評 502 班的查證報告", "讀進這份作業")),
    button("手動加作品", () => go("settings"), { class: "primary" }), sign()));
}

// ---------- 單一檢視 ----------

async function gradePage(main) {
  if (!S.view.works.length) { noWorks(main); return; }
  if (!S.view.works.some((w) => w.code === S.code)) {
    S.code = (queue()[0] || {}).code || "";
    S.work = null;
  }
  const w = S.view.works.find((x) => x.code === S.code);
  const list = () => { drawRail($("#rail")); syncHash(false); };
  const built = Boolean(main.querySelector("#judge"));
  if (built) list();  // 清單的選取先跟上
  if (w.has_work && (!S.work || S.work.code !== S.code)) {
    const work = await call("/api/work?" + qs({ batch: S.batch, code: w.code }));
    if (w.code !== S.code || S.mode !== "one" || S.page !== "grade") return;  // 等的時候老師已經換人或換畫面
    S.work = work;
  }
  // 作品讀到了才換掉骨架，中間不閃一格空白
  if (!main.querySelector("#judge")) {
    main.className = "single";
    main.replaceChildren(h("nav", { class: "side", "aria-label": "學生" }, h("div", { class: "roster", id: "rail" }), sign()),
      h("div", { class: "desk", id: "content", tabindex: "-1" }), h("aside", { class: "insp", id: "judge", "aria-label": "評分" }));
    S.workKey = "";
    list();
  } else if (!built) list();
  drawWork(w);
}

// 換到另一位才輕推；同一位重畫不動
function nudge(w) {
  const moved = S.drawn && S.drawn !== w.code && S.dir;
  if (moved) UI.push($("#content"), S.dir);
  else if (S.entering) UI.appear($("#content"), 0);  // 剛從整體切過來
  if (moved || S.entering) UI.appear($("#judge .insp-body"));
  S.drawn = w.code;
  S.dir = 0;
  S.entering = false;
}

function drawWork(w) {
  if (!w.has_work) {
    S.work = null;
    S.workKey = "";
    S.edits = null;
    $("#content").replaceChildren(h("article", { class: "paper" }, paperHead(w), h("p", { class: "blank" }, "沒交")));
    $("#judge").replaceChildren(h("div", { class: "insp-body" }), actions(null), sign("sign-s"));
    nudge(w);
    return;
  }
  const key = JSON.stringify([S.batch, S.work.code, S.work.person, S.work.package, S.work.media, S.work.sections, S.work.twins]);
  if (key !== S.workKey) {
    const same = S.workKey && JSON.parse(S.workKey)[1] === S.work.code;
    if (!same) { S.pageNo = 0; S.focusQ = null; S.editing = false; }
    const box = $("#content");
    const top = same ? box.scrollTop : 0;
    drawContent(box);
    box.scrollTop = top;
    S.workKey = key;
  }
  drawJudge($("#judge"), w);
  nudge(w);
}

async function openWork(code) {
  if (code === S.code && S.work) return;
  if (!(await leave())) return;
  S.edits = null;
  say("");
  const order = S.view.works.length ? queue().map((w) => w.code) : [];
  S.dir = order.indexOf(code) < order.indexOf(S.code) ? -1 : 1;
  S.code = code;
  S.work = null;
  syncHash(true);
  try { await render(); } catch (e) { say(e.message, true); }
}

async function reload() {
  await loadView();
  if (S.mode === "one" && S.code && S.view.works.some((w) => w.code === S.code && w.has_work)) {
    const code = S.code;
    const work = await call("/api/work?" + qs({ batch: S.batch, code }));
    if (code !== S.code) return;  // 已經換到別人，那邊會自己畫
    S.work = work;
  }
  S.edits = null;
  await render();
}

// ---------- 作品 ----------

const clock = (t) => `${Math.floor(t / 60)}:${String(Math.floor(t % 60)).padStart(2, "0")}`;
const seconds = (v) => (typeof v === "number" ? v : String(v).split(":").reduce((a, b) => a * 60 + Number(b), 0));
const media = (path, extra) => `${path}?` + qs(Object.assign({ batch: S.batch, code: S.work.code }, extra));
const frameSrc = (f, set) => media("/media/frame", { id: f.id, set: set || "frames" });
const frameName = (f) => [f.label, f.page ? `第 ${f.page} 頁` : "", typeof f.time === "number" && S.work.package.view === "video" ? clock(f.time) : ""]
  .filter(Boolean).join("　");

// 作品自己有標題就用它；沒有就用學生當標題（作業名稱左上角已經有了）
function paperHead(person) {
  const seat = seatText(person.seat) === person.seat ? `${person.seat} 號` : "名單外";
  const owner = `${manyClasses() ? person.class_name + " " : ""}${seat} ${person.name}`;
  const title = S.work && S.work.package.title;
  return h("header", null, h("h2", null, title || owner), title ? h("span", null, owner) : null);
}

// 段落編號只用來標示，不顯示給人看
const seg = (t) => h("p", { class: "seg", "data-seg": t.at, "data-page": t.page || null }, h("span", { class: "body" }, t.text));

// ---------- 積木（所有程式類作品共用） ----------

const BLOCK_COLOR = { events: "event", event: "event", variables: "data", data: "data", sensing: "sense", sense: "sense",
  control: "ctrl", ctrl: "ctrl", looks: "look", look: "look", sound: "sound", motion: "motion", operators: "op", custom: "custom" };

// 方括號、圓括號裡是填進積木的值
const inputs = (text) => String(text).split(/(\[[^\[\]]*\]|\([^()]*\))/).filter(Boolean)
  .map((part) => (/^(\[.*\]|\(.*\))$/.test(part) ? h("var", null, part.slice(1, -1)) : part));

function blocks(rows) {
  let i = 0;
  const block = (row, hat) => (row.group
    ? h("div", { class: `blk c-${BLOCK_COLOR[row.group] || "other"}${hat ? " hat" : ""}` }, inputs(row.text))
    : h("div", { class: "title" }, row.text));
  const level = (indent) => {
    const out = [];
    while (i < rows.length && rows[i].indent >= indent) {
      const row = rows[i];
      i += 1;
      if (!(i < rows.length && rows[i].indent > row.indent) || !row.group) {
        out.push(block(row, row.group === "events"));
        continue;
      }
      const color = `c-${BLOCK_COLOR[row.group] || "other"}`;
      const inside = [h("div", { class: "inner" }, level(row.indent + 1))];
      if (i + 1 < rows.length && rows[i].indent === row.indent && rows[i].text.startsWith("否則") && rows[i + 1].indent > row.indent) {
        inside.push(h("div", { class: "else" }, rows[i].text));
        i += 1;
        inside.push(h("div", { class: "inner" }, level(row.indent + 1)));
      }
      out.push(h("div", { class: "wrap " + color }, block(row), inside));
    }
    return out;
  };
  return level(0);
}

function codePaper(text) {
  const names = [...new Set(text.map((t) => t.at))];
  return names.map((name) => {
    const list = text.filter((t) => t.at === name);
    return h("article", { class: "paper code" }, /^[ps]?\d+$/i.test(String(name)) ? null : h("h3", null, name),
      h("div", { class: "scripts" }, list.map((t) => (t.rows
        ? h("div", { class: "script" + (t.inactive ? " off" : ""), "data-seg": t.at, title: t.inactive ? "沒接上，不會執行" : null },
          t.inactive ? h("div", { class: "title" }, "沒接上，不會執行") : null, blocks(t.rows))
        : seg(t)))));
  });
}

function thumbs(frames, set, onload, click) {
  return h("div", { class: "shots" + (set === "raw" ? " raw" : "") }, frames.map((f, i) => h("figure", { "data-frame": f.id },
    h("button", { type: "button", "aria-label": "放大 " + (frameName(f) || `第 ${i + 1} 張`), onclick: () => click(f, i) },
      h("img", { src: frameSrc(f, set), alt: frameName(f) || `第 ${i + 1} 張圖`, onload })),
    h("figcaption", null, frameName(f) || String(i + 1)))));
}

let zoomList = [];
let zoomAt = 0;
let zoomSet = "frames";
// 放大與收回時，圖在作品區裡對應的那一張
function thumbOf(frame) {
  if (!frame) return null;
  const big = $("#pageimg");
  if (big && S.work && S.work.media.frames[S.pageNo] && S.work.media.frames[S.pageNo].id === frame.id && zoomSet === "frames") return big;
  const hit = document.querySelector(`#content [data-frame="${CSS.escape(String(frame.id))}"] img`);
  return hit && hit.offsetParent ? hit : null;
}

function zoom(list, i, set) {
  const turn = $("#zoom").hidden ? 0 : Math.sign(i - zoomAt);
  zoomList = list;
  zoomAt = i;
  zoomSet = set || "frames";
  const box = $("#zoom");
  const step = (d) => zoom(zoomList, (zoomAt + d + zoomList.length) % zoomList.length, zoomSet);
  const close = button("關閉", closeZoom, { title: "Esc" });
  box.replaceChildren(h("div", { class: "top" }, h("b", null, frameName(list[i]) || `第 ${i + 1} 張`),
    list.length > 1 ? h("span", null, h("button", { type: "button", class: "icon-btn", "aria-label": "上一張", onclick: () => step(-1) }, icon("chevron-left")),
      h("button", { type: "button", class: "icon-btn", "aria-label": "下一張", onclick: () => step(1) }, icon("chevron-right"))) : null, close),
  h("img", { src: frameSrc(list[i], zoomSet), alt: frameName(list[i]) || `第 ${i + 1} 張圖`, onclick: closeZoom }));
  box.hidden = false;
  close.focus();
  const img = box.querySelector(":scope > img");
  if (turn) UI.push(img, turn, "x"); else UI.zoomIn(box, img, thumbOf(list[i]));
}
function closeZoom() {
  const box = $("#zoom");
  UI.zoomOut(box, box.querySelector(":scope > img"), thumbOf(zoomList[zoomAt]));
  box.hidden = true;
  box.replaceChildren();
}

// 一次一頁：大圖、縮圖列、左右鍵翻頁
function showPage(n) {
  const frames = S.work.media.frames;
  if (!frames.length) return;
  const oldThumb = document.querySelector('#content .strip button[aria-current="true"]');
  const oldNo = S.pageNo;
  S.pageNo = Math.min(frames.length - 1, Math.max(0, n));
  const f = frames[S.pageNo];
  const img = $("#pageimg");
  img.src = frameSrc(f);
  img.alt = frameName(f) || `第 ${S.pageNo + 1} 頁`;
  const start = Math.floor(S.pageNo / 6) * 6;
  document.querySelectorAll("#content .strip button").forEach((b, i) => {
    if (i === S.pageNo) b.setAttribute("aria-current", "true"); else b.removeAttribute("aria-current");
    b.classList.toggle("off", i < start || i >= start + 6);
  });
  const no = f.page || S.pageNo + 1;
  document.querySelectorAll("#content .seg[data-page]").forEach((s2) => { s2.hidden = Number(s2.dataset.page) !== no; });
  const thumb = document.querySelector('#content .strip button[aria-current="true"]');
  if (oldThumb && thumb !== oldThumb) {
    UI.push(img, Math.sign(S.pageNo - oldNo), "x");
    UI.ring(thumb.parentElement, oldThumb, thumb);
  }
}

function releaseCard(m) {
  let loaded = 0;
  const release = action("看過了，沒有姓名", async () => {
    if (!(await ask("放行畫面", ["確認畫面上沒有姓名？放行後機器人看得到這些畫面。"], "放行"))) return "";
    await call("/api/release", { batch: S.batch, code: S.work.code });
    await reload();
    return "已放行";
  }, { disabled: true });
  const strip = h("div", { class: "viewer" });
  const show = button(`看原始畫面（${m.raw_frames.length} 張）`, () => {
    show.disabled = true;
    strip.replaceChildren(thumbs(m.raw_frames, "raw", () => {
      loaded += 1;
      if (loaded >= m.raw_frames.length) release.disabled = false;
    }, (f, i) => zoom(m.raw_frames, i, "raw")), release);
  });
  return [h("p", { class: "banner" }, "畫面裡有沒有姓名，還沒檢查　", show), strip];
}

// 學習單原本的樣子：只有題目，學生的答案填在原位。放進 shadow DOM，樣式不會跑到評分頁
function fillSheet(root, sections) {
  const said = new Map(sections.map((q) => [q.qid, q.segments.map((t) => t.text)]));
  root.querySelectorAll("[data-q]").forEach((e) => {
    const lines = said.get(e.dataset.q) || [];
    const all = "、" + lines.join("、") + "、";
    if (e.dataset.write) {
      e.classList.add("qs-write");
      e.textContent = lines.join("\n") || "沒有寫";
      e.classList.toggle("qs-none", !lines.length);
    } else if (e.dataset.mark) {
      if (lines[0]) e.classList.add("mk-" + lines[0]);
    } else if (e.dataset.star) {
      const on = Number(e.dataset.val) <= Number(lines[0] || 0);
      e.textContent = on ? "★" : "☆";
      e.classList.add("qs-star");
    } else {
      const v = { True: "1", False: "0" }[lines[0]] || null;
      const on = v !== null && /^[01]$/.test(e.dataset.val) ? v === e.dataset.val : all.includes("、" + e.dataset.val + "、") || all.includes("「" + e.dataset.val + "」");
      e.classList.add(on ? "qs-on" : "qs-off");
    }
  });
  root.querySelectorAll("[data-card]").forEach((c) => {
    if (!c.dataset.card.split(" ").some((q) => said.has(q) && said.get(q).length)) c.classList.add("qs-empty");
  });
}
const SHEET_CSS = `:host{display:block;color:#1e293b;font-size:16px;line-height:1.6}
[data-card]{margin-bottom:14px}[data-card]>*{margin-bottom:0!important}
button,div,p,span{pointer-events:none}button{cursor:default}img{max-width:100%;height:auto}
.qs-on{outline:3px solid #0062C4;outline-offset:1px;background:#0062C4!important;color:#fff!important;font-weight:700}
.qs-on *{color:#fff!important}.qs-off{opacity:.5}.qs-star{color:#B96A00!important;font-size:28px}
.qs-write{white-space:pre-wrap;overflow-wrap:anywhere;width:100%!important;max-width:none!important;min-height:44px;height:auto!important;background:#FFF8EC!important;border:2px solid #0062C4;border-radius:12px;padding:8px 12px;font-weight:700;text-align:left}
.qs-none{border:2px dashed #94a3b8;color:#64748b;font-weight:400}
.qs-extra{background:#FFF8EC;border:4px solid #7dd3fc;border-radius:24px;padding:20px}.qs-extra p{margin:0 0 8px;font-size:20px;font-weight:700}
.qs-empty{position:relative}.qs-empty::after{content:"沒有作答";position:absolute;top:12px;right:16px;font-size:13px;color:#64748b;background:#FFF8EC;border-radius:8px;padding:2px 8px}`;
const sheetCache = {};
async function sheetPaper(host) {
  const batch = S.batch, sections = S.work.sections;
  sheetCache[batch] = sheetCache[batch] || call("/api/sheet?" + qs({ batch }));
  let sheet;
  try { sheet = await sheetCache[batch]; } catch (e) { delete sheetCache[batch]; throw e; }
  const root = host.shadowRoot || host.attachShadow({ mode: "open" });
  const css = new CSSStyleSheet();
  css.replaceSync(sheet.css + SHEET_CSS);
  root.adoptedStyleSheets = [css];
  const asked = new Set(sections.map((q) => q.qid));  // 這一班的版本沒有的題目不顯示
  root.replaceChildren(...sheet.cards.filter((c) => c.qids.some((q) => asked.has(q))).map((c) => {
    const box = h("div", { "data-card": c.qids.join(" ") });
    box.append(...document.importNode(new DOMParser().parseFromString(c.html, "text/html").body, true).childNodes);
    return box;
  }));
  root.querySelectorAll("img").forEach((i) => { i.loading = "eager"; });
  const shown = new Set(sheet.cards.flatMap((c) => c.qids));
  root.append(...sections.filter((q) => !shown.has(q.qid) && q.segments.length).map((q) => h("div", { class: "qs-extra", "data-card": q.qid },
    h("p", null, q.prompt || q.title), h("div", { "data-q": q.qid, "data-write": "1" }))));  // 底稿沒有的題目也要看得到答案
  fillSheet(root, sections);
}

function textPaper(person, pkg) {
  const qsec = S.work.sections;
  if (qsec && S.work.sheet) {
    const words = h("div", { hidden: S.words !== true }, qsec.map((q) => h("section", { class: "qsec", "data-qid": q.qid }, h("h3", null, q.prompt || q.title),
      q.empty ? h("p", { class: "blank" }, q.empty) : q.segments.map(seg))));
    const host = h("div", { class: "sheet-view", hidden: S.words === true });
    const flip = button(S.words ? "看學習單" : "只看答案", () => showWords(!S.words), { class: "link", id: "sheet-flip" });
    run(async () => { await sheetPaper(host); return ""; });
    return h("article", { class: "paper with-sheet" }, paperHead(person), h("div", { class: "sheet-tools" }, flip), host, words);
  }
  let body;
  if (qsec) {
    body = qsec.map((q) => h("section", { class: "qsec", "data-qid": q.qid }, h("h3", null, q.prompt || q.title),
      q.empty ? h("p", { class: "blank" }, q.empty) : q.segments.map(seg)));
  } else {
    let last = null;
    body = (pkg.text || []).map((t) => {
      const name = t.group || t.label || t.section || (typeof t.at === "string" && !/^(p|s|seg)?[-_ ]?\d+$/i.test(t.at) ? t.at : "") || t.prompt || "";
      const head = name && name !== last ? h("h3", null, name) : null;
      last = name;
      return [head, seg(t)];
    });
  }
  return h("article", { class: "paper" }, paperHead(person), body);
}

function drawContent(box) {
  const { package: pkg, media: m, person } = S.work;
  const out = pkg.problems.map((p) => h("p", { class: "banner" }, plain(p)));
  if (S.work.twins.length) {
    out.unshift(h("p", { class: "alike" }, S.work.twins.map((t) => h("button", { type: "button", class: "link", onclick: () => openWork(t.code) }, twinText([t])))));
  }
  const unchecked = pkg.frames_state === "unchecked";
  if (unchecked) out.push(...releaseCard(m));
  const text = pkg.text || [];
  const frames = unchecked ? [] : m.frames;
  const code = text.some((t) => t.rows);
  if (m.video) out.push(h("div", { class: "viewer" }, h("video", { id: "video", controls: true, preload: "metadata", src: media("/media/video") })));
  if (pkg.view === "pages" && frames.length) {
    out.push(h("div", { class: "viewer" },
      h("div", { class: "slide" }, h("button", { type: "button", "aria-label": "放大這一頁", onclick: () => zoom(m.frames, S.pageNo) }, h("img", { id: "pageimg" }))),
      h("div", { class: "strip" }, frames.map((f, i) => h("button", { type: "button", "data-frame": f.id, title: frameName(f) || `第 ${i + 1} 頁`, onclick: () => showPage(i) },
        h("img", { src: frameSrc(f), alt: frameName(f) || `第 ${i + 1} 頁` })))),
      text.map((t) => h("p", { class: "note seg", "data-seg": t.at, "data-page": t.page || null }, h("span", { class: "body" }, t.text)))));
  } else {
    if (code && frames.length) {
      out.push(h("div", { class: "stage-shot" }, h("button", { type: "button", "aria-label": "放大畫面", onclick: () => zoom(m.frames, 0) },
        h("img", { src: frameSrc(frames[0]), alt: frameName(frames[0]) || "作品畫面" }))));
    }
    const rest = code ? frames.slice(1) : frames;
    const others = rest.length ? thumbs(rest, "frames", null, (f, i) => { if (pkg.view === "video" && m.video) seek(f.time); else zoom(rest, i); }) : null;
    if (others && !code) out.push(others);
    if (pkg.transcript && pkg.transcript.length) {
      out.push(h("article", { class: "paper" }, paperHead(person), h("h3", null, "影片裡說的話"), pkg.transcript.map((t) => h("p", { class: "seg", "data-start": t.start },
        h("button", { type: "button", class: "time", onclick: () => seek(t.start) }, clock(t.start)), h("span", { class: "body" }, t.text)))));
    }
    if (code) out.push(...[...codePaper(text), others].filter(Boolean));  // 造型放在程式後面，先看到舞台和積木
    else if (text.length || S.work.sections) out.push(textPaper(person, pkg));
    if (pkg.metrics.length && pkg.view !== "text") out.push(h("p", { class: "note" }, pkg.metrics.map((x) => `${x.name} ${x.value}`).join("　　")));
  }
  box.replaceChildren(...out);
  if (pkg.view === "pages" && frames.length) showPage(S.pageNo);
}

function seek(t) {
  const v = $("#video");
  if (!v) return;
  const goTo = () => { v.pause(); v.currentTime = t; };
  if (v.readyState) goTo(); else v.addEventListener("loadedmetadata", goTo, { once: true });
  v.scrollIntoView({ block: "nearest" });
}

// 忽略空白與全半形差異，回傳 quote 在原文的 [起, 迄)
function locate(text, quote) {
  let norm = "";
  const at = [];
  for (let i = 0; i < text.length; i += 1) {
    for (const c of text[i].normalize("NFKC")) if (!/\s/.test(c)) { norm += c; at.push(i); }
  }
  const q = String(quote).normalize("NFKC").replace(/\s+/g, "");
  const p = q ? norm.indexOf(q) : -1;
  return p < 0 ? null : [at[p], at[p + q.length - 1] + 1];
}

function clearMarks() {
  document.querySelectorAll("#content .seg .body").forEach((n) => {
    n.querySelectorAll(".tag").forEach((t) => t.remove());
    n.textContent = n.textContent;
  });
}

function clearHits() {
  document.querySelectorAll("#content .hit").forEach((n) => n.classList.remove("hit"));
  clearMarks();
}

const evidenceOf = (row) => [row.evidence, (row.checks || []).map((c) => c.evidence)].flat(3).filter((v) => v && typeof v === "object");
const LEVEL = { done: "做到", part: "部分", none: "沒做到", ask: "要你決定" };
const RANK = ["done", "part", "none", "ask"];

function levelOf(e, open) {
  if (open.has(e.row.id)) return "ask";
  const points = !e.points || e.points.value === "" ? null : Number(e.points.value);
  if (points === null) return null;
  return points >= e.row.max ? "done" : points ? "part" : "none";
}

// 每一處引用都黏著「項目：結果」；同一句被幾項引用就排幾個標籤
function paintMarks(active) {
  clearMarks();
  if (!S.edits || S.edits.covered || !S.work) return;
  const open = new Set(undecided().map((e) => e.row.id));
  const spots = new Map();
  for (const e of S.edits.items) {
    const level = !e.skipped && levelOf(e, open);
    if (!level) continue;
    for (const ev of evidenceOf(e.row)) {
      if (ev.quote === undefined && ev.segment === undefined) continue;
      let node = ev.segment !== undefined ? document.querySelector(`#content [data-seg="${CSS.escape(String(ev.segment))}"]`) : null;
      let range = null;
      if (ev.quote !== undefined) {
        for (const n of node ? [node] : document.querySelectorAll("#content .seg")) {
          const body = n.querySelector(".body");
          range = body && locate(body.textContent, ev.quote);
          if (range) { node = n; break; }
        }
      }
      const body = node && node.querySelector(".body");
      if (!body) continue;
      if (!spots.has(body)) spots.set(body, []);
      spots.get(body).push({ range: range || [0, body.textContent.length], id: e.row.id, title: e.row.title, level });
    }
  }
  for (const [body, list] of spots) {
    const text = body.textContent;
    const out = [];
    let at = 0;
    list.sort((a, b) => a.range[0] - b.range[0]);
    for (let i = 0; i < list.length;) {
      const from = list[i].range[0];
      let to = list[i].range[1];
      const same = [list[i]];
      for (i += 1; i < list.length && list[i].range[0] < to; i += 1) { same.push(list[i]); to = Math.max(to, list[i].range[1]); }
      const items = [...new Map(same.map((x) => [x.id, x])).values()];
      const worst = RANK[Math.max(...items.map((x) => RANK.indexOf(x.level)))];
      const on = items.some((x) => x.id === active) ? " on" : "";
      out.push(text.slice(at, from), h("mark", { class: worst + on, "data-item": items.map((x) => x.id).join(" ") }, text.slice(from, to)),
        ...items.map((x) => h("span", { class: "tag " + x.level }, `${x.title}：${LEVEL[x.level]}`)));
      at = to;
    }
    body.replaceChildren(...out, text.slice(at));
  }
}

function markText(node, range) {
  const body = node.querySelector(".body");
  if (!body) return;
  const t = body.textContent;
  const [a, b] = range || [0, t.length];
  body.replaceChildren(t.slice(0, a), h("mark", null, t.slice(a, b)), t.slice(b));
}

// 學習單與純答案切換；看評分依據時要標出原文，先切到純答案
function showWords(on) {
  const flip = $("#sheet-flip");
  if (!flip) return;
  S.words = on;
  flip.textContent = on ? "看學習單" : "只看答案";
  const host = document.querySelector("#content .sheet-view");
  host.hidden = on;
  host.nextElementSibling.hidden = !on;
}

function showEvidence(ev) {
  if (ev.quote !== undefined || ev.segment !== undefined) showWords(true);
  clearHits();
  const frames = S.work.media.frames;
  const paged = Boolean($("#pageimg"));
  if (ev.page !== undefined && paged) showPage(Math.max(0, frames.findIndex((x) => x.page === Number(ev.page))));
  if (ev.frame !== undefined) {
    const i = frames.findIndex((x) => x.id === ev.frame);
    if (paged && i >= 0) showPage(i);
    const fig = document.querySelector(`#content figure[data-frame="${CSS.escape(String(ev.frame))}"]`);
    if (fig) { fig.classList.add("hit"); fig.scrollIntoView({ block: "nearest" }); }
    if (i >= 0) seek(frames[i].time);
  }
  if (ev.time !== undefined) seek(seconds(ev.time));
  let target = ev.segment !== undefined ? document.querySelector(`#content [data-seg="${CSS.escape(String(ev.segment))}"]`) : null;
  let range = null;
  if (ev.quote !== undefined) {
    const pool = target ? [target] : [...document.querySelectorAll("#content .seg")];
    for (const node of pool) {
      const body = node.querySelector(".body");
      range = body && locate(body.textContent, ev.quote);
      if (range) { target = node; break; }
    }
  }
  if (!target) return;
  if (paged && target.dataset.page) showPage(Math.max(0, frames.findIndex((x) => x.page === Number(target.dataset.page))));
  markText(target, range);
  if (target.dataset.start !== undefined && ev.time === undefined) seek(Number(target.dataset.start));
  target.scrollIntoView({ block: "nearest" });
}

// 問到哪一題，作品就捲到那裡
function focusWork(row, ev) {
  const list = Array.isArray(ev) ? ev : ev ? [ev] : [];
  clearHits();
  if (list.length) showEvidence(list[0]);
  paintMarks(row.id);
  const hit = document.querySelector(`#content mark[data-item~="${CSS.escape(String(row.id))}"]`);
  if (hit) hit.scrollIntoView({ block: "nearest" });
  const section = row.qid ? document.querySelector(`#content .qsec[data-qid="${CSS.escape(String(row.qid))}"]`) : null;
  if (section) {
    section.classList.add("hit");
    section.scrollIntoView({ block: "nearest" });
  }
}

function evidence(list) {
  const arr = Array.isArray(list) ? list : list ? [list] : [];
  return arr.filter((e) => e && typeof e === "object").map((ev) => {
    const parts = [];
    if (ev.time !== undefined) parts.push(`時間 ${typeof ev.time === "number" ? clock(ev.time) : ev.time}`);
    if (ev.frame !== undefined) {
      const f = S.work.media.frames.find((x) => x.id === ev.frame);
      parts.push("看圖" + (f && frameName(f) ? `：${frameName(f)}` : ""));
    }
    if (ev.page !== undefined) parts.push(`第 ${ev.page} 頁`);
    if (ev.quote !== undefined) parts.push(`「${ev.quote}」`);
    else if (ev.segment !== undefined) parts.push("看這一段");
    return h("button", { type: "button", class: "link", title: parts.join(" "), onclick: () => showEvidence(ev) }, parts.join(" "));
  });
}

// ---------- 分數與決定 ----------

const METRIC = [[/^duration = (.*)$/, "長度 $1 秒"], [/^chars = (.*)$/, "字數 $1"], [/^segments = (.*)$/, "段落數 $1"]];
const note = (n) => plain(METRIC.reduce((s, [re, to]) => s.replace(re, to), String(n)));
const pickKey = () => `${S.batch}/${S.work.code}/${S.work.state.judgement_no}/`;

function dirty() {
  if (!S.edits) return false;
  const c = changes();
  return c.items.length > 0 || c.praise !== null || c.suggestion !== null || Boolean(c.overall) || forcedItems().length > 0;
}

const teacherComment = (e) => (e.comment.value !== e.before.comment || e.row.comment_source === "teacher" ? e.comment.value : null);

function changes() {
  const items = [];
  for (const e of S.edits.items) {
    const points = e.points ? e.points.value.trim() : "";
    const comment = e.comment.value;
    const scoreChanged = e.points !== null && points !== e.before.points;
    if (!scoreChanged && comment === e.before.comment) continue;
    const keep = e.points !== null && points !== "" && (scoreChanged || e.row.source === "teacher" || (e.row.status === "待確認" && S.edits.force.has(e.row.id)));
    items.push({ id: e.row.id, points: keep ? Number(points) : null, comment: teacherComment(e) });
  }
  const val = (e) => (!e || e.input.value === e.before ? null : e.input.value);
  const out = { items, praise: val(S.edits.praise), suggestion: val(S.edits.suggestion) };
  const o = S.edits.overall;
  const text = o.score.value.trim();
  if (text !== o.before.score || (text && o.reason.value !== o.before.reason)) {
    out.overall = { score: text === "" ? null : Number(text), reason: o.reason.value,
      blind: S.hide && !localStorage.getItem(seenKey(S.work.code)) };
  }
  return out;
}

// 選了答案、分數和機器人原本一樣的項目，也要記成老師決定了
function forcedItems() {
  const changed = new Set(changes().items.map((i) => i.id));
  return S.edits.items.filter((e) => e.points && S.edits.force.has(e.row.id) && !changed.has(e.row.id) && e.points.value !== "")
    .map((e) => ({ id: e.row.id, points: Number(e.points.value), comment: teacherComment(e) }));
}

function checkMine() {
  const mine = S.edits.overall.score;
  const v = mine.value.trim();
  if (mine.validity.badInput || (v !== "" && !(Number.isInteger(Number(v)) && v >= 0 && v <= 100))) throw new Error("總分要填 0 到 100 的整數");
}

async function saveAll() {
  if (!dirty()) return false;
  checkMine();
  const forced = forcedItems();
  const c = changes();
  await call("/api/save", Object.assign({ batch: S.batch, code: S.work.code }, c, { items: c.items.concat(forced) }));
  S.edits = null;
  return true;
}

// 把目前作品的狀態整理成可編輯的欄位；答過的答案從 S.picks 放回來
function buildEdits(state, hidden) {
  const whole = (v) => (v === null || v === undefined ? "" : String(v));
  const field = (props) => h(props.rows ? "textarea" : "input", props);
  S.edits = { items: [], force: new Set(), covered: hidden };
  const mine = field({ class: "num", type: "number", min: 0, max: 100, step: 1, "aria-label": "我給的總分", value: whole(state.teacher_total) });
  const reason = field({ maxlength: 200, value: state.teacher_reason || "", "aria-label": "一句理由", placeholder: "一句理由" });
  S.edits.overall = { score: mine, reason, before: { score: mine.value, reason: reason.value } };
  for (const key of ["praise", "suggestion"]) {
    const input = field({ rows: 3, value: state[key] || "", "aria-label": key === "praise" ? "做到什麼" : "可以改的地方" });
    if (!hidden) S.edits[key] = { input, before: input.value };
  }
  if (hidden) return;
  for (const row of state.items) {
    const comment = field({ rows: 2, value: row.comment || "", "aria-label": row.title + " 評語" });
    const skipped = (state.skipped || []).includes(row.id);  // 看不到版面，這一項不計分
    const points = row.mode === "feedback" || skipped ? null
      : field({ class: "num", type: "number", min: 0, max: row.max, step: 1, "aria-label": row.title + " 得分", value: whole(row.points) });
    const entry = { row, points, comment, skipped, before: { points: points ? points.value : "", comment: comment.value }, picked: {} };
    if (row.status === "待確認" && points) {
      entry.base = row.decide ? row.decide.base : 0;
      entry.asks = row.decide ? row.decide.questions : [];
      for (const q of entry.asks) {
        const n = S.picks[pickKey() + row.id + "/" + q.id];
        if (n !== undefined && q.options[n]) entry.picked[q.id] = q.options[n].points;
      }
      applyPicks(entry);
    }
    S.edits.items.push(entry);
  }
}

const itemSum = (e, extra) => e.base + e.asks.reduce((n, q) => n + (Object.assign({}, e.picked, extra)[q.id] || 0), 0);

function applyPicks(entry) {
  const done = entry.asks.length > 0 && entry.asks.every((q) => entry.picked[q.id] !== undefined);
  entry.points.value = done ? String(itemSum(entry)) : entry.before.points;
  if (done) S.edits.force.add(entry.row.id); else S.edits.force.delete(entry.row.id);
}

// 還沒決定的項目；老師直接給了總分就不用逐題決定
function undecided() {
  if (!S.edits || S.edits.covered || S.edits.overall.score.value.trim() !== "") return [];
  return S.edits.items.filter((e) => e.asks && !S.edits.force.has(e.row.id));
}

const valueOf = (e) => (e.points.value === "" ? 0 : Number(e.points.value));
// 這一題是不是最後一個要決定的
const lastOne = (entry, q) => !undecided().some((e) => e !== entry) && entry.asks.every((x) => x === q || entry.picked[x.id] !== undefined);

// 換算總分只查程式端給的表
function totalIf(entry, points) {
  const { state } = S.work;
  const total = S.edits.items.reduce((n, e) => (e.points && e !== entry ? n + valueOf(e) - (e.row.points || 0) : n), state.total - (entry.row.points || 0) + points);
  const final = state.finals[total];
  return final === undefined ? null : final;
}

function shownScore() {
  const { state, package: pkg } = S.work;
  const mine = S.edits.overall.score.value.trim();
  if (mine !== "") return { n: mine, why: "你給的分數" };
  if (state.teacher_total !== null) return { n: "?", why: "已清掉你的分數" };
  if (!state.judged) return { n: "?", why: "還沒評" };
  let total = 0;
  let changed = false;
  for (const e of S.edits.items) {
    if (!e.points) continue;
    total += valueOf(e);
    changed = changed || e.points.value !== e.before.points || S.edits.force.has(e.row.id);
  }
  const final = changed ? (pkg.status === "unreadable" ? null : state.finals[total]) : state.final;
  return { n: final === null || final === undefined ? "?" : String(final), why: !changed && state.anchored ? "依成績錨點" : "" };
}

const questions = () => S.edits.items.filter((e) => e.asks).flatMap((entry) => entry.asks.map((q) => ({ entry, q })));

function currentQuestion() {
  const all = questions();
  if (S.focusQ) {
    const found = all.find((x) => x.entry.row.id === S.focusQ.item && x.q.id === S.focusQ.q);
    if (found) return found;
  }
  const open = new Set(undecided().map((e) => e.row.id));
  return all.find((x) => open.has(x.entry.row.id) && x.entry.picked[x.q.id] === undefined) || null;
}

function pickAnswer(entry, q, n) {
  say("");
  S.picks[pickKey() + entry.row.id + "/" + q.id] = n;
  entry.picked[q.id] = q.options[n].points;
  applyPicks(entry);
  S.focusQ = null;
  refreshJudge(true);
}

// ---------- 評分欄 ----------

function headNode() {
  const { state } = S.work;
  if (S.edits.covered) {
    return h("div", { class: "head blind" }, h("h2", { class: "cap" }, "我給的總分"), S.edits.overall.score, S.edits.overall.reason);
  }
  const cur = S.editing ? null : currentQuestion();
  if (cur) {
    const { entry, q } = cur;
    const picked = entry.picked[q.id];
    const problem = q.problem && q.problem !== RESULT.unsure ? (q.result === "yes" ? "機器人說有做到，但" : "") + plain(q.problem) : "";
    const tip = [problem, q.comment].filter(Boolean).join("　");
    return h("div", { class: "head ask" + (q.options.length > 2 ? " tall" : "") }, h("h2", { title: tip || null }, q.text),
      choiceBox(q, q.options.map((o, n) => {
        const final = lastOne(entry, q) ? totalIf(entry, itemSum(entry, { [q.id]: o.points })) : null;
        return choice(n + 1, final === null ? null : String(final), o.text,
          picked === undefined ? null : picked === o.points, () => pickAnswer(entry, q, n));
      })));
  }
  const manual = S.editing ? null : undecided().find((e) => !e.asks.length);
  if (manual) {
    return h("div", { class: "head ask" }, h("h2", null, `「${manual.row.title}」給幾分？`),
      button("打開評分細節", () => { S.editing = true; refreshJudge(); }));
  }
  const s = shownScore();
  return h("div", { class: "head score" }, h("b", { id: "total" }, s.n),
    h("button", { type: "button", title: "改分數或改決定", onclick: () => { S.editing = !S.editing; refreshJudge(); } }, S.editing ? "完成" : "改分數"),
    s.why ? h("span", { class: "why" }, s.why) : null);
}

const mark = (e) => {
  const points = e.points.value === "" ? null : Number(e.points.value);
  if (points === null) return null;
  const level = points >= e.row.max ? "done" : points ? "part" : "none";
  return h("span", { class: "state level " + level }, level === "done" ? icon("check") : h("i", { class: "mk " + level }), LEVEL[level]);
};

// 沒全做到的原因：先看沒做到的檢核點，沒有就用這一項的評語
const reasonOf = (row) => (row.checks || []).filter((c) => c.result && c.result !== "yes").map((c) => c.comment || c.label).filter(Boolean).join("；") || row.comment || row.level_desc || "";

function itemsNode() {
  const { state } = S.work;
  const open = new Set(undecided().map((e) => e.row.id));
  const rows = S.edits.items.filter((e) => e.points || e.skipped).map((e) => {
    if (e.skipped) return h("li", null, e.row.title, h("span", { class: "state" }, "沒看到版面，不計分"));
    const waiting = open.has(e.row.id);
    const pick = () => {
      const q = e.asks && e.asks[0];
      S.editing = false;
      S.focusQ = q ? { item: e.row.id, q: q.id } : null;
      refreshJudge(true);
      if (!q) focusWork(e.row, e.row.evidence || (e.row.checks || []).map((c) => c.evidence).flat().filter(Boolean)[0]);
    };
    return h("li", { class: waiting ? "ask" : "", role: "button", tabindex: "0", onclick: pick,
      onkeydown: (ev) => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); ev.stopPropagation(); pick(); } } },
    e.row.title, waiting || !state.judged && e.row.source !== "teacher" ? null : mark(e),
    !waiting && e.points.value !== "" && Number(e.points.value) < e.row.max && reasonOf(e.row) ? h("small", { class: "reason" }, reasonOf(e.row)) : null);
  });
  return rows.length ? h("ul", { class: "box items" }, rows) : null;
}

// 改分數：每一項的分數、評語、機器人看到什麼
function editNode() {
  const { state } = S.work;
  const item = (e) => {
    const row = e.row;
    const notes = (row.notes || []).filter((n) => !(row.checks || []).some((c) => String(n).startsWith(c.id + "：")) && !String(n).startsWith("要你決定："));
    return h("div", null, h("div", { class: "line" }, h("b", null, row.title), e.points ? h("span", null, e.points, `／${row.max}`) : null),
      notes.map((n) => h("small", null, note(n))),
      (row.checks || []).map((c) => [h("small", null, `${c.label || c.desc}：${RESULT[c.result] || "沒有作答"}`, c.comment ? `。${c.comment}` : ""),
        h("div", { class: "links" }, evidence(c.evidence))]),
      h("div", { class: "links" }, evidence(row.evidence)), e.comment,
      row.source === "teacher" ? action("改回機器人的分數", async () => {
        await saveAll();
        await call("/api/save", { batch: S.batch, code: S.work.code, items: [{ id: row.id, points: null, comment: null }] });
        await reload();
        return "已改回";
      }, { class: "link" }) : null);
  };
  const total = h("div", null, h("div", { class: "line" }, h("b", null, "總分"), S.edits.overall.score), S.edits.overall.reason,
    state.teacher_total === null ? null : action("清除我的分數", async () => {
      S.edits.overall.score.value = "";
      await saveAll();
      await reload();
      return "已清除";
    }, { class: "link" }));
  return h("div", { class: "box edit" }, total, S.edits.items.map(item));
}

// 給學生的話：平時是兩段文字，點一下才變輸入框
function wordsNode(w) {
  const line = (key) => {
    const field = S.edits[key];
    const p = h("p", { tabindex: "0", title: "點一下修改" }, field.input.value);
    const edit = () => {
      p.replaceWith(field.input);
      field.input.focus();
    };
    p.addEventListener("click", edit);
    p.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); e.stopPropagation(); edit(); } });
    field.input.onblur = () => {
      p.textContent = field.input.value;
      field.input.replaceWith(p);
      if (w.confirmed) run(async () => ((await saveAll()) ? (await reload(), "已儲存") : ""));  // 已確認的沒有確認鈕，離開欄位就存
    };
    return p;
  };
  return [h("h2", { class: "cap" }, "給學生的話"), h("div", { class: "box words" }, line("praise"), line("suggestion"))];
}

function alerts(w) {
  const { state } = S.work;
  const out = [];
  if (!S.view.rubric_id) out.push(["還沒有評分標準", button("選評分標準", () => go("rubric"), { class: "link" })]);
  if (state.stale) out.push(["作品或評分標準改過了，要請 Claude 重評"]);
  else if (w.label === "待評" || w.label === "處理中") {
    const book = S.overview.batches.find((b) => b.id === S.batch);
    const text = book ? `繼續評「${book.title}」還沒評的作品（作業 ${book.id}）` : "";
    out.push(book ? ["還沒評 ", toClaude(text), " ", action("複製", () => copy(text), { class: "link" })] : ["還沒評。跟 Claude 說：繼續評這份作業"]);
  }
  if (onlySaved(w) && !(S.work.package.problems || []).some((p) => p.startsWith("只有存檔"))) out.push(["學生只有存檔，還沒繳交"]);
  if (w.label === "讀不到") out.push(["作品讀不到，請打開確認"]);
  return out.map((parts) => h("p", { class: "alert" }, parts));
}

// 底部：上一份、主按鈕
function actions(primary) {
  const prev = neighbor(-1);
  if (!primary) {
    const next = neighbor(1);
    primary = h("button", { type: "button", class: "primary", id: "primary", disabled: !next, onclick: () => next && openWork(next.code) }, "看下一份");
  }
  return h("div", { class: "actions" }, h("button", { type: "button", class: "icon-btn", id: "prev", title: "上一份（↑）", "aria-label": "上一份", disabled: !prev,
    onclick: () => prev && openWork(prev.code) }, icon("chevron-left")), primary);
}

const ANCHOR_TIP = "以這個分數，當作和這份完成度相似的標準。可以設很多份；分數相同的，每一份都是這個分數的標準。Claude 評分時會先參考。";
function anchorNode(w) {
  const { state } = S.work;
  if (state.final === null && !state.anchor) return null;
  const on = state.anchor;
  return h("div", { class: "anchor-line" },
    action(on ? "取消成績錨定" : "設為成績錨定", async () => {
      await saveAll();
      await call("/api/anchor", { batch: S.batch, code: w.code, on: !on });
      await reload();
      return on ? "已取消錨定" : "已設為成績錨點";
    }, { class: on ? "on" : "", id: "anchor" }),
    h("span", { class: "tip", tabindex: "0", role: "note", "aria-label": ANCHOR_TIP }, "?", h("span", { class: "tip-text", "aria-hidden": "true" }, ANCHOR_TIP)));
}

function bodyNodes(w) {
  if (S.edits.covered) return [headNode()];
  const waiting = w.label === "待評" || w.label === "處理中";
  return [...alerts(w), waiting && !S.editing ? null : headNode(), anchorNode(w), itemsNode(), S.editing ? editNode() : null, ...wordsNode(w),
    w.confirmed ? action("取消確認", async () => {
      await call("/api/confirm", { batch: S.batch, works: [{ code: w.code }], confirmed: false });
      await reload();
      return "已取消確認";
    }, { class: "link" }) : null].filter(Boolean);
}

function drawJudge(box, w) {
  const { state, code } = S.work;
  const hidden = S.hide && state.teacher_total === null && !state.confirmed;
  if (!hidden) localStorage.setItem(seenKey(code), "1");
  buildEdits(state, hidden);
  const scroller = box.querySelector(".insp-body");
  const keep = box.dataset.code === code && scroller ? scroller.scrollTop : 0;
  box.dataset.code = code;
  let primary = null;
  const waiting = w.label === "待評" || w.label === "處理中";
  if (hidden) {
    primary = action("存我的分數", async () => {
      if (S.edits.overall.score.value.trim() === "") throw new Error("先填分數");
      await saveAll();
      await reload();
      return "已儲存";
    }, { class: "primary", id: "primary" });
  } else if (!state.confirmed && !waiting && S.view.rubric_id) {
    primary = action([nextTodo() ? "確認，看下一份" : "確認", h("kbd", null, "Enter")], confirmNext, { class: "primary", id: "primary" });
  }
  const body = h("div", { class: "insp-body" }, bodyNodes(w));
  box.replaceChildren(body, actions(primary), sign("sign-s"));
  body.scrollTop = keep;
  S.edits.overall.score.addEventListener("input", () => { if (!hidden) paintPrimary(); });
  paintPrimary();
  paintMarks();
  // 換到一件新的，作品捲到第一題要決定的地方
  const opened = pickKey();
  if (S.focused !== opened) {
    const cur = !hidden && currentQuestion();
    if (cur) focusWork(cur.entry.row, cur.q.evidence);
    S.focused = opened;
  }
}

// 只重畫分數和項目，其他欄位（含打到一半的字）留著
function refreshJudge(move) {
  const w = S.view.works.find((x) => x.code === S.code);
  const body = $("#judge .insp-body");
  const keep = body.scrollTop;
  const total = $("#total") && $("#total").textContent;
  body.replaceChildren(...bodyNodes(w));
  body.scrollTop = move ? 0 : keep;
  paintPrimary();
  paintMarks();
  UI.pop(body.querySelector('.choice[aria-pressed="true"] .ico'));
  if ($("#total") && $("#total").textContent !== total) UI.bump($("#total"));
  const cur = !S.editing && currentQuestion();
  if (move && cur) focusWork(cur.entry.row, cur.q.evidence);
  const first = move && body.querySelector('.choice[aria-pressed="true"], .choice');
  if (first) first.focus({ preventScroll: true });
}

// 還有沒決定的：看起來停用，但按了會帶到那一題
function paintPrimary() {
  const primary = $("#primary");
  if (!primary || (S.edits && S.edits.covered)) return;
  if (undecided().length) primary.setAttribute("aria-disabled", "true"); else primary.removeAttribute("aria-disabled");
}

function neighbor(step) {
  const list = queue();
  const at = list.findIndex((w) => w.code === S.code);
  return list[at + step] || null;
}

// 確認後要看的下一份：佇列裡下一個還沒確認、有東西可看的，找不到就從頭找
function nextTodo() {
  const list = queue();
  const at = list.findIndex((w) => w.code === S.code);
  return [...list.slice(at + 1), ...list.slice(0, at)].find((w) => w.has_work && !w.confirmed && w.label !== "待評" && w.label !== "處理中") || null;
}

async function confirmNext() {
  if (!S.work || S.work.code !== S.code) return "";  // 下一份還在讀：不替還沒看到的作品確認
  const open = undecided();
  if (open.length) {
    S.focusQ = null;
    S.editing = !currentQuestion();
    refreshJudge(true);
    throw new Error("還有要你決定的，先選答案。");
  }
  const next = nextTodo();
  const { state, code } = S.work;
  await saveAll();
  const r = await call("/api/confirm", { batch: S.batch, works: [{ code, judgement_no: state.judgement_no }] });
  if (!r.done) {
    await reload();
    if (r.failed[0].reason.includes("剛剛有更新")) return "這份剛重新評過，已換成新結果，看一下再按一次「確認」。";
    throw new Error(r.failed[0].reason);
  }
  S.edits = null;
  if (next) { S.code = next.code; S.work = null; S.dir = 1; syncHash(false); }
  await reload();
  return next ? "已確認" : "這份作業看完了";
}

// ---------- 評分標準 ----------

async function rubricPage() {
  if (!S.rubrics.length) S.rubrics = await call("/api/rubrics");
  const choose = (label) => {
    const sel = h("select", { "aria-label": label }, S.rubrics.map((r) => h("option", { value: r.id }, r.title)));
    if (S.view.rubric_id) sel.value = S.view.rubric_id;
    return frow(label, sel, action("改用這一套", async () => {
      await call("/api/rubric_assign", { batch: S.batch, id: sel.value });
      await reload();
      return "已換評分標準";
    }));
  };
  if (!S.view.rubric_id) {
    S.rubrics = await call("/api/rubrics");
    return [group("還沒有評分標準", frow("跟 Claude 說：幫這份作業擬評分標準"), choose("選一套現成的"))];
  }
  let r;
  try {
    r = await call("/api/rubric?" + qs({ id: S.view.rubric_id }));
  } catch (e) {
    return [group(S.view.rubric_title, frow(plain(e.message)), choose("換一套評分標準"))];
  }
  const rows = [];
  const removed = [];
  const list = h("div", { class: "box form rubric" });
  const sum = h("p", { class: "rubric-sum", role: "status" });
  const lines = (x) => x.look.value.split("\n").map((l) => l.trim()).filter(Boolean);
  const was = r.items.reduce((n, i) => n + i.points, 0);
  // 和存檔時的算法一樣（rubric_store._refit）：分段點照比例搬，換算分不動
  const fitted = (total) => {
    const steps = r.scale.steps;
    if (total === was) return steps.slice(1, -1);
    const out = [];
    for (const [x, y] of steps.slice(1, -1)) {
      const nx = Math.floor((2 * x * total + was) / (2 * was));
      if (nx > (out.length ? out[out.length - 1][0] : 0) && nx < total) out.push([nx, y]);
    }
    return out;
  };
  const recount = () => {
    const shown = rows.filter((x) => !x.hidden);
    const total = shown.reduce((n, x) => n + (Number(x.points.value) || 0), 0);
    shown.forEach((x) => { x.share.textContent = total ? `占 ${Math.round(100 * (Number(x.points.value) || 0) / total)}%` : ""; });
    let text = `滿分 ${total} 分`;
    if (r.scale && total) {
      text += ` → 成績 ${r.scale.min}～${r.scale.max}`;
      const mid = r.scale.steps ? fitted(total) : [];
      if (mid.length) text += "（" + mid.map(([x, y]) => `拿 ${x} 分得 ${y}`).join("、") + "）";
    }
    const last = removed[removed.length - 1];
    sum.replaceChildren(text, last ? button(`復原「${last.row.title.value || "新的項目"}」`, () => {
      removed.pop();
      rows.splice(last.at, 0, last.row);
      show();
    }, { class: "link" }) : "");
  };
  const show = (focus) => {
    const nodes = rows.filter((x) => !x.hidden).map((x) => x.card);
    list.replaceChildren(...nodes, h("button", { type: "button", class: "frow add", onclick: () => {
      const x = addRow({ title: "", points: 10, look: [], mode: "checklist" });
      show(x);
    } }, icon("plus"), "加一項"));
    recount();
    if (focus) focus.title.focus();
  };
  const addRow = (item) => {
    const row = { id: item.id, hidden: item.mode === "feedback",  // 給學生的話不配分，不列出，原樣保留
      title: h("input", { class: "path", value: item.title || "", "aria-label": "項目名稱", placeholder: "項目名稱" }),
      points: h("input", { class: "num", type: "number", min: 1, value: String(item.points ?? 0), "aria-label": "配分" }),
      look: h("textarea", { rows: Math.max(3, (item.look || []).length), value: (item.look || []).join("\n"), "aria-label": "會看什麼，一行一句", placeholder: "會看什麼，一行一句" }),
      share: h("small", { class: "share" }) };
    row.look.readOnly = item.mode === "auto";  // 程式自己算的項目只調配分
    // 配分比句子少時自動補到夠，不讓老師撞到錯誤
    const enough = () => {
      const least = item.mode === "checklist" ? Math.max(1, lines(row).length) : 1;
      if (Number(row.points.value) < least) row.points.value = String(least);
      recount();
    };
    row.points.addEventListener("input", recount);
    row.points.addEventListener("change", enough);
    row.look.addEventListener("change", enough);
    row.card = h("div", { class: "frow editing" },
      h("div", { class: "line" }, row.title, row.points, "分",
        h("button", { type: "button", class: "icon-btn danger", title: "刪掉這一項", "aria-label": "刪掉這一項", onclick: () => {
          const at = rows.indexOf(row);
          removed.push({ row, at });
          rows.splice(at, 1);
          show();
        } }, "×")),
      row.look, row.share);
    rows.push(row);
    return row;
  };
  r.items.forEach(addRow);
  show();
  const note = h("textarea", { rows: 4, value: r.context || "", "aria-label": "給 AI 的提醒" });
  const draftNow = () => JSON.stringify([rows.map((x) => [x.id, x.title.value.trim(), Number(x.points.value), lines(x)]), note.value.trim()]);
  const original = draftNow();
  const saveBtn = action("儲存並要求重評", async () => {
    if (draftNow() === original) return "沒有改到內容，不用重評";
    const items = rows.map((x) => {
      const item = { title: x.title.value.trim(), points: Number(x.points.value), look: lines(x) };
      if (x.id) item.id = x.id;
      return item;
    });
    if (items.some((i) => !i.title)) throw new Error("每一項都要有名稱");
    if (!items.some((i) => i.points > 0)) throw new Error("至少留一個有配分的項目");
    const using = S.overview.batches.filter((b) => b.rubric === r.id && b.counts);
    const judged = using.reduce((n, b) => n + b.counts.check + b.counts.ok + b.counts.done, 0);
    if (judged && !(await ask(`改「${r.title}」？`, [`用這份標準的 ${using.length} 份作業、最多 ${judged} 件評過的作品會變成「要重評」，AI 打的分數先收起來，重評後才回來。你自己改過的分數會保留。`], "儲存並重評"))) return "還沒儲存";
    const result = await call("/api/rubric_update", { id: r.id, changes: { items, context: note.value } });
    S.rubrics = [];
    S.asked = result.changed ? r.id : "";
    S.overview = await call("/api/overview");
    await reload();
    await render();
    if (result.problems && result.problems.length) return "存好了，但要注意：" + result.problems.join("；");
    return result.changed ? "存好了" : "沒有改到內容，不用重評";
  }, { class: "primary" });
  const users = S.overview.batches.filter((b) => b.rubric === r.id).length;
  const approve = h("div", { class: "box form" }, r.status === "draft"
    ? frow("這份是 AI 擬的。看完內容沒問題就按確認", action("確認評分標準", async () => {
      await call("/api/rubric_approve", { id: r.id });
      await render();
      return "已確認評分標準";
    }))
    : frow(h("span", { class: "dim" }, "這份評分標準你已經確認過了")));
  return [h("div", { class: "rubric-main" }, regrade(), h("h2", { class: "cap" }, r.title + (users > 1 ? `（${users} 份作業共用，改了會一起重評）` : "")), sum, list),
    h("aside", { class: "rubric-side" }, approve, h("h2", { class: "cap" }, "給 AI 的提醒"), note,
      h("div", { class: "actions-end" }, saveBtn),
      h("div", { class: "box form apart" }, choose("換一套評分標準")))];
}

// 網頁叫不動 AI：給老師一句可以直接貼給 Claude 的話
function regrade() {
  const n = S.view ? S.view.works.filter((w) => w.label === "需重評").length : 0;
  const book = n && S.overview.batches.find((b) => b.id === S.batch);
  if (!book) return null;
  const text = `請重評「${book.title}」裡需要重評的 ${n} 件作品（作業 ${book.id}），評分標準改過了。`;
  return h("div", { class: "regrade" }, h("span", null, `${n} 件要重評。把這句話交給 Claude：`), h("code", null, text),
    toClaude(text), action("複製", () => copy(text)));
}

// ---------- 設定 ----------

const NEXT_STEP = { classroom: "還沒接", platform: "還沒接", firebase: "還沒接" };
// 還沒接的時候，一句話說少了什麼
const WITHOUT = { classroom: "讀不到 Classroom 作業和雲端硬碟檔案", platform: "讀不到評分平台的作業，成績也送不過去",
  firebase: "讀不到學習單，也抓不到裡面的學生作品", canva: "抓不到學生的影片和手冊" };
const LOST = { platform: "找不到資料夾，可能被移走或改名", firebase: "找不到金鑰檔，可能被移走或改名" };
const unmet = (id, text) => h("span", { class: "dim" }, `${text}：${WITHOUT[id]}`);

async function settingsPage(main) {
  const here = location.hash;
  if (!main.querySelector(".kinds")) {  // 查連接狀態要幾秒，先換畫面
    formPage(main, "settings-page", [group("讀取設定中", ...[0, 1, 2, 3].map(() => frow(h("i", { class: "sk sk-line", style: { width: "200px" } }))))]);
  }
  const v = await call("/api/settings");
  S.rubrics = await call("/api/rubrics");
  if (location.hash !== here) return;  // 等的時候老師已經換頁了
  const src = Object.fromEntries(v.sources.map((x) => [x.id, x]));
  const detail = (id) => (v.detail[id] && typeof v.detail[id] === "object" ? v.detail[id] : {});
  const status = (id) => detail(id).missing ? h("span", { class: "dim" }, LOST[id])
    : src[id] && src[id].ready ? h("span", { class: "dim" }, "已接好") : unmet(id, src[id] ? NEXT_STEP[id] || "還沒接好" : "還不能用");
  const redraw = async (message) => { S.overview = await call("/api/overview"); await settingsPage(main); return message; };
  const pathRow = (label, value, path, okText) => {
    const input = h("input", { class: "path", value: value || "", "aria-label": label });
    return h("div", { class: "frow" }, input, action(okText, async () => {
      if (!input.value.trim()) throw new Error("先貼上路徑");
      await call(path, { path: input.value.trim() });
      return redraw("已儲存");
    }));
  };
  // 不常改的欄位收在「換一個…」底下，還沒接好就直接打開
  const fold = (summary, open, ...rows) => h("div", { class: "frow" }, h("details", { class: "full", open }, h("summary", null, summary), rows));
  const expired = detail("google").expired;
  const google = detail("google").connected || (src.classroom && src.classroom.ready);
  const platformDir = detail("platform").dir || "";
  const firebasePath = detail("firebase").path || "";
  const clientId = h("input", { "aria-label": "用戶端編號" });
  const secret = h("input", { type: "password", autocomplete: "off", "aria-label": "用戶端密鑰" });
  const connect = async () => {
    const r = await call("/api/google_connect", { client_id: clientId.value.trim(), secret: secret.value.trim() });
    window.location.href = r.url;
    return "";
  };
  const borrowed = detail("google").borrowed;
  const fields = () => [frow("用戶端編號", clientId), frow("用戶端密鑰", secret)];
  const drop = () => action("中斷連接", async () => {
    if (!(await ask("中斷 Google 連接", ["之後要讀 Classroom 作業，得重新連接。"], "中斷"))) return "";
    await call("/api/google_disconnect", {});
    return redraw("已中斷");
  });
  // 沿用評分平台的授權時沒有中斷鈕，自己另外連接的欄位收起來
  const googleGroup = borrowed ? group("Google Classroom",
    frow(h("span", { class: "dim" }, expired ? "登入過期，請到評分平台重新授權" : "已接好（沿用評分平台）")),
    detail("google").no_drive ? frow(h("span", { class: "dim" }, "讀不到雲端硬碟檔案，請到評分平台重新授權")) : null,
    fold("另外連接自己的 Google", false, fields(), frow(h("span"), action("連接 Google", connect))))
    : group("Google Classroom",
      frow(expired ? h("span", { class: "dim" }, "登入過期") : google ? (detail("google").account || "已接好") : status("classroom"),
        expired ? action("重新連接 Google", connect) : null, expired || google ? drop() : action("連接 Google", connect)),
      google && !expired ? null : fold(detail("google").client_set ? "換一組欄位" : "第一次要先填兩個欄位",
        !detail("google").client_set, fields()));
  const links = [
    group("收件匣資料夾", frow(h("span", { class: "dim", title: "照「作業／班級」放檔案，檔名含座號" }, v.folder || ""),
      action("打開資料夾", async () => { const r = await call("/api/open_folder", {}); return "已打開 " + r.folder; })),
      fold("換一個資料夾", false, pathRow("資料夾位置", v.folder, "/api/set_folder", "改用這個資料夾"))),
    googleGroup,
    canvaCard((detail("canva").state) || "none"),
    group("評分平台", frow(platformDir ? h("span", { class: "dim" }, detail("platform").running ? "已接好" : "已接好，讀作業前先開啟評分平台") : status("platform")),
      fold(platformDir ? "換一個資料夾" : "指定評分平台資料夾", !platformDir, pathRow("評分平台位置", platformDir, "/api/set_platform", "連接"))),
    group("學習單資料庫", frow(status("firebase")),
      fold("指定金鑰檔", !(src.firebase && src.firebase.ready), pathRow("金鑰檔位置", firebasePath, "/api/set_key", "連接"))),
  ];
  formPage(main, "settings-page", [links, skillsCard(v), kindsCard(v),
    group("手動加作品", h("div", { class: "frow" }, h("details", { class: "full" }, h("summary", null, "平常跟 Claude 說就好"), manualCards())))]);
}

const CANVA_TEXT = { ok: "已接好", expired: "登入過期", connecting: "登入後把視窗關掉" };

// 只換自己這一塊，老師正在填的其他欄位不受影響
function canvaCard(first) {
  const box = h("div");
  const draw = (state) => {
    const connect = action("連接 Canva", async () => {
      await call("/api/canva_connect", {});
      draw("connecting");
      return "";
    });
    const drop = action("中斷連接", async () => {
      if (!(await ask("中斷 Canva 連接", ["之後要抓學生的 Canva 作品，得重新登入。"], "中斷"))) return "";
      await call("/api/canva_disconnect", {});
      draw("none");
      return "已中斷";
    });
    const buttons = state === "connecting" ? [button("連接中", null, { disabled: true })]
      : state === "ok" ? [drop] : state === "expired" ? [connect, drop] : [connect];
    const text = state === "none" ? unmet("canva", "還沒接") : h("span", { class: "dim" }, CANVA_TEXT[state]);
    box.replaceChildren(group("Canva", frow(text, ...buttons)));
    if (state === "connecting") setTimeout(watch, 1500);
  };
  const watch = async () => {
    if (!box.isConnected) return;
    let state = "connecting";
    try { state = (await call("/api/canva_state")).state; } catch (e) { /* 下一次再試 */ }
    if (state === "connecting") { setTimeout(watch, 1500); return; }
    draw(state);
    say(state === "ok" ? "Canva 已接好" : "沒有完成登入");
  };
  draw(first);
  return box;
}

// ---------- 表件格式 ----------

function formsParts(forms) {
  const file = h("input", { type: "file", multiple: true, hidden: true, "aria-label": "選空白表件", accept: FORM_TYPES.join(","), onchange: () => run(async () => {
    const files = [...file.files];
    file.value = "";
    return files.length ? addForm(files) : "";
  }) });
  const text = (f) => `撰寫「${f.name}」。空白表件在 ${f.path}/，用這裡的檔案套版，成品另存，不要改到空白檔。`;
  return [h("div", { class: "roster-tools" }, h("button", { type: "button", class: "primary", onclick: () => file.click() }, "新增表件"), file),
    forms.length ? group("", forms.map((f) => h("div", { class: "frow skill" },
    h("div", null, h("b", null, f.name), h("p", { class: "dim", title: f.files.join("\n") }, f.note || f.files.join("、") || "資料夾裡還沒有檔案")),
    h("div", { class: "ctl" }, action("看空白表件", async () => { await call("/api/open_forms", { id: f.id }); return "已打開資料夾"; }, { "aria-label": "看空白表件 " + f.name }), action("複製", () => copy(text(f))), toClaude(text(f), "btn solid", "撰寫", f.skill)))))
    : h("p", { class: "dim" }, "還沒有表件")];
}

const FORM_TYPES = [".docx", ".doc", ".odt", ".pdf", ".xlsx", ".xls", ".ods"];

// 選好檔案、取個名稱，就複製進來；原本的檔案不動
async function addForm(files) {
  const bad = files.find((f) => !FORM_TYPES.some((t) => f.name.toLowerCase().endsWith(t)));
  if (bad) throw new Error(`「${bad.name}」不能用，請選 Word、Excel、ODF 或 PDF 檔`);
  const name = h("input", { value: files[0].name.replace(/\.[^.]+$/, ""), maxlength: "60", "aria-label": "表件名稱" });
  if (!(await ask("新增表件", [h("section", { class: "form-new" }, h("label", null, "表件名稱", name),
    h("p", { class: "dim" }, files.map((f) => f.name).join("、")))], "新增"))) return "";
  let id = "";
  for (const f of files) {
    const q = id ? { name: id, filename: f.name } : { name: name.value, filename: f.name, new: "1" };
    id = (await send("/api/form_file?" + qs(q), { method: "POST", body: f })).id;
  }
  await render();
  return "已新增表件";
}

// ---------- 技能檢視（只看，不能改） ----------

function skillsCard(v) {
  if (!v.skills.length) return null;
  return group("技能", v.skills.map((s) => h("div", { class: "frow skill" },
    h("div", null, h("b", null, s.name), h("p", { class: "dim", title: s.description }, s.description)),
    action("檢視", async () => { showSkill(await call("/api/skill?id=" + encodeURIComponent(s.id))); return ""; }, { "aria-label": "檢視 " + s.name }))));
}

function showSkill(s) {
  const doc = h("article", { class: "skill-doc" });
  const tabs = s.files.map((f, i) => button(f.title, () => pick(i)));
  const pick = (i) => {
    tabs.forEach((t, n) => t.setAttribute("aria-pressed", String(n === i)));
    doc.replaceChildren(...markdown(s.files[i].text));
    doc.scrollTop = 0;
  };
  pick(0);
  ask(s.name, [h("section", { class: "skill-view" }, tabs.length > 1 ? h("nav", null, tabs) : null, doc)], "關閉", "");
}

// 技能檔用到的 Markdown：標題、清單、表格、程式碼、粗體。一律當文字放進去，不當 HTML
function inline(text) {
  return text.split(/(`[^`]+`|\*\*.+?\*\*)/).filter(Boolean).map((t) =>
    /^`.+`$/.test(t) ? h("code", null, t.slice(1, -1)) : /^\*\*.+\*\*$/.test(t) ? h("b", null, inline(t.slice(2, -2))) : t);
}

function markdown(text) {
  const lines = text.split("\n"), out = [];
  const cells = (l) => l.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
  const item = /^(\s*)([-*]|\d+\.)\s+(.*)$/;
  for (let i = 0; i < lines.length; i++) {
    const l = lines[i], head = l.match(/^(#{1,6})\s+(.*)$/), li = l.match(item);
    if (!l.trim()) continue;
    if (/^\s*```/.test(l)) {
      const code = [];
      while (++i < lines.length && !/^\s*```/.test(lines[i])) code.push(lines[i]);
      out.push(h("pre", null, code.join("\n")));
    } else if (/^-{3,}\s*$/.test(l)) out.push(h("hr"));
    else if (head) out.push(h(head[1].length < 3 ? "h3" : "h4", null, inline(head[2])));
    else if (/^\s*\|/.test(l) && /^\s*\|[\s:|-]+$/.test(lines[i + 1] || "")) {
      const body = [];
      for (i += 2; i < lines.length && /^\s*\|/.test(lines[i]); i++) body.push(cells(lines[i]));
      i--;
      out.push(h("table", null, h("thead", null, h("tr", null, cells(l).map((c) => h("th", null, inline(c))))),
        h("tbody", null, body.map((r) => h("tr", null, r.map((c) => h("td", null, inline(c))))))));
    } else if (li) {
      out.push(h("p", { class: "li" + (li[1].length > 1 ? " in" : "") }, h("i", null, /\d/.test(li[2]) ? li[2] : "•"), h("span", null, inline(li[3]))));
    } else out.push(h("p", null, inline(l.replace(/^\s*>\s?/, "").trim())));
  }
  return out;
}

function kindsCard(v) {
  return h("div", { class: "kinds" }, group("看得懂的作品種類",
    v.kinds.map((k) => frow(k.name, h("span", { class: "dim" }, k.extensions.join(" ")))),
    v.links.length ? frow("貼連結", h("span", { class: "dim" }, v.links.join("、"))) : null,
    v.cloud ? frow("Classroom", h("span", { class: "dim" }, `${v.cloud}直接讀進來`)) : null));
}
function manualCards() {
  const title = h("input", { "aria-label": "作業名稱" });
  const sel = h("select", { "aria-label": "評分標準" }, S.rubrics.map((r) => h("option", { value: r.id }, r.title)));
  const out = [group("新增作業", frow("名稱", title), frow("評分標準", sel), frow(h("span"), action("建立", async () => {
      const r = await call("/api/create", { title: title.value, rubric: sel.value });
      go("settings", r.batch);
      S.batch = r.batch;
      await reload();
      return "已建立，現在可以匯入名單與作品";
    })))];
  if (!S.view) return out;
  const again = async () => { await loadView(); await render(); };
  const roster = h("textarea", { class: "full", rows: 6, "aria-label": "名單" });
  const rosterCard = group(`匯入名單到「${S.view.batch.title}」（班級 座號 姓名）`, h("div", { class: "frow" }, roster), frow(h("span"), action("匯入名單", async () => {
    const r = await call("/api/roster", { batch: S.batch, text: roster.value });
    await again();
    return `名單共 ${r.count} 人`;
  })));
  const sources = kind() === "video" ? [linkCard(again), fileCard(again, ".mp4", "選影片檔")]
    : [fileCard(again, ".txt,.md", "選文字檔"), firebaseCard(again), classroomCard(again)];
  out.push(rosterCard, sources);
  if (kind() === "video") {
    out.push(action("重新檢查影片畫面", async () => {
      const r = await call("/api/process", { batch: S.batch, retry: true });
      await again();
      return `處理 ${r.done} 件`;
    }));
  }
  return out;
}

function linkCard(reload) {
  const text = h("textarea", { class: "full", rows: 6, "aria-label": "作品連結" });
  return group("貼上連結（班級 座號 連結）", h("div", { class: "frow" }, text), frow(h("span"), action("匯入連結", async () => {
    const r = await call("/api/links", { batch: S.batch, text: text.value });
    await reload();
    return `匯入 ${r.done} 件` + r.failed.map((f) => `；第 ${f.line} 行：${f.reason}`).join("");
  })));
}

function guess(file, works) {
  const n = file.name;
  const byName = works.filter((w) => w.name && n.includes(w.name));
  if (byName.length === 1) return byName[0];
  const hit = works.filter((w) => new RegExp(`(^|\\D)${w.class_name.replace(/[^\w-]/g, "")}[-_ ]0?${w.seat.replace(/\D/g, "")}(\\D|$)`).test(n));
  return hit.length === 1 ? hit[0] : null;
}

function fileCard(reload, accept, label) {
  const list = h("div");
  let rows = [];
  const input = h("input", {
    type: "file", accept, multiple: true, "aria-label": label,
    onchange: () => {
      const works = S.view.works;
      rows = [...input.files].map((file) => {
        const sel = h("select", null, h("option", { value: "" }, "選學生"),
          works.map((w, i) => h("option", { value: i }, who(w))));
        const g = guess(file, works);
        if (g) sel.value = String(works.indexOf(g));
        return { file, sel };
      });
      list.replaceChildren(...rows.map((r) => frow(r.file.name, r.sel)));
      if (!works.length) say("先匯入名單，再選檔案。", true);
    },
  });
  return group(label, frow("檔案", input), list, frow(h("span"), action("上傳", async () => {
    if (!rows.length) throw new Error("還沒選檔案");
    if (rows.some((r) => r.sel.value === "")) throw new Error("每個檔案都要選學生");
    let done = 0;
    const failed = [];
    for (const r of rows) {
      const w = S.view.works[Number(r.sel.value)];
      say(`處理第 ${done + failed.length + 1}／${rows.length} 個檔案…`);
      try {
        await send("/api/upload?" + qs({ batch: S.batch, class_name: w.class_name, seat: w.seat, filename: r.file.name }),
          { method: "POST", body: r.file });
        done += 1;
      } catch (e) {
        failed.push(`${who(w)}：${e.message}`);
      }
    }
    await reload();
    return `完成 ${done} 件` + failed.map((f) => "；" + f).join("");
  })));
}

function importSummary(r) {
  const c = r.counts;
  return `新增 ${c.new}、更新 ${c.updated}、沒變 ${c.unchanged}` +
    (r.skipped.length ? "。略過：" + r.skipped.map((s) => `${s.seat ? s.seat + "號" : "沒有座號"}（${s.reason}）`).join("、") : "");
}

function firebaseCard(reload) {
  const sheet = h("input", { list: "sheets", value: WORKSHEETS[0], "aria-label": "作業" });
  const cls = h("select", { "aria-label": "班級" });
  const read = action("讀取", async () => {
    const label = cls.options[cls.selectedIndex];
    if (!label || !sheet.value) throw new Error("先選作業和班級");
    if (!(await ask("從學習單資料庫讀取", [`作業：${sheet.value}`, `班級：${label.textContent}`], "讀取"))) return "";
    const r = await call("/api/fetch_firebase", { batch: S.batch, worksheet_id: sheet.value, class_name: cls.value });
    await reload();
    return importSummary(r);
  });
  return group("從學習單資料庫", frow(h("span", null, "作業", h("datalist", { id: "sheets" }, WORKSHEETS.map((w) => h("option", { value: w })))), sheet),
    frow("班級", action("列出班級", async () => {
      const r = await call("/api/firebase_classes", {});
      cls.replaceChildren(...r.classes.map((c) => h("option", { value: c.class_name }, c.label)));
      return `${r.classes.length} 個班`;
    }), cls), frow(h("span"), read));
}

function classroomCard(reload) {
  const course = h("select", { "aria-label": "課程" });
  const work = h("select", { "aria-label": "作業" });
  const qid = h("select", { "aria-label": "放到哪一份" }, h("option", { value: "doc" }, "文件一"), h("option", { value: "doc2" }, "文件二"));
  if ((S.view.qids || []).includes("doc2")) qid.value = "doc2";
  const prompt = h("input", { "aria-label": "題目" });
  const cls = h("select", { "aria-label": "限定班級" }, h("option", { value: "" }, "全部班級"));
  course.addEventListener("change", () => work.replaceChildren());
  return group("透過評分平台讀 Classroom",
    frow("課程", action("列出課程", async () => {
      const r = await call("/api/classroom_courses", {});
      course.replaceChildren(...r.courses.map((c) => h("option", { value: c.id }, c.name)));
      work.replaceChildren();
      return `${r.courses.length} 個課程`;
    }), course),
    frow("作業", action("列出作業", async () => {
      if (!course.value) throw new Error("先選課程");
      const r = await call("/api/classroom_coursework", { course_id: course.value });
      work.replaceChildren(...r.coursework.map((c) => h("option", { value: c.id }, c.title)));
      return `${r.coursework.length} 份作業`;
    }), work),
    frow("班級", action("列出班級", async () => {
      const r = await call("/api/firebase_classes", {});
      cls.replaceChildren(h("option", { value: "" }, "全部班級"), ...r.classes.map((c) => h("option", { value: c.class_name }, c.label)));
      return `${r.classes.length} 個班`;
    }), cls),
    frow("放到", qid), frow("題目說明", prompt),
    frow(h("span"), action("讀取", async () => {
      if (!course.value || !work.value) throw new Error("先選課程和作業");
      const lines = [`作業：${work.options[work.selectedIndex].textContent}`, `課程：${course.options[course.selectedIndex].textContent}`,
        `班級：${cls.options[cls.selectedIndex].textContent}`];
      if (!(await ask("從 Classroom 讀取", lines, "讀取"))) return "";
      const r = await call("/api/fetch_classroom", { batch: S.batch, course_id: course.value, coursework_id: work.value, qid: qid.value, prompt: prompt.value, class_name: cls.value });
      await reload();
      return importSummary(r);
    })));
}


// ---------- 比較、匯出 ----------

async function setBlind(on) {
  if (!(await leave())) return;
  if (on) localStorage.setItem(blindKey(), "1"); else localStorage.removeItem(blindKey());
  S.hide = on;
  S.edits = null;
  S.work = null;
  S.workKey = "";
  if (S.page === "grade") await render(); else await go("grade");
}

function compareParts() {
  const c = S.view.compare;
  const lean = !c.mean_diff ? "" : `你平均比機器人${c.mean_diff > 0 ? "高" : "低"} ${Math.abs(c.mean_diff)} 分`;
  const summary = !c.count ? "還沒有你的分數" : !c.compared ? "機器人還沒評這些作品" : lean || "你和機器人平均一樣";
  return [
    group("", frow(summary, button(S.hide ? "顯示機器人分數" : "先不看機器人分數，自己評", () => setBlind(!S.hide)))),
    c.count ? group(`你評了 ${c.count} 件`, h("table", { class: "plain" },
      h("tr", null, ["班級", "座號", "姓名", "你給的", "機器人", "差距", "你的理由"].map((t) => h("th", null, t))),
      c.rows.map((r) => h("tr", null, h("td", null, r.class_name), h("td", null, r.seat), h("td", null, r.name), h("td", null, r.teacher),
        h("td", null, r.robot === null ? "還沒評" : r.robot, r.robot_pending ? `（${r.robot_pending} 項不確定）` : null),
        h("td", null, r.gap === null ? "—" : r.gap), h("td", null, r.reason))))) : null,
  ];
}

async function exportFiles() {
  await leave();
  const r = await call("/api/export", { batch: S.batch });
  const left = r.total - r.confirmed;
  const lines = !r.confirmed ? ["還沒有確認過的作品，只做了成績表。"]
    : left ? [`還有 ${left} 份沒確認，回饋單只放確認過的。`] : [];
  if (await ask("已匯出", lines, "打開資料夾", "關閉")) await call("/api/open_export", {});
  return "";
}

async function toPlatform() {
  const done = S.view.works.filter((w) => w.confirmed).length;
  if (!(await ask("送到評分平台", [`送出確認過的 ${done} 件。`, "送出後到評分平台的教師端按「匯入」。"], "送出"))) return "";
  const r = await call("/api/to_platform", { batch: S.batch });
  await ask(`已送出 ${r.count} 件`, ["到評分平台的教師端按「匯入」。", ...r.skipped.map((s) => `${s.who} 沒送出：${s.reason}`)], "好", null);
  return "";
}

// ---------- 學期成績 ----------

S.semClass = "";
S.sem = null;

// 和 semester.py 的 round1／total_of 是同一套算法
const round1 = (v) => Math.floor(v * 10 + 0.5 + 1e-9) / 10;
const semCounted = (c) => c.include && c.weight > 0 && c.present;
const semValue = (cell, c, missing) => (cell.score !== null ? cell.score
  : cell.state === "missing" && missing.mode === "score" && c.include && c.present ? missing.score : null);

function semTotal(cells, columns, missing) {
  let top = 0;
  let bottom = 0;
  for (const c of columns) {
    const v = semCounted(c) ? semValue(cells[c.id], c, missing) : null;
    if (v !== null) { top += v * c.weight; bottom += c.weight; }
  }
  return bottom ? round1(top / bottom) : null;
}

const semMean = (values) => {
  const got = values.filter((v) => v !== null);
  return got.length ? round1(got.reduce((a, b) => a + b, 0) / got.length) : null;
};
const one = (v) => (v === null ? "—" : v.toFixed(1));

function semHeader() {
  const d = S.sem;
  const has = Boolean(d && d.group);
  const back = h("button", { type: "button", class: "icon-btn", title: "回到作品", "aria-label": "回到作品", onclick: () => go("grade") }, icon("chevron-left"));
  const grade = has ? h("button", { type: "button", class: "switcher", title: "換年級", "aria-haspopup": "menu", "aria-expanded": "false",
    onclick: (e) => openMenu(e.currentTarget, "books sem-grades", d.groups.map((g) => ({ label: g.title, current: g.id === d.group.id, run: () => semClass(g.classes[0]) }))) },
  h("span", null, d.group.title), icon("chevron-down")) : null;
  const classes = has ? h("nav", { class: "segmented sem-classes", "aria-label": "班級", style: { "--n": String(d.group.classes.length) } },
    d.group.classes.map((c) => h("a", { href: "#/semester/" + c, "aria-current": c === d.class_name ? "page" : null }, c))) : h("span");
  let end = null;
  if (has) {
    const mode = h("select", { "aria-label": "沒交的作業", onchange: (e) => semMissing(e.target.value, null) },
      h("option", { value: "skip" }, "沒交不列入"), h("option", { value: "score" }, "沒交以分數計"));
    mode.value = d.missing.mode;
    const points = d.missing.mode === "score" ? h("input", { type: "number", class: "num sem-points", min: "0", max: String(d.cap), "aria-label": "沒交算幾分",
      value: String(d.missing.score), onchange: (e) => { if (e.target.value !== "") semMissing("score", Number(e.target.value)); } }) : null;
    end = [mode, points ? h("span", { class: "dim" }, points, " 分") : null,
      action("重新讀取", async () => { await call("/api/semester_refresh", {}); await semesterPage($("#main")); return "讀好了"; },
        { title: d.read_at ? "上次讀取 " + d.read_at.replace("T", " ").slice(0, 16) : "讀評分平台的成績和名單", id: "sem-refresh" }),
      h("button", { type: "button", class: "primary", "aria-haspopup": "menu", "aria-expanded": "false", id: "sem-export",
        onclick: (e) => openMenu(e.currentTarget, "", [{ label: `這一班（${d.class_name}）`, icon: "sheet", run: () => run(() => semExport([d.class_name])) },
          { label: `${d.group.title}全部班級`, icon: "sheet", run: () => run(() => semExport(d.group.classes)) }]) }, "匯出")];
  }
  $("#toolbar").replaceChildren(h("div", { class: "tb-start" }, back, h("h1", { class: "switcher" }, h("span", null, "加權總分")), grade), classes,
    h("div", { class: "tb-end" }, end, helpButton()));
}

function semClass(name) {
  S.semClass = name;
  go("semester");
}

async function semesterPage(main) {
  const here = location.hash;
  const d = await call("/api/semester?" + qs(S.semClass ? { class: S.semClass } : {}));
  if (location.hash !== here || S.page !== "semester") return;
  S.sem = d;
  S.semClass = d.class_name || "";
  syncHash(false);
  semHeader();
  semDraw(main);
}

async function semMissing(mode, score) {
  await run(async () => {
    await call("/api/semester_missing", { mode, score });
    return "";
  });
  await semesterPage($("#main"));
}

function semDraw(main) {
  const d = S.sem;
  S.workKey = "";
  if (!d.group) {
    main.className = "page";
    main.replaceChildren(h("div", { class: "empty" }, h("h2", { class: "sem-none" }, "還沒有加權總分的設定"),
      button("回到作品", () => go("grade"), { class: "primary" }), sign()));
    return;
  }
  const old = main.querySelector(".sem-split");
  const same = old && old.dataset.cls === d.class_name;
  const at = same ? [old.scrollTop, old.scrollLeft] : [0, 0];
  const active = document.activeElement;
  const focus = active && active.dataset ? active.dataset.sem : null;
  // 打到一半的格子：重畫後打開同一格，打的字不掉
  const typed = active && active.classList.contains("sem-input") && !active.dataset.done ? active.value : null;
  main.className = "over";
  const head = h("tr", null, h("th", { class: "sem-who" }, h("span", { class: "sem-seat" }, "座號"), "姓名"),
    d.columns.map(semHead), h("th", { class: "sem-lost" }, "缺交"), h("th", { class: "sem-total" }, "學期成績"));
  const body = d.rows.map((r) => h("tr", { "data-seat": r.seat },
    h("th", { class: "sem-who", scope: "row" }, h("span", { class: "sem-seat", title: r.unlisted ? "班級名單上沒有這個帳號" : null }, r.unlisted ? "名單外" : r.seat), r.name),
    d.columns.map((c) => h("td", { "data-col": c.id }, semCell(r, c))),
    h("td", { class: "sem-lost" }), h("td", { class: "sem-total" })));
  const foot = h("tr", { class: "sem-mean" }, h("th", { class: "sem-who", scope: "row" }, h("span", { class: "sem-seat" }), "班平均"),
    d.columns.map((c) => h("td", { "data-col": c.id })), h("td", { class: "sem-lost" }), h("td", { class: "sem-total" }));
  if (!d.rows.length) {
    main.className = "page";
    main.replaceChildren(h("div", { class: "empty" }, h("h2", { class: "sem-none" }, "這班還沒有名單"), sign()));
    return;
  }
  const area = h("div", { class: "area" });
  S.redrawing = true;
  main.replaceChildren(...[d.read_at ? null : h("p", { class: "banner" }, "還沒讀過評分平台，按「重新讀取」"),
    area, sign()].filter(Boolean));
  const shape = fit(d.rows.length, area.clientHeight - 150, 22, 34, 2);
  const parts = shape.cols > 1 ? chunk(body, Math.ceil(body.length / 2)) : [body];
  // 配分和列入只在第一欄設定；第二欄只放名稱
  const plainHead = () => h("tr", null, h("th", { class: "sem-who" }, h("span", { class: "sem-seat" }, "座號"), "姓名"),
    d.columns.map((c) => h("th", null, h("span", { class: "sem-name", title: c.title }, c.title))), h("th", { class: "sem-lost" }, "缺交"), h("th", { class: "sem-total" }, "學期成績"));
  const sheet = h("div", { class: "split sem-split", "data-cls": d.class_name, style: { "--cols": String(parts.length), "--rh": shape.rh + "px" } },
    parts.map((part, i) => h("div", { class: "sheet sem-sheet" }, h("table", { class: "sem" }, h("thead", null, i ? plainHead() : head), h("tbody", null, part),
      i === parts.length - 1 ? h("tfoot", null, foot) : null))));
  area.append(sheet);
  S.redrawing = false;
  sheet.scrollTop = at[0];
  sheet.scrollLeft = at[1];
  semNumbers();
  const back = focus && main.querySelector(`[data-sem="${CSS.escape(focus)}"]`);
  if (!back) return;
  back.focus({ preventScroll: true });
  if (typed === null) return;
  back.click();
  main.querySelector(".sem-input").value = typed;
}

function semHead(c) {
  const weight = h("input", { type: "number", class: "num", min: "0", step: "any", value: String(c.weight), "data-sem": "w:" + c.id,
    "aria-label": c.title + " 配分",
    oninput: (e) => { const n = Number(e.target.value); if (e.target.value !== "" && n >= 0) { c.weight = n; semNumbers(); semSaveColumn(c); } },
    onblur: (e) => { if (e.target.value === "" || Number(e.target.value) < 0) e.target.value = String(c.weight); },
    onkeydown: (e) => { if (e.key === "Enter") e.target.blur(); } });
  const include = h("input", { type: "checkbox", checked: c.include, "data-sem": "i:" + c.id, "aria-label": c.title + " 列入",
    onchange: (e) => { c.include = e.target.checked; semNumbers(); semSaveColumn(c); } });
  return h("th", { "data-col": c.id }, h("span", { class: "sem-name", title: c.title }, c.title),
    h("span", { class: "sem-set" }, weight, h("span", { class: "sem-share" })),
    h("label", null, include, "列入"));
}

// 只更新數字，不重畫輸入框（打字中的焦點留著）
function semNumbers() {
  const d = S.sem;
  const sheet = $("#main .sem-split");
  if (!sheet) return;
  const sum = d.columns.filter(semCounted).reduce((n, c) => n + c.weight, 0);
  for (const c of d.columns) {
    const th = sheet.querySelector(`thead th[data-col="${CSS.escape(c.id)}"]`);
    th.querySelector(".sem-share").textContent = semCounted(c) ? Math.round((c.weight / sum) * 100) + "%" : !c.present ? "這班沒有" : "不算";
    th.classList.toggle("off", !semCounted(c));
    sheet.querySelectorAll(`td[data-col="${CSS.escape(c.id)}"]`).forEach((td) => td.classList.toggle("off", !semCounted(c)));
    sheet.querySelector(`tfoot td[data-col="${CSS.escape(c.id)}"]`).textContent = one(semMean(d.rows.map((r) => semValue(r.cells[c.id], c, d.missing))));
  }
  const rows = sheet.querySelectorAll("tbody tr");
  d.rows.forEach((r, i) => {
    r.total = semTotal(r.cells, d.columns, d.missing);
    r.missing = d.columns.filter((c) => semCounted(c) && r.cells[c.id].state === "missing").length;
    rows[i].querySelector(".sem-lost").textContent = r.missing || "";
    rows[i].querySelector(".sem-total").textContent = one(r.total);
  });
  sheet.querySelector("tfoot .sem-total").textContent = one(semMean(d.rows.map((r) => r.total)));
}

const semTimers = {};
function semSaveColumn(c) {
  const body = { group: S.sem.group.id, column: c.id, weight: c.weight, include: c.include };
  const cls = S.sem.class_name;
  const key = body.group + "/" + c.id;
  clearTimeout(semTimers[key]);
  semTimers[key] = setTimeout(async () => {
    try {
      await call("/api/semester_column", body);
      const d = await call("/api/semester?" + qs({ class: cls }));  // 存好後以後端為準
      if (S.page !== "semester" || S.sem.class_name !== cls) return;
      const active = document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.sem : "";
      for (const col of S.sem.columns) {
        const fresh = d.columns.find((x) => x.id === col.id);
        if (fresh && active !== "w:" + col.id) Object.assign(col, fresh);
      }
      S.sem.rows.forEach((r) => { const f = d.rows.find((x) => x.seat === r.seat); if (f) r.cells = f.cells; });
      semNumbers();
    } catch (e) { say(e.message, true); }
  }, 400);
}

function semCell(r, c) {
  const cell = r.cells[c.id];
  const key = `c:${r.seat}:${c.id}`;
  const edit = h("button", { type: "button", class: "sem-score" + (cell.origin === "teacher" ? " mine" : ""), "data-sem": key,
    title: cell.origin === "teacher" ? "你改的，清空就恢復" : null, "aria-label": `${r.seat} 號 ${c.title} ${cell.score === null ? "沒有分數" : cell.score}`,
    onclick: (e) => semEdit(e.currentTarget, r, c) }, cell.origin === "teacher" ? icon("pencil") : null,
  cell.score === null ? (cell.state === "review" ? "" : "—") : String(cell.score));
  if (cell.state !== "review") return edit;
  const why = cell.reason ? `${cell.reason}（點一下看作品）` : cell.score === null ? "要你決定，看作品" : "請你看一下，點一下看作品";
  return h("span", { class: "sem-review" }, h("button", { type: "button", class: "sem-dot", title: why, "aria-label": `${r.seat} 號 ${c.title} ${why}`,
    onclick: () => { S.mode = "one"; location.hash = `#/${cell.batch}/${cell.code}`; } }, h("i")), edit);
}

function semEdit(button, r, c) {
  const cell = r.cells[c.id];
  const before = cell.score === null ? "" : String(cell.score);
  let done = false;
  const input = h("input", { type: "number", class: "num sem-input", min: "0", max: String(S.sem.cap), step: "any", value: before,
    "data-sem": button.dataset.sem, "aria-label": button.getAttribute("aria-label") });
  const finish = async (save, next) => {
    if (done || S.redrawing) return;
    done = true;
    input.dataset.done = "1";
    const text = input.value.trim();
    const cls = S.sem.class_name;
    // 空白＝恢復原本的分數；沒改就不動
    if (save && text !== before && !(text === "" && cell.origin !== "teacher")) {
      await run(async () => {
        await call("/api/semester_score", { class_name: cls, seat: r.seat, column: c.id, score: text === "" ? null : Number(text) });
        return "";
      });
      if (S.page !== "semester" || S.semClass !== cls) return;
      const active = document.activeElement;
      const keep = active && active !== input && active.dataset ? active.dataset.sem : next || button.dataset.sem;
      await semesterPage($("#main"));
      const back = keep && $(`#main [data-sem="${CSS.escape(keep)}"]`);
      if (back && (next || keep !== button.dataset.sem)) back.focus({ preventScroll: true });
      return;
    }
    input.replaceWith(button);
    const to = next && $(`#main [data-sem="${CSS.escape(next)}"]`);
    if (to) to.focus();
  };
  input.addEventListener("blur", () => finish(true));
  input.addEventListener("keydown", (e) => {
    if (e.key === "Escape") { finish(false, button.dataset.sem); }
    if (e.key === "Enter") {
      e.preventDefault();
      const below = S.sem.rows[S.sem.rows.indexOf(r) + 1];
      finish(true, below ? `c:${below.seat}:${c.id}` : button.dataset.sem);
    }
  });
  button.replaceWith(input);
  input.focus();
  input.select();
}

async function semExport(classes) {
  const r = await call("/api/semester_export", { classes });
  if (await ask("已匯出", [r.files[0].name], "打開資料夾", "關閉")) await call("/api/open_export", {});
  return "";
}

// ---------- 自動更新 ----------

const typing = () => {
  const a = document.activeElement;
  return dirty() || (a && ["INPUT", "TEXTAREA", "SELECT"].includes(a.tagName) && a.type !== "checkbox" && $("#main").contains(a));
};

let polling = false;
async function poll() {
  if (polling || document.hidden || !$("#modal").hidden || $("#menu").firstChild || S.open) return;
  polling = true;
  try {
    const { stamp } = await call("/api/pulse");
    if (stamp !== S.stamp) {
      const first = !S.stamp;
      if (!first) await onChange();
      S.stamp = stamp;
    }
  } catch (e) { /* 程式暫時沒開，下一次再試 */ }
  polling = false;
}

async function onChange() {
  S.overview = await call("/api/overview");
  if (S.page === "semester") {
    if (!typing() && !$("#toolbar").contains(document.activeElement)) await semesterPage($("#main"));  // 打到一半的格子由 semDraw 接回去
    return;
  }
  if (S.page === "home") { await render(); return; }
  if (S.page === "roster" || S.page === "forms") return;
  const known = S.overview.batches.some((b) => b.id === S.batch);
  if (!known) { await route(); return; }
  await loadView();
  if (S.page === "settings" || S.page === "rubric") { drawHeader(); return; }  // 可能正在填表
  if (S.page !== "grade" || S.mode !== "one") { await render(); return; }
  drawHeader();
  if (!$("#rail") || !S.code) { await render(); return; }
  drawRail($("#rail"));
  const w = S.view.works.find((x) => x.code === S.code);
  if (!w) { await render(); return; }
  if (!w.has_work) return;
  const fresh = await call("/api/work?" + qs({ batch: S.batch, code: S.code }));
  if (S.work && JSON.stringify(fresh) === JSON.stringify(S.work)) return;
  if (typing()) { say("這一件有新的結果。你正在改的字不會被蓋掉，儲存或確認後就會更新。"); return; }
  S.work = fresh;
  drawWork(w);
}

// ---------- 鍵盤 ----------

// ↑↓ 在同一組元素間移動焦點
function step(list, delta) {
  const at = list.indexOf(document.activeElement);
  const next = list[at < 0 ? 0 : Math.min(list.length - 1, Math.max(0, at + delta))];
  if (next) next.focus();
}

function closePop() {
  const key = S.open;
  S.open = "";
  drawTable();
  const back = document.querySelector(`#main .fill[data-key="${key}"]`);
  if (back) back.focus();
}

document.addEventListener("keydown", (e) => {
  if (!$("#zoom").hidden) {
    if (e.key === "Escape") closeZoom();
    else if (e.key === "ArrowLeft") zoom(zoomList, (zoomAt + zoomList.length - 1) % zoomList.length, zoomSet);
    else if (e.key === "ArrowRight") zoom(zoomList, (zoomAt + 1) % zoomList.length, zoomSet);
    return;
  }
  if (!$("#modal").hidden) {
    if (e.key === "Escape") ($("#cancel") || $("#modal .primary")).click();
    return;
  }
  const arrow = e.key === "ArrowUp" ? -1 : e.key === "ArrowDown" ? 1 : 0;
  if ($("#menu").firstChild) {
    if (e.key === "Escape" || e.key === "Tab") { e.preventDefault(); closeMenu(); }
    else if (arrow) { e.preventDefault(); step([...document.querySelectorAll("#menu button")], arrow); }
    return;
  }
  const t = e.target;
  if (e.ctrlKey || e.altKey || e.metaKey || S.page !== "grade" || !S.view) return;
  if (["INPUT", "TEXTAREA", "SELECT", "VIDEO"].includes(t.tagName) && t.type !== "checkbox") {
    if (e.key === "Escape") t.blur();
    return;
  }
  const number = /^[1-5]$/.test(e.key) && !e.repeat ? Number(e.key) - 1 : -1;
  if (S.mode === "all") {
    if (S.open && e.key === "Escape") closePop();
    else if (S.open && number >= 0) {
      const b = document.querySelectorAll("#main .pop .choice")[number];
      if (b) { e.preventDefault(); b.click(); }
    } else if (arrow && !S.open) {
      e.preventDefault();
      step([...document.querySelectorAll("#main .tbody .tr")], arrow);
    }
    return;
  }
  if (number >= 0) {
    const b = document.querySelectorAll("#judge .head .choice")[number];
    if (b) { e.preventDefault(); b.click(); }
  } else if (arrow) {
    const next = neighbor(arrow);
    e.preventDefault();
    if (next) openWork(next.code);
  } else if ((e.key === "ArrowLeft" || e.key === "ArrowRight") && $("#pageimg")) {
    e.preventDefault();
    showPage(S.pageNo + (e.key === "ArrowLeft" ? -1 : 1));
  } else if (e.key === "Enter" && !e.repeat && (!["BUTTON", "SUMMARY", "A"].includes(t.tagName) || t.classList.contains("row") || t.classList.contains("choice"))) {
    const primary = $("#primary");
    e.preventDefault();
    if (primary) primary.click();
  }
});

window.addEventListener("beforeunload", (e) => { if (dirty()) e.preventDefault(); });
window.addEventListener("hashchange", route);

(async () => {
  await route();
  // 學生成績先在背景抓好，點下去直接有
  call("/api/report").then((d) => { S.report = S.report || d; }).catch(() => {});
  await poll();
  setInterval(poll, 3000);
})();
