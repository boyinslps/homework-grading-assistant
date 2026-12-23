"use strict";
// 所有學生內容一律用 textContent／文字節點輸出，不用 innerHTML。
let token = document.querySelector('meta[name="token"]').content;
const $ = (s) => document.querySelector(s);
const S = { tab: "batch", batch: "", view: null, code: "", work: null, rubrics: [], edits: null };
S.hide = localStorage.getItem("hide") !== "0";  // 第一次使用預設蓋住
const draftMark = (w) => ((w.problems || []).some((p) => p.startsWith("只有存檔")) ? h("span", { class: "chip s-check" }, "只有存檔") : null);
const seenKey = (code) => `seen:${S.batch}:${code}`;
// 「先不看機器人分數」打開時，老師還沒給分的作品蓋住
const covered = (w) => S.hide && w.has_work && w.teacher_total === null;
const stateChip = (w) => (covered(w) ? h("span", { class: "chip s-todo" }, "還沒給分") : chip(w.label));
const WORKSHEETS = ["g5-L05-fri", "g5-L05", "g5-L06"];

function h(tag, props, ...kids) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else if (k === "class") node.className = v;
    else if (k === "value" || k === "checked" || k === "disabled") node[k] = v;
    else node.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat(Infinity)) {
    if (kid === null || kid === undefined || kid === false) continue;
    node.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  return node;
}
const card = (color, title, ...kids) => h("section", { class: "card " + color }, title ? h("h2", null, title) : null, ...kids);
const qs = (o) => new URLSearchParams(o).toString();

function say(text, isError) {
  const box = $("#msg");
  box.textContent = text || "";
  box.hidden = !text;
  box.className = isError ? "error" : "";
}

// 程式重開過、頁面權杖過期時，自己換新的再送一次（沒儲存的改動不會掉）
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
    const done = (v) => { modal.hidden = true; modal.replaceChildren(); resolve(v); };
    modal.replaceChildren(h("div", { class: "box" }, h("h2", null, title), lines.map((l) => h("div", null, l)),
      h("div", { class: "row" }, h("button", { class: "main", type: "button", onclick: () => done(true) }, okText || "確定"),
        h("button", { type: "button", onclick: () => done(false) }, "取消"))));
    modal.hidden = false;
  });
}

async function leaveOk() {
  if (!dirty()) return true;
  return ask("有改動還沒儲存", ["離開後這些改動會消失。"], "不儲存，離開");
}

// ---------- 共用 ----------

const STATE_CLASS = { "已確認": "s-done", "待老師確認": "s-wait", "有待確認": "s-check", "畫面待放行": "s-check",
  "需重評": "s-bad", "讀不到": "s-bad", "待評": "s-todo", "處理中": "s-todo", "未繳": "s-none" };
const chip = (label) => h("span", { class: "chip " + (STATE_CLASS[label] || "s-none") }, label);
const who = (w) => `${w.class_name} ${w.seat}號 ${w.name}`;
const kind = () => S.view && S.view.batch.kind;

async function loadBatches() {
  const list = await call("/api/batches");
  const sel = $("#batch");
  sel.replaceChildren(h("option", { value: "" }, "（未選）"),
    ...list.map((b) => h("option", { value: b.id }, b.title)));
  sel.value = S.batch;
}

async function loadView() {
  S.view = S.batch ? await call("/api/batch?" + qs({ batch: S.batch })) : null;
}

async function selectBatch(id) {
  S.batch = id;
  S.code = "";
  S.work = null;
  S.edits = null;
  S.openImport = undefined;
  $("#batch").value = id;
  sessionStorage.setItem("batch", id);
  await loadView();
  render();
  if (kind() === "video") {  // 抓檔角色下載的影片在這裡塗抹姓名
    const r = await call("/api/process", { batch: id });
    if (r.done && S.batch === id) { await loadView(); render(); }
  }
}

