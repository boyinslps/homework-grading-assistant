"use strict";
// 所有學生內容一律用 textContent／文字節點輸出，不用 innerHTML。
let token = document.querySelector('meta[name="token"]').content;
const $ = (s) => document.querySelector(s);
// overview=全部作業的摘要；view=目前作業；work=目前作品
const S = { picks: {}, focused: "", page: "grade", batch: "", overview: null, view: null, code: "", work: null, rubrics: [], edits: null,
  stamp: "", workKey: "", pageNo: 0, after: "" };
// 「我先自己評，再比較」：預設關，按了才對那一份作業蓋住機器人分數，依作業記住
S.hide = false;
const blindKey = () => `blind:${S.batch}`;
const narrow = window.matchMedia("(max-width: 1100px)");
let railChoice = localStorage.getItem("rail");  // "0" 收合
let narrowOpen = false;
const draftMark = (w) => ((w.problems || []).some((p) => p.startsWith("只有存檔")) ? h("span", { class: "chip s-check" }, "只有存檔") : null);
const seenKey = (code) => `seen:${S.batch}:${code}`;
// 「先不看機器人分數」打開時，老師還沒給分的作品蓋住
const covered = (w) => S.hide && w.has_work && !w.confirmed && w.teacher_total === null;
const stateChip = (w) => (covered(w) ? h("span", { class: "chip s-todo" }, "還沒給分") : chip(w.label));
const WORKSHEETS = ["g5-L05-fri", "g5-L05", "g5-L06"];
const EXAMPLE = "跟 Claude 說：幫我評 502 班的查證報告";

function h(tag, props, ...kids) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else if (k === "class") node.className = v;
    else if (k === "value" || k === "checked" || k === "disabled" || k === "open") node[k] = v;
    else node.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat(Infinity)) {
    if (kid === null || kid === undefined || kid === false || kid === "") continue;
    node.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  return node;
}
const card = (color, title, ...kids) => h("section", { class: "card " + color }, title ? h("h2", null, title) : null, ...kids);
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
  if (text && !isError && text !== "處理中…") sayTimer = setTimeout(() => say(""), 6000);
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

// 按鈕動作：執行中停用，錯誤顯示在上方
function action(label, fn, props) {
  const btn = h("button", Object.assign({ type: "button" }, props), label);
  btn.addEventListener("click", async () => {
    if (btn.disabled) return;
    btn.disabled = true;
    say("處理中…");
    try {
      say(await fn());
    } catch (e) {
      say(e.message, true);
    } finally {
      btn.disabled = false;
    }
  });
  return btn;
}

function ask(title, lines, okText) {
  return new Promise((resolve) => {
    const modal = $("#modal");
    const before = document.activeElement;
    say("");
    const done = (v) => { modal.hidden = true; modal.replaceChildren(); if (before && before.focus) before.focus(); resolve(v); };
    const ok = h("button", { class: "main", type: "button", onclick: () => done(true) }, okText || "確定");
    modal.replaceChildren(h("div", { class: "box", role: "dialog", "aria-modal": "true", "aria-label": title }, h("h2", null, title),
      h("div", { class: "lines" }, lines.map((l) => h("div", null, l))),
      h("div", { class: "row end" }, h("button", { type: "button", id: "cancel", onclick: () => done(false) }, "取消"), ok)));
    modal.hidden = false;
    ok.focus();
  });
}

async function leaveOk() {
  if (!dirty()) return true;
  const gone = S.work ? pickKey() : "";
  const ok = await ask("有改動還沒儲存", ["離開後這些改動會消失。"], "不儲存，離開");
  if (ok && gone) for (const k of Object.keys(S.picks)) if (k.startsWith(gone)) delete S.picks[k];
  return ok;
}

const STATE_CLASS = { "已確認": "s-done", "待老師確認": "s-wait", "有待確認": "s-check", "畫面待放行": "s-check",
  "需重評": "s-bad", "讀不到": "s-bad", "待評": "s-todo", "處理中": "s-todo", "未繳": "s-none" };
const STATE_TEXT = { "待老師確認": "等你確認", "有待確認": "有地方要你決定", "畫面待放行": "畫面要先看過", "待評": "還沒評", "未繳": "沒交" };
const chip = (label) => h("span", { class: "chip " + (STATE_CLASS[label] || "s-none") }, STATE_TEXT[label] || plain(label));
const who = (w) => `${w.class_name} ${w.seat}號 ${w.name}`;
const kind = () => S.view && S.view.batch.kind;

// ---------- 網址與畫面切換 ----------

const PAGES = { compare: "和我的分數比較", export: "匯出", rubric: "評分標準", settings: "設定" };

function readHash() {
  const [, a = "", b = ""] = location.hash.split("/");
  if (a === "settings") return { page: "settings", batch: S.batch };
  if (/^B-[A-Z0-9]+$/.test(a)) return { page: PAGES[b] ? b : "grade", batch: a };
  return { page: "grade", batch: "" };
}

const hashOf = (page, batch) => (page === "settings" ? "#/settings" : batch ? `#/${batch}${page === "grade" ? "" : "/" + page}` : "#/");

function go(page, batch) {
  const next = hashOf(page, batch === undefined ? S.batch : batch);
  if (location.hash === next) return route();
  location.hash = next;
  return undefined;
}

let shown = "#/";
async function route() {
  const to = readHash();
  if (dirty() && location.hash !== shown && !(await leaveOk())) {
    history.replaceState(null, "", shown);
    $("#batch").value = S.batch;
    return;
  }
  S.edits = null;
  say("");
  try {
    S.overview = await call("/api/overview");
    let batch = to.batch;
    if (!batch || !S.overview.batches.some((b) => b.id === batch)) batch = defaultBatch();
    if (batch !== S.batch) {
      S.batch = batch;
      S.code = "";
      S.work = null;
      sessionStorage.setItem("batch", batch);
    }
    S.page = to.page;
    shown = hashOf(S.page, S.batch);
    if (location.hash !== shown) history.replaceState(null, "", shown);
    await loadView();
    await render();
    if (kind() === "video" && S.page === "grade") {  // 抓檔角色下載的影片在這裡塗抹姓名
      const r = await call("/api/process", { batch: S.batch });
      if (r.done) await reload();
    }
  } catch (e) { say(e.message, true); }
}

const todo = (b) => (b.counts ? b.counts.check + b.counts.ok + b.counts.wait : 0);

function defaultBatch() {
  const list = S.overview.batches;
  if (list.some((b) => b.id === S.batch)) return S.batch;
  const last = sessionStorage.getItem("batch");
  if (list.some((b) => b.id === last)) return last;
  return (list.find(todo) || list[0] || {}).id || "";
}

async function loadView() {
  S.view = S.batch ? await call("/api/batch?" + qs({ batch: S.batch })) : null;
  S.hide = localStorage.getItem(blindKey()) === "1";
}

function drawHeader() {
  const sel = $("#batch");
  const option = (b) => h("option", { value: b.id }, b.title + (todo(b) ? `（還有 ${todo(b)} 件）` : ""));
  const open = S.overview.batches.filter(todo);
  const rest = S.overview.batches.filter((b) => !todo(b));
  if (document.activeElement !== sel) {
    sel.replaceChildren(open.length ? h("optgroup", { label: "要你看的" }, open.map(option)) : "",
      rest.length ? h("optgroup", { label: "已完成" }, rest.map(option)) : "");
    sel.value = S.batch;
  }
  $("#pick").hidden = !S.batch;
  $("#railbtn").hidden = S.page !== "grade" || !S.batch;
  const c = S.view && S.view.works;
  const look = c ? c.filter((w) => groupOf(w) === "check").length : 0;
  $("#counts").textContent = c ? `${look ? `要你看 ${look}・` : ""}已確認 ${c.filter((w) => w.confirmed).length}／${c.filter((w) => w.has_work).length} 件` : "";
  const tabs = Object.entries(PAGES).filter(([id]) => S.batch || id === "settings").map(([id, label]) => h("button", {
    type: "button", class: S.page === id ? "on" : "", "aria-current": S.page === id ? "page" : null,
    onclick: () => { const m = $("#tabs details"); if (m) m.open = false; go(S.page === id ? "grade" : id); },
  }, label));
  if (narrow.matches && tabs.length > 1) $("#tabs").replaceChildren(h("details", { class: "menu" }, h("summary", null, "更多"), h("div", null, tabs)));
  else $("#tabs").replaceChildren(...tabs);
}

