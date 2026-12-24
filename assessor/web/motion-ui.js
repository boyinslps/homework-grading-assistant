"use strict";
// 切換動態集中在這裡；時間與曲線只定義在這一處。made by 資訊老師黃博胤
// 原則：畫面先到位再補動作（不擋輸入）、同一元件的舊動作直接取消、函式庫沒載到或系統要求減少動態時什麼都不做。
window.MotionUI = (() => {
  const T = { fast: 0.12, base: 0.16, move: 0.2, view: 0.26 };  // 秒
  const EASE = [0.2, 0, 0, 1];                                  // 淡入淡出
  const still = matchMedia("(prefers-reduced-motion: reduce)");
  const on = () => !still.matches && !document.hidden && Boolean(window.Motion && window.Motion.animate);
  const fade = (duration) => ({ duration, ease: EASE });
  const spring = (duration) => ({ type: window.Motion.spring, bounce: 0, duration });  // 不回彈
  const running = new WeakMap();

  const clear = (el) => ["transform", "opacity", "transform-origin"].forEach((p) => el.style.removeProperty(p));

  function stop(el) {
    const old = running.get(el);
    if (!old) return;
    running.delete(el);
    old.cancel();
    clear(el);
  }

  // 只動 transform 與 opacity；結束後把 inline style 拿掉，不留下堆疊環境
  function play(el, keyframes, options, origin, done) {
    stop(el);
    if (origin) el.style.transformOrigin = origin;
    const anim = window.Motion.animate(el, keyframes, options);
    running.set(el, anim);
    anim.then(() => {
      if (running.get(el) !== anim) return;
      running.delete(el);
      clear(el);
      if (done) done();
    });
  }

  // 任何一步出錯都不能影響頁面功能
  const safe = (fn) => (...args) => { try { return on() ? fn(...args) : undefined; } catch (e) { console.warn("動態略過", e); return undefined; } };

  const box = (el) => {
    const r = el && el.getBoundingClientRect();
    return r && r.width && r.height ? r : null;
  };
  const place = (node, r) => Object.assign(node.style, { position: "fixed", left: `${r.left}px`, top: `${r.top}px`, width: `${r.width}px`, height: `${r.height}px`,
    right: "auto", bottom: "auto", margin: "0", maxWidth: "none", maxHeight: "none" });

  // 裝飾用的分身：點不到、讀不到、不帶 id，做完就移除
  function ghost(node, keyframes, options, origin) {
    node.classList.add("fx-ghost");
    node.setAttribute("aria-hidden", "true");
    node.inert = true;
    [node, ...node.querySelectorAll("[id]")].forEach((n) => n.removeAttribute("id"));
    document.body.append(node);
    const remove = () => node.remove();
    setTimeout(remove, 600);  // 保險：動畫沒有回報結束也不留在畫面上
    try { play(node, keyframes, options, origin, remove); } catch (e) { remove(); throw e; }
  }

  // 從 a 的位置大小看起來像 b
  const onto = (a, b) => `translate(${b.left - a.left}px, ${b.top - a.top}px) scale(${b.width / a.width}, ${b.height / a.height})`;
  const identity = "translate(0px, 0px) scale(1, 1)";

  // 整體 ↔ 單一：一塊空白紙面從那一列展開（或收回那一列），新畫面同時淡入
  function view(row, desk, toOne) {
    const main = document.querySelector("#main");
    play(main, { opacity: [0, 1] }, fade(T.base));
    if (!row || !desk) return;
    const node = document.createElement("div");
    node.className = "fx-sheet";
    place(node, desk);
    const small = onto(desk, row);
    ghost(node, { transform: toOne ? [small, identity] : [identity, small], opacity: [0.9, 0] },
      { transform: spring(T.view), opacity: { duration: T.view, ease: "easeIn" } }, "0 0");
  }

  // 換作品、翻頁：依方向輕推。dir 1＝往後
  function push(el, dir, axis) {
    if (!el) return;
    const d = `${(dir || 0) * 12}px`;
    play(el, { transform: [axis === "x" ? `translate(${d}, 0px)` : `translate(0px, ${d})`, "translate(0px, 0px)"], opacity: [0.35, 1] },
      { transform: spring(T.base), opacity: fade(T.base) });
  }

  const appear = (el, from = 0.4) => { if (el) play(el, { opacity: [from, 1] }, fade(T.base)); };

  // 列移位：先記舊位置（offsetTop 不受捲動影響），重畫後從舊位置滑到新位置
  function measure(container, selector) {
    const map = new Map();
    if (container) container.querySelectorAll(selector).forEach((n) => map.set(n.dataset.code, { top: n.offsetTop, done: n.hasAttribute("data-done") }));
    return map;
  }

  function flip(container, selector, before, limit) {
    if (!container || !before || !before.size) return;
    const moved = [...container.querySelectorAll(selector)].map((node) => {
      const old = before.get(node.dataset.code);
      return old ? { node, dy: old.top - node.offsetTop, done: !old.done && node.hasAttribute("data-done") } : null;
    }).filter(Boolean);
    const far = Math.max(0, ...moved.map((m) => Math.abs(m.dy)));
    for (const { node, dy, done } of moved) {
      if (done) pop(node.querySelector(":scope > .ico"));
      if (!dy) continue;
      if (Math.abs(dy) > limit) { appear(node, 0); continue; }  // 跳太遠就淡入，不飛過整個畫面
      node.classList.add("fx-moving");
      if (Math.abs(dy) === far) node.classList.add("fx-lead");
      play(node, { transform: [`translate(0px, ${dy}px)`, "translate(0px, 0px)"] }, spring(T.move), null,
        () => node.classList.remove("fx-moving", "fx-lead"));
    }
  }

  // 勾勾、分數出現時的一下
  function pop(el) {
    if (el) play(el, { transform: ["scale(0.5)", "scale(1)"], opacity: [0, 1] }, { transform: spring(T.move), opacity: fade(T.fast) });
  }

  function bump(el) {
    if (el) play(el, { transform: ["translate(0px, 6px)", "translate(0px, 0px)"], opacity: [0.2, 1] }, { transform: spring(T.base), opacity: fade(T.base) });
  }

  // 選單、面板、對話框
  function enter(el, origin) {
    if (el) play(el, { transform: ["scale(0.96)", "scale(1)"], opacity: [0, 1] }, { transform: spring(T.base), opacity: fade(T.fast) }, origin);
  }

  function leaveMenu(el, origin) {
    const r = box(el);
    if (!r) return;
    const node = el.cloneNode(true);
    place(node, r);
    ghost(node, { transform: ["scale(1)", "scale(0.97)"], opacity: [1, 0] }, fade(T.fast), origin);
  }

  function leaveDialog(el) {
    if (!el || el.hidden) return;
    const node = el.cloneNode(true);
    node.classList.add("fx-modal");
    ghost(node, { opacity: [1, 0] }, fade(T.fast));
  }

  // 圖片實際畫出來的範圍（contain 會留白）
  function drawn(img, r) {
    if (!img.naturalWidth || getComputedStyle(img).objectFit === "cover") return r;
    const s = Math.min(r.width / img.naturalWidth, r.height / img.naturalHeight);
    const width = img.naturalWidth * s;
    const height = img.naturalHeight * s;
    return { left: r.left + (r.width - width) / 2, top: r.top + (r.height - height) / 2, width, height };
  }

  // 讓以 a 為元素框、實際畫在 inner 的圖，蓋到 b 上（等比例，以中心對齊）
  function cover(a, inner, b) {
    const s = Math.max(b.width / inner.width, b.height / inner.height);
    return `translate(${b.left + b.width / 2 - a.left - a.width / 2}px, ${b.top + b.height / 2 - a.top - a.height / 2}px) scale(${s})`;
  }

  // 放大：從縮圖展開
  function zoomIn(layer, img, from) {
    play(layer, { opacity: [0, 1] }, fade(T.fast));
    const r = box(img);
    const f = box(from);
    if (!r || !f) { appear(img, 0); return; }
    const start = () => {
      const inner = drawn(from, r);
      const whole = img.naturalWidth ? drawn(img, r) : inner;
      play(img, { transform: [cover(r, whole, drawn(from, f)), "translate(0px, 0px) scale(1)"] }, spring(T.view));
    };
    if (from.naturalWidth) start(); else appear(img, 0);
  }

  // 關閉：收回縮圖。layer 要在清空之前呼叫
  function zoomOut(layer, img, to) {
    if (!layer || layer.hidden || !img) return;
    const shade = document.createElement("div");
    shade.className = "fx-shade";
    ghost(shade, { opacity: [1, 0] }, fade(T.base));
    const r = box(img);
    if (!r) return;
    const inner = drawn(img, r);
    const node = img.cloneNode();
    node.className = "fx-fly";
    node.alt = "";
    place(node, inner);
    const f = box(to);
    ghost(node, { transform: ["translate(0px, 0px) scale(1)", f ? cover(inner, inner, drawn(to, f)) : "translate(0px, 0px) scale(0.96)"], opacity: [1, 0] },
      { transform: spring(T.move), opacity: { duration: T.move, ease: "easeIn" } });
  }

  // 縮圖列選取框滑到新位置；滑動時先藏住本來的框
  function ring(strip, fromEl, toEl) {
    const a = box(fromEl);
    const b = box(toEl);
    document.querySelectorAll(".fx-ring").forEach((n) => n.remove());
    if (!strip || !a || !b) return;
    strip.classList.add("fx-sliding");
    const node = document.createElement("div");
    node.className = "fx-ring";
    place(node, b);
    ghost(node, { transform: [onto(b, a), identity] }, spring(T.base), "0 0");
    const back = () => { if (!node.isConnected) strip.classList.remove("fx-sliding"); else requestAnimationFrame(back); };
    requestAnimationFrame(back);
  }

  // 摺疊區展開（收合直接收，不拖住下面的版面）
  const reveal = safe((details) => {
    for (const el of details.children) {
      if (el.tagName !== "SUMMARY") play(el, { transform: ["translate(0px, -6px)", "translate(0px, 0px)"], opacity: [0, 1] }, { transform: spring(T.base), opacity: fade(T.base) });
    }
  });
  document.addEventListener("click", (e) => {
    const summary = e.target.closest && e.target.closest("summary");
    if (summary) requestAnimationFrame(() => { if (summary.parentElement.open) reveal(summary.parentElement); });
  });

  return {
    view: safe(view), push: safe(push), appear: safe(appear), measure: safe(measure), flip: safe(flip), pop: safe(pop), bump: safe(bump),
    enter: safe(enter), leaveMenu: safe(leaveMenu), leaveDialog: safe(leaveDialog), zoomIn: safe(zoomIn), zoomOut: safe(zoomOut), ring: safe(ring), reveal,
    rect: (el) => box(el),
  };
})();
