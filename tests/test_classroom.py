"""自己的 Classroom 授權與評分平台兩條路：假的本機伺服器。"""
import json

import pytest

from assessor import classroom, connections, finder, sources, store

from conftest import NAME, OTHER
from google_fake import Fake


@pytest.fixture
def fake(tmp_path, monkeypatch):
    f = Fake()
    monkeypatch.setenv("ASSESSOR_CONFIG", str(tmp_path / "config.json"))
    monkeypatch.setenv("ASSESSOR_INBOX", str(tmp_path / "收件匣"))
    monkeypatch.setenv("ASSESSOR_NO_OFFICE", "1")
    monkeypatch.delenv(sources.KEY_ENV, raising=False)
    monkeypatch.setattr(connections, "TOKEN_URL", f.url + "/token")
    monkeypatch.setattr(connections, "ABOUT_URL", f.url + "/about")
    monkeypatch.setattr(classroom, "API", f.url + "/v1")
    monkeypatch.setattr(classroom, "DRIVE", f.url)
    monkeypatch.setattr(sources, "PLATFORM", "http://127.0.0.1:9")
    yield f
    f.close()


def connect():
    connections.set_google_client("fake-client", "fake-secret")
    url = connections.google_auth_url()
    state = url.split("state=")[1].split("&")[0]
    connections.google_callback({"state": state, "code": "假"})


def dump(batch):
    return json.dumps([store.load_package(batch, c) for c in store.codes(batch)], ensure_ascii=False)


def test_own_authorization(fake):
    connect()
    found = finder.assignments("幫我評 620 班的查證文件")
    assert [(a["source"], a["title"], a["classes"]) for a in found] == [("classroom", "查證文件一", ["620"])]
    out = finder.prepare(found[0]["key"])
    assert (out["works"], out["ready"], out["to_fetch"], out["not_submitted"], out["unmatched"]) == (2, 1, 1, 1, 0)
    text = dump(out["batch"])
    assert "章魚有三顆心臟" in text and "上傳的 Word 檔" in text and "DAFake12345" in text
    assert NAME not in text + json.dumps(out, ensure_ascii=False) and OTHER not in text and "只讀文字" in text  # 版面匯出失敗時退回純文字

    downloads = len(fake.downloads)
    again = finder.prepare(found[0]["key"])
    assert again["batch"] == out["batch"] and len(fake.downloads) == downloads  # 沒變的不重抓
    fake.modified = "2026-12-02T00:00:00Z"
    fake.files["doc1"]["text"] = "改過的內容"
    finder.prepare(found[0]["key"])
    assert "改過的內容" in dump(out["batch"])


def test_platform_is_used_without_own_authorization(fake, monkeypatch):
    monkeypatch.setattr(sources, "PLATFORM", fake.url)
    rows = {s["id"]: s["ready"] for s in finder.sources()}
    assert rows["platform"] and not rows["classroom"]
    found = finder.assignments("查證文件")
    assert [a["source"] for a in found] == ["platform"]
    out = finder.prepare(found[0]["key"])
    assert out["works"] == 1 and out["not_submitted"] == 2
    assert "平台讀到的內容" in dump(out["batch"]) and NAME not in dump(out["batch"])


def test_broken_source_does_not_hide_the_folder(fake, tmp_path):
    connect()
    fake.close()
    folder = tmp_path / "收件匣" / "海報" / "620"
    folder.mkdir(parents=True)
    (folder / "1.txt").write_text("內容", "utf-8")
    assert [a["source"] for a in finder.assignments()] == ["folder"]


def test_google_links_are_read_with_own_authorization(fake):
    connect()
    fake.files["linkeddoc123"] = {"mimeType": "application/vnd.google-apps.document", "name": "x",
                                  "text": "連結文件的內容"}
    fake.subs = [{"userId": "u1", "state": "TURNED_IN", "assignmentSubmission": {"attachments": [
        {"link": {"url": "https://docs.google.com/document/d/linkeddoc123/edit"}}]}}]
    out = finder.prepare(finder.assignments("查證文件")[0]["key"])
    assert out["ready"] == 1 and out["to_fetch"] == 0 and "連結文件的內容" in dump(out["batch"])


def test_google_link_without_authorization_says_what_to_do(env):
    from assessor import api, store as s
    batch = s.create_batch("虛構", None, kind="pages")
    codes, names, extra = api.register_people(batch, [{"class_name": "6-20", "seat": "40", "name": NAME}])
    finder._from_link(batch, codes[0], {"link": "https://docs.google.com/presentation/d/abcdefghij123/edit"},
                      names, extra, "slides")
    pkg = s.load_package(batch, codes[0])
    assert pkg["status"] == "unreadable" and finder.NEED_GOOGLE in pkg["problems"] and not pkg.get("source")
