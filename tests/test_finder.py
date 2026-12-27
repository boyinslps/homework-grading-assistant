"""finder 端到端：只開資料夾來源。虛構姓名，班級 6-20。不開 Office、沒有 OCR。"""
import json

import pytest

from assessor import api, connections, finder, intake, sources, store
from assessor.common import AssessorError

from conftest import NAME, OTHER

CLS = "6-20"


@pytest.fixture(autouse=True)
def local(tmp_path, monkeypatch):
    inbox = tmp_path / "收件匣"
    inbox.mkdir()
    monkeypatch.setenv("ASSESSOR_INBOX", str(inbox))
    monkeypatch.setenv("ASSESSOR_CONFIG", str(tmp_path / "config.json"))
    monkeypatch.setenv("ASSESSOR_NO_OFFICE", "1")
    monkeypatch.delenv(sources.KEY_ENV, raising=False)
    monkeypatch.setattr(sources, "PLATFORM", "http://127.0.0.1:9")  # 沒有評分平台
    return inbox


@pytest.fixture
def homework(local):
    folder = local / "查證報告" / CLS
    folder.mkdir(parents=True)
    (folder / "名單.csv").write_text("班級,座號,姓名\n6-20,40,%s\n6-20,41,%s\n6-20,42,陳假想\n" % (NAME, OTHER), "utf-8-sig")
    (folder / ("40%s.txt" % NAME)).write_text("我是%s，章魚有三顆心臟。" % NAME, "utf-8")
    (folder / "40_第二頁.md").write_text("查了兩個網站。", "utf-8")
    (folder / "41號.txt").write_text("虛擬花的查證。", "utf-8")
    (folder / "不知道是誰.txt").write_text("x", "utf-8")
    return folder


@pytest.mark.parametrize("label, cls, expected", [
    ("50712", None, ("507", "12", "")),
    ("12王小明", "507", ("507", "12", "王小明")),
    ("12_王小明", "507", ("507", "12", "王小明")),
    ("12-王小明 (1)", "507", ("507", "12", "王小明")),
    ("12 王小明查證報告", "507", ("507", "12", "王小明")),
    ("07", "507", ("507", "7", "")),
    ("6-20-40", None, ("6-20", "40", "")),
    ("查證報告", "507", None),
    ("115上查證", "507", None),
    ("50812", "507", None),
    ("王小明", "507", None),
])
def test_parse_person(label, cls, expected):
    got = intake.parse_person(label, cls, [])
    assert (got and (got["class_name"], got["seat"], got["name"])) == expected


def test_parse_person_by_name_needs_roster():
    roster = [{"class_name": "507", "seat": "3", "name": "王小明"}]
    assert intake.parse_person("王小明的海報", "507", roster)["seat"] == "3"
    assert intake.parse_person("5王小明", "507", roster) is None  # 座號和名單對不起來


def test_class_names():
    for text in ("502", "五年二班", "5年2班", "115-1 五年02班"):
        assert intake.canon_class(text) == "502"
    assert intake.canon_class("示範班") == "示範班"


def test_assignments_loose_match(homework, local):
    (local / "第5節 海報" / "502").mkdir(parents=True)
    (local / "第5節 海報" / "502" / "12.txt").write_text("海報", "utf-8")
    for query in ("502 班的第5節", "五年二班 第五節 海報", "幫我評 502 班的海報"):
        assert [a["title"] for a in finder.assignments(query)] == ["第5節 海報"], query
    assert [a["title"] for a in finder.assignments("幫我評 6-20 班的查核報告")] == ["查證報告"]
    assert finder.assignments("社會科地圖") == []
    assert finder.assignments("第3節") == [] or finder.assignments("第3節")[0]["title"] != "第5節 海報"
    assert str(local) not in json.dumps(finder.assignments(), ensure_ascii=False)


def test_person_folder_name_is_not_a_class(local):
    (local / "海報" / "王小明").mkdir(parents=True)
    (local / "海報" / "王小明" / "a.txt").write_text("內容", "utf-8")
    assert "王小明" not in json.dumps(finder.assignments(), ensure_ascii=False)


def test_prepare_folder_then_update(homework):
    key = finder.assignments("查證")[0]["key"]
    out = finder.prepare(key, CLS)
    assert (out["works"], out["ready"], out["not_submitted"], out["unmatched"], out["rubric"]) == (2, 2, 1, 1, None)
    dumped = json.dumps(out, ensure_ascii=False)
    assert NAME not in dumped and "王測明" not in dumped and "不知道是誰" not in dumped
    assert finder.unmatched(out["batch"]) == ["%s\\不知道是誰.txt" % CLS]
    texts = {c: store.load_package(out["batch"], c) for c in store.codes(out["batch"])}
    body = json.dumps(texts, ensure_ascii=False)
    assert NAME not in body and "虛擬花" not in body and "三顆心臟" in body and "查了兩個網站" in body

    code = next(c for c, p in texts.items() if "三顆心臟" in json.dumps(p, ensure_ascii=False))
    api.set_teacher_total(out["batch"], code, 95)
    again = finder.prepare(key, CLS)
    assert again["batch"] == out["batch"] and sorted(store.codes(again["batch"])) == sorted(texts)
    assert store.load_package(again["batch"], code) == texts[code]

    (homework / "40_第二頁.md").write_text("改過了，查了三個網站。", "utf-8")
    finder.prepare(key, CLS)
    assert "三個網站" in json.dumps(store.load_package(out["batch"], code), ensure_ascii=False)
    state = store.work_state(out["batch"], code)
    assert state["teacher_total"] == 95 and state["label"] == "需重評"