function render() {
  const tabs = [["batch", "批次"], ["review", "批改"], ["export", "匯出"]];
  $("#tabs").replaceChildren(...tabs.map(([id, label]) => h("button", {
    type: "button", class: S.tab === id ? "on" : "",
    onclick: async () => {
      if (!(await leaveOk())) return;
      S.edits = null;
      S.tab = id;
      say("");
      try { await loadView(); render(); } catch (e) { say(e.message, true); }
    },
  }, label)));
  const main = $("#main");
  main.className = S.tab === "review" && S.view ? "reviewing" : "";
  if (S.tab === "batch") main.replaceChildren(...batchPage());
  else if (!S.view) main.replaceChildren(card("orange", null, "先在右上角選批次。"));
  else if (S.tab === "review") reviewPage(main);
  else main.replaceChildren(...exportPage());
}

// ---------- 批次 ----------

function batchPage() {
  const title = h("input", { class: "grow", placeholder: "" });
  const sel = h("select", null, S.rubrics.map((r) => h("option", { value: r.id },
    `${r.title}（${r.kind === "video" ? "影片" : "文字"}）`)));
  const out = [card("orange", "建立批次",
    h("div", { class: "row" }, h("label", null, "標題"), title, h("label", null, "規準"), sel,
      action("建立", async () => {
        const r = await call("/api/create", { title: title.value, rubric: sel.value });
        await loadBatches();
        await selectBatch(r.batch);
        return "已建立";
      }, { class: "main" })))];
  if (!S.view) return out;
  const reload = async () => { await loadView(); render(); };

  const roster = h("textarea", { rows: 6, "aria-label": "名單" });
  const rosterCard = card("", "匯入名單（班級 座號 姓名）", roster, action("匯入名單", async () => {
    const r = await call("/api/roster", { batch: S.batch, text: roster.value });
    await reload();
    return `名單共 ${r.count} 人`;
  }));

  const sources = kind() === "video" ? [linkCard(reload), fileCard(reload, ".mp4", "選 MP4")]
    : [fileCard(reload, ".txt,.md", "選 .txt／.md"), firebaseCard(reload), classroomCard(reload)];
  const imports = h("div", { class: "cols" }, h("div", null, rosterCard, sources.slice(0, 1)), h("div", null, sources.slice(1)));
  // 還沒有作品時展開匯入；有作品後「進度」「比較」放上面
  const hasWork = S.view.works.some((w) => w.has_work);
  if (S.openImport === undefined) S.openImport = !hasWork;
  if (!hasWork) return [...out, imports, progressCard(reload), compareCard()];
  const more = h("details", { open: S.openImport }, h("summary", null, "建立批次與匯入作品"), out, imports);
  more.addEventListener("toggle", () => { S.openImport = more.open; });
  return [progressCard(reload), compareCard(), more];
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
    if (!(await ask("從 Firebase 讀取", [`作業：${sheet.value}`, `班級：${label.textContent}`], "讀取"))) return "";
    const r = await call("/api/fetch_firebase", { batch: S.batch, worksheet_id: sheet.value, class_name: cls.value });
    await reload();
    return importSummary(r);
  });
  return card("violet", "從 Firebase", h("datalist", { id: "sheets" }, WORKSHEETS.map((w) => h("option", { value: w }))),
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
  const qid = h("select", { "aria-label": "題號" }, h("option", { value: "doc" }, "doc"), h("option", { value: "doc2" }, "doc2"));
  if ((S.view.qids || []).includes("doc2")) qid.value = "doc2";
  const prompt = h("input", { class: "grow", "aria-label": "題目" });
  const cls = h("select", { "aria-label": "限定班級" }, h("option", { value: "" }, "全部班級"));
  course.addEventListener("change", () => work.replaceChildren());
  return card("orange", "從 Classroom",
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
    h("div", { class: "row" }, "題號", qid, "題目", prompt, action("讀取", async () => {
      if (!course.value || !work.value) throw new Error("先選課程和作業");
      const lines = [`作業：${work.options[work.selectedIndex].textContent}`, `課程：${course.options[course.selectedIndex].textContent}`,
        `班級：${cls.options[cls.selectedIndex].textContent}`];
      if (!(await ask("從 Classroom 讀取", lines, "讀取"))) return "";
      const r = await call("/api/fetch_classroom", { batch: S.batch, course_id: course.value, coursework_id: work.value, qid: qid.value, prompt: prompt.value, class_name: cls.value });
      await reload();
      return importSummary(r);
    })));
}

