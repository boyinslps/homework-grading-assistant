"""用工具專屬的 Edge 設定檔操作 Canva：老師登入（python -m assessor.canva）與下載學生作品。

登入狀態由 Edge 自己存在設定檔，這裡不讀 cookie、不讀也不記網址和密碼。
不做任何隱藏自動化的事；遇到防機器人檢查就讓老師自己處理，處理不了就停。
CANVA_TEST_* 只給測試用，而且只在網址是 http://127.0.0.1 時有效。
"""
import os
import re
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from . import connections
from .common import data_root, try_lock

LOGIN_URL = "https://www.canva.com/login"
LOGIN_SECONDS = 600
LOGGED_OUT = re.compile(r"^\s*(登入|註冊|免費註冊|Log in|Sign up)\s*$", re.I)
LOGGED_IN = re.compile(r"建立設計|^\s*(首頁|專案|Home|Projects)\s*$|Create a design", re.I)
FILE_TYPES = r"MP4|PNG|JPG|PDF|GIF|SVG|PPTX"
MAGIC = {"mp4": lambda head: head[4:8] == b"ftyp", "pdf": lambda head: head.startswith(b"%PDF")}
LOCAL = "http://127.0.0.1:"


class Stop(Exception):
    """整批都做不下去：state 是 need_login 或 blocked。"""

    def __init__(self, state):
        super().__init__(state)
        self.state = state


def _launch(playwright, headless):
    return playwright.chromium.launch_persistent_context(
        str(connections.canva_profile()), channel="msedge", headless=headless, accept_downloads=True,
        locale="zh-TW", no_viewport=True)


# ---------- 登入 ----------

def _logged_in(page, host) -> bool:
    url = urlsplit(page.url)
    if url.netloc != host or re.match(r"/(login|signup)", url.path):
        return False

    def seen(name):
        return page.get_by_role("button", name=name).or_(page.get_by_role("link", name=name)).first.is_visible()

    return not seen(LOGGED_OUT) and seen(LOGGED_IN)


def login() -> int:
    """開視窗讓老師登入，偵測到登入成功就自己關窗。0 成功、2 老師關窗、3 逾時、5 別人在用。"""
    from playwright.sync_api import Error, sync_playwright
    test = os.environ.get("CANVA_TEST_LOGIN_URL", "")
    test = test if test.startswith(LOCAL) else ""
    url = test or LOGIN_URL
    seconds = float(os.environ.get("CANVA_TEST_TIMEOUT") or 30) if test else LOGIN_SECONDS
    host = urlsplit(url).netloc
    with try_lock(connections.canva_login_lock(), wait=2) as mine, \
            try_lock(connections.canva_lock(), wait=2) as free:
        if not (mine and free):
            return 5
        with sync_playwright() as p:
            context = _launch(p, headless=bool(test))
            code, hits, end = 3, 0, time.monotonic() + seconds
            try:
                page = context.pages[0] if context.pages else context.new_page()
                page.goto(url, wait_until="domcontentloaded", timeout=60000)
                while time.monotonic() < end:
                    pages = context.pages
                    if not pages:
                        code = 2
                        break
                    try:
                        done = any(_logged_in(x, host) for x in pages)
                    except Error:  # 正在換頁
                        done = False
                    hits = hits + 1 if done else 0
                    if hits >= 3:  # 連續幾秒都是登入後的畫面才算
                        code = 0
                        break
                    pages[0].wait_for_timeout(1000)
            except Error:  # 視窗被關掉
                code = 2
            try:
                context.close()
            except Error:
                pass
        if code == 0:
            connections.canva_mark_connected()
        return code


# ---------- 下載 ----------

def download(jobs: list[dict], report) -> str:
    """jobs=[{"url", "out": 不含副檔名的路徑, "format": mp4|pdf|auto}]。
    每件做完呼叫 report(job, ok, why)。回傳 done、need_login、blocked。
    一件失敗不影響其他件；要登入或被真人檢查擋住才整批停。"""
    from playwright.sync_api import sync_playwright
    test = bool(os.environ.get("CANVA_TEST_HEADLESS")) and all(j["url"].startswith(LOCAL) for j in jobs)

    def ms(value):
        return min(value, 5000) if test else value

    with sync_playwright() as p:
        context = _launch(p, headless=test)
        try:
            for job in jobs:
                page = context.new_page()
                try:
                    _one(page, job, ms)
                    report(job, True, "")
                except Stop as e:
                    return e.state
                except Exception as e:  # noqa: BLE001
                    if _challenged(page):
                        return "blocked"
                    report(job, False, str(e).split("\n")[0][:120])
                finally:
                    Path(job["out"] + ".part").unlink(missing_ok=True)
                    page.close()
                time.sleep(0 if test else 3)
        finally:
            context.close()
    return "done"


