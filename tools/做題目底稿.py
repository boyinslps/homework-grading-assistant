"""把學習單網頁做成「只留題目」的底稿，評分頁照原本的樣子顯示題目與學生答案。

用法：PYTHONPATH=. python tools/做題目底稿.py 清單.json [學習單代號 …]
清單：{代號: {"file": 學習單.html, "titles": [作業名稱裡的字], "self": [打勾自評的題號], "skip": [不收的題號],
             "inputs": [沒有題號標記的輸入欄 id], "drop": [不要的段落開頭文字], "extra": [{"title": 標題, "qid": 題號}]}}
底稿寫到 data/題目底稿/，只留本機。開網頁時擋掉資料庫，不會讀寫任何學生資料。
"""
import base64
import io
import json
import sys
from pathlib import Path
from urllib.parse import unquote, urlparse

from PIL import Image
from playwright.sync_api import sync_playwright

OUT = Path(__file__).resolve().parent.parent / "data" / "題目底稿"
ALLOWED = ("cdn.tailwindcss.com", "fonts.googleapis.com", "fonts.gstatic.com")

CAPTURE = r"""(conf) => {
  const drop = new Set([...(conf.self || []), ...(conf.skip || [])]);
  document.querySelectorAll('.step,section').forEach((s) => { s.classList.remove('hidden'); s.style.display = 'block'; });
  const CONTROL = 'button,input,textarea,.clause';
  const jobs = [];  // [題號, 範圍]
  document.querySelectorAll('[data-qid]').forEach((s) => {
    if (/Feedback/.test(s.className)) return;
    let a = s;
    while (a.parentElement && !(a.matches(CONTROL) || a.querySelector(CONTROL))) a = a.parentElement;
    jobs.push([s.dataset.qid, a]);
  });
  (conf.inputs || []).forEach((id) => { const e = document.getElementById(id); if (e) jobs.push([id, e]); });
  document.querySelectorAll('.clause').forEach((c, i) => { c.setAttribute('data-q', 'c' + (i + 1)); c.setAttribute('data-mark', '1'); });
  const kept = jobs.filter(([q]) => !drop.has(q)).sort((x, y) => (x[1].contains(y[1]) ? 1 : -1));
  for (const [qid, scope] of kept) {  // 小範圍先標，大範圍只補還沒標的
    const all = scope.matches(CONTROL) ? [scope] : [...scope.querySelectorAll(CONTROL)];
    for (const e of all) {
      if (e.hasAttribute('data-q') || /^(checkbox|radio)$/.test(e.type)) continue;
      if (e.tagName === 'BUTTON') {
        const d = e.dataset;
        if (/推送|顯示|公布|送出|繳交|清除|複製|標事實|標意見|檢查|投票|產生/.test(e.textContent) && !d.k) continue;
        if (d.site) { e.setAttribute('data-q', d.k ? `site${d.site}_${d.k}` : `site${d.site}_rating`); if (!d.k && /[☆★]/.test(e.textContent)) e.setAttribute('data-star', '1'); }
        else e.setAttribute('data-q', qid);
        e.setAttribute('data-val', d.v !== undefined ? d.v : e.textContent.replace(/[☐☑✓✔]/g, '').trim());
      } else {
        const id = e.dataset.qid || (/^(q\d+[ab]?|[a-z]\d+|hook|core|src|essay|reason)$/.test(e.id) ? e.id : qid);
        e.setAttribute('data-q', id); e.setAttribute('data-write', '1');
      }
    }
  }
  const card = (e) => { let a = e; while (a.parentElement && a.parentElement !== document.body) {
      const c = String(a.className || '');
      if (a.tagName !== 'SECTION' && /rounded-(2xl|3xl)/.test(c) && /border|bg-/.test(c) && a.querySelector('[data-q]') && a.innerText.trim().length > 12) return a;
      a = a.parentElement; }
    a = e; while (a.parentElement !== document.body && a.innerText.trim().length < 7) a = a.parentElement;
    return a; };
  let cards = [...new Set([...document.querySelectorAll('[data-q]')].filter((e) => !drop.has(e.dataset.q)).map(card))];
  cards = cards.filter((c) => !cards.some((o) => o !== c && o.contains(c)));
  cards.sort((a, b) => (a.compareDocumentPosition(b) & 4 ? -1 : 1));
  const styles = [], out = [];
  for (const c of cards) {
    const live = [c, ...c.querySelectorAll('*')], copy = c.cloneNode(true), dead = [copy, ...copy.querySelectorAll('*')], gone = [];
    live.forEach((e, i) => {
      const d = dead[i];
      if (/^(SCRIPT|IFRAME|VIDEO|AUDIO|STYLE|SELECT)$/.test(e.tagName) || (e !== c && getComputedStyle(e).display === 'none')
        || e.classList.contains('qtypeSlot') || /Feedback/.test(String(e.className)) || (e.tagName === 'BUTTON' && !e.dataset.q)
        || (e.children.length === 0 && /尚未完成|人$|^\d★$|沒有人投票|答案等老師公布/.test(e.textContent.trim()))) { gone.push(d); return; }
      if (e.tagName === 'IMG') d.setAttribute('src', e.src);
      if (e.dataset.write) { const n = document.createElement('div'); n.className = e.className; n.dataset.q = e.dataset.q; n.dataset.write = '1'; if (d.parentNode) d.replaceWith(n); }
      const st = e.getAttribute('style');
      if (st && e !== c) { styles.push(st); d.classList.add('qs-s' + (styles.length - 1)); }
      for (const a of [...d.attributes]) if (/^on|^(style|id|href|title|contenteditable|tabindex)$/.test(a.name)) d.removeAttribute(a.name);
    });
    gone.forEach((d) => d.remove());
    for (const t of conf.drop || []) for (const d of [...copy.querySelectorAll('*')]) {
      if (d.isConnected === false && copy.contains(d) && d.textContent.trim().startsWith(t) && !d.querySelector('[data-q]') && !d.dataset.q) { d.remove(); break; }
    }
    for (const d of [...copy.querySelectorAll('div,p,span')].reverse()) {  // 影片、投票圖拿掉後留下的空框
      if (!d.textContent.trim() && !d.dataset.q && !d.querySelector('img,svg,[data-q]')) d.remove();
    }
    out.push(copy);
  }
  const box = document.createElement('div'); box.append(...out); document.body.append(box);
  const css = [];
  const walk = (rules) => { let t = ''; for (const r of rules) {
    if (r.selectorText) {
      const plain = r.selectorText.replace(/::?(before|after|hover|focus|active|disabled|placeholder|backdrop|focus-within|-[\w-]+)(\([^)]*\))?/g, '');
      let hit = /\.mk-/.test(plain) || /^(\*|:root|html|body|:host)/.test(plain.trim()) || !plain.trim();
      try { hit = hit || !!box.querySelector(plain); } catch (e) { hit = false; }
      if (hit) t += r.cssText.replace(/(^|,\s*)(html|body|:root)(?=[\s,{])/g, '$1:host') + '\n';
    } else if (r.media && matchMedia(r.media.mediaText).matches) t += walk(r.cssRules);
  } return t; };
  for (const s of document.styleSheets) { try { css.push(walk(s.cssRules)); } catch (e) { /* 外部字型 */ } }
  styles.forEach((s, i) => css.push(`.qs-s${i}{${s}}`));
  return { css: css.join('\n'), cards: out.map((c) => ({ qids: [...new Set([...c.querySelectorAll('[data-q]')].map((e) => e.dataset.q).concat(c.dataset.q || []))], html: c.outerHTML })),
    images: [...box.querySelectorAll('img')].map((i) => i.getAttribute('src')) };
}"""