// 主要顯示換算分，原始分放旁邊小字
function score(w) {
  if (!w.has_work || covered(w)) return "";
  if (w.teacher_total !== null) return [h("b", null, String(w.teacher_total)), " ", h("small", null, "老師給的")];
  if (w.label === "待評") return "";
  return [h("b", null, w.final === null ? "—" : String(w.final)), " ", h("small", null, `原始 ${w.total}／${w.max}`)];
}

function progressCard(reload) {
  const works = S.view.works;
  const count = {};
  works.forEach((w) => { const l = covered(w) ? "還沒給分" : w.label; count[l] = (count[l] || 0) + 1; });
  return card("", "進度",
    h("div", { class: "row" }, Object.entries(count).map(([k, n]) => h("span", null, chip(k), ` ${n}`)),
      action("重新整理", async () => { await reload(); return ""; }),
      kind() === "video" ? action("重新檢查畫面", async () => {
        const r = await call("/api/process", { batch: S.batch, retry: true });
        await reload();
        return `處理 ${r.done} 件`;
      }) : null),
    h("div", null, "點一列可以打開那件作品。"),
    h("table", null, h("tr", null, ["班級", "座號", "姓名", "狀態", "分數", "備註"].map((t) => h("th", null, t))),
      works.map((w) => h("tr", {
        class: "click",
        onclick: () => { S.tab = "review"; S.code = w.code; S.work = null; render(); openWork(w.code); },
      }, h("td", null, w.class_name), h("td", null, w.seat), h("td", null, w.name), h("td", null, stateChip(w), " ", draftMark(w)),
      h("td", null, score(w)), h("td", null, (w.problems || []).join("；"))))));
}

function compareCard() {
  const c = S.view.compare;
  const lean = c.mean_diff === null ? "" : c.mean_diff === 0 ? "老師和機器人平均一樣"
    : `老師平均比機器人${c.mean_diff > 0 ? "高" : "低"} ${Math.abs(c.mean_diff)} 分`;
  const summary = c.count ? `老師評了 ${c.count} 件。` + (c.compared ? `平均差距 ${c.mean_gap} 分，${lean}。` : "機器人還沒評這些作品。")
    : "在批改頁填「我給的總分」後，這裡會列出和機器人的差別。";
  return card("violet", "比較（老師和機器人）", h("div", null, summary),
    c.count ? h("table", null, h("tr", null, ["班級", "座號", "姓名", "老師", "機器人", "差距", "老師的理由"].map((t) => h("th", null, t))),
      c.rows.map((r) => h("tr", null, h("td", null, r.class_name), h("td", null, r.seat), h("td", null, r.name),
        h("td", null, r.teacher),
        h("td", null, r.robot === null ? "還沒評" : r.robot, r.robot_pending ? h("small", null, `（${r.robot_pending} 項不確定）`) : null),
        h("td", null, r.gap === null ? "—" : r.gap), h("td", null, r.reason)))) : null);
}

// ---------- 批改 ----------

const eligible = () => S.view.works.filter((w) => w.has_work && w.label === "待老師確認" && !covered(w));

