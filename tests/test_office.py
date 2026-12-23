"""Office 殘留清理。規則部分不需要 Office；強制停止的三種情況要 ASSESSOR_TEST_OFFICE=1 才實跑。"""
import json
import os
import subprocess
import sys
import time

import docx
import pytest
from PIL import Image
from pptx import Presentation

from assessor.adapters import _office


@pytest.fixture
def fake(tmp_path, monkeypatch):
    monkeypatch.setenv("ASSESSOR_DATA", str(tmp_path))
    killed, state = [], {"running": {100}, "created": {100: 5_000}, "window": False}
    monkeypatch.setattr(_office, "_processes", lambda image: state["running"])
    monkeypatch.setattr(_office, "_created", lambda pid: state["created"].get(pid))
    monkeypatch.setattr(_office, "_has_window", lambda pid: state["window"])
    monkeypatch.setattr(_office.subprocess, "run", lambda args, **k: killed.append(int(args[2])))
    (tmp_path / "office_run").mkdir()

    def record(owner=(999, 1), **what):
        data = dict({"image": "WINWORD.EXE", "pid": 100, "created": 5_000, "owner": list(owner)}, **what)
        (tmp_path / "office_run" / "r.json").write_text(json.dumps(data), "ascii")

    return record, state, killed, tmp_path / "office_run" / "r.json"


@pytest.mark.parametrize("change", [
    {"window": True},                  # 有可見視窗
    {"created": {100: 6_000}},         # 啟動時間不符（PID 被別人重用）
    {"running": set()},                # 不是自動化開的
])
def test_mismatch_is_never_touched(fake, change):
    record, state, killed, _ = fake
    record()
    state.update(change)
    _office.cleanup()
    assert killed == []


def test_orphan_is_closed_but_live_owner_is_not(fake):
    record, state, killed, path = fake
    state["created"][999] = 1          # 主人還在
    record()
    _office.cleanup()
    assert killed == [] and path.exists()
    del state["created"][999]
    _office.cleanup()
    assert killed == [100] and not path.exists()


# ---------- 畫面與失敗原因 ----------

@pytest.mark.parametrize("hwnd", [lambda: 1234, 1234])
def test_window_pid_accepts_method_or_number(monkeypatch, hwnd):
    import win32process

    monkeypatch.setattr(win32process, "GetWindowThreadProcessId", lambda h: (1, h + 1))
    app = type("App", (), {})()
    app.HWND = hwnd
    assert _office._window_pid(app) == 1235


def test_window_pid_failure_is_logged_not_raised(tmp_path, monkeypatch):
    monkeypatch.setenv("ASSESSOR_DATA", str(tmp_path))
    assert _office._window_pid(object()) is None
    assert "pid AttributeError" in (tmp_path / "office_errors.log").read_text("utf-8")


def test_error_log_drops_paths_and_names(tmp_path, monkeypatch):
    monkeypatch.setenv("ASSESSOR_DATA", str(tmp_path))
    source = tmp_path / "王測明的簡報.pptx"
    _office.log_error("slides#1", OSError("打不開 '%s'，王測明的簡報.pptx 壞了 C:\\Users\\x\\y.tmp" % source), source)
    text = (tmp_path / "office_errors.log").read_text("utf-8")
    assert "OSError" in text and "王測明" not in text and "Users" not in text and str(tmp_path) not in text


def make_pptx(path, n):
    p = Presentation()
    for i in range(n):
        p.slides.add_slide(p.slide_layouts[1]).shapes.title.text = "第%d張" % i
    p.save(path)
    return path


def assert_slides_rendered(out, n):
    shots = sorted(out.glob("p*.jpg"))
    assert len(shots) == n
    for shot in shots:
        with Image.open(shot) as im:
            assert im.width == 1280 and im.convert("L").getextrema()[0] < 200   # 有字，不是空白


