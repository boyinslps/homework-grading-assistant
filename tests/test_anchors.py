"""成績錨點：老師標的標準作品，AI 評分先參考。"""
import json

import pytest

from assessor import anchors, api, mcp_server, rubric, rubric_store, store, web
from assessor.common import AssessorError

from conftest import ANSWERS, CLASS, NAME, OTHER, judgement, report_item, rubric as make_rubric

SEATS = [("40", NAME), ("41", OTHER), ("42", "虛構丙"), ("43", "虛構丁")]


@pytest.fixture
def works(env):
    r = dict(make_rubric("report"), id="t-anchor", scale={"min": 80, "max": 100})
    (env / "rubrics" / "anchor.json").write_text(json.dumps(r, ensure_ascii=False), "utf-8")
    b = api.create_batch("台詞文件（虛構一）", "t-anchor")
    api.import_roster(b, [{"class_name": CLASS, "seat": s, "name": n} for s, n in SEATS])
    codes = [i["code"] for i in api.import_items(b, [report_item(ANSWERS, s, n) for s, n in SEATS])]
    return b, codes


def grade(b, code, **extra):
    store.submit_judgement(b, code, {**judgement({"segment": "s01"}), **extra})
    return store.work_state(b, code)


def test_needs_a_score_and_keeps_confirmation(works):
    b, (a, *_) = works
    with pytest.raises(AssessorError, match="先給分"):
        anchors.set_anchor(b, a, True)
    api.set_teacher_total(b, a, 88)
    api.confirm_work(b, a)
    anchors.set_anchor(b, a, True)
    st = store.work_state(b, a)
    assert st["anchor"] and st["confirmed"] and st["final"] == 88
    assert [w["anchor"] for w in api.list_works_with_identity(b) if w["code"] == a] == [True]
    anchors.set_anchor(b, a, False)
    assert not store.work_state(b, a)["anchor"] and anchors.find(b) == []


def test_scores_follow_anchors(works):
    b, (high, low, x, y) = works
    api.set_teacher_total(b, high, 96)
    api.set_teacher_total(b, low, 85)
    for c in (high, low):
        anchors.set_anchor(b, c, True)
    assert [a["score"] for a in anchors.find(b)] == [96, 85]
    st = grade(b, x, similar_to=low)
    assert st["final"] == 85 and st["anchored"]
    assert grade(b, x, better_than=high)["final"] >= 97
    assert 86 <= grade(b, x, better_than=low, worse_than=high)["final"] <= 95
    free = grade(b, x)
    assert not free["anchored"]
    with pytest.raises(AssessorError, match="錨點"):
        grade(b, x, similar_to=y)
    with pytest.raises(AssessorError):
        grade(b, x, better_than=high, worse_than=low)


def test_teacher_edit_wins_over_anchor(works):
    b, (a, x, *_) = works
    api.set_teacher_total(b, a, 81)
    anchors.set_anchor(b, a, True)
    st = grade(b, x, similar_to=a)
    item = next(i for i in st["items"] if i["max"])
    api.set_teacher_score(b, x, item["id"], item["max"])
    st = store.work_state(b, x)
    assert not st["anchored"] and st["final"] == rubric.final_score(store.batch_rubric(b), st["total"])


def test_many_anchors_same_score_and_other_classes(works):
    b, (a, c, *_) = works
    for code in (a, c):
        api.set_teacher_total(b, code, 100)
        anchors.set_anchor(b, code, True)
    other = api.create_batch("台詞文件（虛構二）", "t-anchor")
    unrelated = api.create_batch("別的作業（虛構二）", "t-anchor")
    assert {x["code"] for x in anchors.find(other)} == {a, c}
    assert anchors.find(unrelated) == []


def test_agent_sees_anchor_and_is_told_to_fix_the_standard(works):
    b, (a, x, *_) = works
    grade(b, a)
    st = store.work_state(b, a)
    api.set_teacher_total(b, a, 83)
    anchors.set_anchor(b, a, True)
    head = json.dumps(mcp_server._anchors(b), ensure_ascii=False)
    assert a in head and "similar_to" in head and "標準要先改" in head and NAME not in head and "虛構一" not in head
    first = str(mcp_server.next_works(b, 1)[0])
    assert "錨點" in first and NAME not in first
    full = rubric.max_score(store.batch_rubric(b))
    if 0 < st["total"] < full:
        made = json.loads(mcp_server.draft_rubric(batch=b, steps=[[st["total"], 83]]))
        assert made["rubric_id"].startswith("u-") and anchors.by_rubric(b, a) == 83


def test_steps_do_not_ask_for_regrading(works):
    b, (a, *_) = works
    grade(b, a)
    made = rubric_store.revise("t-anchor", steps=[[1, 90]])
    rubric_store.assign(b, made["id"])
    assert not store.work_state(b, a)["stale"]
    assert store.batch_rubric(b)["scale"]["steps"][1] == [1, 90]
    with pytest.raises(AssessorError):
        rubric_store.revise("t-anchor", steps=[5])


def test_route(works):
    b, (a, *_) = works
    api.set_teacher_total(b, a, 90)
    web._anchor(None, {"batch": b, "code": a, "on": True})
    assert web.work_view(b, a)["state"]["anchor"]
    assert next(w for w in web.batch_view(b)["works"] if w["code"] == a)["anchor"]