function reviewPage(main) {
  const list = h("div", null, S.view.works.map((w) => h("button", {
    type: "button", class: "person" + (w.code === S.code ? " on" : ""), "data-code": w.code,
    onclick: async () => {
      if (!(await leaveOk())) return;
      S.edits = null;
      openWork(w.code);
    },
  }, h("span", null, `${w.seat}號 ${w.name}`, h("br"), h("small", null, w.class_name, " "), draftMark(w)),
    h("span", { class: "right" }, stateChip(w), h("br"), score(w)))));
  const n = eligible().length;
  const bulk = action(`確認所有沒有待確認項目的作品（${n} 件）`, async () => {
    if (dirty()) throw new Error("有改動還沒儲存");
    const todo = eligible();
    if (!(await ask("一次確認", [`要確認 ${todo.length} 件作品。`, ...todo.map(who)], `確認 ${todo.length} 件`))) return "";
    const r = await call("/api/confirm", { batch: S.batch, works: todo.map((w) => ({ code: w.code, judgement_no: w.judgement_no })) });
    await refresh();
    return `已確認 ${r.done} 件` + (r.failed.length ? `，${r.failed.length} 件沒確認：${r.failed[0].reason}` : "");
  }, { disabled: !n });
  const content = h("div", { id: "content" });
  const judge = h("div", { id: "judge" });
  const hide = h("input", {
    type: "checkbox", checked: S.hide,
    onchange: async (e) => {
      if (!(await leaveOk())) { e.target.checked = S.hide; return; }
      S.hide = e.target.checked;
      localStorage.setItem("hide", S.hide ? "1" : "0");
      S.edits = null;
      render();
    },
  });
  main.replaceChildren(h("div", { class: "row" }, h("label", { class: "toggle" }, hide, " 先不看機器人分數"), bulk,
    action("重新整理", async () => {
      if (!(await leaveOk())) return "";
      S.edits = null;
      await refresh();
      return "";
    })), h("div", { class: "review" }, list, content, judge));
  if (S.work && S.work.code === S.code) { drawContent(content); drawJudge(judge); }
  const current = list.querySelector(".person.on");
  if (current) current.scrollIntoView({ block: "nearest" });
}

async function refresh() {
  await loadView();
  if (S.code) S.work = await call("/api/work?" + qs({ batch: S.batch, code: S.code }));
  S.edits = null;
  render();
}

function nextButton() {
  const at = S.view.works.findIndex((w) => w.code === S.code);
  const next = S.view.works.slice(at + 1).find((w) => w.has_work);
  return h("button", {
    type: "button", id: "next", disabled: !next,
    onclick: async () => {
      if (!(await leaveOk())) return;
      S.edits = null;
      say("");
      await openWork(next.code);
    },
  }, "下一件");
}

async function openWork(code) {
  const w = S.view.works.find((x) => x.code === code);
  S.code = code;
  S.edits = null;
  if (!w || !w.has_work) {
    S.work = null;
    render();
    $("#content").replaceChildren(card("orange", w ? who(w) : "", "沒有作品。"));
    return;
  }
  try {
    S.work = await call("/api/work?" + qs({ batch: S.batch, code }));
    render();
    say("");
  } catch (e) { say(e.message, true); }
}

const clock = (t) => `${Math.floor(t / 60)}:${String(Math.floor(t % 60)).padStart(2, "0")}`;
const seconds = (v) => (typeof v === "number" ? v : String(v).split(":").reduce((a, b) => a * 60 + Number(b), 0));
const media = (path, extra) => `${path}?` + qs(Object.assign({ batch: S.batch, code: S.work.code }, extra));

function frameStrip(frames, set, onload) {
  return h("div", { class: "frames" + (set === "raw" ? " raw" : "") }, frames.map((f) => h("figure", {
    "data-frame": f.id, onclick: () => seek(f.time),
  }, h("img", { src: media("/media/frame", { id: f.id, set }), alt: f.id, onload }), `${f.id}　${clock(f.time)}`)));
}