async function render() {
  drawHeader();
  const main = $("#main");
  if (S.page === "settings") { await settingsPage(main); return; }
  if (!S.view) { main.className = "page"; main.replaceChildren(...emptyPage()); return; }
  if (S.page === "grade") { await gradePage(main); return; }
  main.className = "page";
  const back = h("div", { class: "row" }, h("button", { type: "button", onclick: () => go("grade") }, "‹ 回到批改"),
    h("h2", { class: "title" }, PAGES[S.page]));
  if (S.page === "compare") main.replaceChildren(back, blindCard(), compareCard());
  else if (S.page === "export") main.replaceChildren(back, exportCard());
  else {
    const here = location.hash;
    const parts = await rubricPage();
    if (location.hash === here) main.replaceChildren(back, ...parts);
  }
}

// ---------- 空白頁 ----------

async function copy(text) {
  try { await navigator.clipboard.writeText(text); } catch (e) { return "複製不了，請直接照著念給 Claude。"; }
  return "已複製";
}

function emptyPage() {
  const platform = S.overview && S.overview.platform;
  return [h("div", { class: "empty" },
    h("div", { class: "say" }, EXAMPLE),
    h("div", null, action("複製這句話", () => copy("幫我評 502 班的查證報告"), { class: "main" })),
    h("p", null, "評好的作業會自動出現在這一頁，你只要看過、按確認。"),
    h("div", { class: "entries" },
      h("div", { class: "card mint" }, h("h3", null, "作品是檔案"), h("p", null, "照「作業／班級」放進收件匣就好。"),
        action("打開收件匣資料夾", async () => { const r = await call("/api/open_folder", {}); return "已打開 " + r.folder; })),
      h("div", { class: "card violet" }, h("h3", null, "作業交在 Classroom"), h("p", null, "接一次，之後直接讀。"),
        h("button", { type: "button", onclick: () => go("settings") }, "連接 Google Classroom")),
      h("div", { class: "card orange" }, h("h3", null, "有用評分平台"), h("p", null, platform ? "已經接好了。" : "接上後成績可以送回去。"),
        h("button", { type: "button", onclick: () => go("settings") }, platform ? "查看連接" : "連接評分平台"))))];
}

// ---------- 佇列 ----------

const GROUPS = [["check", "要你看的"], ["mine", "還沒給分"], ["ok", "沒問題"], ["wait", "還沒評完"], ["done", "已確認"], ["missing", "沒交"]];
const groupOf = (w) => (covered(w) && !w.confirmed ? "mine" : w.group);

function queue() {
  return GROUPS.flatMap(([id]) => (S.view.works.filter((w) => groupOf(w) === id)));
}

const eligible = () => S.view.works.filter((w) => w.group === "ok" && !covered(w));

function score(w) {
  if (!w.has_work || covered(w)) return "";
  if (w.teacher_total !== null) return String(w.teacher_total);
  if (w.label === "待評" || w.final === null) return "";
  return String(w.final);
}

function railRow(w, many) {
  const g = groupOf(w);
  const why = g === "check" ? (draftMark(w) ? "只有存檔" : STATE_TEXT[w.label] || plain(w.label)) : "";
  return h("button", {
    type: "button", class: "person" + (w.code === S.code ? " on" : ""), "data-code": w.code,
    "aria-current": w.code === S.code ? "true" : null, onclick: () => openWork(w.code),
  }, h("span", null, `${w.seat}號 ${w.name}`, many || why ? h("small", null, [many ? w.class_name : "", why].filter(Boolean).join("　")) : null),
  h("b", null, score(w)));
}

function drawRail(box) {
  const top = box.scrollTop;
  const many = new Set(S.view.works.map((w) => w.class_name)).size > 1;
  const out = S.hide ? [h("div", { class: "notice" }, "蓋分中：先給你的分數。",
    h("button", { type: "button", onclick: () => setBlind(false) }, "結束"))] : [];
  for (const [id, label] of GROUPS) {
    const works = S.view.works.filter((w) => groupOf(w) === id);
    if (!works.length) continue;
    const rows = works.map((w) => railRow(w, many));
    if (id === "done" || id === "missing") {
      const key = "open-" + id;
      const d = h("details", { open: localStorage.getItem(key) === "1" || works.some((w) => w.code === S.code) },
        h("summary", null, `${label} ${works.length}`), rows);
      d.addEventListener("toggle", () => localStorage.setItem(key, d.open ? "1" : "0"));
      out.push(d);
      continue;
    }
    out.push(h("h3", null, `${label} ${works.length}`));
    if (id === "ok" && eligible().length) out.push(bulkButton());
    out.push(...rows);
  }
  if (S.view.unmatched.length) {
    out.push(h("details", null, h("summary", null, `認不出是誰 ${S.view.unmatched.length}`),
      S.view.unmatched.map((n) => h("div", { class: "file" }, n)),
      h("small", null, "把檔名改成含座號，例如 502-07，再請 Claude 讀一次。")));
  }
  box.replaceChildren(...out);
  box.scrollTop = top;
  const on = box.querySelector(".person.on");
  if (on) on.scrollIntoView({ block: "nearest" });
}

function bulkButton() {
  const n = eligible().length;
  return action(`一次確認這 ${n} 件`, async () => {
    if (dirty()) throw new Error("有改動還沒儲存");
    const list = eligible();
    const lines = list.map((w) => `${who(w)}　${score(w)} 分`);
    if (!(await ask(`確認這 ${list.length} 件的分數`, lines, `確認 ${list.length} 件`))) return "";
    const r = await call("/api/confirm", { batch: S.batch, works: list.map((w) => ({ code: w.code, judgement_no: w.judgement_no })) });
    await reload();
    return `已確認 ${r.done} 件` + (r.failed.length ? `，${r.failed.length} 件沒確認：${r.failed[0].reason}` : "");
  }, { class: "bulk" });
}

// ---------- 批改頁 ----------

const railHidden = () => (narrow.matches ? !narrowOpen : railChoice === "0");

function layout() {
  const main = $("#main");
  main.classList.toggle("norail", railHidden());
  $("#railbtn").textContent = railHidden() ? "顯示名單" : "收合名單";
  $("#railbtn").setAttribute("aria-expanded", String(!railHidden()));
}

async function gradePage(main) {
  if (main.className.split(" ")[0] !== "grade") {
    const handle = h("div", { id: "handle", title: "拖拉調整名單寬度", onpointerdown: startDrag });
    main.className = "grade";
    main.replaceChildren(h("nav", { id: "rail", "aria-label": "學生" }), handle, h("section", { id: "content", tabindex: "-1" }),
      h("aside", null, h("div", { id: "judge" }), h("div", { id: "bar" })));
    S.workKey = "";
  }
  layout();
  if (!S.view.works.some((w) => w.code === S.code)) {
    S.code = (queue()[0] || {}).code || "";
    S.work = null;
  }
  drawRail($("#rail"));
  if (!S.code) {
    $("#content").replaceChildren(card("orange", "這份作業還沒有作品", h("p", null, EXAMPLE.replace("評 502 班的查證報告", "讀進這份作業")),
      h("button", { type: "button", onclick: () => go("settings") }, "或到設定裡手動加作品")));
    $("#judge").replaceChildren();
    $("#bar").replaceChildren();
    return;
  }
  const w = S.view.works.find((x) => x.code === S.code);
  if (w.has_work && (!S.work || S.work.code !== S.code)) {
    S.work = await call("/api/work?" + qs({ batch: S.batch, code: S.code }));
  }
  drawWork(w);
}

function drawWork(w) {
  if (!w.has_work) {
    S.work = null;
    S.workKey = "";
    $("#content").replaceChildren(card("orange", who(w), "這位同學沒有交。"));
    $("#judge").replaceChildren();
    drawBar(null);
    return;
  }
  const key = JSON.stringify([S.batch, S.work.code, S.work.person, S.work.package, S.work.media, S.work.sections]);
  if (key !== S.workKey) {
    const same = S.workKey && JSON.parse(S.workKey)[1] === S.work.code;
    if (!same) S.pageNo = 0;
    const box = $("#content");
    const top = same ? box.scrollTop : 0;
    drawContent(box);
    box.scrollTop = top;
    S.workKey = key;
  }
  const side = $("#judge");
  const keepTop = side.dataset.code === S.work.code ? side.scrollTop : 0;
  const open = side.dataset.code === S.work.code && side.querySelector("details.more") ? side.querySelector("details.more").open : false;
  side.dataset.code = S.work.code;
  drawJudge(side, open);
  side.scrollTop = keepTop;
}

