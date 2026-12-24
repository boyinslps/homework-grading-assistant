"""用工具專屬的 Edge 設定檔操作 Canva：老師登入（python -m assessor.canva）與下載學生作品。

登入狀態由 Edge 自己存在設定檔，這裡不讀 cookie、不讀也不記網址和密碼。
不做任何隱藏自動化的事；遇到防機器人檢查就讓老師自己處理，處理不了就停。
CANVA_TEST_* 只給測試用，而且只在網址是 http://127.0.0.1 時有效。
"""
import os
import re
import subprocess
import sys
import time
import winreg
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from . import connections
from .common import data_root, try_lock

LOGIN_URL = "https://www.canva.com/login"
LOGIN_SECONDS = 1800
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
# 老師用一般的 Edge 登入（自動化視窗會被 Google 擋）。關窗之後才用 Playwright 開同一設定檔確認一次。

def edge_path() -> str | None:
    try:
        return winreg.QueryValue(winreg.HKEY_LOCAL_MACHINE,
                                 r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe")
    except OSError:
        roots = (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"))
        found = (Path(r) / "Microsoft/Edge/Application/msedge.exe" for r in roots if r)
        return next((str(p) for p in found if p.is_file()), None)


def _wait(condition, seconds) -> bool:
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end:
            return False
        time.sleep(0.3)
    return True


def _seen(page, name) -> bool:
    return page.get_by_role("button", name=name).or_(page.get_by_role("link", name=name)).first.is_visible()


def _check(url, headless, seconds) -> str:
    """開同一個設定檔看一眼：in 已登入、out 明確登出、unknown 看不出來（含真人檢查、連不上）。"""
    from playwright.sync_api import sync_playwright
    host = urlsplit(url).netloc
    try:
        with sync_playwright() as p:
            context = _launch(p, headless)
            try:
                page = context.pages[0] if context.pages else context.new_page()
                page.goto(url, wait_until="domcontentloaded", timeout=seconds * 1000)
                end, inside, outside = time.monotonic() + seconds, 0, 0
                while time.monotonic() < end:
                    if _challenged(page):
                        return "unknown"
                    at = urlsplit(page.url)
                    if at.netloc == host:
                        out = bool(re.match(r"/(login|signup)", at.path)) or _seen(page, LOGGED_OUT)
                        inside = inside + 1 if not out and _seen(page, LOGGED_IN) else 0
                        # 登入後開登入頁會自己跳走，所以要停在登出畫面好幾秒才算
                        outside = outside + 1 if out and _seen(page, LOGGED_OUT) else 0
                        if inside >= 2:
                            return "in"
                        if outside >= 5:
                            return "out"
                    page.wait_for_timeout(1000)
                if outside >= 2:  # 電腦忙時看不滿五次，但最後一直停在登出畫面
                    return "out"
            finally:
                context.close()
    except Exception:  # noqa: BLE001
        pass
    return "unknown"


def login() -> int:
    """開一般 Edge 讓老師登入，等他關窗再確認。0 已接好、2 沒有登入、3 逾時、5 別人在用、1 Edge 開不起來。"""
    test = os.environ.get("CANVA_TEST_LOGIN_URL", "")
    test = test if test.startswith(LOCAL) else ""
    url = test or LOGIN_URL
    seconds = float(os.environ.get("CANVA_TEST_TIMEOUT") or 40) if test else LOGIN_SECONDS
    edge = edge_path()
    with try_lock(connections.canva_login_lock(), wait=2) as mine, \
            try_lock(connections.canva_lock(), wait=2) as free:
        if not (mine and free):
            return 5
        if not edge:
            return 1
        # 只指定設定檔與網址，沒有任何自動化參數；關掉背景模式，關窗後程序才會結束
        args = [edge, "--user-data-dir=%s" % connections.canva_profile().resolve(), "--no-first-run",
                "--disable-background-mode"]
        args += ["--window-position=-2400,-2400"] if test else []  # 測試的視窗開在畫面外
        subprocess.Popen([*args, url])
        # msedge.exe 可能交給別的程序後就結束，所以看設定檔有沒有被占用，不看程序
        if not _wait(connections.canva_profile_busy, 30):
            return 1
        if not _wait(lambda: not connections.canva_profile_busy(), seconds):
            return 3  # 視窗留著，不替老師關
        found = _check(url, bool(test), 8 if test else 20)
        if found == "out":
            connections.canva_forget()
            return 2
        connections.canva_mark_connected()
        return 0


# ---------- 下載 ----------

def download(jobs: list[dict], report) -> str:
    """jobs=[{"url", "out": 不含副檔名的路徑, "format": mp4|pdf|auto}]。
    每件做完呼叫 report(job, ok, why)。回傳 done、need_login、blocked。
    一件失敗不影響其他件；要登入或被真人檢查擋住才整批停。"""
    from playwright.sync_api import sync_playwright
    test = bool(os.environ.get("CANVA_TEST_HEADLESS")) and all(j["url"].startswith(LOCAL) for j in jobs)

    def ms(value):
        return min(value, int(os.environ.get("CANVA_TEST_MS") or 5000)) if test else value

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
    page.goto(job["url"], wait_until="domcontentloaded", timeout=60000)
    _pass_check(page, ms)
    _check_login(page)
    try:
        page.wait_for_url(re.compile("/design/"), timeout=ms(30000))
        url = urlsplit(page.url)
        if url.netloc not in ("www.canva.com", "canva.com") and not page.url.startswith(LOCAL):
            raise RuntimeError("連結沒有通到 Canva")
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
    job["file"] = "%s.%s" % (job["out"], got)
    os.replace(part, job["file"])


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