function drawContent(box) {
  const { package: pkg, media: m, person } = S.work;
  const out = [h("h3", null, who(person))];
  if (pkg.problems.length) out.push(card("orange", null, pkg.problems.map((p) => h("div", { class: "warn" }, p))));
  if (m.video) out.push(h("video", { id: "video", controls: true, preload: "metadata", src: media("/media/video") }));
  if (pkg.frames_state === "unchecked") {
    let loaded = 0;
    const release = action("看過了，放行", async () => {
      if (!(await ask("放行畫面", ["確認畫面上沒有姓名？放行後評審看得到這些影格。"], "放行"))) return "";
      await call("/api/release", { batch: S.batch, code: S.work.code });
      await refresh();
      return "已放行";
    }, { class: "main", disabled: true });
    const strip = h("div");
    const show = h("button", {
      type: "button",
      onclick: () => {
        show.disabled = true;
        strip.replaceChildren(frameStrip(m.raw_frames, "raw", () => {
          loaded += 1;
          if (loaded === m.raw_frames.length) release.disabled = false;
        }), release);
      },
    }, `看原始影格（${m.raw_frames.length} 張）`);
    out.push(card("pink", "畫面姓名未檢查", show, strip));
  } else if (m.frames.length) {
    out.push(card("violet", "影格", frameStrip(m.frames, "frames")));
  }
  if (pkg.transcript && pkg.transcript.length) {
    out.push(card("mint", "逐字稿", pkg.transcript.map((t) => h("div", {
      class: "seg", "data-start": t.start, onclick: () => seek(t.start),
    }, h("small", null, clock(t.start) + " "), h("span", { class: "body" }, t.text)))));
  }
  // 段落編號只用來標示，不顯示給人看
  const seg = (t) => h("div", { class: "seg", "data-seg": t.at }, h("span", { class: "body" }, t.text));
  if (S.work.sections) {
    out.push(card("mint", "作品內容", S.work.sections.map((q) => [h("div", { class: "prompt" }, q.title),
      q.prompt && q.prompt !== q.title ? h("small", null, q.prompt) : null,
      q.empty ? h("div", { class: "warn" }, q.empty) : q.segments.map(seg)])));
  } else if (pkg.text && pkg.text.length) {
    out.push(card("mint", "作品內容", pkg.text.map(seg)));
  }
  box.replaceChildren(...out);
}

function seek(t) {
  const v = $("#video");
  if (!v) return;
  const go = () => { v.pause(); v.currentTime = t; };
  if (v.readyState) go(); else v.addEventListener("loadedmetadata", go, { once: true });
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
  document.querySelectorAll("#content .body").forEach((n) => { n.textContent = n.textContent; });
}

function showEvidence(ev) {
  clearHits();
  if (ev.frame !== undefined) {
    const f = S.work.media.frames.find((x) => x.id === ev.frame);
    const fig = document.querySelector(`#content figure[data-frame="${CSS.escape(String(ev.frame))}"]`);
    if (fig) { fig.classList.add("hit"); fig.scrollIntoView({ block: "nearest" }); }
    if (f) seek(f.time);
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
    if (ev.frame !== undefined) parts.push(`影格 ${ev.frame}`);
    if (ev.page !== undefined) parts.push(`第 ${ev.page} 頁`);
    if (ev.segment !== undefined) parts.push("看這一段");
    if (ev.quote !== undefined) parts.push(`「${ev.quote}」`);
    return h("button", { type: "button", class: "ev", title: parts.join(" "), onclick: () => showEvidence(ev) }, parts.join(" "));
  });
}

