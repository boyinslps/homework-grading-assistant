"""缺漏核對：踩過的每一個坑各一條。虛構資料，不連任何服務。

made by 資訊老師黃博胤
"""
from assessor import api, coverage, holdout, roster, store

SCRIPT = "1.（開頭）你知道嗎？\n2.（主體）章魚有三顆心臟。\n3.（行動呼籲）分享出去！"


def work(**kw):
    return {"judged": True, "text": "", "lines_short": False, "source_short": False, **kw}


def test_every_seat_is_accounted_for():
    """沒交的也要列；Classroom 有、名單沒有的座號不可以默默消失。"""
    got = coverage.classify(listed={1, 2, 3}, accounts={1, 4}, works={1: work()}, saved={2: {"script": SCRIPT}})
    assert got == {"已評": [1], "沒交・學習單有台詞（可以補）": [2], "沒交・也沒有台詞": [3, 4], "名單沒有這個座號": [4]}


def test_blank_and_partial_work_can_be_filled():
    saved = {"script": SCRIPT, "src": "https://example.test"}
    got = coverage.classify({1, 2}, set(), {1: work(judged=False), 2: work(lines_short=True, text="第1句：\n第2句：")},
                            {1: saved, 2: saved})
    assert got["空白・學習單有台詞（可以補）"] == [1] and got["已評・學習單比較完整（可以補）"] == [2]
    assert coverage.richer(work(source_short=True, text="來源網址：x"), saved) == []


def test_empty_template_and_none_are_not_content():
    assert coverage.count_lines("第 1 句（①開頭）：\n關鍵字：\n第 2 句（②主體）：") == 0
    assert coverage.count_lines(SCRIPT) == 3
    assert coverage.count_lines("1.（開頭）99999999\n2.（主體）uuuuuuuu") == 0
    assert coverage._script_in({"scriptAll": None, "src": "None", "s1": ""}) == ("", "")
    assert coverage._script_in(['{"scriptAll": "1.（開頭）哈囉", "src": "u"}']) == ("1.（開頭）哈囉", "u")


def test_saves_are_matched_by_fields_not_by_document_name(monkeypatch):
    """六年級上 g5 的課：要用欄位裡的年級班級座號認人。"""
    row = {"worksheetId": "g5-L10", "grade": 6, "className": 10, "studentId": 19, "text": SCRIPT}
    monkeypatch.setattr(coverage, "_query", lambda name, fields: [row] if name == "studentWork" else [])
    assert ("610", 19) in coverage.saved_scripts(coverage.SAVED_LESSONS["g5-script-doc"])


def test_hold_and_restore_seats(tmp_path, monkeypatch):
    """暫時移出：名單和缺交列都拿掉，有作品的不准移，放得回來。"""
    monkeypatch.setenv("ASSESSOR_DATA", str(tmp_path))
    roster.edit("502", "1", "虛構甲")
    roster.edit("502", "2", "虛構乙")
    batch = store.create_batch("虛構作業", None)
    codes = api.register_people(batch, [{"class_name": "502", "seat": "1", "name": "虛構甲"}],
                                [{"class_name": "502", "seat": "2", "name": "虛構乙"}])[0]
    holdout.hold(["502:2"])
    assert holdout.held() == {("502", 2)} and roster.load()["502"] == {"1": "虛構甲"}
    assert [p["seat"] for p in api._mapping(batch)["people"].values()] == ["1"]
    assert coverage.classify({1}, set(), {}, {}, {2})["暫時移出"] == [2]
    holdout.restore()
    assert holdout.held() == set() and roster.load()["502"]["2"] == "虛構乙"
    assert sorted(p["seat"] for p in api._mapping(batch)["people"].values()) == ["1", "2"]
    assert codes[0] in api._mapping(batch)["people"]