async function openWork(code) {
  if (code === S.code && S.work) return;
  if (!(await leaveOk())) return;
  S.edits = null;
  say("");
  S.code = code;
  S.work = null;
  if (narrow.matches) narrowOpen = false;
  try { await render(); } catch (e) { say(e.message, true); }
  if (document.activeElement && document.activeElement.classList.contains("person")) document.activeElement.blur();
}

async function reload() {
  S.overview = await call("/api/overview");
  await loadView();
  if (S.code && S.view.works.some((w) => w.code === S.code && w.has_work)) {
    S.work = await call("/api/work?" + qs({ batch: S.batch, code: S.code }));
  }
  S.edits = null;
  await render();
}
const refresh = reload;

function startDrag(e) {
  const move = (ev) => document.documentElement.style.setProperty("--rail", Math.min(360, Math.max(170, ev.clientX)) + "px");
  const up = () => {
    window.removeEventListener("pointermove", move);
    window.removeEventListener("pointerup", up);
    localStorage.setItem("railw", getComputedStyle(document.documentElement).getPropertyValue("--rail"));
  };
  e.preventDefault();
  window.addEventListener("pointermove", move);
  window.addEventListener("pointerup", up);
}

// ---------- 作品 ----------

const clock = (t) => `${Math.floor(t / 60)}:${String(Math.floor(t % 60)).padStart(2, "0")}`;
const seconds = (v) => (typeof v === "number" ? v : String(v).split(":").reduce((a, b) => a * 60 + Number(b), 0));
const media = (path, extra) => `${path}?` + qs(Object.assign({ batch: S.batch, code: S.work.code }, extra));
const frameSrc = (f, set) => media("/media/frame", { id: f.id, set: set || "frames" });
const frameName = (f) => [f.label, f.page ? `第 ${f.page} 頁` : "", typeof f.time === "number" && S.work.package.view === "video" ? clock(f.time) : ""]
  .filter(Boolean).join("　");

// 段落編號只用來標示，不顯示給人看
const seg = (t) => h("div", { class: "seg", "data-seg": t.at, "data-page": t.page || null }, h("span", { class: "body" }, t.text));

function thumbs(frames, set, onload, click) {
  return h("div", { class: "frames" + (set === "raw" ? " raw" : "") }, frames.map((f, i) => h("figure", { "data-frame": f.id },
    h("button", { type: "button", "aria-label": "放大 " + (frameName(f) || `第 ${i + 1} 張`), onclick: () => click(f, i) },
      h("img", { src: frameSrc(f, set), alt: frameName(f) || `第 ${i + 1} 張圖`, onload })),
    h("figcaption", null, frameName(f) || String(i + 1)))));
}

let zoomList = [];
let zoomAt = 0;
let zoomSet = "frames";
function zoom(list, i, set) {
  zoomList = list;
  zoomAt = i;
  zoomSet = set || "frames";
  const box = $("#zoom");
  const step = (d) => zoom(zoomList, (zoomAt + d + zoomList.length) % zoomList.length, zoomSet);
  const close = h("button", { type: "button", onclick: closeZoom }, "關閉（Esc）");
  box.replaceChildren(h("div", { class: "row" }, h("b", null, frameName(list[i]) || `第 ${i + 1} 張`), `${i + 1}／${list.length}`,
    list.length > 1 ? [h("button", { type: "button", onclick: () => step(-1) }, "‹ 上一張"),
      h("button", { type: "button", onclick: () => step(1) }, "下一張 ›")] : null, close),
  h("img", { src: frameSrc(list[i], zoomSet), alt: frameName(list[i]) || `第 ${i + 1} 張圖`, onclick: closeZoom }));
  box.hidden = false;
  close.focus();
}
function closeZoom() {
  const box = $("#zoom");
  box.hidden = true;
  box.replaceChildren();
}

// 一次一頁：大圖、縮圖列、左右鍵翻頁
function showPage(n) {
  const frames = S.work.media.frames;
  if (!frames.length) return;
  S.pageNo = Math.min(frames.length - 1, Math.max(0, n));
  const f = frames[S.pageNo];
  const img = $("#pageimg");
  img.src = frameSrc(f);
  img.alt = frameName(f) || `第 ${S.pageNo + 1} 頁`;
  $("#pagenum").textContent = `第 ${S.pageNo + 1}／${frames.length} 頁`;
  $("#prevpage").disabled = S.pageNo === 0;
  $("#nextpage").disabled = S.pageNo === frames.length - 1;
  document.querySelectorAll("#content .strip figure").forEach((n2, i) => n2.classList.toggle("on", i === S.pageNo));
  const on = document.querySelector("#content .strip figure.on");
  if (on) on.parentNode.scrollLeft = on.offsetLeft - on.parentNode.clientWidth / 2 + on.clientWidth / 2;
  const no = f.page || S.pageNo + 1;
  document.querySelectorAll("#content .seg[data-page]").forEach((s2) => { s2.hidden = Number(s2.dataset.page) !== no; });
}

function textGroups(text) {
  const groups = new Map();
  for (const t of text) {
    const name = t.group || t.label || t.section || (typeof t.at === "string" && !/^(p|s|seg)?[-_ ]?\d+$/i.test(t.at) ? t.at : "") || t.prompt || "";
    if (!groups.has(name)) groups.set(name, []);
    groups.get(name).push(t);
  }
  return [...groups].map(([name, list], i) => {
    if (!name) return list.map(seg);
    const long = list.reduce((n, t) => n + t.text.length + 40 * (t.text.split("\n").length - 1), 0) > 400;
    return h("details", { class: "group", open: !long || i === 0 }, h("summary", null, name), list.map(seg));
  });
}

function releaseCard(m) {
  let loaded = 0;
  const release = action("看過了，沒有姓名", async () => {
    if (!(await ask("放行畫面", ["確認畫面上沒有姓名？放行後機器人看得到這些畫面。"], "放行"))) return "";
    await call("/api/release", { batch: S.batch, code: S.work.code });
    await reload();
    return "已放行";
  }, { disabled: true });
  const strip = h("div");
  const show = h("button", {
    type: "button",
    onclick: () => {
      show.disabled = true;
      strip.replaceChildren(thumbs(m.raw_frames, "raw", () => {
        loaded += 1;
        if (loaded >= m.raw_frames.length) release.disabled = false;
      }, (f, i) => zoom(m.raw_frames, i, "raw")), release);
    },
  }, `看原始畫面（${m.raw_frames.length} 張）`);
  return card("pink", "畫面裡有沒有姓名，還沒檢查", show, strip);
}

function drawContent(box) {
  const { package: pkg, media: m, person } = S.work;
  const out = [h("h2", { class: "who" }, who(person))];
  if (pkg.problems.length) out.push(h("div", { class: "notice" }, pkg.problems.map((p) => h("div", null, plain(p)))));
  if (pkg.view !== "text" && pkg.metrics.length) out.push(h("dl", { class: "metrics" }, pkg.metrics.map((x) => h("div", null, h("dt", null, x.name), h("dd", null, x.value)))));
  if (m.video) out.push(h("video", { id: "video", controls: true, preload: "metadata", src: media("/media/video") }));
  const unchecked = pkg.frames_state === "unchecked";
  if (unchecked) out.push(releaseCard(m));
  const text = pkg.text || [];
  const paged = pkg.view === "pages" && !unchecked && m.frames.length;
  if (paged) {
    out.push(h("div", { class: "pager" },
      h("div", { class: "row" }, h("button", { type: "button", id: "prevpage", onclick: () => showPage(S.pageNo - 1) }, "‹ 上一頁"),
        h("b", { id: "pagenum" }), h("button", { type: "button", id: "nextpage", onclick: () => showPage(S.pageNo + 1) }, "下一頁 ›"),
        h("small", null, "← → 翻頁，點圖放大")),
      h("button", { type: "button", class: "sheet", "aria-label": "放大這一頁", onclick: () => zoom(m.frames, S.pageNo) }, h("img", { id: "pageimg" })),
      h("div", { class: "strip" }, thumbs(m.frames, "frames", null, (f, i) => showPage(i)))));
  } else if (!unchecked && m.frames.length) {
    out.push(card("violet", pkg.view === "video" ? "影片畫面" : "圖片", thumbs(m.frames, "frames", null,
      (f, i) => { if (pkg.view === "video" && m.video) seek(f.time); else zoom(m.frames, i); })));
  }
  if (pkg.transcript && pkg.transcript.length) {
    out.push(card("mint", "影片裡說的話", pkg.transcript.map((t) => h("div", { class: "seg", "data-start": t.start },
      h("button", { type: "button", class: "time", onclick: () => seek(t.start) }, clock(t.start)), h("span", { class: "body" }, t.text)))));
  }
  if (paged && text.length) {
    const byPage = text.every((t) => t.page);
    out.push(h("details", { class: "group", open: byPage }, h("summary", null, byPage ? "這一頁的文字" : "整份文字"), text.map(seg)));
  } else if (S.work.sections) {
    out.push(card("mint", "作品內容", S.work.sections.map((q) => h("div", { class: "qsec", "data-qid": q.qid }, h("div", { class: "prompt" }, q.title),
      q.prompt && q.prompt !== q.title ? h("small", null, q.prompt) : null,
      q.empty ? h("div", { class: "warn" }, q.empty) : q.segments.map(seg)))));
  } else if (text.length) {
    out.push(card("mint", "作品內容", pkg.view === "text" ? text.map(seg) : textGroups(text)));
  }
  box.replaceChildren(...out);
  if (paged) showPage(S.pageNo);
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

function clearHits() {
  document.querySelectorAll("#content .hit").forEach((n) => n.classList.remove("hit"));
  document.querySelectorAll("#content .seg .body").forEach((n) => { n.textContent = n.textContent; });
}

function showEvidence(ev) {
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
      range = locate(node.querySelector(".body").textContent, ev.quote);
      if (range) { target = node; break; }
    }
  }
  if (!target) return;
  if (paged && target.dataset.page) showPage(Math.max(0, frames.findIndex((x) => x.page === Number(target.dataset.page))));
  const group = target.closest("details");
  if (group) group.open = true;
  target.classList.add("hit");
  if (range) {
    const body = target.querySelector(".body");
    const t = body.textContent;
    body.replaceChildren(t.slice(0, range[0]), h("mark", null, t.slice(range[0], range[1])), t.slice(range[1]));
  }
  if (target.dataset.start !== undefined && ev.time === undefined) seek(Number(target.dataset.start));
  target.scrollIntoView({ block: "center" });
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
    if (ev.segment !== undefined) parts.push("看這一段");
    if (ev.quote !== undefined) parts.push(`「${ev.quote}」`);
    return h("button", { type: "button", class: "ev", title: parts.join(" "), onclick: () => showEvidence(ev) }, parts.join(" "));
  });
}

