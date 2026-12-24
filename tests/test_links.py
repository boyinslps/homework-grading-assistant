"""Canva 連結的認法：短網址、學習單的文字＋作品、資料夾、Classroom、Google 文件畫面。全部假資料。"""
import importlib.util
import io
import json

import pytest

from assessor import adapters, api, fetch, finder, intake, sources, store

from assessor.common import data_root

from conftest import NAME, ROOT, make_video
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
        assert out["to_fetch"] == 1 and out["canva_pending"] == 1 and NAME not in dump(out["batch"])
        del g.files["doc1"]["pdf"]
        g.modified = "2026-12-02T00:00:00Z"
        finder.prepare(finder.assignments("查證文件", "classroom")[0]["key"])
        notes = [n for c in store.codes(out["batch"]) for n in store.load_package(out["batch"], c)["problems"]]
        assert any("匯出不了版面" in n for n in notes) and "章魚有三顆心臟" in dump(out["batch"])
    finally:
        g.close()


# ---------- 用同一次授權下載、換連結重抓 ----------

def fake_download(monkeypatch, fail=()):
    """假下載：依要求的格式寫檔。回傳每次要下載的網址。"""
    from assessor import canva, connections
    asked = []

    def download(jobs, report):
        for job in jobs:
            asked.append(job["url"])
            if job["url"] in fail:
                report(job, False, "假的失敗")
                continue
            job["file"] = job["out"] + (".pdf" if job["format"] == "pdf" else ".mp4")
            page = io.BytesIO()
            from PIL import Image
            Image.new("RGB", (300, 400), "white").save(page, "PDF")
            with open(job["file"], "wb") as f:
                f.write(page.getvalue())
            report(job, True, "")
        return "done"

    monkeypatch.setattr(canva, "download", download)
    connections.canva_mark_connected()
    return asked


def script(*args):
    spec = importlib.util.spec_from_file_location("works_tool", ROOT / "tools" / "抓作品.py")
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    with pytest.raises(SystemExit):
        tool.main(list(args))
    return json.loads((data_root() / "works.json").read_text("utf-8"))


def test_folder_links_download_with_the_same_login_and_merge_text(local, monkeypatch):
    inbox, _ = local
    folder = inbox / "手冊" / "501"
    folder.mkdir(parents=True)
    (folder / "1.url").write_text("[InternetShortcut]\nURL=https://canva.link/abc\n", "utf-8")
    (folder / "2.txt").write_text("我的心得很長\n" + LONG, "utf-8")
    (folder / "3.txt").write_text("https://canva.link/dead", "utf-8")
    key = finder.assignments("手冊")[0]["key"]
    before = finder.prepare(key)
    assert before["canva_pending"] == 3
    assert sorted(p["format"] for p in finder.canva_pending(before["batch"])) == ["pdf"] * 3
    assert not intake.CANVA_LINK.search(json.dumps([before] + [store.load_package(before["batch"], c)
                                                  for c in store.codes(before["batch"])]))
    asked = fake_download(monkeypatch)
    status = script("--批次", before["batch"])
    assert (status["state"], status["ok"], status["remaining"]) == ("done", 3, 0)
    assert sorted(asked) == sorted([LONG, LONG, "https://canva.link/dead"])   # 打不開的短網址交給瀏覽器試
    after = finder.prepare(key)
    pkgs = [store.load_package(after["batch"], c) for c in store.codes(after["batch"])]
    assert after["canva_pending"] == 0 and all(p["frames"] for p in pkgs)
    both = next(p for p in pkgs if "我的心得很長" in json.dumps(p["text"], ensure_ascii=False))
    assert finder.LINK_UNREAD not in both["problems"]
    assert finder.prepare(key)["canva_pending"] == 0


def test_new_link_is_fetched_again_and_old_file_survives_failure(local, monkeypatch):
    first, second = LONG, LONG.replace("12345", "67890")
    worksheet(monkeypatch, [first])
    asked = fake_download(monkeypatch)
    monkeypatch.setattr(sources, "fetch_firebase", sources.fetch_firebase)
    assert script("501")["ok"] == 1
    assert script("501")["skipped"] == 1 and len(asked) == 1
    work = intake.works_folder("501", "g5-L12") / "50101.mp4"
    old = work.stat().st_mtime_ns
    worksheet(monkeypatch, [second])
    assert intake.works_file("501", "g5-L12", 1, second) is None      # 舊檔不冒充新作品
    fake_download(monkeypatch, fail=(second,))
    assert script("501")["failed"] == 1 and work.stat().st_mtime_ns == old
    asked = fake_download(monkeypatch)
    assert script("501")["ok"] == 1 and asked == [second]
    assert intake.works_file("501", "g5-L12", 1, second) == work


def test_classroom_text_and_link_become_one_work(local, monkeypatch):
    from assessor import connections
    from test_classroom import connect, dump
    g = Fake()
    for name, path in (("TOKEN_URL", "/token"), ("REVOKE_URL", "/revoke"), ("ABOUT_URL", "/about")):
        monkeypatch.setattr(connections, name, g.url + path)
    from assessor import classroom
    monkeypatch.setattr(classroom, "API", g.url + "/v1")
    monkeypatch.setattr(classroom, "DRIVE", g.url)
    try:
        connect()
        g.subs = [{"userId": "u1", "state": "TURNED_IN", "shortAnswerSubmission": {"answer": "我的做法說明"},
                   "assignmentSubmission": {"attachments": [{"link": {"url": "https://canva.link/abc"}}]}}]
        key = finder.assignments("查證文件", "classroom")[0]["key"]
        before = finder.prepare(key)
        assert before["canva_pending"] == 1
        code = store.codes(before["batch"])[0]
        assert finder.LINK_UNREAD in store.load_package(before["batch"], code)["problems"]
        fake_download(monkeypatch)
        assert script("--批次", before["batch"])["ok"] == 1
        after = finder.prepare(key)
        pkg = store.load_package(after["batch"], code)
        assert len(store.codes(after["batch"])) == 1 and pkg["frames"] and "我的做法說明" in dump(after["batch"])
        assert after["canva_pending"] == 0 and finder.LINK_UNREAD not in pkg["problems"]
    finally:
        g.close()
