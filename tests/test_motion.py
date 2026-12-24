"""切換動態：不擋操作、減少動態與載入失敗時照常、沒有 CSP 錯誤。全部是虛構資料。made by 資訊老師黃博胤"""
import random
import threading
import time

import pytest
from PIL import Image, ImageDraw

from assessor import api, store, web

from conftest import CLASS, judgement

playwright = pytest.importorskip("playwright.sync_api")

SURNAMES, GIVEN = "王林陳黃張李吳劉蔡楊", ["測明", "虛花", "假安", "試文"]
FRAMED = 3  # 前幾位有圖片（放大、翻頁用）


def slide(path, text, color):
    img = Image.new("RGB", (640, 360), color)
    d = ImageDraw.Draw(img)
    d.rectangle((40, 40, 600, 100), fill=(30, 41, 59))
    for i in range(4):
        d.rectangle((60, 140 + i * 45, 340 + (i * 70) % 240, 160 + i * 45), fill=(100, 116, 139))
    d.text((60, 62), text, fill=(251, 241, 222))
    img.save(path, "JPEG")


def build_class(count=40):
    batch = api.create_batch("虛構六年級班", "t-report")
    people = [{"class_name": CLASS, "seat": str(i + 1), "name": SURNAMES[i % 10] + GIVEN[i // 10]} for i in range(count)]
    api.import_roster(batch, people)
    items = [dict(p, source="file", answers=[{"qid": "q1", "prompt": "你查到什麼？", "answer": f"第 {p['seat']} 份：章魚有三顆心臟，血是藍色的。"},
                                             {"qid": "q2", "prompt": "來源？", "answer": "找了兩個虛構網站互相比對。"}])
             for p in people]
    codes = [r["code"] for r in api.import_items(batch, items)]
    for n, code in enumerate(codes):
        store.submit_judgement(batch, code, judgement({"segment": "s01"}))
        if n >= FRAMED:
            continue
        d = store.work_dir(batch, code)
        (d / "frames").mkdir(exist_ok=True)
        frames = []
        for i, color in enumerate([(227, 243, 253), (224, 247, 243), (255, 235, 211), (238, 234, 254)]):
            slide(d / "frames" / f"f{i + 1:02d}.jpg", f"SLIDE {i + 1}", color)
            frames.append({"id": f"f{i + 1:02d}", "time": i + 1.0, "page": i + 1, "file": f"frames/f{i + 1:02d}.jpg"})
        pkg = store.load_package(batch, code)
        pkg.update(frames=frames, frames_state="released", view="pages", status="ready")
        store.save_package(batch, code, pkg)
        store.submit_judgement(batch, code, judgement({"segment": "s01"}))
    return batch, codes


@pytest.fixture(scope="module")
def browser():
    with playwright.sync_playwright() as p:
        b = p.chromium.launch(channel="msedge", headless=True)
        yield b
        b.close()


@pytest.fixture
def site(env):
    server = web.Server(0)
    assert server.server_port not in (8795, 8780)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    batch, codes = build_class()
    yield f"http://127.0.0.1:{server.server_port}/#/{batch}/", batch, codes
    server.shutdown()
    server.server_close()


class Tab:
    def __init__(self, browser, **options):
        self.context = browser.new_context(viewport={"width": 1440, "height": 900}, **options)
        self.page = self.context.new_page()
        self.errors = []
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.page.on("console", lambda m: m.type in ("error", "warning") and self.errors.append(m.text))
        self.page.add_init_script("window.csp = []; document.addEventListener('securitypolicyviolation', e => window.csp.push(e.violatedDirective));")

    def current(self):
        return self.page.get_attribute("#rail [aria-current=true]", "data-code")

    def shown(self):
        return self.page.text_content("#content .paper header, #content .note") or ""

    def animations(self):
        return self.page.evaluate("document.getAnimations().filter(a => !(a instanceof CSSTransition)).length")

    def settle(self):
        self.page.wait_for_function("() => !document.getAnimations().length && !document.querySelector('.fx-ghost')")

    def clean(self):
        assert self.page.evaluate("window.csp") == []
        assert self.errors == []
        # 動畫結束後不留 inline 的 transform／opacity
        assert self.page.evaluate("[...document.querySelectorAll('[style]')].filter(n => n.style.transform || n.style.opacity).length") == 0
        self.context.close()


def queue(page):
    return page.eval_on_selector_all("#rail button.row", "rows => rows.map(r => r.dataset.code)")


def open_one(tab, url, code):
    tab.page.goto(url + code)
    tab.page.wait_for_selector("#judge #primary")


def tour(tab, url, codes):
    """每一種有動態的操作各做一次。"""
    page = tab.page
    page.goto(url + "all")
    page.wait_for_selector(".tbody .tr")
    page.click(f".tbody .tr[data-code='{codes[0]}']")
    page.wait_for_selector("#pageimg")
    page.click("#content .strip button >> nth=2")
    page.click("#content .slide button")
    page.wait_for_selector("#zoom img")
    page.keyboard.press("ArrowRight")
    page.keyboard.press("Escape")
    assert page.is_hidden("#zoom")
    page.keyboard.press("ArrowDown")
    page.click(".toolbar .segmented >> text=整體")
    page.wait_for_selector(".tbody .tr")
    page.click("[aria-label=更多]")
    page.click("#menu >> text=設定")
    page.click("summary >> text=平常跟 Claude 說就好")
    assert page.is_visible(".full[open] .box")
    page.click(".toolbar [aria-label=回到作品]")
    page.wait_for_selector(".tbody .tr")
    page.click(".toolbar .primary")
    page.wait_for_selector("#modal:not([hidden])")
    page.keyboard.press("Escape")
    assert page.is_hidden("#modal")


def test_animates_and_leaves_nothing_behind(browser, site):
    url, _, codes = site
    tab = Tab(browser)
    page = tab.page
    page.goto(url + "all")
    page.wait_for_selector(".tbody .tr")
    assert tab.animations() == 0  # 第一次載入不做進場
    page.click(f".tbody .tr[data-code='{codes[0]}']")
    assert tab.animations() > 0
    page.wait_for_selector("#judge #primary")  # 資料讀完才算換好畫面
    tab.settle()
    tour(tab, url, codes)
    tab.settle()
    tab.clean()


def test_next_ten_times_ends_on_the_right_work(browser, site, monkeypatch):
    url, _, codes = site
    real = web.work_view

    def slow(*args):  # 回應快慢不一，舊的晚到也不能蓋掉新的
        time.sleep(random.Random(args[1]).uniform(0, .15))
        return real(*args)

    monkeypatch.setattr(web, "work_view", slow)
    tab = Tab(browser)
    open_one(tab, url, codes[0])
    order = queue(tab.page)
    start = order.index(codes[0])
    for _ in range(10):
        tab.page.keyboard.press("ArrowDown")
    want = order[start + 10]
    tab.page.wait_for_load_state("networkidle")
    tab.page.wait_for_timeout(500)
    tab.settle()
    seat = tab.page.text_content(f"#rail [data-code='{want}'] .seat")
    assert tab.current() == want and tab.page.url.endswith(want)
    assert f"{seat} 號" in tab.shown() or f"第 {seat} 份" in tab.page.text_content("#content")
    tab.clean()


def test_confirm_during_animation_records_the_shown_work(browser, site):
    url, batch, codes = site
    tab = Tab(browser)
    page = tab.page
    open_one(tab, url, codes[5])
    tab.settle()
    cdp = tab.context.new_cdp_session(page)
    cdp.send("Animation.enable")
    cdp.send("Animation.setPlaybackRate", {"playbackRate": 0.02})  # 放慢，確保按下時動畫還在跑
    order = queue(page)
    target = order[order.index(codes[5]) + 1]
    page.keyboard.press("ArrowDown")
    page.wait_for_function("code => document.querySelector('#judge').dataset.code === code", arg=target)
    assert tab.animations() > 0
    page.keyboard.press("Enter")
    page.wait_for_function("code => document.querySelector('#judge').dataset.code !== code", arg=target)
    done = [w["code"] for w in api.list_works_with_identity(batch) if w.get("confirmed")]
    assert done == [target]
    cdp.send("Animation.setPlaybackRate", {"playbackRate": 1})
    tab.context.close()


def test_reduced_motion_has_no_animation(browser, site):
    url, _, codes = site
    tab = Tab(browser, reduced_motion="reduce")
    page = tab.page
    page.add_init_script("window.moved = 0; const real = Element.prototype.animate;"
                         "Element.prototype.animate = function (...a) { if (this.isConnected) window.moved += 1; return real.apply(this, a); };")
    tour(tab, url, codes)
    assert page.evaluate("window.moved") == 0 and tab.animations() == 0
    assert page.evaluate("!document.querySelector('.fx-ghost')")
    tab.clean()


@pytest.mark.parametrize("missing", ["**/vendor/motion.min.js", "**/motion-ui.js"])
def test_works_when_motion_fails_to_load(browser, site, missing):
    url, batch, codes = site
    tab = Tab(browser)
    tab.page.route(missing, lambda route: route.abort())
    tour(tab, url, codes)
    open_one(tab, url, codes[5])
    tab.page.keyboard.press("Enter")
    tab.page.wait_for_function("code => document.querySelector('#judge').dataset.code !== code", arg=codes[5])
    assert [w["code"] for w in api.list_works_with_identity(batch) if w.get("confirmed")] == [codes[5]]
    assert tab.animations() == 0
    assert all("ERR_FAILED" in e for e in tab.errors), tab.errors  # 只有那個被擋掉的檔案
    tab.errors.clear()
    tab.clean()
