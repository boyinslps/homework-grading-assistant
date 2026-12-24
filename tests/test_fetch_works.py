"""抓學生作品：略過已下載、統計、一次一個、過期、MCP 回傳不含個資。虛構姓名、假的學習單與 Canva。"""
import json
import os
import subprocess
import sys

import pytest

from assessor import connections, sources
from assessor.common import data_root, try_lock

from conftest import NAME, OTHER, ROOT
from test_mcp import assert_clean, session


@pytest.fixture(autouse=True)
def local(tmp_path, monkeypatch):
    monkeypatch.setenv("ASSESSOR_INBOX", str(tmp_path / "收件匣"))
    monkeypatch.setenv("ASSESSOR_CONFIG", str(tmp_path / "config.json"))
    monkeypatch.delenv(sources.KEY_ENV, raising=False)
    monkeypatch.setenv("PYTHONPATH", str(ROOT))
    return tmp_path / "收件匣"


def script(*args, **env):
    p = subprocess.run([sys.executable, "-X", "utf8", str(ROOT / "tests" / "fake_works.py"), *args],
                       capture_output=True, text=True, encoding="utf-8", env=dict(os.environ, **env))
    status = json.loads((data_root() / "works.json").read_text("utf-8")) if (data_root() / "works.json").is_file() else {}
    return p.returncode, status, p.stdout


def counts(status):
    return tuple(status[k] for k in ("total", "ok", "failed", "skipped", "remaining", "no_link"))


def test_needs_connect_first_then_skips_downloaded(local):
    code, status, _ = script("501")
    assert (code, status["state"], counts(status)) == (3, "need_login", (2, 0, 0, 0, 2, 1))
    connections.canva_mark_connected()
    code, status, out = script("501", FAKE_FAIL="2")
    assert (code, status["state"], counts(status)) == (0, "done", (2, 1, 1, 0, 0, 1)), out
    assert (local / "501 行動影片" / "50101.mp4").is_file() and NAME not in out and OTHER not in out
    code, status, out = script("501")
    assert counts(status) == (2, 1, 0, 1, 0, 1) and "略過（之前下載過）1" in out
    assert counts(script("501")[1]) == (2, 0, 0, 2, 0, 1)
    assert NAME not in json.dumps(status, ensure_ascii=False) and "canva" not in json.dumps(status)


def test_limit_expired_and_only_one_at_a_time(local):
    connections.canva_mark_connected()
    assert counts(script("501", "--最多", "1")[1]) == (2, 1, 0, 0, 1, 1)
    code, status, _ = script("501", FAKE_STATE="need_login")
    assert (code, status["state"]) == (3, "need_login") and connections.canva_state() == "expired"
    assert script("501")[0] == 3   # 過期就不再開瀏覽器
    with try_lock(data_root() / ".works.lock"):
        assert script("501")[0] == 5


def test_booklet_is_pdf_in_its_own_folder(local):
    connections.canva_mark_connected()
    code, status, _ = script("401")
    assert code == 0 and status["title"] == "401 旅遊手冊"
    assert sorted(p.name for p in (local / "401 旅遊手冊").glob("*.pdf")) == ["40101.pdf", "40102.pdf"]
    assert script("501", "--學習單", "g5-L07", "--格式", "pdf")[1]["title"] == "501 作品 g5-L07"
    assert script("601")[1]["state"] == "error"   # 六年級沒有預設學習單


def test_mcp_tool_reports_counts_only(local):
    call = ("fetch_class_works", {"class_name": "501"})
    _, before = session("assistant", [call, call], script="fake_works_server.py")
    assert "開始下載" in before[0][1] and "連接 Canva" in before[1][1]
    connections.canva_mark_connected()
    with try_lock(data_root() / ".works.lock"):
        _, busy = session("assistant", [call], script="fake_works_server.py")
    _, res = session("assistant", [call, call, ("find_homework", {"query": "501 行動影片"}),
                                   ("fetch_class_works", {"class_name": "王小明"})], script="fake_works_server.py")
    assert "另一個下載" in busy[0][1]
    done = json.loads(res[1][1])
    assert (done["狀態"], done["成功"], done["交了但沒有連結"]) == ("下載完成", 2, 1)
    found = json.loads(res[2][1])["assignments"]
    assert [(a["source"], a["title"], a["count"]) for a in found] == [("folder", "501 行動影片", 2)]
    assert res[3][0]
    assert_clean(before + busy + res, "canva.link", "secretA", "50101", str(local), "王小明")


def test_mcp_never_loads_name_modules():
    code = ("import sys, assessor.mcp_server as m; bad=[n for n in ('intake','finder','classroom','identity_read')"
            " if 'assessor.'+n in sys.modules]; sys.exit(','.join(bad) or 0)")
    assert subprocess.run([sys.executable, "-c", code], cwd=str(ROOT)).returncode == 0


def test_mcp_folder_links_one_login_and_no_links_in_replies(local):
    folder = local / "手冊" / "501"
    folder.mkdir(parents=True)
    (folder / "1.url").write_text("[InternetShortcut]\nURL=https://www.canva.com/design/DAFakeSecret1/view\n", "utf-8")
    connections.canva_mark_connected()
    _, found = session("assistant", [("find_homework", {"query": "手冊"})], script="fake_works_server.py")
    key = json.loads(found[0][1])["assignments"][0]["key"]
    prepare = ("prepare_grading", {"key": key})
    _, first = session("assistant", [prepare], script="fake_works_server.py")
    reply = json.loads(first[0][1])
    assert reply["canva_pending"] == 1 and 'fetch_class_works(batch="%s")' % reply["batch"] in reply["下一步"]
    fetch = ("fetch_class_works", {"batch": reply["batch"]})
    _, res = session("assistant", [fetch, fetch, prepare], script="fake_works_server.py")
    assert json.loads(res[1][1])["成功"] == 1 and "prepare_grading" in res[1][1]
    assert json.loads(res[2][1])["canva_pending"] == 0
    assert_clean(first + res, "canva.com", str(local))