// ---------- 分數與確認 ----------

const RESULT = { yes: "做到", no: "沒做到", unsure: "不確定" };
const METRIC = [[/^duration = (.*)$/, "長度 $1 秒"], [/^chars = (.*)$/, "字數 $1"], [/^segments = (.*)$/, "段落數 $1"]];
const note = (n) => plain(METRIC.reduce((s, [re, to]) => s.replace(re, to), String(n)));

function dirty() {
  if (!S.edits) return false;
  const c = changes();
  return c.items.length > 0 || c.praise !== null || c.suggestion !== null || Boolean(c.overall);
}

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

const teacherComment = (e) => (e.comment.value !== e.before.comment || e.row.comment_source === "teacher" ? e.comment.value : null);

// 和程式端同一個算法：整數運算、0.5 進位
const convert = (scale, total, full) => (scale
  ? scale.min + Math.floor((2 * (scale.max - scale.min) * total + full) / (2 * full)) : total);

// 打字時就更新分數
function showScore() {
  const box = $("#score");
  if (!box) return;
  const { state, package: pkg } = S.work;
  const mine = S.edits.overall.score.value.trim();
  const unsaved = mine !== S.edits.overall.before.score;
  const big = (n, ...rest) => box.replaceChildren(h("b", null, n), h("small", null, ...rest));
  if (mine !== "") {
    big(mine, `你給的分數${unsaved ? "（未儲存）" : ""}`,
      S.edits.covered ? "" : state.robot_final === null ? "；機器人還沒評" : `；機器人給 ${state.robot_final}`);
    return;
  }
  if (state.teacher_total !== null) { big("?", "已清掉你的分數，儲存後生效"); return; }
  if (!state.judged) { big("?", "機器人還沒評"); return; }
  if (S.edits.covered) { big("?", "先給你的分數"); return; }
  let total = 0;
  let open = 0;
  let changed = false;
  for (const e of S.edits.items) {
    if (!e.points) continue;
    const v = e.points.value === "" ? null : Number(e.points.value);
    const edited = e.points.value !== e.before.points;
    const valid = v !== null && Number.isInteger(v) && v >= 0 && v <= e.row.max;
    changed = changed || edited || S.edits.force.has(e.row.id);
    total += valid ? v : 0;
    if (!valid || (e.row.status === "待確認" && !edited && !S.edits.force.has(e.row.id))) open += 1;
  }
  let final = state.final;
  if (changed) final = open || pkg.status === "unreadable" ? null : convert(state.scale, total, state.max);
  big(final === null ? "?" : String(final), final === null ? "決定後算分" : `分${changed ? "（未儲存）" : ""}`);
}

async function save() {
  if (!dirty()) return false;
  const c = changes();
  await call("/api/save", Object.assign({ batch: S.batch, code: S.work.code }, c));
  return true;
}

function itemCard(row) {
  const comment = h("textarea", { rows: 2, value: row.comment || "", "aria-label": row.title + " 評語" });
  let points = null;
  if (row.mode !== "feedback") {
    points = h("input", { class: "score", type: "number", min: 0, max: row.max, step: 1, "aria-label": row.title + " 得分",
      value: row.points === null || row.points === undefined ? "" : String(row.points) });
  }
  S.edits.items.push({ row, points, comment, before: { points: points ? points.value : "", comment: comment.value } });
  if (points) {
    points.addEventListener("input", () => {
      showScore();
      drawDirty();
    });
  }
  comment.addEventListener("input", () => drawDirty());
  const pending = row.status === "待確認";
  const head = h("div", { class: "row" }, h("h3", { class: "grow" }, row.title), points ? h("span", null, points, `／${row.max}`) : null,
    row.source === "teacher" ? h("span", { class: "chip s-done" }, "你改過") : null);
  const tools = h("div", { class: "row" },
    row.source === "teacher" ? action("改回機器人的分數", async () => {
      await save();
      await call("/api/save", { batch: S.batch, code: S.work.code, items: [{ id: row.id, points: null, comment: null }] });
      await reload();
      return "已改回";
    }) : null);
  // 檢核點自己會顯示原因，上面不重複列「代號：原因」
  const notes = (row.notes || []).filter((n) => !(row.checks || []).some((c) => String(n).startsWith(c.id + "："))).map((n) => h("div", { class: pending ? "warn" : "" }, note(n)));
  const checks = (row.checks || []).map((c) => h("div", { class: "check" },
    h("div", null, `${c.label || c.desc}（${c.points}／${c.max}）${RESULT[c.result] || "沒有作答"}`),
    c.problem && c.problem !== RESULT[c.result] ? h("div", { class: "warn" }, plain(c.problem)) : null,
    c.comment ? h("div", null, c.comment) : null,
    h("div", { class: "row" }, evidence(c.evidence))));
  return h("section", { class: "card " + (pending ? "orange" : "") }, head, notes, checks,
    h("div", { class: "row" }, evidence(row.evidence)), tools, h("label", { class: "field" }, "評語（可不填）", comment));
}

// ---------- 要你決定：直接問、直接點 ----------

const pickKey = () => `${S.batch}/${S.work.code}/${S.work.state.judgement_no}/`;
const asQuestion = (label) => String(label).replace(/[。？?！!，,、；;：:\s]+$/, "").replace(/嗎$/, "") + "嗎？";