def picture(src: str) -> str:
    path = Path(unquote(urlparse(src).path).lstrip("/"))
    if not src.startswith("file:") or not path.is_file():
        return ""
    im = Image.open(path).convert("RGB")
    im.thumbnail((760, 760))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=78)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def main(listing: str, only: list[str]):
    todo = json.loads(Path(listing).read_text("utf-8"))
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge")
        for ws, conf in todo.items():
            if only and ws not in only:
                continue
            page = browser.new_page(viewport={"width": 900, "height": 900})
            page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(("file:", "data:"))
                       or urlparse(r.request.url).hostname in ALLOWED else r.abort())
            page.goto(Path(conf["file"]).as_uri(), wait_until="load")
            page.wait_for_timeout(900)
            got = page.evaluate(CAPTURE, conf)
            page.close()
            for src in set(got.pop("images")):
                for c in got["cards"]:
                    c["html"] = c["html"].replace('src="%s"' % src.replace("&", "&amp;"), 'src="%s"' % picture(src))
            for e in conf.get("extra", []):
                got["cards"].append({"qids": [e["qid"]], "html": '<div class="qs-extra"><p>%s</p><div data-q="%s" data-write="1"></div></div>' % (e["title"], e["qid"])})
            got.update(id=ws, titles=conf["titles"], self=conf.get("self", []))
            text = json.dumps(got, ensure_ascii=False).encode("utf-8", "replace")
            (OUT / (ws + ".json")).write_bytes(text)
            print(ws, len(got["cards"]), "題組", [c["qids"] for c in got["cards"]], len(text) // 1024, "KB")
        browser.close()


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2:])