const RESULT = { yes: "做到", no: "沒做到", unsure: "不確定" };
const METRIC = [[/^duration = (.*)$/, "長度 $1 秒"], [/^chars = (.*)$/, "字數 $1"], [/^segments = (.*)$/, "段落數 $1"]];
const note = (n) => METRIC.reduce((s, [re, to]) => s.replace(re, to), String(n));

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
    const keep = e.points !== null && points !== "" && (scoreChanged || e.row.source === "teacher" || e.row.status === "待確認");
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
  const { state, package: pkg } = S.work;
  const mine = S.edits.overall.score.value.trim();
  const unsaved = mine !== S.edits.overall.before.score;
  if (mine !== "") {
    const robot = state.robot_final === null ? "機器人還沒評" : `機器人 ${state.robot_final}`;
    box.replaceChildren(`分數 ${mine} `, h("small", null, `老師給的${unsaved ? "（未儲存）" : ""}・${robot}`));
    return;
  }
  if (state.teacher_total !== null) {
    box.replaceChildren("分數 — ", h("small", null, "已清掉總分，按「儲存」後生效"));
    return;
  }
  if (S.edits.covered) {
    box.replaceChildren("分數 — ", h("small", null, "先給你的分數"));
    return;
  }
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
  box.replaceChildren(`分數 ${final === null ? "—" : final} `,
    h("small", null, `原始 ${changed ? total : state.total}／${state.max}${changed ? "（未儲存）" : ""}`));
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
  if (points) points.addEventListener("input", showScore);
  const pending = row.status === "待確認";
  const head = h("div", { class: "row" }, h("h3", null, row.title), points ? [points, `／${row.max}`] : null,
    row.mode === "levels" && Number.isInteger(row.level) ? h("span", null, `等級 ${row.level}`) : null,
    pending ? h("span", { class: "chip s-check" }, "待確認") : null,
    row.source === "teacher" ? h("span", { class: "chip s-done" }, "老師改分") : null,
    pending && points ? h("button", { type: "button", onclick: (e) => {
      if (points.value === "") return say("先填分數。", true);
      S.edits.force.add(row.id);
      showScore();
      e.target.disabled = true;
      say("按「儲存」或「確認」後採用。");
    } }, "採用這個分數") : null,
    row.source === "teacher" ? action("撤銷改分", async () => {
      await save();
      await call("/api/save", { batch: S.batch, code: S.work.code, items: [{ id: row.id, points: null, comment: null }] });
      await refresh();
      return "已撤銷";
    }) : null);
  // 檢核點自己會顯示原因，上面不重複列「代號：原因」
  const notes = (row.notes || []).filter((n) => !(row.checks || []).some((c) => String(n).startsWith(c.id + "："))).map((n) => h("div", { class: pending ? "warn" : "" }, note(n)));
  const checks = (row.checks || []).map((c) => h("div", { class: "check" },
    h("div", null, `${c.label || c.desc}（${c.points}／${c.max}）${RESULT[c.result] || "沒有作答"}`),
    c.problem && c.problem !== RESULT[c.result] ? h("div", { class: "warn" }, c.problem) : null,
    c.comment ? h("div", null, c.comment) : null,
    h("div", { class: "row" }, evidence(c.evidence))));
  return h("section", { class: "card " + (pending ? "orange" : "") }, head, notes, checks,
    h("div", { class: "row" }, evidence(row.evidence)), comment);
}

