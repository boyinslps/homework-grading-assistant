import subprocess

import pytest
from PIL import Image

from assessor import api, ingest, store
from assessor.common import AssessorError

from conftest import CLASS, NAME, SEAT, judgement, make_video

SEVEN = ["章魚的秘密", "你知道嗎", "章魚有心臟", "而且有三顆", "兩顆送到鰓", "一顆送全身", "很神奇吧"]


def add(tmp_path, lines=SEVEN, **kw):
    b = api.create_batch("甲", "t-video")
    video = make_video(tmp_path / f"{NAME}的作品.mp4", lines, **kw)
    return b, api.add_work_file(b, CLASS, SEAT, video, NAME)


def test_every_subtitle_line_gets_a_frame_without_audio(tmp_path):
    b, code = add(tmp_path)
    pkg = store.load_package(b, code)
    m = pkg["metrics"]
    assert m["has_audio"] is False and m["mean_volume_db"] is None and m["silence_ratio"] is None
    assert pkg["status"] == "needs_review" and pkg["transcript"] is None
    assert not any("音" in p for p in pkg["problems"])  # 沒有音軌是正常情況
    times = [f["time"] for f in pkg["frames"]]
    assert len(times) <= 24 and all(any(i * 5 < t < i * 5 + 5 for t in times) for i in range(7)), times
    info = subprocess.run([ingest.ffmpeg_path(), "-i", str(store.work_dir(b, code) / "source.mp4")],
                          capture_output=True).stderr.decode("utf-8", "replace")
    assert "機密標題" not in info


def test_audio_metrics_and_transcriber(tmp_path):
    ingest.set_transcriber(lambda p: [{"start": 0, "end": 1, "text": f"大家好我是{NAME}"}])
    b, code = add(tmp_path, SEVEN[:3], audio=True)
    pkg = store.load_package(b, code)
    assert pkg["metrics"]["has_audio"] and isinstance(pkg["metrics"]["mean_volume_db"], float)
    assert pkg["transcript"][0]["text"] == "大家好我是〔姓名〕"


def test_pick_times():
    assert len(ingest.pick_times(35.3, [5.0, 10.0, 15.0, 20.0, 25.0, 30.0])) >= 7
    many = ingest.pick_times(200, [i * 2 for i in range(1, 100)])
    assert len(many) == 24 and many[-1] > 190
    assert len(ingest.pick_times(120, [])) == 24


def test_broken_file_is_unreadable(tmp_path):
    bad = tmp_path / "x.mp4"
    bad.write_bytes(b"\0\0\0\x18ftypisom" + b"junk" * 50)
    b = api.create_batch("甲", "t-video")
    code = api.add_work_file(b, CLASS, SEAT, bad, NAME)
    pkg = store.load_package(b, code)
    assert pkg["status"] == "unreadable" and pkg["metrics"] == {}
    with pytest.raises(AssessorError):
        store.submit_judgement(b, code, judgement({"frame": "f01"}))


def test_release_frames_then_grade(tmp_path):
    b, code = add(tmp_path, SEVEN[:3])
    with pytest.raises(AssessorError):
        store.submit_judgement(b, code, judgement({"frame": "f01"}))
    api.release_frames(b, code)
    res = store.submit_judgement(b, code, judgement({"frame": "f01", "time": "0:03"}))
    assert res["pending"] == [] and res["total"] == 38
    res = store.submit_judgement(b, code, judgement({"frame": "f99"}))
    assert res["pending"] == ["chk", "lv"]
    res = store.submit_judgement(b, code, judgement({"time": "1:00"}))
    assert res["pending"] == ["chk", "lv"]


def test_real_ocr_paints_name(tmp_path, real_ocr):
    b, code = add(tmp_path, ["作者 王測明", "章魚有三顆心臟"])
    pkg = store.load_package(b, code)
    assert pkg["frames_state"] == "redacted" and pkg["status"] == "ready"
    paths = api.media_paths(b, code)
    dark = {}
    for (fid, t, p) in paths["frames"]:
        with Image.open(p) as im:
            im = im.convert("L")
            w, h = im.size
            band = im.crop((0, int(h * 0.82), w, int(h * 0.92)))
            hist = band.histogram()
            dark[t] = sum(hist[20:70]) / (band.width * band.height)
    first = [v for t, v in dark.items() if t < 5]
    second = [v for t, v in dark.items() if t > 5]
    assert min(first) > 0.05 and max(second) < 0.05, dark