// 一個要決定的項目：一題一塊按鈕，全部答完才算這一項決定了
function decideCard(row) {
  const whole = (v) => (v === null || v === undefined ? "" : String(v));
  const input = h("input", { class: "score", type: "number", min: 0, max: row.max, step: 1, "aria-label": row.title + " 得分", value: whole(row.points) });
  const comment = h("textarea", { rows: 2, value: row.comment || "", "aria-label": row.title + " 評語" });
  const entry = { row, points: input, comment, before: { points: input.value, comment: comment.value } };
  S.edits.items.push(entry);

  const open = (row.checks || []).filter((c) => c.problem);
  let asks = [];
  if (row.mode === "checklist" && open.length) {
    const base = (row.checks || []).filter((c) => !c.problem).reduce((n, c) => n + c.points, 0);
    asks = open.map((c) => ({ id: c.id, text: asQuestion(c.label || c.desc), why: c, evidence: c.evidence,
      options: [{ v: c.max, text: "有做到" }, { v: 0, text: "沒做到" }],
      sub: (v, picked) => `這一項 ${base + v + open.reduce((n, o) => n + (o.id !== c.id && picked[o.id] !== undefined ? picked[o.id] : 0), 0)}／${row.max} 分` }));
    entry.total = (picked) => base + open.reduce((n, o) => n + picked[o.id], 0);
  } else if (row.options) {
    asks = [{ id: "level", text: `「${row.title}」做到哪一級？`, evidence: row.evidence,
      options: row.options.map((o) => ({ v: o.points, text: o.text, level: o.level })), sub: (v) => `${v}／${row.max} 分` }];
    entry.total = (picked) => picked.level;
  } else if (input.value !== "") {
    asks = [{ id: "keep", text: `「${row.title}」照機器人的分數嗎？`, evidence: row.evidence,
      options: [{ v: row.points, text: "照這個分數" }], sub: (v) => `${v}／${row.max} 分` }];
    entry.total = (picked) => picked.keep;
  }

  const picked = {};
  const paints = [];
  const apply = () => {
    const done = asks.length && asks.every((a) => picked[a.id] !== undefined);
    input.value = done ? String(entry.total(picked)) : entry.before.points;
    if (done) S.edits.force.add(row.id); else S.edits.force.delete(row.id);
    paints.forEach((f) => f());
  };
  const blocks = asks.map((a) => {
    const key = pickKey() + row.id + "/" + a.id;
    const block = h("div", { class: "q", "data-item": row.id, "data-qid": row.qid || null });
    const buttons = a.options.map((o, n) => {
      const small = h("small", null);
      const b = h("button", { type: "button", class: "answer", "aria-pressed": "false", onclick: () => {
        say("");
        picked[a.id] = o.v;
        S.picks[key] = n;
        block.dataset.pick = String(n);
        apply();
        showScore();
        drawDirty();
        markCurrent(true);
      } }, h("b", null, h("kbd", null, String(n + 1)), o.text), small);
      paints.push(() => {
        small.textContent = a.sub(o.v, picked);
        b.setAttribute("aria-pressed", String(block.dataset.pick === String(n)));
      });
      return b;
    });
    const c = a.why;
    block.replaceChildren(...[c ? h("small", null, row.title) : null, h("h4", null, a.text),
      c && c.problem !== RESULT.unsure ? h("div", { class: "warn" }, (c.result === "yes" ? "機器人說有做到，但" : "") + plain(c.problem)) : null,
      c && c.comment ? h("div", { class: "hint" }, c.comment) : null,
      h("div", { class: "answers" + (a.options.length > 2 || row.options ? " tall" : "") }, buttons),
      h("div", { class: "row" }, evidence(a.evidence))].filter(Boolean));
    block.focusWork = () => focusWork(row, a.evidence);
    block.querySelector("h4").addEventListener("click", block.focusWork);
    const before = S.picks[key];
    if (before !== undefined && a.options[before]) {
      picked[a.id] = a.options[before].v;
      block.dataset.pick = String(before);
    }
    return block;
  });
  apply();

  input.addEventListener("input", () => {
    // 自己填的分數蓋過按鈕的答案
    for (const b of blocks) { delete b.dataset.pick; }
    for (const a of asks) { delete picked[a.id]; delete S.picks[pickKey() + row.id + "/" + a.id]; }
    paints.forEach((f) => f());
    const v = Number(input.value);
    if (input.value !== "" && Number.isInteger(v) && v >= 0 && v <= row.max) S.edits.force.add(row.id); else S.edits.force.delete(row.id);
    showScore();
    drawDirty();
    markCurrent();
  });
  comment.addEventListener("input", () => drawDirty());
  entry.blocks = blocks;
  const notes = (row.notes || []).filter((n) => !(row.checks || []).some((c) => String(n).startsWith(c.id + "：")) && !(asks.length && (n === "不確定" || n === "沒有作答")));
  return h("section", { class: "card orange decide" },
    asks.length ? null : h("h4", null, `「${row.title}」給幾分？`),
    notes.map((n) => h("div", { class: "warn" }, note(n))), blocks,
    h("details", { class: "own", open: !asks.length }, h("summary", null, "自己填分數、寫評語"),
      h("div", { class: "row" }, row.title, input, `／${row.max}`), h("label", { class: "field" }, "評語（可不填）", comment)));
}

// 要決定的項目裡已經做到（或確定沒做到）的檢核點，收在評分細節
function settledCard(row) {
  const done = (row.checks || []).filter((c) => !c.problem);
  if (!done.length) return null;
  return h("section", { class: "card" }, h("h3", null, row.title + "（其他檢核點）"), done.map((c) => h("div", { class: "check" },
    h("div", null, `${c.label || c.desc}（${c.points}／${c.max}）${RESULT[c.result]}`), h("div", { class: "row" }, evidence(c.evidence)))));
}

// 還沒決定的項目；老師直接給了總分就不用逐題決定
function undecided() {
  if (!S.edits || S.edits.covered || S.edits.overall.score.value.trim() !== "") return [];
  return S.edits.items.filter((e) => e.blocks && !S.edits.force.has(e.row.id));
}

// 目前這一題：第一個沒答的；標出來，作品區跟著捲到相關的地方
function markCurrent(move) {
  const blocks = [...document.querySelectorAll("#judge .q")];
  const open = new Set(undecided().map((e) => e.row.id));
  const now = blocks.find((b) => b.dataset.pick === undefined && open.has(b.dataset.item)) || null;
  blocks.forEach((b) => b.classList.toggle("now", b === now));
  const primary = $("#primary");
  if (primary) primary.classList.toggle("waiting", open.size > 0);
  if (move && now) {
    now.scrollIntoView({ block: "nearest" });
    now.focusWork();
  }
  return now;
}

function focusWork(row, ev) {
  const list = Array.isArray(ev) ? ev : ev ? [ev] : [];
  clearHits();
  if (list.length) showEvidence(list[0]);
  const section = row.qid ? document.querySelector(`#content .qsec[data-qid="${CSS.escape(String(row.qid))}"]`) : null;
  if (section) {
    section.classList.add("hit");
    section.scrollIntoView({ block: "nearest" });
  }
}

function checkMine() {
  const mine = S.edits.overall.score;
  const v = mine.value.trim();
  if (mine.validity.badInput || (v !== "" && !(Number.isInteger(Number(v)) && v >= 0 && v <= 100))) throw new Error("總分要填 0 到 100 的整數");
}

// 按過「就用這個分數」但內容沒改的項目
function forcedItems() {
  const changed = new Set(changes().items.map((i) => i.id));
  return S.edits.items.filter((e) => e.points && S.edits.force.has(e.row.id) && !changed.has(e.row.id) && e.points.value !== "")
    .map((e) => ({ id: e.row.id, points: Number(e.points.value), comment: teacherComment(e) }));
}

async function saveAll() {
  checkMine();
  const forced = forcedItems();
  const saved = await save();
  if (forced.length) await call("/api/save", { batch: S.batch, code: S.work.code, items: forced });
  return saved || forced.length > 0;
}

function neighbor(step) {
  const list = queue();
  const at = list.findIndex((w) => w.code === S.code);
  return list[at + step] || null;
}

// 確認後要看的下一件：佇列裡下一個還沒確認、有東西可看的，找不到就從頭找
function nextTodo() {
  const list = queue();
  const at = list.findIndex((w) => w.code === S.code);
  return [...list.slice(at + 1), ...list.slice(0, at)].find((w) => w.has_work && !w.confirmed && w.label !== "待評" && w.label !== "處理中") || null;
}

async function confirmNext() {
  const open = undecided();
  if (open.length) {
    const now = markCurrent(true);
    if (!now) {  // 這一項沒有按鈕可按，打開讓老師自己填
      const own = open[0].points.closest("details");
      own.open = true;
      open[0].points.focus();
    }
    throw new Error("還有沒決定的題目，先選答案。");
  }
  const next = nextTodo();
  const { state, code } = S.work;
  await saveAll();
  const r = await call("/api/confirm", { batch: S.batch, works: [{ code, judgement_no: state.judgement_no }] });
  if (!r.done) {
    await reload();
    if (r.failed[0].reason.includes("剛剛有更新")) return "這件剛重新評過，已換成新結果，看一下再按一次「確認」。";
    throw new Error(r.failed[0].reason);
  }
  S.edits = null;
  if (next) { S.code = next.code; S.work = null; }
  await reload();
  return next ? "已確認，換下一件" : "已確認，這份作業看完了";
}

function drawDirty() {
  const b = $("#save");
  if (b) b.hidden = !dirty();
}

