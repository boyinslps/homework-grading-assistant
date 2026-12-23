"""作品轉作品包：影片（ffmpeg，沒有 ffprobe）與文字報告。本模組不讀對照表，姓名由呼叫者傳入。"""
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw

from . import redact, store
from .common import AssessorError, work_dir, write_bytes

DEFAULT_FFMPEG = r"C:\Users\Roki\tools\ffmpeg\bin\ffmpeg.exe"
MAX_FRAMES = 24
LONG_SIDE = 768
SCENE_THRESHOLD = 0.02   # 白底換字幕的 scene 分數只有 0.02～0.05
MERGE_WINDOW = 0.5       # 同一次切換常連續觸發兩次
FILL_GAP = 4.0           # 段落長於這個秒數就再補點
MAX_DURATION = 1800
NOT_CHECKED = "畫面姓名未檢查"
WAITING = "等本機頁面做畫面姓名塗抹"
NO_VIDEO = "尚未取得影片檔"

_transcriber = None


def set_transcriber(func):
    """逐字稿外掛：func(影片路徑: Path) -> [{"start":秒,"end":秒,"text":str}]。預設沒有。"""
    global _transcriber
    _transcriber = func


# ---------- ffmpeg ----------

def ffmpeg_path() -> str:
    p = os.environ.get("ASSESSOR_FFMPEG") or DEFAULT_FFMPEG
    if not Path(p).is_file():
        p = shutil.which("ffmpeg")
    if not p:
        raise AssessorError("找不到 ffmpeg，請設定 ASSESSOR_FFMPEG")
    return p


def _ffmpeg(args, check=True) -> str:
    """回傳 stderr 文字。輸入只准讀本機檔（不讓播放清單之類的假影片去抓網路或別的協定）。"""
    try:
        p = subprocess.run([ffmpeg_path(), "-hide_banner", "-nostdin", "-protocol_whitelist", "file", *args],
                           capture_output=True, timeout=900)
    except (OSError, subprocess.SubprocessError):
        raise AssessorError("影片處理失敗") from None
    err = p.stderr.decode("utf-8", "replace")
    if check and p.returncode != 0:
        raise AssessorError("影片處理失敗，檔案可能損壞")
    return err


def is_mp4(path: Path) -> bool:
    with open(path, "rb") as f:
        return f.read(12)[4:8] == b"ftyp"


def probe(path: Path) -> dict:
    out = _ffmpeg(["-i", str(path)], check=False)
    d = re.search(r"Duration:\s*(\d+):(\d+):(\d+(\.\d+)?)", out)
    v = re.search(r"Stream #.*?Video:.*?,\s*(\d{2,5})x(\d{2,5})", out)
    if not d or not v:
        raise AssessorError("讀不到影片的長度或畫面")
    w, h = int(v.group(1)), int(v.group(2))
    rot = re.search(r"rotation of (-?\d+)", out)
    if rot and abs(int(rot.group(1))) % 180 == 90:
        w, h = h, w
    return {"duration": round(int(d.group(1)) * 3600 + int(d.group(2)) * 60 + float(d.group(3)), 2),
            "width": w, "height": h, "has_audio": bool(re.search(r"Stream #.*?Audio:", out))}


def scene_cuts(path: Path) -> list[float]:
    out = _ffmpeg(["-i", str(path), "-map", "0:v:0", "-vf",
                   "select='gt(scene,%s)',showinfo" % SCENE_THRESHOLD, "-f", "null", "-"])
    cuts = []
    for t in sorted(float(x) for x in re.findall(r"pts_time:\s*([0-9.]+)", out)):
        if not cuts or t - cuts[-1] >= MERGE_WINDOW:
            cuts.append(round(t, 2))
    return cuts


