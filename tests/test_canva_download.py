"""Canva 下載的判斷：假網頁、無視窗的 Edge。不連真的 Canva。"""
import pytest

from assessor import canva

from canva_fake import Fake


@pytest.fixture
def web(monkeypatch):
    f = Fake()
    monkeypatch.setenv("CANVA_TEST_HEADLESS", "1")
    monkeypatch.setenv("CANVA_TEST_MS", "4000")
    yield f
    f.close()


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