// 固定在右下的工具列：上一件、儲存（有改動才出現）、唯一的主要按鈕
function drawBar(primary) {
  const prev = neighbor(-1);
  const saver = S.work && !(S.edits && S.edits.covered) ? action("儲存", async () => {
    if (!(await saveAll())) return "沒有改動";
    await reload();
    return "已儲存";
  }, { id: "save", hidden: true }) : null;
  if (!primary) {
    const next = neighbor(1);
    primary = h("button", { type: "button", class: "main", id: "primary", disabled: !next, onclick: () => next && openWork(next.code) }, "看下一件");
  }
  $("#bar").replaceChildren(h("button", { type: "button", id: "prev", disabled: !prev, onclick: () => prev && openWork(prev.code) }, "‹ 上一件"),
    saver || "", primary);
  drawDirty();
}

// 排在「要你看的」的理由，用一兩句話講完
function whyCard(w, state, pending) {
  if (groupOf(w) !== "check") return null;
  const why = [];
  if (draftMark(w)) why.push("學生只有存檔，還沒繳交");
  if (w.label === "畫面待放行") why.push("畫面裡有沒有姓名，要你先看過");
  if (w.label === "讀不到") why.push("作品讀不到，請打開確認");
  if (!why.length && pending.length) return null;
  if (!why.length) why.push(...state.items.length ? [STATE_TEXT[w.label] || plain(w.label)] : ["作品需要你看一下"]);
  return h("div", { class: "notice why" }, h("b", null, "為什麼要看"), why.map((t) => h("div", null, t)));
}

function drawJudge(box, moreOpen) {
  const { state, code } = S.work;
  const w = S.view.works.find((x) => x.code === code);
  const hidden = S.hide && state.teacher_total === null && !state.confirmed;
  S.edits = { items: [], force: new Set(), covered: hidden };
  if (!hidden) localStorage.setItem(seenKey(code), "1");
  const mine = h("input", { class: "score", type: "number", min: 0, max: 100, step: 1, "aria-label": "我給的總分",
    value: state.teacher_total === null ? "" : String(state.teacher_total) });
  const why = h("input", { maxlength: 200, value: state.teacher_reason || "", "aria-label": "一句理由" });
  S.edits.overall = { score: mine, reason: why, before: { score: mine.value, reason: why.value } };
  mine.addEventListener("input", () => { showScore(); drawDirty(); markCurrent(); });
  why.addEventListener("input", () => drawDirty());
  const praise = h("textarea", { rows: 3, value: state.praise || "", "aria-label": "做到什麼", oninput: () => drawDirty() });
  const suggestion = h("textarea", { rows: 3, value: state.suggestion || "", "aria-label": "可以改的地方", oninput: () => drawDirty() });
  if (!hidden) {
    S.edits.praise = { input: praise, before: praise.value };
    S.edits.suggestion = { input: suggestion, before: suggestion.value };
  }
  const mineRows = [h("div", { class: "row" }, "分數", mine, h("small", null, "通常 80～100")),
    h("label", { class: "field" }, "一句理由（可不填）", why),
    state.teacher_total === null ? null : action("清除我的分數", async () => {
      mine.value = "";
      await save();
      await reload();
      return "已清除";
    })];
  const head = h("div", { class: "scorebox" }, h("div", { id: "score" }), chip(state.label));
  const noRubric = !S.view.rubric_id ? h("div", { class: "notice" }, "還沒有評分標準，所以沒有分數。",
    h("button", { type: "button", onclick: () => go("rubric") }, "選評分標準")) : null;
  const draft = S.view.draft ? h("div", { class: "notice" }, "標準還沒確認。", h("button", { type: "button", onclick: () => go("rubric") }, "看評分標準")) : null;
  if (hidden) {
    const saveMine = action("存我的分數", async () => {
      checkMine();
      if (mine.value.trim() === "") throw new Error("先填分數");
      await save();
      await reload();
      return "已儲存，現在可以對照機器人的分數";
    }, { class: "main", id: "primary" });
    box.replaceChildren(head, h("section", { class: "card violet" }, h("h3", null, "我給的總分"), mineRows),
      h("p", null, "存好你的分數後，才會顯示機器人的評分。想直接看，按名單上方的「結束」。"));
    drawBar(saveMine);
    showScore();
    return;
  }
  const waiting = w.label === "待評" || w.label === "處理中";
  // 還沒評過的作品沒有「要你決定」的事，項目一律收在細節裡
  const pending = waiting ? [] : state.items.filter((i) => i.status === "待確認");
  const others = waiting ? state.items : state.items.filter((i) => i.status !== "待確認");
  const out = [head, noRubric, draft, whyCard(w, state, pending),
    state.stale ? h("div", { class: "notice" }, "作品或評分標準改過了，要請 Claude 重評。") : null,
    waiting ? h("div", { class: "notice" }, "機器人還沒評這一件。跟 Claude 說：繼續評這份作業。") : null,
    pending.length ? [h("h3", null, "要你決定"), h("small", null, "點答案就算決定；也可以按數字鍵，再按 Enter 確認。"), pending.map(decideCard)] : null,
    h("section", { class: "card mint" }, h("h3", null, "給學生的話"), h("label", { class: "field" }, "做到什麼", praise),
      h("label", { class: "field" }, "可以改的地方", suggestion))];
  const mineBox = h("details", { class: "group", open: state.teacher_total !== null }, h("summary", null, "改總分"), mineRows);
  const more = h("details", { class: "group more", open: moreOpen }, h("summary", null, "看評分細節"), others.map(itemCard), pending.map(settledCard));
  out.push(mineBox, others.length || pending.some((i) => (i.checks || []).some((c) => !c.problem)) ? more : null);
  if (state.confirmed) {
    out.push(h("div", { class: "undo" }, action("取消確認", async () => {
      await call("/api/confirm", { batch: S.batch, works: [{ code }], confirmed: false });
      await reload();
      return "已取消確認";
    })));
    if (!nextTodo()) {
      out.push(card("orange", "這份作業都看完了", h("button", { type: "button", onclick: () => go("export") },
        S.overview.platform ? "匯出或送到評分平台" : "匯出成績與回饋單")));
    }
  }
  box.replaceChildren(...out.flat(2).filter(Boolean));
  const canConfirm = !state.confirmed && !waiting && S.view.rubric_id;
  drawBar(canConfirm ? action(nextTodo() ? "確認並看下一件" : "確認", confirmNext, { class: "main", id: "primary" }) : null);
  showScore();
  const opened = pickKey();
  markCurrent(Boolean(canConfirm) && S.focused !== opened);
  S.focused = opened;
}

// ---------- 比較與匯出 ----------

async function setBlind(on) {
  if (!(await leaveOk())) return;
  if (on) localStorage.setItem(blindKey(), "1"); else localStorage.removeItem(blindKey());
  S.hide = on;
  S.edits = null;
  S.code = "";
  S.work = null;
  S.workKey = "";
  if (S.page === "grade") await render(); else await go("grade");
}

function blindCard() {
  return card("mint", "想對齊你和機器人的標準？", h("p", null, "先蓋住機器人的分數，你自己給分，再回到這頁比較。只影響這一份作業。"),
    h("button", { type: "button", onclick: () => setBlind(!S.hide) }, S.hide ? "結束，顯示機器人分數" : "我先自己評，再比較"));
}

function compareCard() {
  const c = S.view.compare;
  const lean = c.mean_diff === null ? "" : c.mean_diff === 0 ? "你和機器人平均一樣"
    : `你平均比機器人${c.mean_diff > 0 ? "高" : "低"} ${Math.abs(c.mean_diff)} 分`;
  const summary = c.count ? `你評了 ${c.count} 件。` + (c.compared ? `平均差距 ${c.mean_gap} 分，${lean}。` : "機器人還沒評這些作品。")
    : "還沒有你的分數。批改時在「改總分」填，或按上面的按鈕先自己評。";
  return card("violet", "", h("div", null, summary),
    c.count ? h("table", null, h("tr", null, ["班級", "座號", "姓名", "你給的", "機器人", "差距", "你的理由"].map((t) => h("th", null, t))),
      c.rows.map((r) => h("tr", null, h("td", null, r.class_name), h("td", null, r.seat), h("td", null, r.name),
        h("td", null, r.teacher),
        h("td", null, r.robot === null ? "還沒評" : r.robot, r.robot_pending ? h("small", null, `（${r.robot_pending} 項不確定）`) : null),
        h("td", null, r.gap === null ? "—" : r.gap), h("td", null, r.reason)))) : null);
}