def pick_times(duration: float, cuts: list[float], limit: int = MAX_FRAMES) -> list[float]:
    """每段（兩個切換點之間）取中點避開轉場；長段再等分補點。"""
    edges = [0.0] + [c for c in cuts if MERGE_WINDOW <= c <= duration - MERGE_WINDOW] + [duration]
    spans = [(a, b) for a, b in zip(edges, edges[1:]) if b > a]
    parts = [max(1, math.ceil((b - a) / FILL_GAP - 1e-6)) for a, b in spans]
    while sum(parts) > limit and max(parts) > 1:
        i = max(range(len(parts)), key=lambda k: (spans[k][1] - spans[k][0]) / parts[k] if parts[k] > 1 else -1)
        parts[i] -= 1
    times = []
    for (a, b), n in zip(spans, parts):
        step = (b - a) / n
        times += [round(a + step * (k + 0.5), 2) for k in range(n)]
    if len(times) > limit:  # 切換太多：平均挑
        times = [times[int((k + 0.5) * len(times) / limit)] for k in range(limit)]
    return times


def volume(path: Path, duration: float) -> tuple:
    out = _ffmpeg(["-i", str(path), "-map", "0:a:0", "-af", "volumedetect,silencedetect=noise=-35dB:d=0.5",
                   "-f", "null", "-"])
    m = re.search(r"mean_volume:\s*(-?[0-9.]+) dB", out)
    silent = sum(float(x) for x in re.findall(r"silence_duration:\s*([0-9.]+)", out))
    ratio = round(min(1.0, silent / duration), 2) if duration else None
    return (float(m.group(1)) if m else None), ratio


def _grab(video: Path, t: float, dest: Path):
    _ffmpeg(["-ss", "%.2f" % t, "-i", str(video), "-map", "0:v:0", "-frames:v", "1", "-vf",
             "scale='if(gt(iw,ih),min(%d,iw),-2)':'if(gt(iw,ih),-2,min(%d,ih))'" % (LONG_SIDE, LONG_SIDE),
             "-map_metadata", "-1", "-q:v", "3", "-y", str(dest)])
    if not dest.is_file():
        raise AssessorError("抽影格失敗")


# ---------- 影片 ----------

def new_package(code: str, kind: str, source: dict | None = None) -> dict:
    return {"code": code, "kind": kind, "status": "pending", "problems": [NO_VIDEO] if kind == "video" else [],
            "text": [], "transcript": None, "frames": [], "frames_state": "none",
            "metrics": {}, "content_id": None, "source": source}


def ingest_video(batch: str, code: str, src: Path) -> dict:
    """轉成作品包。影格先放 raw_frames/，塗抹（redact_frames）之前 MCP 一張都拿不到。"""
    src = Path(src)
    with store.work_lock(batch, code) as d:
        old = store.load_package(batch, code)
        pkg = new_package(code, "video", old.get("source"))
        for name in ("raw_frames", "frames"):
            shutil.rmtree(d / name, ignore_errors=True)
        (d / "sheet.jpg").unlink(missing_ok=True)
        (d / "source.mp4").unlink(missing_ok=True)
        try:
            _build_video(d, src, pkg)
        except AssessorError as e:
            pkg.update(status="unreadable", problems=[str(e)], frames=[], metrics={})
            shutil.rmtree(d / "raw_frames", ignore_errors=True)
        store.save_package(batch, code, pkg)
    return pkg


