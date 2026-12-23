"""擬稿、確認、修改、指定、自動項目。"""
import json
import subprocess

import pytest

from assessor import api, rubric, rubric_store, store
from assessor.common import ROOT, AssessorError

from conftest import ANSWERS, report_item

SIMPLE = [{"name": "內容", "points": 10, "look": ["有寫出例子", "有自己的想法"]},
          {"name": "字數", "points": 5, "auto": {"metric": "字數", "min": 5}}]


def test_draft_is_simple_lenient_and_usable():
    made = rubric_store.draft("示範作業", "any", SIMPLE)
    r = rubric.load(made["id"])
    assert (r["status"], r["draft"], r["match"], r["scale"]) == ("draft", True, ["示範作業"], {"min": 80, "max": 100})
    assert "從寬" in r["context"] and [i["mode"] for i in r["items"]] == ["checklist", "auto", "feedback"]
    assert r["items"][1]["rule"] == {"metric": "chars", "min": 5}
    assert [c["points"] for c in r["items"][0]["checks"]] == [5, 5]
    text = rubric_store.plain(made["id"])
    assert "還沒確認" in text and "有寫出例子" in text and "至少 5" in text and "c" + "heck" not in text


def test_draft_scales_small_points_and_rejects_unknown_metric():
    made = rubric_store.draft("小分數", "any", [{"name": "a", "points": 1, "look": ["x", "y"]}])
    assert made["problems"] and rubric.load(made["id"])["items"][0]["points"] == 10
    with pytest.raises(AssessorError) as e:
        rubric_store.draft("錯", "any", [{"name": "a", "points": 1, "auto": {"metric": "沒有這個", "min": 1}}])
    assert "chars" in str(e.value)
    with pytest.raises(AssessorError):
        rubric_store.draft("錯", "不存在的種類", SIMPLE)


def test_approve_and_matching_fields_keep_hash():
    rid = rubric_store.draft("示範", "any", SIMPLE)["id"]
    before = rubric.digest(rubric.load(rid))
    rubric_store.approve(rid)
    assert rubric.load(rid)["draft"] is False and rubric.digest(rubric.load(rid)) == before
    assert rubric_store.update(rid, {"match": ["甲"], "assignment_ids": ["乙"]})["changed"] is False
    assert rubric_store.update(rid, {"items": rubric_store.view(rid)["items"]})["changed"] is False


def test_approving_legacy_draft_keeps_hash(env):
    old = dict(json.loads((env / "rubrics" / "report.json").read_text("utf-8")), id="legacy", draft=True)
    (env / "rubrics" / "legacy.json").write_text(json.dumps(old, ensure_ascii=False), "utf-8")
    rubric_store.approve("legacy")
    assert rubric.load("legacy")["draft"] is False and rubric.digest(rubric.load("legacy")) == rubric.digest(old)


def test_shipped_rubrics_hash_unchanged_and_generic_valid(monkeypatch):
    monkeypatch.delenv("ASSESSOR_RUBRICS")
    all_ = rubric.available()
    assert {"general-text", "general-slides", "general-image"} <= set(all_)
    for rid in ("g5-l05-doc", "g5-l05-fri", "g5-l06-doc2", "g5-video"):
        r, path = all_[rid]
        old = subprocess.run(["git", "show", "HEAD:rubrics/" + path.name], cwd=ROOT, capture_output=True, check=True)
        assert rubric.digest(r) == rubric.digest(json.loads(old.stdout.decode("utf-8-sig"))), rid
        assert r["match"]
    assert any(i["mode"] == "auto" for i in all_["general-slides"][0]["items"])
    assert not any(all_[x][0].get("match") for x in ("general-text", "general-slides", "general-image"))


def test_batch_without_rubric_then_assign_edit_and_restale():
    b = store.create_batch("示範班作業")
    code = api.import_items(b, [report_item(ANSWERS)])[0]["code"]
    assert api.list_works_with_identity(b)[0]["label"] == "待評" and api.export_data(b)["rubric"]["id"] is None
    with pytest.raises(AssessorError):
        store.submit_judgement(b, code, {"items": []})
    with pytest.raises(AssessorError):
        api.confirm_work(b, code)

    rid = rubric_store.draft("示範", "any", [{"name": "甲", "points": 10, "look": ["一"]},
                                           {"name": "乙", "points": 10, "look": ["二"]}])["id"]
    rubric_store.assign(b, rid)
    first, second = rubric_store.view(rid)["items"][:2]
    ev = [{"segment": "s01"}]
    r = rubric.load(rid)
    store.submit_judgement(b, code, {"items": [
        {"id": i["id"], "checks": [{"id": i["checks"][0]["id"], "result": "yes", "evidence": ev}]}
        for i in r["items"][:2]]})
    api.set_teacher_score(b, code, first["id"], 7)

    assert rubric_store.update(rid, {"items": [first]})["changed"] is True
    state = store.work_state(b, code)
    assert state["label"] == "需重評" and state["stale"]
    assert [(i["id"], i["points"], i["source"]) for i in state["items"]] == [(first["id"], 7, "teacher")]
    added = rubric_store.update(rid, {"items": [first, {"title": "丙", "points": 5, "look": ["三"]}]})
    assert added["changed"] and rubric_store.view(rid)["items"][1]["id"] != second["id"]


def test_assign_checks_media_type():
    video = store.create_batch("影片", None, "video")
    docs = store.create_batch("文件", None, "pages")
    rubric_store.assign(docs, "t-report")          # report 與 pages 相容
    rubric_store.assign(video, "t-video")
    with pytest.raises(AssessorError):
        rubric_store.assign(video, "t-report")
    with pytest.raises(AssessorError):
        rubric_store.assign(docs, "t-video")


def test_scoring_segment_by_name_and_shared_at():
    from assessor import scoring
    pkg = {"text": [{"id": "s01", "at": "貓咪", "text": "當綠旗被點擊"}, {"id": "s02", "at": "貓咪", "text": "移動十步"}]}
    for ev in ({"segment": "s01"}, {"segment": "貓咪"}, {"segment": "貓咪", "quote": "移動十步"}, {"quote": "綠旗"}):
        assert scoring.check_one(ev, pkg) is None, ev
    assert scoring.check_one({"segment": "s09"}, pkg)


def test_auto_equals_bool():
    from assessor import scoring
    r = {"items": [{"id": "a", "title": "t", "mode": "auto", "points": 5, "rule": {"metric": "uses_loop", "equals": True}}]}
    assert scoring.score(r, {"metrics": {"uses_loop": True}}, {})["total"] == 5
    assert scoring.score(r, {"metrics": {"uses_loop": False}}, {})["total"] == 0