function exportCard() {
  const works = S.view.works;
  const done = works.filter((w) => w.confirmed).length;
  const links = h("div");
  return card("mint", "", h("p", null, `已確認 ${done}／${works.length} 人。只有確認過的會出現在回饋單。`),
    S.view.draft ? h("div", { class: "warn" }, "評分標準還沒確認。") : null,
    h("div", { class: "row" }, action("匯出 Excel 與 Word", async () => {
      const r = await call("/api/export", { batch: S.batch });
      links.replaceChildren(h("p", null, `存到 ${r.folder}`),
        ...r.files.map((f) => h("div", null, h("a", { href: "/download?" + qs({ id: f.id }), download: f.name }, f.name))),
        r.confirmed ? "" : h("div", { class: "warn" }, "沒有確認過的作品，沒有做 Word。"));
      return "匯出完成";
    }, { class: "main" }), S.overview.platform ? action("送到評分平台", async () => {
      if (!(await ask("送到評分平台", [`送出確認過的 ${done} 件。`, "送出後到評分平台的教師端按「匯入」。"], "送出"))) return "";
      const r = await call("/api/to_platform", { batch: S.batch });
      links.replaceChildren(h("p", null, `已送出 ${r.count} 件。到評分平台的教師端按「匯入」。`),
        ...r.skipped.map((s) => h("div", { class: "warn" }, `${s.who} 沒送出：${s.reason}`)));
      return "已送出";
    }) : null), links);
}

// ---------- 評分標準 ----------

async function rubricPage() {
  if (!S.rubrics.length) S.rubrics = await call("/api/rubrics");
  const choose = () => {
    const sel = h("select", { "aria-label": "換一套評分標準" }, S.rubrics.map((r) => h("option", { value: r.id }, r.title)));
    if (S.view.rubric_id) sel.value = S.view.rubric_id;
    return h("div", { class: "row" }, sel, action("這份作業改用它", async () => {
      await call("/api/rubric_assign", { batch: S.batch, id: sel.value });
      await reload();
      return "已換評分標準";
    }));
  };
  if (!S.view.rubric_id) {
    S.rubrics = await call("/api/rubrics");
    return [card("orange", "還沒有評分標準", h("p", null, "跟 Claude 說：幫這份作業擬評分標準。或選一套現成的："), choose())];
  }
  let r;
  try {
    r = await call("/api/rubric?" + qs({ id: S.view.rubric_id }));
  } catch (e) {
    return [card("orange", S.view.rubric_title, h("p", null, plain(e.message)), choose())];
  }
  const rows = [];
  const list = h("div");
  const addRow = (item) => {
    const row = { id: item.id,
      title: h("input", { value: item.title || "", "aria-label": "項目名稱" }),
      points: h("input", { class: "score", type: "number", min: 0, value: String(item.points ?? 0), "aria-label": "配分" }),
      look: h("textarea", { rows: Math.max(2, (item.look || []).length), value: (item.look || []).join("\n"), "aria-label": "要看什麼" }) };
    const node = h("section", { class: "card mint" },
      h("div", { class: "row" }, h("label", { class: "grow field" }, "項目名稱", row.title), h("label", { class: "field" }, "配分", row.points),
        h("button", { type: "button", onclick: () => { rows.splice(rows.indexOf(row), 1); node.remove(); } }, "刪掉這項")),
      h("label", { class: "field" }, "要看什麼（一行一句）", row.look));
    rows.push(row);
    list.append(node);
  };
  r.items.forEach(addRow);
  const status = r.status === "draft" ? h("div", { class: "notice" }, "標準還沒確認。看過沒問題就按：",
    action("這套標準可以用", async () => {
      await call("/api/rubric_approve", { id: r.id });
      await reload();
      return "已確認評分標準";
    })) : null;
  const saveBtn = action("儲存評分標準", async () => {
    const items = rows.map((x) => {
      const item = { title: x.title.value.trim(), points: Number(x.points.value), look: x.look.value.split("\n").map((l) => l.trim()).filter(Boolean) };
      if (x.id) item.id = x.id;
      return item;
    });
    if (items.some((i) => !i.title)) throw new Error("每一項都要有名稱");
    const result = await call("/api/rubric_update", { id: r.id, changes: { items } });
    await reload();
    if (result.problems && result.problems.length) return "存好了，但要注意：" + result.problems.join("；");
    const n = S.view.works.filter((w) => w.label === "需重評").length;
    return n ? `存好了。有 ${n} 件需要重評，跟 Claude 說「繼續評這份作業」。` : "存好了。";
  }, { class: "main" });
  return [status, card("", r.title, h("p", null, "改完按儲存。改了配分或要看什麼，評過的作品要重評。")), list,
    h("div", { class: "row sticky" }, h("button", { type: "button", onclick: () => addRow({ title: "", points: 10, look: [] }) }, "加一項"), saveBtn),
    h("details", { class: "group" }, h("summary", null, "換一套評分標準"), choose())].filter(Boolean);
}

// ---------- 設定 ----------

const NEXT_STEP = { classroom: "還沒接。下一步：填下面兩個欄位，再按「連接 Google」。",
  platform: "還沒接。下一步：在下面貼上評分平台的資料夾位置。", firebase: "還沒接。下一步：在下面貼上金鑰檔的位置。" };

async function settingsPage(main) {
  const here = location.hash;
  if (!main.querySelector(".kinds")) {  // 查連接狀態要幾秒，先換畫面
    main.className = "page";
    main.replaceChildren(h("p", null, "讀取設定中…"));
  }
  const v = await call("/api/settings");
  S.rubrics = await call("/api/rubrics");
  if (location.hash !== here) return;  // 等的時候老師已經換頁了
  const src = Object.fromEntries(v.sources.map((x) => [x.id, x]));
  const detail = (id) => (v.detail[id] && typeof v.detail[id] === "object" ? v.detail[id] : {});
  const status = (id) => h("div", { class: "state " + (src[id] && src[id].ready ? "ok" : "") },
    src[id] ? (src[id].ready ? "已接好" : NEXT_STEP[id] || "還沒接好") : "還不能用");
  const redraw = async (message) => { S.overview = await call("/api/overview"); await settingsPage(main); return message; };
  const pathField = (label, value, path, okText) => {
    const input = h("input", { class: "grow", value: value || "", "aria-label": label });
    return h("div", { class: "row" }, input, action(okText, async () => {
      if (!input.value.trim()) throw new Error("先貼上路徑");
      await call(path, { path: input.value.trim() });
      return redraw("已儲存");
    }));
  };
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
  const cards = h("div", { class: "cols" },
    card("mint", "收件匣資料夾", h("p", null, "照「作業／班級」放檔案，檔名含座號。"), status("folder"),
      h("div", { class: "row" }, action("打開資料夾", async () => { const r = await call("/api/open_folder", {}); return "已打開 " + r.folder; })),
      h("details", null, h("summary", null, "換一個資料夾"), pathField("資料夾位置", v.folder, "/api/set_folder", "改用這個資料夾"))),
    card("violet", "Google Classroom", h("p", null, "用你自己的 Google 帳號讀作業。"), status("classroom"),
      google ? [detail("google").account ? h("div", null, `帳號 ${detail("google").account}`) : null,
        action("中斷連接", async () => {
          if (!(await ask("中斷 Google 連接", ["之後要讀 Classroom 作業，得重新連接。"], "中斷"))) return "";
          await call("/api/google_disconnect", {});
          return redraw("已中斷");
        })]
        : [h("details", { open: !detail("google").client_set }, h("summary", null, detail("google").client_set ? "換一組欄位" : "第一次要先填兩個欄位"), h("label", { class: "field" }, "用戶端編號", clientId),
          h("label", { class: "field" }, "用戶端密鑰", secret)), action("連接 Google", connect)]),
    card("orange", "評分平台", h("p", null, "成績可以送回平台，也可以讀平台的作業。"),
      platformDir ? h("div", { class: "state ok" }, detail("platform").running ? "已接好" : "已接好。要讀平台的作業時，先開啟評分平台。") : status("platform"),
      h("details", { open: !platformDir }, h("summary", null, platformDir ? "換一個資料夾" : "指定評分平台資料夾"),
        pathField("評分平台位置", platformDir, "/api/set_platform", "連接"))),
    card("", "學習單資料庫", h("p", null, "讀學生在網頁學習單的作答。"), status("firebase"),
      h("details", { open: !(src.firebase && src.firebase.ready) }, h("summary", null, "指定金鑰檔"), pathField("金鑰檔位置", firebasePath, "/api/set_key", "連接"))));
  const back = h("div", { class: "row" }, h("button", { type: "button", onclick: () => go("grade") }, S.batch ? "‹ 回到批改" : "‹ 回首頁"),
    h("h2", { class: "title" }, "設定"));
  const manual = h("details", { class: "group" }, h("summary", null, "手動加作品（平常跟 Claude 說就好）"), manualCards());
  main.className = "page";
  main.replaceChildren(back, cards, kindsCard(v), manual);
}

