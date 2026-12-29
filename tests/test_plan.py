"""作業表：存、讀、刪，以及 Claude 讀得到。made by 資訊老師黃博胤"""
import pytest

from assessor import plan, rubric, web
from assessor.common import AssessorError


def test_plan_roundtrip(tmp_path, monkeypatch):
    from assessor import mcp_server
    monkeypatch.setenv("ASSESSOR_DATA", str(tmp_path))
    rid = next(iter(rubric.available()))
    plan.save("5", "海報", rid)
    plan.save("5", "海報", rid)
    assert [r["title"] for r in plan.rows("5")] == ["海報"] and plan.rows("4") == []
    view = web.plan_view("5")
    assert view["rows"][0]["planned"] and view["rows"][0]["classes"] == []
    assert "海報" in mcp_server.homework_plan("5")
    with pytest.raises(AssessorError):
        plan.save("9", "海報", rid)
    with pytest.raises(AssessorError):
        plan.save("5", "海報", "no-such-rubric")
    plan.save("5", "海報", remove=True)
    assert plan.rows() == []
