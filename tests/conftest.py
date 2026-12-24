import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont

from assessor import api, ingest, redact

ROOT = Path(__file__).resolve().parent.parent
FONT = r"C:\Windows\Fonts\msjh.ttc"
NAME, OTHER = "王測明", "林虛擬花"   # 虛構姓名
CLASS, SEAT = "6-20", "40"


def rubric(kind):
    items = [
        {"id": "len", "title": "長度", "mode": "auto", "points": 10,
         "rule": {"metric": "duration" if kind == "video" else "chars", "min": 10}},
        {"id": "chk", "title": "檢核", "mode": "checklist", "points": 30,
         "checks": [{"id": "a", "desc": "甲", "points": 20}, {"id": "b", "desc": "乙", "points": 10}]},
        {"id": "lv", "title": "等級", "mode": "levels", "points": 10, "levels": {str(i): "說明" for i in range(5)}},
        {"id": "fb", "title": "建議", "mode": "feedback", "points": 0},
    ]
    return {"id": "t-" + kind, "title": "虛構規準", "version": 1, "kind": kind, "context": "測試", "items": items}


def judgement(ev):
    return {"items": [
        {"id": "chk", "checks": [{"id": "a", "result": "yes", "evidence": [ev]}, {"id": "b", "result": "no"}]},
        {"id": "lv", "level": 3, "evidence": [ev], "comment": "不錯"},
        {"id": "fb", "comment": "加油"}],
        "feedback": {"praise": "你有寫清楚", "suggestion": "再加一個例子"}}


LOCAL_OCR = str(redact.ocr_python())   # 測試會換掉環境變數，先記住這台電腦真的 OCR 位置


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    rubrics = tmp_path / "rubrics"
    rubrics.mkdir()
    for kind in ("video", "report"):
        (rubrics / f"{kind}.json").write_text(json.dumps(rubric(kind), ensure_ascii=False), "utf-8")
    monkeypatch.setenv("ASSESSOR_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("ASSESSOR_RUBRICS", str(rubrics))
    monkeypatch.setenv("ASSESSOR_CONFIG", str(tmp_path / "config.json"))
    monkeypatch.setenv("ASSESSOR_PLATFORM_CANDIDATES", "")  # 測試絕不可讀到這台電腦真的評分平台
    monkeypatch.setenv("ASSESSOR_OCR_PYTHON", str(tmp_path / "沒有這個.exe"))  # 預設當作沒有 OCR
    ingest.set_transcriber(None)
    return tmp_path


@pytest.fixture
def real_ocr(monkeypatch):
    monkeypatch.setenv("ASSESSOR_OCR_PYTHON", LOCAL_OCR)
    if not redact.ocr_available():
        pytest.skip("本機沒有 OCR 執行環境")


@pytest.fixture
def report_batch():
    b = api.create_batch("虛構六年級班", "t-report")
    api.import_roster(b, [{"class_name": CLASS, "seat": SEAT, "name": NAME},
                          {"class_name": CLASS, "seat": "41", "name": OTHER}])
    return b


def report_item(answer, seat=SEAT, name=NAME):
    return {"class_name": CLASS, "seat": seat, "name": name, "source": "firebase", "source_id": "虛構-1",
            "submitted_at": "2026-12-01T10:00:00", "answers": answer}


ANSWERS = [{"qid": "q1", "prompt": "你查到什麼？", "answer": f"我是{NAME}，我查到章魚有三顆心臟。"},
           {"qid": "q2", "prompt": "來源？", "answer": ["測明找了兩個網站。", "虛擬花幫我看過。"]}]


def make_video(path, lines, seconds_each=5, audio=False, size=(540, 960), metadata="機密標題"):
    """白底、每 seconds_each 秒換一行小字。"""
    ffmpeg = ingest.ffmpeg_path()
    frames = path.parent / (path.stem + "_src")
    frames.mkdir()
    font = ImageFont.truetype(FONT, 30)
    for i, line in enumerate(lines):
        im = Image.new("RGB", size, "white")
        ImageDraw.Draw(im).text((40, size[1] - 150), line, fill="black", font=font)
        im.save(frames / f"{i:02d}.png")
    args = [ffmpeg, "-hide_banner", "-loglevel", "error", "-framerate", f"1/{seconds_each}",
            "-i", str(frames / "%02d.png")]
    if audio:
        args += ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100"]
    args += ["-vf", "fps=30,format=yuv420p", "-t", str(seconds_each * len(lines)), "-c:v", "libx264",
             "-metadata", "title=" + metadata, "-y", str(path)]
    subprocess.run(args, check=True, capture_output=True, timeout=300)
    shutil.rmtree(frames)
    return path
