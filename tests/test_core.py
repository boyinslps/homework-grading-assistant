import json
import subprocess
import sys
import threading

import pytest

from assessor import api, redact, rubric, scoring, store
from assessor.common import AssessorError, data_root
from assessor.identity import new_work_code

from conftest import ANSWERS, CLASS, NAME, OTHER, ROOT, SEAT, judgement, report_item


def test_codes_are_random_and_not_reused():
    codes = [new_work_code() for _ in range(60)]
    assert len(set(codes)) == 60
    assert not any(SEAT in c and len(set(codes)) < 60 for c in codes)
    b1 = api.create_batch("甲", "t-report")
    b2 = api.create_batch("乙", "t-report")
    a = api.import_items(b1, [report_item(ANSWERS)])[0]["code"]
    b = api.import_items(b2, [report_item(ANSWERS)])[0]["code"]
    assert a != b  # 同一座號、不同批次，代號不同（不由座號推算）


def test_mapping_is_encrypted_on_disk(report_batch):
    api.import_items(report_batch, [report_item(ANSWERS)])
    raw = (data_root() / report_batch / "對照.bin").read_bytes()
    for needle in (NAME, CLASS, "虛構-1"):
        assert needle.encode() not in raw
    assert any(r["name"] == NAME and r["has_work"] for r in api.list_works_with_identity(report_batch))


def test_names_masked_in_stored_work(report_batch):
    code = api.import_items(report_batch, [report_item(ANSWERS)])[0]["code"]
    text = json.dumps(store.load_package(report_batch, code), ensure_ascii=False)
    for needle in (NAME, "測明", OTHER, "虛擬花"):
        assert needle not in text
    assert "〔姓名〕" in text


def test_mask_variants():
    m = lambda s: redact.mask(s, ["王測明", "李華", "Amy Chen"], ["6-20-40"])
    assert m("王 測 明和測明") == "〔姓名〕和〔姓名〕"
    assert m("李華說華麗") == "〔姓名〕說華麗"  # 單字的名不換
    assert "Amy" not in m("I am amy chen, Amy!")
    assert m("六年20班 40號") == "〔班級〕"
    assert m("12月3號") == "12月3號"
    assert "6-20-40" not in m("代號6-20-40")
    assert m(m("王測明")) == "〔姓名〕"


def test_later_roster_remasks_existing_work():
    b = api.create_batch("甲", "t-report")
    code = api.import_items(b, [report_item([{"qid": "q", "answer": f"{OTHER}說得對"}])])[0]["code"]
    assert OTHER in store.load_package(b, code)["text"][0]["text"]
    api.import_roster(b, [{"class_name": CLASS, "seat": "41", "name": OTHER}])
    assert OTHER not in store.load_package(b, code)["text"][0]["text"]


def test_text_package_shape(report_batch):
    res = api.import_items(report_batch, [report_item(ANSWERS + [{"qid": "q3", "prompt": "圖", "answer": "![x](a.png)"},
                                                              {"qid": "q4", "prompt": "空", "answer": ""}])])[0]
    pkg = store.load_package(report_batch, res["code"])
    assert [s["at"] for s in pkg["text"]] == ["s01", "s02", "s03"]
    assert [s["qid"] for s in pkg["text"]] == ["q1", "q2", "q2"]
    assert pkg["metrics"]["images"] == 1
    assert any("圖片" in p for p in res["problems"]) and any("q4" in p for p in res["problems"])
    doc = {"class_name": CLASS, "seat": "41", "name": OTHER, "source": "classroom",
           "document": {"paragraphs": [{"text": "大標題", "heading": 1}, "第一段", "第二段"], "images": 2}}
    code = api.import_items(report_batch, [doc])[0]["code"]
    pkg = store.load_package(report_batch, code)
    assert [s["text"] for s in pkg["text"]] == ["大標題", "第一段", "第二段"]
    assert pkg["text"][0]["heading"] == 1 and pkg["metrics"]["images"] == 2


def test_empty_work_is_unreadable_and_not_scored(report_batch):
    res = api.import_items(report_batch, [report_item([{"qid": "q1", "answer": ""}])])[0]
    assert res["status"] == "unreadable"
    with pytest.raises(AssessorError):
        store.submit_judgement(report_batch, res["code"], judgement({"segment": "s01"}))


@pytest.mark.parametrize("evidence", [
    {"quote": "章魚有九顆心臟"}, {"quote": "你查到什麼"}, {"segment": "s99"}, {"frame": "f01"},
    {"time": "0:05"}, {"page": 1}, {"segment": "s02", "quote": "章魚"}, {"quote": "章"}, {}, {"other": 1},
])
def test_fake_evidence_is_blocked(report_batch, evidence):
    code = api.import_items(report_batch, [report_item(ANSWERS)])[0]["code"]
    res = store.submit_judgement(report_batch, code, judgement(evidence))
    assert set(res["pending"]) == {"chk", "lv"}
    assert res["total"] == 10  # 只剩 auto 的長度分