def _build_video(d: Path, src: Path, pkg: dict):
    if not src.is_file() or not is_mp4(src):
        raise AssessorError("檔案不是 MP4 影片")
    clean = d / "source.mp4"
    # 去中繼資料：只留影像與聲音軌
    _ffmpeg(["-f", "mov", "-i", str(src), "-map", "0:v:0", "-map", "0:a:0?", "-map_metadata", "-1",
             "-map_chapters", "-1", "-c", "copy", "-fflags", "+bitexact", "-y", str(clean)])
    info = probe(clean)
    if info["duration"] <= 0 or info["duration"] > MAX_DURATION:
        raise AssessorError("影片長度不在可處理範圍")
    cuts = scene_cuts(clean)
    problems = []
    mean, silence, transcript = None, None, None
    if info["has_audio"]:
        mean, silence = volume(clean, info["duration"])
        if _transcriber is None:
            problems.append("沒有安裝語音轉文字，聲音內容沒有檢查（沒有逐字稿）")
        else:
            try:
                transcript = [{"start": float(s["start"]), "end": float(s["end"]), "text": str(s["text"])}
                              for s in _transcriber(clean)]
            except Exception:  # noqa: BLE001  外掛錯誤訊息可能含路徑
                problems.append("語音轉文字失敗，沒有逐字稿")
    (d / "raw_frames").mkdir()
    frames = []
    for t in pick_times(info["duration"], cuts):
        fid = "f%02d" % (len(frames) + 1)
        try:
            _grab(clean, t, d / "raw_frames" / (fid + ".jpg"))
        except AssessorError:
            if t < info["duration"] - 1:
                raise
            continue
        frames.append({"id": fid, "time": t, "file": "frames/%s.jpg" % fid})
    if not frames:
        raise AssessorError("抽不到任何畫面")
    with open(clean, "rb") as f:
        pkg["content_id"] = hashlib.file_digest(f, "sha256").hexdigest()
    pkg.update(status="pending", problems=problems + [WAITING], frames=frames, frames_state="waiting",
               transcript=transcript,
               metrics={"duration": info["duration"], "width": info["width"], "height": info["height"],
                        "has_audio": info["has_audio"], "mean_volume_db": mean, "silence_ratio": silence,
                        "scene_count": len(cuts) + 1, "page_count": None})


