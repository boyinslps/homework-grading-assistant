"""Canva 連接與下載：假網頁、無視窗的 Edge。不連真的 Canva。"""
import time

import pytest

from assessor import canva, connections
from assessor.common import AssessorError, data_root, try_lock

from canva_fake import Fake


@pytest.fixture
def web(monkeypatch):
    f = Fake()
    monkeypatch.setenv("CANVA_TEST_HEADLESS", "1")
    monkeypatch.setattr(connections, "_canva_window", None)
    yield f
    f.close()


def connect(web, monkeypatch, mode, seconds=30):
    monkeypatch.setenv("CANVA_TEST_LOGIN_URL", "%s/login?%s" % (web.url, mode))
    monkeypatch.setenv("CANVA_TEST_TIMEOUT", str(seconds))
    connections.canva_connect()
    assert connections.canva_state() == "connecting"
    end = time.monotonic() + 60
    while connections.canva_state() == "connecting":
        assert time.monotonic() < end
        time.sleep(0.3)
    connections._canva_window.wait(30)
    return connections.canva_state(), connections._canva_window.returncode


def test_login_is_detected_and_window_closes_itself(web, monkeypatch):
    assert connections.canva_state() == "none"
    assert connect(web, monkeypatch, "ok") == ("ok", 0)


@pytest.mark.parametrize("mode, seconds", [("stay", 3), ("out", 4)])
def test_timeout_or_logged_out_home_stays_unconnected(web, monkeypatch, mode, seconds):
    assert connect(web, monkeypatch, mode, seconds) == ("none", 3)


def test_teacher_closes_the_window(web, monkeypatch):
    monkeypatch.setenv("CANVA_TEST_LOGIN_URL", web.url + "/login?stay")
    monkeypatch.setattr(canva, "_logged_in", lambda page, host: page.close())
    assert canva.login() == 2
    assert connections.canva_state() == "none"


def test_expired_and_reconnect(web, monkeypatch):
    connections.canva_mark_expired()           # 沒接過就沒有「過期」
    assert connections.canva_state() == "none"
    connections.canva_mark_connected()
    connections.canva_mark_expired()
    assert connections.canva_state() == "expired"
    assert connect(web, monkeypatch, "stay", 2)[0] == "expired"
    assert connect(web, monkeypatch, "ok")[0] == "ok"


def test_disconnect_removes_only_the_tool_profile(env):
    profile = connections.canva_profile()
    (profile / "Default").mkdir(parents=True)
    (profile / "Default" / "x").write_text("x", "utf-8")
    other = data_root() / "留著.txt"
    other.write_text("x", "utf-8")
    connections.canva_mark_connected()
    with try_lock(connections.canva_lock()):   # 下載中
        with pytest.raises(AssessorError):
            connections.canva_disconnect()
    assert profile.is_dir()
    connections.canva_disconnect()
    assert not profile.exists() and other.is_file() and connections.canva_state() == "none"


def jobs(web, tmp_path, *cases, fmt="mp4"):
    return [{"url": "%s/design/%s/view" % (web.url, c), "out": str(tmp_path / str(i)), "format": fmt}
            for i, c in enumerate(cases)]


def run(todo):
    done = []
    state = canva.download(todo, lambda job, ok, why: done.append((ok, why)))
    return state, done


def test_download_judgements(web, tmp_path):
    todo = jobs(web, tmp_path, "mp4", "format", "nomp4", "wrong", "broken", "mp4")
    todo[0]["url"] = todo[0]["url"].replace("/view", "/edit")   # 一律改看檢視頁
    state, done = run(todo)
    assert state == "done" and [ok for ok, _ in done] == [True, True, False, False, False, True], done
    assert "沒有 MP4" in done[2][1] and "不是 MP4" in done[3][1]
    assert sorted(p.name for p in tmp_path.glob("[0-9]*")) == ["0.mp4", "1.mp4", "5.mp4"]
    assert "/design/mp4/view" in web.seen


def test_download_pdf_and_auto(web, tmp_path):
    todo = jobs(web, tmp_path, "format", "pdf", "mp4", fmt="pdf")
    todo.append(dict(jobs(web, tmp_path, "pdf")[0], out=str(tmp_path / "3"), format="auto"))
    state, done = run(todo)
    assert [ok for ok, _ in done] == [True, True, False, True], done
    assert sorted(p.name for p in tmp_path.glob("[0-9]*")) == ["0.pdf", "1.pdf", "3.pdf"]


@pytest.mark.parametrize("case, expected", [("login", "need_login"), ("redirect", "need_login"),
                                            ("blocked", "blocked")])
def test_download_stops_on_login_or_human_check(web, tmp_path, case, expected):
    state, done = run(jobs(web, tmp_path, "mp4", case, "mp4"))
    assert state == expected and [ok for ok, _ in done] == [True]