@pytest.mark.skipif(os.environ.get("ASSESSOR_TEST_OFFICE") != "1", reason="要實際開 Office")
@pytest.mark.parametrize("teacher_open", [False, True])
def test_office_really_produces_pages(tmp_path, monkeypatch, teacher_open):
    import pythoncom
    import win32com.client

    monkeypatch.setenv("ASSESSOR_DATA", str(tmp_path / "data"))
    monkeypatch.delenv("ASSESSOR_NO_OFFICE", raising=False)
    teacher = None
    if teacher_open:
        assert not _office._processes("POWERPNT.EXE")
        try:
            win32com.client.GetActiveObject("PowerPoint.Application")
            pytest.skip("PowerPoint 已經開著，不動它")
        except pythoncom.com_error:
            pass
        teacher = win32com.client.Dispatch("PowerPoint.Application")
        teacher.Visible = True
        teacher.Presentations.Add()
    try:
        out = tmp_path / "s"
        out.mkdir()
        assert _office.run("slides", make_pptx(tmp_path / "a.pptx", 3), out, 90)
        assert_slides_rendered(out, 3)
        d = docx.Document()
        d.add_paragraph("章魚有三顆心臟。")
        d.save(tmp_path / "a.docx")
        pages = tmp_path / "w"
        pages.mkdir()
        assert _office.run("word", tmp_path / "a.docx", pages, 90)
        assert (pages / "pages.pdf").read_bytes()[:5] == b"%PDF-"
    finally:
        _office.close()
        if teacher is not None:
            assert teacher.Presentations.Count == 1
            teacher.Presentations(1).Close()
            teacher.Quit()


# ---------- 實際強制停止 ----------

JOB = ("import sys;from pathlib import Path;from assessor.adapters import _office;s=Path(sys.argv[1]);"
       "w=s.parent/'warm';w.mkdir(exist_ok=True)\n"
       "(s.parent/'first').write_text(str(_office.run(sys.argv[2],s,w,120)))\n"
       "o=s.parent/'out';o.mkdir(exist_ok=True)\nfor i in range(20): _office.run(sys.argv[2],s,o,120)")


def office_now():
    return _office._processes("WINWORD.EXE") | _office._processes("POWERPNT.EXE")


def children():
    """轉檔子程序的 PID。"""
    import win32com.client
    rows = win32com.client.GetObject("winmgmts:").ExecQuery(
        "SELECT ProcessId, CommandLine FROM Win32_Process WHERE Name='python.exe'")
    return {int(p.ProcessId) for p in rows if "assessor.adapters._office " in str(p.CommandLine)}


@pytest.mark.skipif(os.environ.get("ASSESSOR_TEST_OFFICE") != "1", reason="要實際開 Office")
@pytest.mark.parametrize("kind", ["word", "slides"])
@pytest.mark.parametrize("case", ["child", "parent", "tree"])
def test_forced_stop_leaves_no_office(tmp_path, monkeypatch, kind, case):
    monkeypatch.setenv("ASSESSOR_DATA", str(tmp_path / "data"))
    monkeypatch.delenv("ASSESSOR_NO_OFFICE", raising=False)
    if kind == "word":
        source = tmp_path / "a.docx"
        d = docx.Document()
        for _ in range(300):
            d.add_paragraph("章魚有三顆心臟。" * 20)
        d.save(source)
    else:
        source = tmp_path / "a.pptx"
        p = Presentation()
        for i in range(60):
            p.slides.add_slide(p.slide_layouts[1]).shapes.title.text = "第%d張" % i
        p.save(source)
    before, others = office_now(), children()
    job = subprocess.Popen([sys.executable, "-B", "-c", JOB, str(source), kind], cwd=str(_office.ROOT))
    try:
        for _ in range(100):
            time.sleep(0.2)
            if office_now() - before:
                break
        opened = office_now() - before
        assert opened
        first = source.parent / "first"
        for _ in range(300):               # 先確認轉檔成功過一次，再中途停掉
            if first.is_file() and first.read_text():
                break
            time.sleep(0.2)
        assert first.read_text() == "True"
        if kind == "slides":
            assert_slides_rendered(source.parent / "warm", 60)
        else:
            assert (source.parent / "warm" / "pages.pdf").stat().st_size > 1000
        time.sleep(0.5)
        if case == "child":
            for pid in children() - others:
                subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True)
            time.sleep(6)
            assert not opened & office_now()
        elif case == "parent":
            job.kill()
            time.sleep(10)
        else:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(job.pid)], capture_output=True)
            time.sleep(2)
            _office.cleanup()          # 下次開始前
            time.sleep(2)
        if case != "child":
            assert not opened & office_now()
    finally:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(job.pid)], capture_output=True)
        time.sleep(1)
        _office.cleanup()
