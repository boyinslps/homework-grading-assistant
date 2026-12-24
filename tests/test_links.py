"""Canva 連結的認法：短網址、學習單的文字＋作品、資料夾、Classroom、Google 文件畫面。全部假資料。"""
import io
import json

import pytest

from assessor import adapters, api, fetch, finder, intake, sources, store

from conftest import NAME, make_video
from google_fake import Fake

LONG = "https://www.canva.com/design/DAFake12345/view"


class Reply:
    def __init__(self, status, location=None):
        self.status, self.location = status, location

    def getheader(self, name, default=None):
        return self.location or default


@pytest.fixture(autouse=True)
def local(tmp_path, monkeypatch):
    monkeypatch.setenv("ASSESSOR_INBOX", str(tmp_path / "收件匣"))
    monkeypatch.setenv("ASSESSOR_CONFIG", str(tmp_path / "config.json"))
    monkeypatch.setenv("ASSESSOR_NO_OFFICE", "1")
    monkeypatch.delenv(sources.KEY_ENV, raising=False)
    monkeypatch.setattr(sources, "PLATFORM", "http://127.0.0.1:9")
    calls = []
    monkeypatch.setattr(fetch, "resolve", lambda host: ["8.8.8.8"])
    monkeypatch.setattr(fetch, "open_https", lambda host, ip, path: calls.append((host, path))
                        or Reply(301, None if "dead" in path else LONG))
    return tmp_path / "收件匣", calls


def test_short_link_reads_one_location_and_stays_on_canva(local):
    _, calls = local
    assert fetch.expand_short("https://canva.link/abc") == LONG and calls == [("canva.link", "/abc")]
    assert fetch.expand_short(LONG) == LONG and len(calls) == 1
    for bad in ("https://evil.example/design/x", "http://www.canva.com/design/x",
                "https://www.canva.com.evil.example/design/x", "https://www.canva.com/login", None):
        assert fetch.expand_short("https://canva.link/a", opener=lambda *a: Reply(302, bad)) is None, bad
    assert fetch.expand_short("https://canva.link/a", opener=lambda *a: Reply(200, LONG)) is None
    assert fetch.expand_short("http://canva.link/a") is None
    assert fetch.expand_short("https://canva.link/a", resolver=lambda h: ["127.0.0.1"]) is None


def worksheet(monkeypatch, *answers):
    people = [{"class_name": "501", "seat": str(i), "name": NAME if i == 1 else "虛構同學%d" % i}
              for i in range(1, len(answers) + 1)]
    items = [dict(p, source_id="虛構", submitted_at=None,
                  answers=[{"qid": "q%d" % j, "prompt": "題%d" % j, "answer": v} for j, v in enumerate(a, 1)])
             for p, a in zip(people, answers)]
    monkeypatch.setattr(sources, "fetch_firebase", lambda s, c: {"items": items, "skipped": [], "roster": people})
    monkeypatch.setattr(finder, "_lookup", lambda key: {"source": "firebase", "ref": {"worksheet": "g5-L12"},
                                                        "title": "虛構學習單", "classes": ["501"]})


def packages(out):
    codes = store.codes(out["batch"])
    mapping = {w["code"]: int(w["seat"]) for w in api.list_works_with_identity(out["batch"])}
    return {mapping[c]: store.load_package(out["batch"], c) for c in codes}


def test_worksheet_keeps_text_and_work(local, monkeypatch, tmp_path):
    link = "https://canva.link/abc"
    worksheet(monkeypatch, ["我學到要查來源", link], ["我覺得很好玩", link], [link])
    before = finder.prepare("k")
    got = packages(before)
    assert [got[i]["status"] for i in (1, 2, 3)] == ["ready", "ready", "unreadable"]
    assert all(finder.NOT_FETCHED in p["problems"] for p in got.values())
    assert any("fetch_class_works" in n for n in before["notes"]) and before["not_submitted"] == 0
    folder = intake.works_folder("501", "g5-L12")
    folder.mkdir(parents=True)
    video = make_video(tmp_path / "v.mp4", ["一", "二"])
    for seat in (1, 3):
        (folder / ("501%02d.mp4" % seat)).write_bytes(video.read_bytes())
    after = finder.prepare("k")
    got = packages(after)
    assert got[1]["kind"] == "video" and got[1]["frames"] and got[3]["frames"]
    assert "我學到要查來源" in json.dumps(got[1]["text"], ensure_ascii=False) and got[1]["qids"] == ["q1", "q2"]
    assert finder.NOT_FETCHED not in got[1]["problems"] and finder.NOT_FETCHED in got[2]["problems"]
    assert NAME not in json.dumps(got[1], ensure_ascii=False)


def test_folder_link_files(local):
    inbox, _ = local
    folder = inbox / "手冊" / "501"
    folder.mkdir(parents=True)
    (folder / "1.url").write_text("[InternetShortcut]\nURL=https://canva.link/abc\n", "utf-8")
    (folder / "2.txt").write_text("我的心得很長\nhttps://canva.link/abc", "utf-8")
    (folder / "3.txt").write_text("https://canva.link/dead", "utf-8")
    out = finder.prepare(finder.assignments("手冊")[0]["key"])
    pkgs = [store.load_package(out["batch"], c) for c in store.codes(out["batch"])]
    linked = [p for p in pkgs if (p.get("source") or {}).get("design_id") == "DAFake12345"]
    assert len(linked) == 1 and out["to_fetch"] == 1
    notes = [n for p in pkgs for n in p["problems"]]
    assert finder.LINK_UNREAD in notes and finder.SHORT_FAILED in notes
    assert "我的心得很長" in json.dumps([p["text"] for p in pkgs], ensure_ascii=False)


def test_classroom_short_link_and_google_doc_pages(local, monkeypatch):
    from assessor import classroom, connections
    from test_classroom import connect, dump
    g = Fake()
    for name, path in (("TOKEN_URL", "/token"), ("REVOKE_URL", "/revoke"), ("ABOUT_URL", "/about")):
        monkeypatch.setattr(connections, name, g.url + path)
    monkeypatch.setattr(classroom, "API", g.url + "/v1")
    monkeypatch.setattr(classroom, "DRIVE", g.url)
    try:
        connect()
        page = io.BytesIO()
        from PIL import Image
        Image.new("RGB", (300, 400), "white").save(page, "PDF")
        g.files["doc1"]["pdf"] = page.getvalue()
        g.subs = [{"userId": "u1", "state": "TURNED_IN", "assignmentSubmission": {"attachments": [
            {"driveFile": {"id": "doc1"}}]}},
            {"userId": "u2", "state": "TURNED_IN", "assignmentSubmission": {"attachments": [
                {"link": {"url": "https://canva.link/abc"}}]}}]
        out = finder.prepare(finder.assignments("查證文件", "classroom")[0]["key"])
        pkgs = [store.load_package(out["batch"], c) for c in store.codes(out["batch"])]
        doc = next(p for p in pkgs if p["text"])
        assert doc["frames"] and doc["kind"] == "pages" and "章魚有三顆心臟" in dump(out["batch"])
        assert out["to_fetch"] == 1 and NAME not in dump(out["batch"])
        del g.files["doc1"]["pdf"]
        g.modified = "2026-12-02T00:00:00Z"
        finder.prepare(finder.assignments("查證文件", "classroom")[0]["key"])
        notes = [n for c in store.codes(out["batch"]) for n in store.load_package(out["batch"], c)["problems"]]
        assert any("匯出不了版面" in n for n in notes) and "章魚有三顆心臟" in dump(out["batch"])
    finally:
        g.close()