def _challenged(page) -> bool:
    try:
        return bool(re.search("請稍候|Just a moment", page.title(), re.I))
    except Exception:  # noqa: BLE001
        return False


def _pass_check(page, ms):
    if not _challenged(page):
        return
    print("Canva 要確認你是真人，請在視窗裡完成（最多等 3 分鐘）", flush=True)
    end = time.monotonic() + ms(180000) / 1000
    while _challenged(page):
        if time.monotonic() > end:
            raise Stop("blocked")
        page.wait_for_timeout(1000)


def _check_login(page):
    if re.match(r"/(login|signup)", urlsplit(page.url).path) or page.get_by_text("登入或註冊").first.is_visible():
        raise Stop("need_login")


def _one(page, job, ms):
    page.goto(job["url"], wait_until="domcontentloaded", timeout=ms(60000))
    _pass_check(page, ms)
    _check_login(page)
    try:
        page.wait_for_url(re.compile("/design/"), timeout=ms(30000))
        url = urlsplit(page.url)
        if url.path.endswith("/edit"):  # 一律用檢視模式，避免動到學生作品
            view = url._replace(path=url.path[:-4] + "view", query="")
            page.goto(urlunsplit(view), wait_until="domcontentloaded")
            _pass_check(page, ms)
        page.get_by_role("menuitem", name="檔案").click(timeout=ms(45000))
        page.get_by_role("menuitem", name="下載").click(timeout=ms(15000))
    except Stop:
        raise
    except Exception:
        _check_login(page)
        raise
    button = page.get_by_role("button", name="下載", exact=True).last
    end = time.monotonic() + ms(30000) / 1000
    while not button.is_visible() and time.monotonic() < end:
        _check_login(page)
        page.wait_for_timeout(200)
    _check_login(page)
    _pass_check(page, ms)
    want = job.get("format") or "auto"
    allowed = tuple(MAGIC) if want == "auto" else (want,)
    _pick_format(page, ms, allowed)
    with page.expect_download(timeout=ms(360000)) as info:
        button.click(timeout=ms(30000))
    part = Path(job["out"] + ".part")
    info.value.save_as(part)
    with open(part, "rb") as f:
        head = f.read(12)
    got = next((ext for ext in allowed if MAGIC[ext](head)), None)
    if not got:
        raise RuntimeError("下載到的不是 " + "或 ".join(a.upper() for a in allowed))
    os.replace(part, "%s.%s" % (job["out"], got))


def _pick_format(page, ms, allowed):
    """下載面板的格式如果不是要的就改選；沒有格式選單就照原樣下載（之後還會驗檔頭）。"""
    types = re.compile(FILE_TYPES)
    picker = (page.get_by_role("combobox", name=re.compile("檔案類型"))
              .or_(page.get_by_role("combobox").filter(has_text=types))
              .or_(page.get_by_role("button", name=re.compile(r"檔案類型|^\s*(%s)" % FILE_TYPES)))).first
    if not picker.is_visible():
        return
    now = "%s %s" % (picker.inner_text(), picker.get_attribute("aria-label") or "")
    if any(a.upper() in now for a in allowed):
        return
    picker.click(timeout=ms(15000))
    for want in allowed:
        name = re.compile(want.upper())
        option = page.get_by_role("option", name=name)
        for role in ("menuitemradio", "menuitem", "radio", "button"):
            option = option.or_(page.get_by_role(role, name=name))
        try:
            option.first.click(timeout=ms(10000))
            return
        except Exception:  # noqa: BLE001
            pass
    raise RuntimeError("下載面板沒有 %s 可以選" % "或 ".join(a.upper() for a in allowed))


if __name__ == "__main__":
    data_root().mkdir(parents=True, exist_ok=True)
    sys.exit(login())
