"""沒作答規則與三份查證報告規準。"""
import pytest

from assessor import api, rubric, store
from assessor.common import AssessorError

from conftest import CLASS, NAME, SEAT, report_item

SHIPPED = {"g5-l05-fri": (15, {"tool": 2, "desc": 3, "res": 3, "fact": 3, "why": 2, "risk": 2, "advice": 0}),
           "g5-l05-doc": (20, {"doc": 20, "advice": 0}),
           "g5-l06-doc2": (20, {"doc2": 20, "advice": 0})}


@pytest.fixture
def shipped(monkeypatch):
    monkeypatch.delenv("ASSESSOR_RUBRICS")


@pytest.mark.parametrize("rid", SHIPPED)
def test_shipped_report_rubrics(shipped, rid):
    r = rubric.load(rid)
    total, points = SHIPPED[rid]
    assert (r["draft"], r["kind"], rubric.max_score(r)) == (False, "report", total) and r["version"] >= 1
    assert {i["id"]: i["points"] for i in r["items"]} == points
    assert all(i["qid"] == i["id"] for i in r["items"] if i["mode"] != "feedback")
    cards = r["reference"]["cards"]
    assert [c["sel"] for c in cards] == list("CDEGHK") and "由老師看" in r["reference"]["note"]


def submit(batch_rubric, answers, judgement):
    b = api.create_batch("虛構班", batch_rubric)
    code = api.import_items(b, [report_item(answers)])[0]["code"]
    return b, code, store.submit_judgement(b, code, judgement)


def by_id(result):
    return {i["id"]: i for i in result["items"]}


def test_blank_question_is_zero_and_done(shipped):
    cheat = {"items": [
        {"id": "res", "checks": [{"id": c, "result": "yes", "evidence": [{"quote": "章魚"}]} for c in "abc"]},
        {"id": "risk", "level": 4, "evidence": [{"quote": "章魚"}]}]}
    answers = [{"qid": "desc", "answer": "章魚的訊息"}, {"qid": "res", "answer": None}]  # risk 整題沒出現
    b, code, res = submit("g5-l05-fri", answers, cheat)
    for qid in ("res", "risk", "tool"):
        row = by_id(res)[qid]
        assert (row["points"], row["status"], row["notes"]) == (0, "完成", ["沒有作答"])
    assert [c["result"] for c in by_id(res)["res"]["checks"]] == ["no"] * 3 and by_id(res)["risk"]["level"] == 0
    assert res["pending"] == ["desc"] and res["total"] == 0
    assert store.work_state(b, code)["pending"] == ["desc"]


@pytest.mark.parametrize("extra", [
    {"qid": "res", "answer": "![圖](a.png)"}, {"qid": "res", "answer": {"x": 1}},
    {"note": "文件裡的圖片沒有讀進來", "image_qid": "res"}])
def test_unread_content_stays_pending(shipped, extra):
    no = {"items": [{"id": "res", "checks": [{"id": c, "result": "no"} for c in "abc"]}]}
    _, _, res = submit("g5-l05-fri", [{"qid": "desc", "answer": "章魚的訊息"}, extra], no)
    assert by_id(res)["res"]["status"] == "待確認" and "res" in res["pending"]


def test_whole_document_or_wrong_rubric_is_not_blank(shipped):
    b = api.create_batch("虛構班", "g5-l05-doc")
    code = api.import_items(b, [{"class_name": CLASS, "seat": SEAT, "name": NAME, "source": "classroom",
                                 "document": "我的查證文件"}])[0]["code"]
    res = store.submit_judgement(b, code, {"items": []})
    assert by_id(res)["doc"]["status"] == "待確認"
    _, _, res = submit("g5-l06-doc2", [{"qid": "doc", "answer": "題號不是這份規準的"}], {"items": []})
    assert by_id(res)["doc2"]["status"] == "待確認"


def test_bad_qid_in_rubric():
    with pytest.raises(AssessorError):
        rubric.validate({"id": "x", "title": "t", "version": 1, "kind": "report",
                         "items": [{"id": "a", "qid": 3, "title": "t", "mode": "feedback", "points": 0}]})
