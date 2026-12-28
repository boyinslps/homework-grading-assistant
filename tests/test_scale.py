import json

import openpyxl
import pytest
from docx import Document

from assessor import api, export, ingest, rubric, store
from assessor.common import AssessorError

from conftest import ANSWERS, CLASS, NAME, OTHER, judgement, report_item, rubric as make_rubric

SCALE = {"min": 80, "max": 100}


def scaled(env, scale=SCALE):
    r = dict(make_rubric("report"), id="t-scale", scale=scale)
    (env / "rubrics" / "scale.json").write_text(json.dumps(r, ensure_ascii=False), "utf-8")
    return "t-scale"


@pytest.fixture
def batch(env):
    b = api.create_batch("虛構班", scaled(env))
    api.import_roster(b, [{"class_name": CLASS, "seat": "40", "name": NAME},
                          {"class_name": CLASS, "seat": "41", "name": OTHER}])
    return b


def one(points):
    return {"scale": SCALE, "items": [{"points": points}]}


def test_conversion_boundaries():
    assert rubric.final_score(one(40), 0) == 80 and rubric.final_score(one(40), 40) == 100
    assert [rubric.final_score(one(40), n) for n in (1, 3, 5)] == [81, 82, 83]  # .5 一律進位
    assert rubric.final_score(one(3), 1) == 87 and rubric.final_score(one(3), 2) == 93
    assert rubric.final_score({"items": [{"points": 40}]}, 7) == 7
    assert rubric.final_max(one(40)) == 100 and rubric.final_max({"items": [{"points": 40}]}) == 40


@pytest.mark.parametrize("bad", [{"min": 80}, {"min": 100, "max": 80}, {"min": 80, "max": 80}, {"min": -1, "max": 100},
                                 {"min": 80, "max": 101}, {"min": 80.0, "max": 100}, {"min": True, "max": 100}, [80, 100]])
def test_bad_scale_rejected(bad):
    with pytest.raises(AssessorError):
        rubric.validate(dict(make_rubric("report"), scale=bad))


def row(batch, seat="40"):
    return next(w for w in api.list_works_with_identity(batch) if w["seat"] == seat)


def test_final_none_cases_and_values(batch):
    assert row(batch)["final"] is None and row(batch)["final_max"] == 100          # 沒交
    code = api.import_items(batch, [report_item(ANSWERS)])[0]["code"]
    assert row(batch)["final"] is None and row(batch)["judgement_no"] == 0          # 沒判斷
    store.submit_judgement(batch, code, {"items": [{"id": "lv", "level": "unsure"}]})
    assert row(batch)["final"] is None                                              # 待確認
    res = store.submit_judgement(batch, code, judgement({"segment": "s01"}))
    assert "final" not in res and res["total"] == 38                                # MCP 那邊維持原始分
    state = api.get_judgement(batch, code)["state"]
    assert (state["total"], state["final"], state["final_max"]) == (38, 95, 100)
    assert api.export_data(batch)["rows"][0]["final"] == 95

    with pytest.raises(AssessorError):
        api.confirm_work(batch, code, expected_no=1)
    api.confirm_work(batch, code, expected_no=2)
    api.import_items(batch, [report_item([{"qid": "q1", "prompt": "題", "answer": "改過的內容"}])])
    assert row(batch)["label"] == "需重評" and row(batch)["final"] is None

    for item, points in (("len", 0), ("chk", 0), ("lv", 0)):
        api.set_teacher_score(batch, code, item, points)
    assert row(batch)["final"] is None                                              # 老師填完但仍需重評
    api.confirm_work(batch, code)
    assert row(batch)["final"] == 80


def test_unreadable_has_no_final(batch):
    code = api.import_items(batch, [report_item([{"qid": "q1", "prompt": "題", "answer": ""}])])[0]["code"]
    assert row(batch)["label"] == "讀不到" and row(batch)["final"] is None
    for item in ("len", "chk", "lv"):
        api.set_teacher_score(batch, code, item, 1)
    assert row(batch)["final"] is None


def test_teacher_comment_is_marked(batch):
    code = api.import_items(batch, [report_item(ANSWERS)])[0]["code"]
    store.submit_judgement(batch, code, judgement({"segment": "s01"}))
    sources = lambda: {i["id"]: i["comment_source"] for i in api.get_judgement(batch, code)["state"]["items"]}
    assert sources()["lv"] == "agent"
    api.set_teacher_score(batch, code, "lv", 8)
    assert sources()["lv"] == "agent"
    api.set_teacher_score(batch, code, "lv", 8, "老師寫的")
    assert sources()["lv"] == "teacher"


