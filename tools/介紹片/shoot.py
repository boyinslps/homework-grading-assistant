"""照操作順序拍實際畫面；記下每次要點的位置（1920x1080 座標）。"""
import json, sys
from playwright.sync_api import sync_playwright
S = {}
BASE = "http://127.0.0.1:8765/"
K = 1.2
with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge")
    pg = b.new_page(viewport={"width": 1600, "height": 900}, device_scale_factor=K)
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    def wait(ms=900): pg.wait_for_timeout(ms)
    def shot(name, target=None, box=None):
        wait(700)
        info = {}
        if target is not None:
            r = target.bounding_box()
            info["click"] = [(r["x"] + r["width"] / 2) * K, (r["y"] + r["height"] / 2) * K]
            info["rect"] = [r["x"] * K, r["y"] * K, r["width"] * K, r["height"] * K]
        if box is not None:
            r = box.bounding_box()
            info["box"] = [r["x"] * K, r["y"] * K, r["width"] * K, r["height"] * K]
        pg.screenshot(path=f"shots/{name}.png")
        S[name] = info
        json.dump(S, open("shots/meta.json", "w"), indent=1)
        print("ok", name, flush=True)
    def goto(h, ms=2000):
        pg.goto(BASE + h); wait(ms)

    goto("", 6000)
    pg.wait_for_selector(".klass", timeout=60000)
    look = pg.get_by_role("button", name="檢視作業").first
    shot("home", look)
    look.click(); wait(1200)
    ai = pg.locator(".drawer a", has_text="交給 Claude").first
    shot("plan", ai, pg.locator(".drawer"))
    pg.keyboard.press("Escape"); wait()
    card = pg.locator(".klass", has_text="502").first
    shot("home2", card)
    card.click(); wait(2000)
    together = pg.get_by_role("button", name="一起決定").first
    shot("table", together)
    together.click(); wait(1200)
    opt = pg.locator("#modal button", has_text="說出板塊和岩漿的關係")
    shot("together", opt)
    opt.click(); wait(800)
    give = pg.locator("#modal .primary")
    shot("together2", give)
    give.click(); wait(2500)
    shot("together3")
    goto("#/class/502", 2000)
    pg.get_by_text("自然 火山報告").first.click(); wait(2000)
    row = pg.locator(".tr", has_text="王小禾").first
    shot("table2", row)
    row.click(); wait(2000)
    pg.screenshot(path="shots/_one.png")
    ev = pg.locator("#main").get_by_text("舉出真實例子").last
    shot("one", ev)
    ev.click(); wait(1200)
    anchor = pg.locator("#anchor")
    shot("evidence", anchor)
    anchor.click(); wait(1500)
    rub = pg.get_by_text("評分標準", exact=True).first
    shot("anchored", rub)
    rub.click(); wait(2000)
    shot("rubric", pg.get_by_role("button", name="儲存並要求重評"))
    goto("#/class/502", 2000)
    pg.get_by_text("自然 火山報告").first.click(); wait(2000)
    ok = pg.get_by_role("button", name="確認").filter(has_text="份").first
    shot("table3", ok)
    ok.click(); wait(1500)
    pg.screenshot(path="shots/_dbg_confirm.png")
    yes = pg.locator("#modal .primary")
    if yes.count() and yes.first.is_visible():
        shot("confirmask", yes.first)
        yes.first.click(); wait(2000)
    shot("confirmed")
    # 其他兩份也確認，學期成績才有分數
    for title in ("查證小偵探", "短影片台詞文件"):
        pg.locator("#main, nav").get_by_text(title).first.click(); wait(2000)
        btn = pg.get_by_role("button", name="確認").filter(has_text="份").first
        if btn.count():
            btn.click(); wait(1200)
            if yes.count() and yes.first.is_visible(): yes.first.click(); wait(1500)
    goto("#/gradebook/502", 2500)
    pg.locator("#main .class-pick button", has_text="502").click(); wait(1500)
    ratio = pg.get_by_label("平常比例")
    shot("gb0", ratio)
    ratio.fill("60"); ratio.press("Tab"); wait(1500)
    add = pg.get_by_label("加入作業")
    shot("gb1", add)
    add.select_option(index=1); wait(1500)
    pg.get_by_label("加入作業").select_option(index=1); wait(1500)
    pg.get_by_label("加入作業").select_option(index=1); wait(1500)
    paste = pg.get_by_role("button", name="從試算表貼上分數")
    shot("gb2", paste)
    paste.click(); wait(800)
    pg.locator("#modal textarea").fill("\n".join(f"{n} {80 + (n * 7) % 20}" for n in range(1, 25)))
    send = pg.locator("#modal .primary")
    shot("gbpaste", send)
    send.click(); wait(2000)
    shot("gb3", pg.get_by_role("button", name="填入成績系統"))
    goto("#/report", 2500)
    pg.locator("#main .class-pick button", has_text="502").click(); wait(1500)
    shot("report")
    goto("#/forms", 2000)
    shot("forms", pg.locator("#main a", has_text="撰寫").first)
    goto("#/settings", 9000)
    pg.evaluate("""()=>{const w=document.createTreeWalker(document.body,NodeFilter.SHOW_TEXT);let n;while(n=w.nextNode()){if(/AppData|Users/.test(n.nodeValue))n.nodeValue='D:\\\\作業評量\\\\收件匣'}}""")
    view = pg.get_by_role("button", name="檢視 成果評鑑")
    view.scroll_into_view_if_needed()
    shot("settings", view)
    view.click(); wait(1200)
    shot("skill")
    print(errs)
