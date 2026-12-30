"""擬稿、確認、修改、指定、自動項目。"""
import json
import subprocess

import pytest

from assessor import api, rubric, rubric_store, scoring, store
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
    assert {"general", "general-slides", "general-scratch"} <= set(all_)
    assert all_["g5-l05-fri-v4"][0]["match"] and not all_["g5-l05-fri"][0].get("match")
    for rid in ("g5-l05-doc", "g5-l05-fri", "g5-l06-doc2", "g5-video"):
        r, path = all_[rid]
        old = subprocess.run(["git", "show", "HEAD:rubrics/" + path.name], cwd=ROOT, capture_output=True, check=True)
        assert rubric.digest(r) == rubric.digest(json.loads(old.stdout.decode("utf-8-sig"))), rid
    assert not any(all_[x][0].get("match") for x in ("general", "general-slides", "general-scratch"))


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
    assert not state["stale"] and state["final"] is not None  # 只拿掉項目：不必重評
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


# ---------- 現成標準要分得出高低 ----------

PKG = {"text": [{"at": "s01", "text": "內容內容"}]}


def final(rid, content=4, idea=4, topic=True, no=()):
    """照老師會怎麼判斷算換算分。no：沒做到的 (項目, 檢核點)。"""
    from assessor import scoring
    r = rubric.load(rid)
    ev = [{"segment": "s01"}]
    items = []
    for i in r["items"]:
        if i["mode"] == "levels":
            items.append({"id": i["id"], "level": {"content": content, "clear": 0 if content == 0 and topic else 4}.get(i["id"], idea), "evidence": ev})
        elif i["mode"] == "checklist":
            items.append({"id": i["id"], "checks": [
                {"id": c["id"], "evidence": ev,
                 "result": "no" if (i["id"], c["id"]) in no or (i["id"] == "topic" and not topic) else "yes"}
                for c in i["checks"]]})
    res = scoring.score(r, PKG, {"items": items})
    assert not res["pending"]
    return rubric.final_score(r, res["total"]), [i["ask"] for i in res["items"] if i.get("ask")]


@pytest.mark.parametrize("rid", ["general", "general-slides", "general-scratch"])
def test_generic_rubrics_separate_quality(monkeypatch, rid):
    monkeypatch.delenv("ASSESSOR_RUBRICS")
    blank_no = {"general": (), "general-slides": (("layout", "a"), ("layout", "b")),
                "general-scratch": (("runs", "a"), ("play", "a"))}[rid]
    full, asks = final(rid)
    assert 96 <= full <= 100 and not asks
    for missing in (final(rid, content=2, idea=0), final(rid, content=2, idea=2)):
        assert 90 <= missing[0] <= 95
    thin_no = (("play", "a"),) if rid == "general-scratch" else ()
    assert 83 <= final(rid, content=1, idea=0, no=thin_no)[0] <= 89
    score, asks = final(rid, content=0, idea=0, no=blank_no)
    assert 80 <= score <= 84 and asks == ["幾乎是空白的"]
    score, asks = final(rid, content=0, idea=0, topic=False, no=blank_no)
    assert score <= 85 and "看起來離題了" in asks
    assert not any(i["mode"] == "auto" for i in rubric.load(rid)["items"])


def test_ask_needs_decision_but_has_score_and_can_be_confirmed(monkeypatch):
    monkeypatch.delenv("ASSESSOR_RUBRICS")
    b = store.create_batch("示範", "general")
    code = api.import_items(b, [report_item(ANSWERS)])[0]["code"]
    ev = [{"segment": "s01"}]
    store.submit_judgement(b, code, {"items": [
        {"id": "topic", "checks": [{"id": "a", "result": "no"}]}, {"id": "content", "level": 2, "evidence": ev},
        {"id": "idea", "level": 2, "evidence": ev}, {"id": "clear", "level": 4, "evidence": ev}]})
    st = store.work_state(b, code)
    assert (st["label"], st["final"], [a["id"] for a in st["ask"]], st["pending"]) == ("有待確認", 91, ["topic"], ["topic"])
    api.confirm_work(b, code)
    st = store.work_state(b, code)
    assert (st["label"], st["final"], st["ask"], st["pending"]) == ("已確認", 91, [], [])
    api.confirm_work(b, code, False)
    api.set_teacher_score(b, code, "topic", 4)
    st = store.work_state(b, code)
    assert st["ask"] == [] and st["final"] == 93 and st["label"] == "待老師確認"