def test_teacher_total(batch, env, monkeypatch):
    monkeypatch.setenv("ASSESSOR_EXPORT", str(env / "out"))
    first = api.import_items(batch, [report_item(ANSWERS)])[0]["code"]
    second = api.import_items(batch, [report_item(ANSWERS, "41", OTHER)])[0]["code"]
    with pytest.raises(AssessorError):
        api.set_teacher_total(batch, first, 101)

    # 機器人還沒評就先給分、確認；之後機器人仍可評
    api.set_teacher_total(batch, first, 90, f"{NAME}寫得清楚", blind=True)
    api.confirm_work(batch, first)
    assert row(batch)["label"] == "已確認" and row(batch)["final"] == 90
    store.submit_judgement(batch, first, judgement({"segment": "s01"}))       # 95
    assert row(batch)["label"] == "待老師確認" and row(batch)["final"] == 90
    # 有待確認項目也能確認
    store.submit_judgement(batch, second, {"items": [{"id": "lv", "level": "unsure"}]})
    api.set_teacher_total(batch, second, 70)
    api.confirm_work(batch, second)

    result = api.comparison(batch)
    assert [x["code"] for x in result["rows"]] == [second, first]            # 差距大的在前
    assert (result["count"], result["compared"]) == (2, 2)
    one_, two = result["rows"][1], result["rows"][0]
    assert (one_["teacher"], one_["robot"], one_["diff"], one_["blind"]) == (90, 95, -5, True)
    assert two["blind"] is False and result["mean_gap"] == (abs(two["diff"]) + 5) / 2

    safe = json.dumps(api.calibration(batch), ensure_ascii=False)
    assert NAME not in safe and OTHER not in safe and CLASS not in safe
    assert "寫得清楚" in safe and "〔姓名〕" in safe and first in safe and '"checks"' in safe

    api.set_teacher_total(batch, first, 92, "改一下", blind=True)             # 看過之後改分不算沒看就評
    assert row(batch)["teacher_blind"] is False and row(batch)["robot_final"] == 95
    api.confirm_work(batch, first)
    paths = export.export_batch(batch)
    wb = openpyxl.load_workbook(paths["excel"])
    assert [c.value for c in wb["老師與機器人比較"][1]][3:6] == ["老師分數", "機器人分數", "差距"]
    assert wb["老師與機器人比較"].max_row == 3
    header = [c.value for c in wb["總表"][1]]
    assert wb["總表"].cell(2, header.index("分數") + 1).value == 92
    assert "分數　92" in [p.text for p in Document(paths["word"]).paragraphs]

    api.set_teacher_total(batch, first, None)
    assert row(batch)["final"] == 95 and len(store.judgement_history(batch, first)) == 1


def test_list_rubrics(batch):
    assert {"t-scale", "t-report", "t-video"} <= {r["id"] for r in api.list_rubrics()}


def test_export_shows_only_final_in_word(batch, env, monkeypatch):
    monkeypatch.setenv("ASSESSOR_EXPORT", str(env / "out"))
    code = api.import_items(batch, [report_item(ANSWERS)])[0]["code"]
    store.submit_judgement(batch, code, judgement({"segment": "s01"}))
    api.set_teacher_score(batch, code, "lv", 0)
    api.confirm_work(batch, code)
    result = export.export_batch(batch)
    ws = openpyxl.load_workbook(result["excel"])["總表"]
    header = [c.value for c in ws[1]]
    first = dict(zip(header, [c.value for c in ws[2]]))
    assert (first["分數"], first["原始分"], first["原始滿分"]) == (92, 30, 50)
    doc = Document(result["word"])
    assert "分數　92" in [p.text for p in doc.paragraphs]
    table = {r.cells[0].text: r.cells[1].text for r in doc.tables[0].rows}
    assert table == {"項目": "表現", "長度": "做到", "檢核": "部分做到", "等級": "還沒做到"}
    body = "\n".join([p.text for p in doc.paragraphs] + [c for pair in table.items() for c in pair])
    assert "／" not in body and "30" not in body


def test_steps_split_scores_into_three_tiers():
    r = {"scale": {"min": 80, "max": 100, "steps": [[0, 80], [16, 89], [17, 90], [20, 91], [24, 95], [28, 100]]},
         "items": [{"points": 20}, {"points": 8}]}
    assert [rubric.final_score(r, n) for n in (0, 16, 17, 20, 22, 24, 26, 28)] == [80, 89, 90, 91, 93, 95, 98, 100]
    all_ = [rubric.final_score(r, n) for n in range(29)]
    assert all_ == sorted(all_)
    assert rubric.final_score(dict(r, items=[{"points": 14}]), 14) == 100  # 有項目不適用時照比例


@pytest.mark.parametrize("steps", [[[0, 80]], [[0, 80], [0, 100]], [[0, 90], [38, 80]], [[1, 80], [38, 100]], [[0, 80], [5, 100]], "x"])
def test_bad_steps_rejected(steps):
    with pytest.raises(AssessorError):
        rubric.validate(dict(make_rubric("report"), scale=dict(SCALE, steps=steps)))