def test_prepare_can_resume(homework, monkeypatch):
    monkeypatch.setenv("ASSESSOR_PREPARE_SECONDS", "0.000001")
    key = finder.assignments("查證")[0]["key"]
    first = finder.prepare(key, CLS)
    assert first["remaining"] == 1 and first["works"] == 1
    assert (first["done"], first["total"]) == (1, 2)
    second = finder.prepare(key, CLS)
    assert (second["done"], second["total"], second["remaining"]) == (2, 2, 0) and second["works"] == 2 and second["batch"] == first["batch"]


def test_rubric_is_matched_by_title(homework, tmp_path):
    path = tmp_path / "rubrics" / "report.json"
    r = json.loads(path.read_text("utf-8"))
    r["match"] = ["查證報告"]
    path.write_text(json.dumps(r, ensure_ascii=False), "utf-8")
    key = finder.assignments("查證")[0]["key"]
    assert finder.prepare(key, CLS)["rubric"]["id"] == "t-report"


def test_ambiguous_class_is_asked(homework, local):
    (local / "查證報告" / "501").mkdir()
    (local / "查證報告" / "501" / "1.txt").write_text("甲", "utf-8")
    key = finder.assignments("查證")[0]["key"]
    with pytest.raises(AssessorError, match="501"):
        finder.prepare(key)


def test_sources_only_folder():
    rows = {s["id"]: s for s in finder.sources()}
    assert rows["folder"]["ready"] and not rows["classroom"]["ready"] and not rows["platform"]["ready"]
    assert not rows["firebase"]["ready"] and rows["classroom"]["hint"]
    assert connections.status()["folder"]["default"] is False


def test_worksheet_database(tmp_path, monkeypatch):
    """學習單資料庫：作業標題用學習單名稱，不只是代號。假的 Firebase。"""
    from test_sources import PEM, World

    key = tmp_path / "假金鑰.json"
    key.write_text(json.dumps({"client_email": "bot@example.test", "private_key": PEM}), "utf-8")
    platform = tmp_path / "平台"
    platform.mkdir()
    (platform / "server.py").write_text("", "utf-8")
    (platform / "worksheets.json").write_text(json.dumps({"worksheets": [
        {"id": "g5-L05-fri", "title": "L05 查證報告（週五版）", "category": "五上"}]}), "utf-8")
    world = World()
    monkeypatch.setattr(sources, "PLATFORM", "http://127.0.0.1:8780")
    original = world.open

    def fake_open(request, timeout):
        if request.full_url.startswith(sources.PLATFORM):
            raise OSError("沒開")
        return original(request, timeout)

    monkeypatch.setattr(sources, "_open", fake_open)
    connections.set_platform_dir(str(platform))
    connections.set_firebase_key(str(key))
    found = finder.assignments("620 班的查核報告")
    assert [(a["source"], a["title"]) for a in found] == [("firebase", "L05 查證報告（週五版）")]
    out = finder.prepare(found[0]["key"], "620")
    assert out["works"] == 2 and out["not_submitted"] == 1 and out["class_name"] == "620"
    assert NAME not in json.dumps(out, ensure_ascii=False)
    assert finder.prepare(found[0]["key"], "620")["batch"] == out["batch"]


def test_worksheets_merge_platform_file_and_database(tmp_path, monkeypatch):
    """平台的 worksheets.json 不完整時，資料庫裡登記的學習單也要列出來；資料庫讀不到就只給平台那份。"""
    platform = tmp_path / "平台"
    platform.mkdir()
    (platform / "worksheets.json").write_text(json.dumps({"worksheets": [{"id": "g5-L01", "title": "平台的名稱"}]}),
                                              "utf-8")
    monkeypatch.setattr(connections, "platform_dir", lambda: platform)
    monkeypatch.setattr(finder.readers, "firebase_worksheets",
                        lambda: [{"id": "g5-L01", "title": "資料庫的名稱"}, {"id": "g5-L02", "title": "只在資料庫"}])
    assert [(w["id"], w["title"]) for w in finder._worksheets()] == [("g5-L01", "平台的名稱"), ("g5-L02", "只在資料庫")]

    def down():
        raise AssessorError("讀不到")

    monkeypatch.setattr(finder.readers, "firebase_worksheets", down)
    assert [w["id"] for w in finder._worksheets()] == ["g5-L01"]


@pytest.mark.parametrize("files, expect_note", [(2, True), (1, False)])
def test_whole_batch_render_failure_is_reported_and_retried(local, monkeypatch, files, expect_note):
    from pptx import Presentation

    from assessor.adapters import _office

    calls = []

    def broken(action, source, out, timeout=120):
        calls.append(action)
        _office.stats[action][0] += 1
        return False

    monkeypatch.delenv("ASSESSOR_NO_OFFICE", raising=False)
    monkeypatch.setattr(_office, "run", broken)
    monkeypatch.setattr(_office, "soffice", lambda: None)
    folder = local / "虛構簡報" / CLS
    folder.mkdir(parents=True)
    for i in range(files):
        p = Presentation()
        p.slides.add_slide(p.slide_layouts[1]).shapes.title.text = "虛構%d" % i
        p.save(folder / ("%d.pptx" % (40 - i)))
    key = finder.assignments("虛構簡報")[0]["key"]
    out = finder.prepare(key, CLS)
    note = "簡報畫面全部轉不出來，請確認 PowerPoint 能開啟"
    assert (note in out["notes"]) == expect_note and out["remaining"] == 0
    finder.prepare(key, CLS)                       # 電腦修好後再讀一次要重新轉
    assert len(calls) == files * 2