def test_revise_keeps_untouched_judgements_and_teacher_scores():
    b = store.create_batch("示範班作業")
    code = api.import_items(b, [report_item(ANSWERS)])[0]["code"]
    rid = rubric_store.draft("示範", "any", [{"name": "甲", "points": 10, "look": ["一"]},
                                           {"name": "乙", "points": 6, "look": ["二"], "ask": True}], match=[])["id"]
    assert rubric.load(rid)["match"] == []
    rubric_store.assign(b, rid)
    ev = [{"segment": "s01"}]
    jia, yi = rubric.load(rid)["items"][:2]

    def answer(item):
        return {"id": item["id"], "checks": [{"id": item["checks"][0]["id"], "result": "yes", "evidence": ev}]}

    store.submit_judgement(b, code, {"items": [answer(jia), answer(yi)], "feedback": {"praise": "讚"}})
    api.set_teacher_score(b, code, jia["id"], 7)
    new = rubric_store.revise(rid, remove=["乙"], add=[{"name": "有沒有操作說明"}])["id"]
    r = rubric.load(new)
    assert r["items"][0] == jia and r["context"] == rubric.load(rid)["context"] and r["match"] == []
    added = r["items"][1]
    assert (added["title"], added["points"]) == ("有沒有操作說明", 6)  # 沿用被換掉的配分
    rubric_store.assign(b, new)
    state = store.work_state(b, code)
    assert state["redo"] == [added["id"]] and state["label"] == "需重評"
    assert [(i["points"], i["status"]) for i in state["items"][:1]] == [(7, "完成")]
    store.submit_judgement(b, code, {"items": [answer(added)]})
    state = store.work_state(b, code)
    assert [i["points"] for i in state["items"][:2]] == [7, 6] and not state["pending"] and state["praise"] == "讚"


def test_layout_item_skipped_when_pages_not_rendered(monkeypatch):
    monkeypatch.delenv("ASSESSOR_RUBRICS")
    r = rubric.load("general-slides")
    pkg = {"problems": ["沒看到版面（這台電腦轉不出投影片畫面），只看文字和簡報裡的圖片"]}
    used, skipped = store.applicable(r, pkg)
    assert skipped == {"layout", "clear"} and rubric.max_score(used) == rubric.max_score(r) - 14 == 38
    assert store.applicable(r, {"problems": []})[1] == set()


def _final(r, content, idea, read=4, topic=4, extra=None):
    """extra：各種類專用項目拿到幾分；沒給就是全拿（離題、空白的情況另外給 0）。"""
    own = sum(i["points"] for i in r["items"] if i["id"] in ("layout", "runs", "play"))
    total = topic + scoring.level_points(24, content) + scoring.level_points(10, idea) \
        + scoring.level_points(10, read) + (own if extra is None else extra)
    return rubric.final_score(r, total)


@pytest.mark.parametrize("rid", ["general", "general-slides", "general-scratch"])
def test_generic_scores_stay_spread(monkeypatch, rid):
    monkeypatch.delenv("ASSESSOR_RUBRICS")
    r = rubric.load(rid)
    assert _final(r, 4, 4) == 100
    assert 80 <= _final(r, 0, 0, 0, extra=0) <= 83                 # 只有標題
    assert 86 <= _final(r, 1, 0, extra=4 if rid != "general" else 0) <= 89   # 一兩句、清楚
    assert 80 <= _final(r, 0, 0, topic=0, extra=0) <= 85           # 離題但看得清楚
    assert 87 <= _final(r, 3, 0, 0, extra=2 if rid != "general" else 0) <= 91  # 少一塊、字被蓋住
    assert all("沒有指定主題" in rubric.load(x)["items"][0]["checks"][0]["desc"]
               for x in ("general", "general-slides", "general-scratch"))


def test_removing_an_item_refits_the_steps(env):
    rid = rubric_store.draft("分段", "report", [{"name": "甲", "points": 20}, {"name": "乙", "points": 4},
                                              {"name": "丙", "points": 4}])["id"]
    path = env / "rubrics" / (rid + ".json")
    r = json.loads(path.read_text("utf-8"))
    r["scale"]["steps"] = [[0, 80], [20, 93], [24, 96], [28, 100]]
    path.write_text(json.dumps(r, ensure_ascii=False), "utf-8")
    items = [i for i in rubric_store.view(rid)["items"] if i["title"] != "丙"]
    assert rubric_store.update(rid, {"items": items})["changed"] is True
    assert rubric.load(rid)["scale"]["steps"] == [[0, 80], [17, 93], [21, 96], [24, 100]]