def test_real_evidence_and_agent_scores_ignored(report_batch):
    code = api.import_items(report_batch, [report_item(ANSWERS)])[0]["code"]
    j = judgement({"segment": "s01", "quote": "三顆心臟"})
    j["total"] = 999
    for it in j["items"]:
        it["score"] = it["points"] = 999
    j["items"].append({"id": "len", "points": 0, "level": 4})
    res = store.submit_judgement(report_batch, code, j)
    assert res["pending"] == [] and res["total"] == 10 + 20 + 8  # levels 10*3/4=7.5 進位
    j = judgement({"quote": "三顆心臟"})
    j["items"].append({"id": "nope"})
    with pytest.raises(AssessorError):
        store.submit_judgement(report_batch, code, j)


def test_unsure_is_pending_not_zero(report_batch):
    code = api.import_items(report_batch, [report_item(ANSWERS)])[0]["code"]
    res = store.submit_judgement(report_batch, code, {"items": [{"id": "lv", "level": "unsure"}]})
    lv = next(i for i in res["items"] if i["id"] == "lv")
    assert lv["points"] is None and lv["status"] == "待確認"


def test_teacher_score_wins_and_survives_reimport_and_rubric_change(report_batch, env):
    ev = {"quote": "三顆心臟"}
    code = api.import_items(report_batch, [report_item(ANSWERS)])[0]["code"]
    store.submit_judgement(report_batch, code, judgement(ev))
    api.set_teacher_score(report_batch, code, "lv", 2, "老師評語")
    store.submit_judgement(report_batch, code, judgement(ev))
    st = store.work_state(report_batch, code)
    lv = next(i for i in st["items"] if i["id"] == "lv")
    assert (lv["points"], lv["source"], lv["comment"]) == (2, "teacher", "老師評語")
    api.confirm_work(report_batch, code)
    assert store.work_state(report_batch, code)["label"] == "已確認"
    with pytest.raises(AssessorError):
        store.submit_judgement(report_batch, code, judgement(ev))
    # 同一人、內容沒變 → 狀態不動
    assert api.import_items(report_batch, [report_item(ANSWERS)])[0] | {"problems": []} == \
        {"code": code, "change": "unchanged", "status": "ready", "problems": []}
    assert store.work_state(report_batch, code)["confirmed"]
    # 內容變了 → 同代號、需重評、老師分數保留
    res = api.import_items(report_batch, [report_item(ANSWERS + [{"qid": "q9", "answer": "補充"}])])[0]
    assert res["code"] == code and res["change"] == "updated"
    st = store.work_state(report_batch, code)
    assert st["label"] == "需重評" and not st["confirmed"]
    assert next(i for i in st["items"] if i["id"] == "lv")["points"] == 2
    with pytest.raises(AssessorError):
        api.confirm_work(report_batch, code)
    store.submit_judgement(report_batch, code, judgement(ev))
    assert not store.work_state(report_batch, code)["stale"]
    path = env / "rubrics" / "report.json"
    r = json.loads(path.read_text("utf-8"))
    r["version"] = 2
    path.write_text(json.dumps(r), "utf-8")
    assert not store.work_state(report_batch, code)["stale"]  # 項目沒變就不必重評
    r["context"] = "改了判斷依據"
    path.write_text(json.dumps(r), "utf-8")
    st = store.work_state(report_batch, code)
    assert st["label"] == "需重評"
    assert next(i for i in st["items"] if i["id"] == "lv")["points"] == 2


def test_export_data(report_batch):
    code = api.import_items(report_batch, [report_item(ANSWERS)])[0]["code"]
    store.submit_judgement(report_batch, code, judgement({"quote": "三顆心臟"}))
    api.set_teacher_feedback(report_batch, code, praise="很棒")
    api.confirm_work(report_batch, code)
    data = api.export_data(report_batch)
    row, absent = sorted(data["rows"], key=lambda r: int(r["seat"]))
    assert (row["name"], row["total"], row["confirmed"], row["praise"]) == (NAME, 38, True, "很棒")
    assert row["suggestion"] == "再加一個例子"
    assert absent["label"] == "未繳" and absent["total"] is None


def test_concurrent_submissions_keep_full_history(report_batch):
    code = api.import_items(report_batch, [report_item(ANSWERS)])[0]["code"]
    errors = []

    def run():
        try:
            store.submit_judgement(report_batch, code, judgement({"quote": "三顆心臟"}))
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=run) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not errors
    assert [h["no"] for h in store.judgement_history(report_batch, code)] == list(range(1, 9))


def test_bad_ids_cannot_escape():
    for bad in ("..", "B-../../x", "C:\\", ""):
        with pytest.raises(AssessorError):
            store.get_batch(bad)


def test_shipped_video_rubric_is_valid(monkeypatch):
    monkeypatch.delenv("ASSESSOR_RUBRICS")
    r = rubric.load("g5-video")
    assert r["draft"] is True and rubric.max_score(r) == 100


def test_mcp_process_never_imports_identity_read():
    script = ("import sys, json\n"
              "from assessor import mcp_server\n"
              "[mcp_server.build(r) for r in ('fetch','grade')]\n"
              "mcp_server.list_batches()\n"
              "print(json.dumps(sorted(m for m in sys.modules if m.startswith('assessor'))))\n")
    out = subprocess.run([sys.executable, "-c", script], cwd=ROOT, capture_output=True, text=True, check=True)
    mods = json.loads(out.stdout)
    assert "assessor.mcp_server" in mods
    assert not {"assessor.identity_read", "assessor.api", "assessor.identity_write", "assessor.dpapi"} & set(mods)
