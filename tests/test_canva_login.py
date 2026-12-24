"""Canva 連接：一般 Edge 開假網站（畫面外），像老師一樣關窗，再由 Playwright 確認。不連真的 Canva。"""
import subprocess
import time

import pytest

from assessor import canva, connections
from assessor.common import AssessorError, data_root, try_lock

import edge_window
from canva_fake import Fake


@pytest.fixture
def web(monkeypatch):
    f = Fake()
    monkeypatch.setattr(connections, "_canva_window", None)
    yield f
    profile = connections.canva_profile().resolve()
    edge_window.close(profile)
    wait(lambda: not connections.canva_profile_busy(), 10, strict=False)
    edge_window.kill(profile)  # 萬一關不掉，也不留在老師的電腦上
    if connections._canva_window:
        connections._canva_window.wait(30)
    f.close()


def wait(condition, seconds=60, strict=True):
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end:
            assert not strict, "等太久"
            return
        time.sleep(0.3)


def start(web, monkeypatch, mode, seconds=40):
    web.seen.clear()
    monkeypatch.setenv("CANVA_TEST_LOGIN_URL", "%s/login?%s" % (web.url, mode))
    monkeypatch.setenv("CANVA_TEST_TIMEOUT", str(seconds))
    connections.canva_connect()
    assert connections.canva_state() == "connecting"
    wait(lambda: "/login" in web.seen)


def finish():
    wait(lambda: connections.canva_state() != "connecting")
    connections._canva_window.wait(30)
    return connections.canva_state(), connections._canva_window.returncode


def login_and_close(web, monkeypatch, mode):
    start(web, monkeypatch, mode)
    time.sleep(2)
    edge_window.close(connections.canva_profile().resolve())
    return finish()


def test_login_cookie_from_plain_edge_is_still_there_for_playwright(web, monkeypatch):
    """整個做法的前提：一般 Edge 寫的登入 cookie，關掉再開、換 Playwright 開都還在。"""
    assert connections.canva_state() == "none"
    assert login_and_close(web, monkeypatch, "ok") == ("ok", 0)
    assert web.cookies and all("canva=1" in c for c in web.cookies)   # 確認那次（Playwright）帶著登入
    web.cookies.clear()
    assert login_and_close(web, monkeypatch, "stay") == ("ok", 0)     # 一般 Edge 再開，仍是登入的
    assert web.cookies and all("canva=1" in c for c in web.cookies)


@pytest.mark.parametrize("mode", ["blocked", "blank"])
def test_cannot_tell_counts_as_connected(web, monkeypatch, mode):
    assert login_and_close(web, monkeypatch, mode) == ("ok", 0)


@pytest.mark.parametrize("before", ["none", "expired"])
def test_closed_without_logging_in(web, monkeypatch, before):
    if before == "expired":
        connections.canva_mark_connected()
        connections.canva_mark_expired()
    assert login_and_close(web, monkeypatch, "stay") == ("none", 2)


def test_timeout_leaves_the_window_to_the_teacher(web, monkeypatch):
    start(web, monkeypatch, "stay", 3)
    assert finish() == ("none", 3) and connections.canva_profile_busy()
    with pytest.raises(AssessorError):      # 視窗還開著，不能刪
        connections.canva_disconnect()


def test_expired_mark_and_disconnect_removes_only_the_tool_profile(env):
    connections.canva_mark_expired()        # 沒接過就沒有「過期」
    assert connections.canva_state() == "none"
    profile = connections.canva_profile()
    (profile / "Default").mkdir(parents=True)
    (profile / "Default" / "x").write_text("x", "utf-8")
    other = data_root() / "留著.txt"
    other.write_text("x", "utf-8")
    connections.canva_mark_connected()
    connections.canva_mark_expired()
    assert connections.canva_state() == "expired"
    with try_lock(connections.canva_lock()):   # 下載中
        with pytest.raises(AssessorError):
            connections.canva_disconnect()
    assert profile.is_dir()
    connections.canva_disconnect()
    assert not profile.exists() and other.is_file() and connections.canva_state() == "none"


def test_login_window_is_plain_edge(env, monkeypatch):
    """開給老師的視窗只帶設定檔、網址和兩個一般開關。"""
    seen = []
    monkeypatch.setattr(subprocess, "Popen", lambda args, **kw: seen.append(args))
    monkeypatch.setattr(canva, "_wait", lambda condition, seconds: False)
    monkeypatch.delenv("CANVA_TEST_LOGIN_URL", raising=False)
    assert canva.login() == 1
    exe, *args = seen[0]
    assert exe.endswith("msedge.exe") and args == [
        "--user-data-dir=%s" % connections.canva_profile().resolve(), "--no-first-run", "--disable-background-mode",
        "https://www.canva.com/login"]
