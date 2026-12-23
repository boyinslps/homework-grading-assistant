"""工作程序：過濾輸出、標準輸出只有一行；open_teacher_page、send_to_platform。"""
import json
import subprocess
import sys
import types

import pytest

from assessor import api, job, mcp_server
from assessor.common import ROOT, AssessorError

from conftest import ANSWERS, NAME, report_item


def test_scrub():
    assert job.scrub(r"讀不到 D:\收件匣\a") == job.HIDDEN
    assert job.scrub("認不出是誰：阿明的作業.docx") == job.HIDDEN
    assert job.scrub("12 號沒交") == "某號沒交" and job.scrub("50712 重複") == "某號 重複"
    assert NAME not in job.scrub(NAME + "的檔案空白", [NAME])
    assert job.scrub("502 班有 3 件讀不到") == "502 班有 3 件讀不到"


@pytest.fixture
def finder(monkeypatch, report_batch):
    api.import_items(report_batch, [report_item(ANSWERS)])
    fake = types.ModuleType("assessor.finder")
    fake.sources = lambda: [{"id": "folder", "name": "指定資料夾", "ready": True, "hint": r"放到 C:\x\y"}]
    fake.assignments = lambda query="", source=None, refresh=False: [
        {"key": "k%d" % i, "source": "folder", "title": "查證報告", "classes": ["502"], "count": 1, "updated": None,
         "secret": NAME} for i in range(7)]
    fake.prepare = lambda key, class_name=None, rubric_id=None: {
        "batch": report_batch, "title": "查證報告", "class_name": class_name, "works": 1, "ready": 1, "to_fetch": 0,
        "unreadable": 0, "not_submitted": 1, "unmatched": 1, "rubric": None, "remaining": 0,
        "notes": [NAME + " 的檔案是空的", "認不出：x.docx", "3 號沒交"], "names": [NAME]}
    monkeypatch.setitem(sys.modules, "assessor.finder", fake)
    monkeypatch.setattr("assessor.finder", fake, raising=False)
    return report_batch


def test_outputs_are_filtered(finder):
    found = job.run("find", {"query": "x"})["result"]
    assert len(found["assignments"]) == 5 and found["more"] == 2 and found["sources"][0]["hint"] == job.HIDDEN
    made = job.run("prepare", {"key": "k0", "class_name": "502"})["result"]
    assert made["notes"] == ["〔姓名〕 的檔案是空的", job.HIDDEN, "某號沒交"]
    assert NAME not in json.dumps([found, made], ensure_ascii=False)
    assert job.run("prepare", {"key": "k0"})["ok"] and job.run("missing", {"batch": finder})["result"]["not_submitted"] == 1


def test_error_is_generic(finder):
    assert job.run("process", {"batch": "../x"})["ok"] is False
    assert job.run("prepare", {}) == {"ok": False, "error": "內部錯誤"}


def test_subprocess_prints_one_ascii_line(report_batch):
    p = subprocess.run([sys.executable, "-m", "assessor.job", "missing"], cwd=ROOT, capture_output=True,
                       input=json.dumps({"batch": report_batch}).encode(), timeout=50)
    assert p.stdout.count(b"\n") == 1 and json.loads(p.stdout.decode("ascii")) == {"ok": True, "result": {"not_submitted": 2}}


def test_open_teacher_page_starts_once_and_links_batch(monkeypatch, report_batch):
    started = []
    monkeypatch.setenv("ASSESSOR_NO_BROWSER", "1")
    monkeypatch.setattr(mcp_server, "_listening", lambda port: bool(started))
    monkeypatch.setattr(mcp_server, "_start_web", started.append)
    for _ in range(2):
        out = json.loads(mcp_server.open_teacher_page(report_batch))
    assert started == [8795] and out["url"] == "http://127.0.0.1:8795/#/" + report_batch


def test_send_needs_confirmation(report_batch):
    api.import_items(report_batch, [report_item(ANSWERS)])
    with pytest.raises(AssessorError):
        mcp_server.send_to_platform(report_batch)


def test_long_job_returns_pending_then_result(monkeypatch):
    import time
    calls = []

    def slow(action, payload, box):
        calls.append(1)
        time.sleep(0.4)
        box["reply"] = {"ok": True, "result": {"x": 1}}

    monkeypatch.setattr(mcp_server, "_run_job", slow)
    monkeypatch.setattr(mcp_server, "JOB_WAIT", 0.1)
    assert mcp_server._job("find", query="a") is None
    monkeypatch.setattr(mcp_server, "JOB_WAIT", 5)
    assert mcp_server._job("find", query="a") == {"x": 1} and len(calls) == 1


def test_send_output_has_no_identity_or_path(monkeypatch, report_batch):
    from assessor import export
    monkeypatch.setattr(export, "to_platform", lambda b: {
        "count": 2, "skipped": [{"who": "6-20 班 40 號", "reason": "沒有對應的學習單"}], "file": b + ".json"})
    out = job.run("send", {"batch": report_batch})["result"]
    assert out == {"count": 2, "skipped": 1, "skipped_reasons": ["沒有對應的學習單"]}


def test_page_estimate_matches_official_score():
    from assessor import scoring, web
    levels = {str(i): "說明" for i in range(5)}
    for points in range(0, 21):
        r = {"items": [{"id": "lv", "title": "t", "mode": "levels", "points": points, "levels": levels}]}
        state = {"items": [{"id": "lv", "title": "t", "status": scoring.PENDING, "points": None}],
                 "pending": ["lv"], "ask": [], "total": 0, "stale": False}
        web.decide_info(r, state, {})
        for level, option in zip((4, 3, 2, 1, 0), state["items"][0]["decide"]["questions"][0]["options"]):
            pkg = {"text": [{"at": "s01", "text": "內容"}]}
            judged = {"items": [{"id": "lv", "level": level, "evidence": [{"segment": "s01"}]}]}
            assert scoring.score(r, pkg, judged)["total"] == option["points"]