function kindsCard(v) {
  return card("", "看得懂的作品種類",
    h("ul", { class: "kinds" }, v.kinds.map((k) => h("li", null, h("b", null, k.name), h("small", null, k.extensions.join(" "))))),
    v.links.length ? h("p", null, "貼連結也可以：", v.links.join("、")) : null,
    v.cloud ? h("p", null, `Classroom 裡的${v.cloud}會直接讀進來。`) : null);
}

function manualCards() {
  const title = h("input", { class: "grow", "aria-label": "作業名稱" });
  const sel = h("select", { "aria-label": "評分標準" }, S.rubrics.map((r) => h("option", { value: r.id }, r.title)));
  const out = [card("orange", "新增作業", h("div", { class: "row" }, "名稱", title, "評分標準", sel,
    action("建立", async () => {
      const r = await call("/api/create", { title: title.value, rubric: sel.value });
      go("settings", r.batch);
      S.batch = r.batch;
      await reload();
      return "已建立，現在可以匯入名單與作品";
    })))];
  if (!S.view) return out;
  const again = async () => { await loadView(); await render(); };
  const roster = h("textarea", { rows: 6, "aria-label": "名單" });
  out.push(h("p", null, `下面加到目前這份作業：${S.view.batch.title}`));
  const rosterCard = card("", "匯入名單（班級 座號 姓名）", roster, action("匯入名單", async () => {
    const r = await call("/api/roster", { batch: S.batch, text: roster.value });
    await again();
    return `名單共 ${r.count} 人`;
  }));
  const sources = kind() === "video" ? [linkCard(again), fileCard(again, ".mp4", "選影片檔")]
    : [fileCard(again, ".txt,.md", "選文字檔"), firebaseCard(again), classroomCard(again)];
  out.push(h("div", { class: "cols" }, rosterCard, sources));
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
  const text = h("textarea", { rows: 6, "aria-label": "作品連結" });
  return card("violet", "貼上連結（班級 座號 連結）", text, action("匯入連結", async () => {
    const r = await call("/api/links", { batch: S.batch, text: text.value });
    await reload();
    return `匯入 ${r.done} 件` + r.failed.map((f) => `；第 ${f.line} 行：${f.reason}`).join("");
  }));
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
      list.replaceChildren(...rows.map((r) => h("div", { class: "row" }, h("span", { class: "grow" }, r.file.name), r.sel)));
      if (!works.length) say("先匯入名單，再選檔案。", true);
    },
  });
  return card("mint", label, input, list, action("上傳", async () => {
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
  }));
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
  return card("violet", "從學習單資料庫", h("datalist", { id: "sheets" }, WORKSHEETS.map((w) => h("option", { value: w }))),
    h("div", { class: "row" }, "作業", sheet,
      action("列出班級", async () => {
        const r = await call("/api/firebase_classes", {});
        cls.replaceChildren(...r.classes.map((c) => h("option", { value: c.class_name }, c.label)));
        return `${r.classes.length} 個班`;
      }), cls, read));
}

function classroomCard(reload) {
  const course = h("select", { "aria-label": "課程" });
  const work = h("select", { "aria-label": "作業" });
  const qid = h("select", { "aria-label": "放到哪一份" }, h("option", { value: "doc" }, "文件一"), h("option", { value: "doc2" }, "文件二"));
  if ((S.view.qids || []).includes("doc2")) qid.value = "doc2";
  const prompt = h("input", { class: "grow", "aria-label": "題目" });
  const cls = h("select", { "aria-label": "限定班級" }, h("option", { value: "" }, "全部班級"));
  course.addEventListener("change", () => work.replaceChildren());
  return card("orange", "透過評分平台讀 Classroom",
    h("div", { class: "row" },
      action("列出課程", async () => {
        const r = await call("/api/classroom_courses", {});
        course.replaceChildren(...r.courses.map((c) => h("option", { value: c.id }, c.name)));
        work.replaceChildren();
        return `${r.courses.length} 個課程`;
      }), course,
      action("列出作業", async () => {
        if (!course.value) throw new Error("先選課程");
        const r = await call("/api/classroom_coursework", { course_id: course.value });
        work.replaceChildren(...r.coursework.map((c) => h("option", { value: c.id }, c.title)));
        return `${r.coursework.length} 份作業`;
      }), work),
    h("div", { class: "row" },
      action("列出班級", async () => {
        const r = await call("/api/firebase_classes", {});
        cls.replaceChildren(h("option", { value: "" }, "全部班級"), ...r.classes.map((c) => h("option", { value: c.class_name }, c.label)));
        return `${r.classes.length} 個班`;
      }), cls),
    h("div", { class: "row" }, "放到", qid, "題目說明", prompt, action("讀取", async () => {
      if (!course.value || !work.value) throw new Error("先選課程和作業");
      const lines = [`作業：${work.options[work.selectedIndex].textContent}`, `課程：${course.options[course.selectedIndex].textContent}`,
        `班級：${cls.options[cls.selectedIndex].textContent}`];
      if (!(await ask("從 Classroom 讀取", lines, "讀取"))) return "";
      const r = await call("/api/fetch_classroom", { batch: S.batch, course_id: course.value, coursework_id: work.value, qid: qid.value, prompt: prompt.value, class_name: cls.value });
      await reload();
      return importSummary(r);
    })));
}

// ---------- 自動更新 ----------

const typing = () => {
  const a = document.activeElement;
  return dirty() || (a && ["INPUT", "TEXTAREA", "SELECT"].includes(a.tagName) && a.type !== "checkbox" && $("#main").contains(a));
};

let polling = false;
async function poll() {
  if (polling || document.hidden || !$("#modal").hidden) return;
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
  const known = S.overview.batches.some((b) => b.id === S.batch);
  if (!known) { await route(); return; }
  await loadView();
  if (S.page === "settings" || S.page === "rubric") { drawHeader(); return; }  // 可能正在填表
  if (S.page !== "grade") { await render(); return; }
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

document.addEventListener("keydown", (e) => {
  if (!$("#zoom").hidden) {
    if (e.key === "Escape") closeZoom();
    else if (e.key === "ArrowLeft") zoom(zoomList, (zoomAt + zoomList.length - 1) % zoomList.length, zoomSet);
    else if (e.key === "ArrowRight") zoom(zoomList, (zoomAt + 1) % zoomList.length, zoomSet);
    return;
  }
  if (!$("#modal").hidden) {
    if (e.key === "Escape") $("#cancel").click();
    return;
  }
  const t = e.target;
  if (e.ctrlKey || e.altKey || e.metaKey || S.page !== "grade" || !S.view) return;
  if (["INPUT", "TEXTAREA", "SELECT", "VIDEO"].includes(t.tagName) && t.type !== "checkbox") {
    if (e.key === "Escape") t.blur();
    return;
  }
  if (/^[1-5]$/.test(e.key) && !e.repeat) {
    const now = document.querySelector("#judge .q.now");
    const b = now && now.querySelectorAll(".answer")[Number(e.key) - 1];
    if (b) { e.preventDefault(); b.click(); }
  } else if (e.key === "ArrowUp" || e.key === "ArrowDown") {
    const next = neighbor(e.key === "ArrowUp" ? -1 : 1);
    e.preventDefault();
    if (next) openWork(next.code);
  } else if ((e.key === "ArrowLeft" || e.key === "ArrowRight") && $("#pageimg")) {
    e.preventDefault();
    showPage(S.pageNo + (e.key === "ArrowLeft" ? -1 : 1));
  } else if (e.key === "Enter" && !e.repeat && (!["BUTTON", "SUMMARY", "A"].includes(t.tagName) || t.classList.contains("person") || t.classList.contains("answer"))) {
    const primary = $("#primary");
    e.preventDefault();
    if (primary) primary.click();
  }
});

window.addEventListener("beforeunload", (e) => { if (dirty()) e.preventDefault(); });
window.addEventListener("hashchange", route);
narrow.addEventListener("change", () => { narrowOpen = false; drawHeader(); if ($("#rail")) layout(); });
$("#railbtn").addEventListener("click", () => {
  if (narrow.matches) narrowOpen = !narrowOpen;
  else { railChoice = railChoice === "0" ? "1" : "0"; localStorage.setItem("rail", railChoice); }
  layout();
});
$("#batch").addEventListener("change", (e) => go("grade", e.target.value));
if (localStorage.getItem("railw")) document.documentElement.style.setProperty("--rail", localStorage.getItem("railw"));

(async () => {
  await route();
  await poll();
  setInterval(poll, 3000);
})();
