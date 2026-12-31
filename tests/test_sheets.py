"""學習單底稿與打勾自評。"""
import json

import pytest

from assessor import sheets

TITLE = "寫短影片｜測試（999）"


@pytest.fixture
def sheet(tmp_path, monkeypatch):
    monkeypatch.setattr(sheets, "data_root", lambda: tmp_path)
    (tmp_path / "題目底稿").mkdir()
    (tmp_path / "題目底稿" / "a.json").write_text(json.dumps({
        "titles": ["寫短影片"], "self": ["back"], "css": "", "cards": [{"qids": ["core"], "html": "<p>核心訊息</p>"}]}), "utf-8")
    (tmp_path / "題目底稿" / "_清單.json").write_text("{}", "utf-8")


def package(**answers):
    return {"qids": list(answers), "problems": ["題目 back 沒有作答內容", "題目 core 沒有作答內容"],
            "text": [{"qid": q, "at": q, "text": t} for q, t in answers.items() if t]}


def test_sheet_found_by_title(sheet):
    assert sheets.for_title(TITLE)["cards"][0]["qids"] == ["core"]
    assert sheets.for_title("別的作業") is None


def test_self_checks_are_dropped_without_touching_the_original(sheet):
    pkg = package(core="貓會散熱", chk="我寫好了", back="拿回來了")
    kept = sheets.drop_self_checks(pkg, TITLE)
    assert [s["qid"] for s in kept["text"]] == ["core"] and kept["qids"] == ["core"]
    assert kept["problems"] == ["題目 core 沒有作答內容"]
    assert len(pkg["text"]) == 3
    assert [s["qid"] for s in sheets.drop_self_checks(pkg, "別的作業")["text"]] == ["core", "back"]


def test_only_ticks_counts_as_blank(sheet):
    assert sheets.only_self_checks(package(core="", chk="我寫好了"), TITLE)
    assert not sheets.only_self_checks(package(core="貓會散熱", chk="我寫好了"), TITLE)
    assert not sheets.only_self_checks(package(core=""), TITLE)  # 沒有自評題的照原本規則