function drawJudge(box) {
  const { state, package: pkg, code } = S.work;
  const hidden = S.hide && state.teacher_total === null;
  S.edits = { items: [], force: new Set(), covered: hidden };
  if (!hidden) localStorage.setItem(seenKey(code), "1");
  const mine = h("input", { class: "score", type: "number", min: 0, max: 100, step: 1, "aria-label": "我給的總分",
    value: state.teacher_total === null ? "" : String(state.teacher_total) });
  const why = h("input", { class: "grow", maxlength: 200, value: state.teacher_reason, "aria-label": "一句理由" });
  S.edits.overall = { score: mine, reason: why, before: { score: mine.value, reason: why.value } };
  mine.addEventListener("input", showScore);
  const praise = h("textarea", { rows: 3, value: state.praise || "", "aria-label": "做到什麼" });
  const suggestion = h("textarea", { rows: 3, value: state.suggestion || "", "aria-label": "可以改的地方" });
  if (!hidden) {
    S.edits.praise = { input: praise, before: praise.value };
    S.edits.suggestion = { input: suggestion, before: suggestion.value };
  }
  const checkMine = () => {
    const v = mine.value.trim();
    if (mine.validity.badInput || (v !== "" && !(Number.isInteger(Number(v)) && v >= 0 && v <= 100))) {
      throw new Error("總分要填 0 到 100 的整數");
    }
  };
  const mineCard = h("section", { class: "card violet" },
    h("div", { class: "row" }, h("h3", null, "我給的總分"), mine, "（通常 80～100）"),
    h("div", { class: "row" }, "一句理由（可不填）", why),
    h("div", { class: "row" }, action("存我的分數", async () => {
      checkMine();
      if (mine.value.trim() === "" && state.teacher_total === null) throw new Error("先填分數");
      await save();
      await refresh();
      $("#next").focus();
      return "已儲存";
    }, { class: "main" }), state.teacher_total === null ? null : action("清除", async () => {
      mine.value = "";
      await save();
      await refresh();
      return "已清除";
    })));
  const saveBtn = action("儲存", async () => {
    checkMine();
    const forced = forcedItems();
    const saved = await save();
    if (forced.length) await call("/api/save", { batch: S.batch, code, items: forced });
    if (!saved && !forced.length) return "沒有改動";
    await refresh();
    return "已儲存";
  });
  const confirmBtn = state.confirmed
    ? action("取消確認", async () => {
      await call("/api/confirm", { batch: S.batch, works: [{ code }], confirmed: false });
      await refresh();
      return "已取消確認";
    })
    : action("確認", async () => {
      checkMine();
      const forced = forcedItems();
      await save();
      if (forced.length) await call("/api/save", { batch: S.batch, code, items: forced });
      const r = await call("/api/confirm", { batch: S.batch, works: [{ code, judgement_no: state.judgement_no }] });
      await refresh();
      if (r.done) return "已確認";
      if (r.failed[0].reason.includes("剛剛有更新")) return "這件剛重新評過，已換成新結果，看一下再按一次「確認」。";
      throw new Error(r.failed[0].reason);
    }, { class: "main" });
  const bar = h("div", { class: "bar" }, h("h3", { id: "score" }), chip(state.label), saveBtn, confirmBtn, nextButton());
  if (hidden) {
    box.replaceChildren(h("div", { class: "bar" }, h("h3", { id: "score" }), nextButton()), mineCard,
      h("div", null, "存好你的分數後，才會顯示機器人的評分。"));
    showScore();
    return;
  }
  box.replaceChildren(bar, mineCard,
    state.stale ? card("pink", null, "作品或規準已更新，需要重評。") : "",
    ...state.items.map(itemCard),
    card("mint", "給學生的兩句話", h("div", null, "做到什麼"), praise, h("div", null, "可以改的地方"), suggestion));
  showScore();
}

// 按過「採用這個分數」但內容沒改的項目
function forcedItems() {
  const changed = new Set(changes().items.map((i) => i.id));
  return S.edits.items.filter((e) => e.points && S.edits.force.has(e.row.id) && !changed.has(e.row.id) && e.points.value !== "")
    .map((e) => ({ id: e.row.id, points: Number(e.points.value), comment: teacherComment(e) }));
}

// ---------- 匯出 ----------

function exportPage() {
  const works = S.view.works;
  const done = works.filter((w) => w.confirmed).length;
  const links = h("div");
  return [card("mint", "匯出", h("div", null, `已確認 ${done}／${works.length} 人。`),
    S.view.draft ? h("div", { class: "warn" }, "規準還是草稿。") : null,
    action("匯出 Excel 與 Word", async () => {
      const r = await call("/api/export", { batch: S.batch });
      links.replaceChildren(h("div", null, `存到 ${r.folder}`),
        ...r.files.map((f) => h("div", null, h("a", { href: "/download?" + qs({ id: f.id }), download: f.name }, f.name))),
        r.confirmed ? "" : h("div", { class: "warn" }, "沒有已確認的作品，沒有做 Word。"));
      return "匯出完成";
    }, { class: "main" }), links)];
}

window.addEventListener("beforeunload", (e) => { if (dirty()) e.preventDefault(); });
$("#batch").addEventListener("change", async (e) => {
  const id = e.target.value;
  if (!(await leaveOk())) { e.target.value = S.batch; return; }
  try { say(""); await selectBatch(id); } catch (err) { say(err.message, true); }
});

(async () => {
  try {
    S.rubrics = await call("/api/rubrics");
    await loadBatches();
    const last = sessionStorage.getItem("batch") || "";
    if (last && [...$("#batch").options].some((o) => o.value === last)) await selectBatch(last);
    else render();
  } catch (e) { say(e.message, true); }
})();
