"""成績計算：和成績系統一致的算法、貼上整批檢查、單一成績覆蓋。虛構資料。

made by 資訊老師黃博胤
"""
import pytest

from assessor import gradebook, roster
from assessor.common import AssessorError


def test_same_formula_as_grade_system():
    # 研究員的算例（比例 40:60）
    final = lambda stages: gradebook.combine(
        *(gradebook._mean([(s[k], 1) for s in stages]) for k in (0, 1)), 40)
    assert final([(80, 90), (90, 70), (85, 85)]) == 83.0
    assert final([(100, 50), (60, None)]) == 62.0
    assert final([(70, None), (80, None)]) == 75.0
    assert final([(80, 71), (81, 72), (81, 72)]) == 75.27
    assert gradebook._round(0.125) == 0.13


def test_entering_scores(tmp_path, monkeypatch):
    monkeypatch.setenv("ASSESSOR_DATA", str(tmp_path))
    roster.edit("502", "1", "虛構甲")
    roster.edit("502", "2", "虛構乙")
    say = lambda op, **kw: gradebook.change(op, "502", "第一次", **kw)
    say("add_quiz", value="平時考一")
    say("add_quiz", value="平時考二")
    say("paste", item="i1", value="1 80\n2 90")
    say("paste", item="i2", value="1\t100")
    row = gradebook.view("502")["rows"][0]
    assert (row["usual"], row["total"], row["final"]) == (90, None, None)  # 比例還沒填，不算
    gradebook.change("ratio", value="40")
    assert gradebook.view("502")["rows"][0]["final"] == 90  # 只有平常，先用平常
    say("score", item="定期", seat="1", value="70")
    row = gradebook.view("502")["rows"][0]
    assert (row["total"], row["final"]) == (78, 78)
    with pytest.raises(AssessorError):
        say("paste", item="定期", value="1 60\n亂打")
    assert gradebook.view("502")["rows"][0]["exam"] == 70
    say("single", seat="1", value="88")
    row = gradebook.view("502")["rows"][0]
    assert (row["computed"], row["final"]) == (78, 88)
    assert "虛構" not in (tmp_path / "學期成績" / "成績冊.json").read_text(encoding="utf-8")
    assert gradebook.to_fill("502", "第一次", "平常") == {"1": 90, "2": 90}
    assert gradebook.to_fill("502", "第一次", "定期") == {"1": 70}
    assert gradebook.to_fill("502", "第一次", "單一成績")["1"] == 88
    with pytest.raises(AssessorError):
        gradebook.to_fill("502", "第一次", "學期成績")


def test_fill_needs_preview_and_passes_context(tmp_path, monkeypatch):
    from assessor import web
    monkeypatch.setenv("ASSESSOR_DATA", str(tmp_path))
    roster.edit("502", "1", "虛構甲")
    gradebook.change("add_quiz", "502", "第一次", value="小考")
    gradebook.change("score", "502", "第一次", item="i1", seat="1", value="80")
    calls = []

    def fill(scores, column, context, overwrite=False, dry_run=False):
        calls.append((scores, column, context, dry_run))
        return {"filled": ["1"], "same": [], "conflict": [], "notInGrid": [], "failed": [], "reminder": "核對後儲存"}

    fake = {"select": lambda cls, stage: {"context": f"{cls} | {stage}", "rows": [{"seat": "1", "平常": ""}]}, "fill": fill}
    monkeypatch.setattr(web, "_need", lambda module, name: fake[name])
    body = {"class_name": "502", "stage": "第一次", "column": "平常"}
    shown = web._esscore_preview(None, body)
    assert shown["rows"] == [{"seat": "1", "old": "", "new": 80}] and calls[-1][3] is True
    done = web._esscore_fill(None, {"column": "平常", "context": shown["context"], "scores": shown["scores"]})
    assert done["filled"] == 1 and calls[-1] == ({"1": 80}, "平常", "502 | 第一次", False)
    with pytest.raises(AssessorError):
        web._esscore_fill(None, {"column": "平常", "context": "x", "scores": {"1": 101}})


def test_hide_names(tmp_path, monkeypatch):
    from assessor import web
    monkeypatch.setenv("ASSESSOR_DATA", str(tmp_path))
    roster.edit("502", "1", "虛構甲")
    web._names_cache[:] = [0.0, []]
    assert web.hide_names({"rows": [{"name": "虛構甲", "t": "虛構甲的作品"}]}) == {
        "rows": [{"name": web.HIDDEN, "t": web.HIDDEN + "的作品"}]}
    web._names_cache[:] = [0.0, []]
    monkeypatch.setenv("ASSESSOR_HIDE_NAMES", "1")
    with pytest.raises(AssessorError):
        web._roster_edit(None, {"class_name": "502", "seat": "1", "name": web.HIDDEN})