def _sheet(d: Path, frames: list[dict]):
    cell_w, cell_h, label, cols = 240, 320, 22, 4
    sheet = Image.new("RGB", (cell_w * cols, (cell_h + label) * math.ceil(len(frames) / cols)), (251, 241, 222))
    draw = ImageDraw.Draw(sheet)
    for i, fr in enumerate(frames):
        x, y = i % cols * cell_w, i // cols * (cell_h + label)
        with Image.open(d / fr["file"]) as im:
            im = im.convert("RGB")
            im.thumbnail((cell_w - 4, cell_h - 4))
            sheet.paste(im, (x + (cell_w - im.width) // 2, y + label))
        t = fr["time"]
        draw.text((x + 6, y + 5), "%s  %d:%04.1f" % (fr["id"], t // 60, t % 60), fill=(30, 41, 59))
    sheet.save(d / "sheet.jpg", quality=85)


def _finish_frames(batch, code, d, pkg, state, status, problem=None):
    pkg["problems"] = [p for p in pkg["problems"] if p not in (WAITING, NOT_CHECKED)] + ([problem] if problem else [])
    pkg.update(frames_state=state, status=status)
    store.save_package(batch, code, pkg)


def redact_frames(batch: str, code: str, names, extra=()) -> dict:
    """本機頁面呼叫：OCR 塗掉畫面上的姓名，並遮逐字稿。OCR 不可用就擋住影格。"""
    with store.work_lock(batch, code) as d:
        pkg = store.load_package(batch, code)
        if pkg["kind"] != "video" or not pkg.get("frames"):
            return pkg
        if pkg.get("transcript"):
            for s in pkg["transcript"]:
                s["text"] = redact.mask(s["text"], names, extra)
        shutil.rmtree(d / "frames", ignore_errors=True)
        (d / "sheet.jpg").unlink(missing_ok=True)
        (d / "frames").mkdir()
        pairs = [(d / "raw_frames" / (f["id"] + ".jpg"), d / f["file"]) for f in pkg["frames"]]
        if redact.redact_images(pairs, names) is None:
            shutil.rmtree(d / "frames", ignore_errors=True)
            _finish_frames(batch, code, d, pkg, "unchecked", "needs_review", NOT_CHECKED)
        else:
            _sheet(d, pkg["frames"])
            _finish_frames(batch, code, d, pkg, "redacted", "ready")
    return pkg


def release_frames(batch: str, code: str) -> dict:
    """老師在本機頁面逐件看過原始影格後放行。"""
    with store.work_lock(batch, code) as d:
        pkg = store.load_package(batch, code)
        if pkg.get("frames_state") != "unchecked":
            raise AssessorError("這件作品沒有待放行的影格")
        shutil.rmtree(d / "frames", ignore_errors=True)
        (d / "frames").mkdir()
        for f in pkg["frames"]:
            write_bytes(d / f["file"], (d / "raw_frames" / (f["id"] + ".jpg")).read_bytes())
        _sheet(d, pkg["frames"])
        _finish_frames(batch, code, d, pkg, "released", "ready")
    return pkg


# ---------- 文字報告 ----------

_DATA_URI = re.compile(r"data:image/[\w.+-]+;base64,[A-Za-z0-9+/=\s]+")
_MD_IMAGE = re.compile(r"!\[[^\]]*\]\([^)]*\)|<img\b[^>]*>", re.I)
_IMAGE_URL = re.compile(r"https?://\S+\.(png|jpe?g|gif|webp|bmp)(\?\S*)?|https?://firebasestorage\.googleapis\.com/\S+", re.I)


def _strip_images(s: str) -> tuple[str, int]:
    total = 0
    for pat in (_MD_IMAGE, _DATA_URI, _IMAGE_URL):
        s, n = pat.subn("", s)
        total += n
    return s.strip(), total


def build_text(code: str, names, extra=(), answers=None, document=None) -> dict:
    """answers=[{qid, prompt|stem|question, answer:str|list}]，另可放 {note, image_qid?} 系統註記；document=str 或
    {"paragraphs":[str|{text, heading}], "text":str, "images":張數}。回傳作品包（已遮蔽）。
    answers 來源的作品包帶 qids（問過的題號）、unread_qids（有內容沒讀到的題號）、qids_unclear（分不清題目）。"""
    segments, images, problems = [], 0, []
    qids, unread, unclear = [], set(), False

    def clean(v):
        return redact.mask(str(v), names, extra)

    def add(value, **more):
        nonlocal images
        for line in re.split(r"\r?\n", str(value)):
            line, n = _strip_images(line)
            images += n
            if line:
                sid = "s%02d" % (len(segments) + 1)
                segments.append({"at": sid, "text": clean(line), **more})

    if answers is not None:
        for i, a in enumerate(answers, 1):
            if not isinstance(a, dict):
                problems.append("有一題的資料格式讀不懂")
                unclear = True
                continue
            if a.get("note") and "answer" not in a:
                problems.append(clean(a["note"]))
                if a.get("image_qid"):
                    unread.add(clean(a["image_qid"]))
                continue
            qid = clean(a.get("qid") or "q%d" % i)
            prompt = clean(_strip_images(str(a.get("prompt") or a.get("stem") or a.get("question") or ""))[0])
            value = a.get("answer")
            before, img_before = len(segments), images
            qids.append(qid)
            for v in value if isinstance(value, list) else [value]:
                if isinstance(v, dict):
                    problems.append("題目 %s 有讀不懂的作答格式" % qid)
                    unread.add(qid)
                elif v is not None:
                    add(v, qid=qid, prompt=prompt)
            if images > img_before:
                unread.add(qid)
            if len(segments) == before and images == img_before:
                problems.append("題目 %s 沒有作答內容" % qid)
    else:
        doc = {"text": document} if isinstance(document, str) else (document or {})
        paragraphs = doc.get("paragraphs")
        if paragraphs is None:
            paragraphs = [doc.get("text") or ""]
        for p in paragraphs:
            if isinstance(p, dict):
                more = {"heading": p["heading"]} if isinstance(p.get("heading"), int) else {}
                add(p.get("text") or "", **more)
            else:
                add(p)
        extra_images = doc.get("images") or 0
        images += len(extra_images) if isinstance(extra_images, list) else int(extra_images)
    if images:
        problems.append("有 %d 張圖片沒有讀，只記張數" % images)
    pkg = new_package(code, "text")
    if answers is not None:
        pkg.update(qids=qids, unread_qids=sorted(unread), qids_unclear=unclear)
    if not segments:
        problems.append("抽不到任何文字")
    pkg.update(status="ready" if segments else "unreadable", text=segments, problems=problems,
               metrics={"segments": len(segments), "chars": sum(len(re.sub(r"\s", "", s["text"])) for s in segments),
                        "images": images, "page_count": None, "duration": None})
    return pkg
