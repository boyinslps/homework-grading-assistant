"""作品轉作品包：影片（ffmpeg，沒有 ffprobe）與文字報告。本模組不讀對照表，姓名由呼叫者傳入。"""
import math
import os
import re
import shutil
import subprocess
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageOps

from . import redact, store
from .common import AssessorError, write_bytes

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
    from .adapters import _build

    src = Path(src)
    if not src.is_file():
        raise AssessorError("找不到檔案")
    return _build.build(batch, code, [src], adapter_id="video")


def analyze_video(src: Path, clean: Path, shots: Path):
    """回傳 ([(秒, 影格檔)], metrics, problems, transcript)；clean 是去掉中繼資料的 mp4。"""
    if not src.is_file() or not is_mp4(src):
        raise AssessorError("檔案不是 MP4 影片")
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
    shots.mkdir(parents=True, exist_ok=True)
    frames = []
    for t in pick_times(info["duration"], cuts):
        dest = shots / ("f%02d.jpg" % (len(frames) + 1))
        try:
            _grab(clean, t, dest)
        except AssessorError:
            if t < info["duration"] - 1:
                raise
            continue
        frames.append((t, dest))
    if not frames:
        raise AssessorError("抽不到任何畫面")
    metrics = {"duration": info["duration"], "width": info["width"], "height": info["height"],
               "has_audio": info["has_audio"], "mean_volume_db": mean, "silence_ratio": silence,
               "scene_count": len(cuts) + 1, "page_count": None}
    return frames, metrics, problems, transcript


SHEET_WIDTH = 1536
THUMB = (480, 300)
HERO = "開始畫面"      # Scratch 的開始畫面在總覽圖放大、也當縮圖


def _font(size: int = 20):
    try:
        return ImageFont.truetype(r"C:\Windows\Fonts\msjh.ttc", size)
    except OSError:
        return ImageFont.load_default(size)


def _caption(frame: dict) -> str:
    t = frame.get("time")
    note = "%d:%04.1f" % (t // 60, t % 60) if t is not None else "p%d" % frame["page"] if frame.get("page") else ""
    return ("%s  %s" % (frame["id"], note)).strip()


def _grid(items, cols: int, cell_w: int, cell_h: int) -> Image.Image:
    """items=[(圖, 說明)]；不到一整列就把畫布收窄，不留整欄空白。"""
    label = 30
    cols = max(1, min(cols, len(items)))
    canvas = Image.new("RGB", (cell_w * cols, (cell_h + label) * math.ceil(len(items) / cols)), (251, 241, 222))
    draw, font = ImageDraw.Draw(canvas), _font()
    for i, (image, text) in enumerate(items):
        x, y = i % cols * cell_w, i // cols * (cell_h + label)
        fitted = ImageOps.contain(image, (cell_w - 6, cell_h - 4))
        canvas.paste(fitted, (x + (cell_w - fitted.width) // 2, y + label + (cell_h - 4 - fitted.height) // 2))
        draw.text((x + 6, y + 3), text, fill=(30, 41, 59), font=font)
    return canvas


def _plain_sheet(items) -> Image.Image:
    n = len(items)
    ratios = sorted(im.width / im.height for im, _ in items)
    aspect = min(2.2, max(0.45, ratios[n // 2]))
    if aspect < 0.8 and n > 4:
        cols = min(n, 6)
    else:
        cols = {1: 1, 2: 2, 3: 3, 4: 2}.get(n) or (3 if n <= 9 else 4)
    cell_w = min(960, SHEET_WIDTH // cols)
    cell_h = round(cell_w / aspect)
    if cell_h > 960:
        cell_h, cell_w = 960, round(960 * aspect)
    return _grid(items, cols, cell_w, cell_h)


def _trim(image: Image.Image) -> Image.Image:
    """切掉四周單色的留白（Scratch 的圖外圍常有一圈空白）。"""
    flat = Image.new("RGB", image.size, image.getpixel((0, 0)))
    box = ImageChops.difference(image, flat).point(lambda v: 255 if v > 8 else 0).getbbox()
    if not box:
        return image
    pad = 8
    return image.crop((max(0, box[0] - pad), max(0, box[1] - pad),
                       min(image.width, box[2] + pad), min(image.height, box[3] + pad)))


def _sheet(d: Path, frames: list[dict]):
    items = []
    for fr in frames:
        with Image.open(d / fr["file"]) as im:
            items.append((im.convert("RGB"), _caption(fr), HERO in str(fr.get("label", ""))))
    heroes = [(_trim(im), text) for im, text, hero in items if hero]
    rest = [(im, text) for im, text, hero in items if not hero]
    if heroes and rest:   # 開始畫面放大，背景與造型縮小並排在下面
        cols = min(2, len(heroes))
        top = _grid(heroes, cols, SHEET_WIDTH // cols if cols == 2 else 960, 576 if cols == 2 else 720)
        bottom = _plain_sheet([(_trim(im), text) for im, text in rest])
        sheet = Image.new("RGB", (max(top.width, bottom.width), top.height + bottom.height), (251, 241, 222))
        sheet.paste(top, ((sheet.width - top.width) // 2, 0))
        sheet.paste(bottom, ((sheet.width - bottom.width) // 2, top.height))
    else:
        sheet = _plain_sheet(heroes or [(im, text) for im, text, _ in items])
    sheet.save(d / "sheet.jpg", quality=85)


def _thumb(d: Path, pkg: dict):
    """作品牆的縮圖（用塗好姓名的圖）。影片取中間那張，Scratch 取開始畫面，其他取第一張。"""
    frames = pkg.get("frames") or []
    if not frames:
        return
    chosen = next((f for f in frames if HERO in str(f.get("label", ""))),
                  frames[len(frames) // 2] if pkg.get("kind") == "video" else frames[0])
    with Image.open(d / chosen["file"]) as im:
        im = im.convert("RGB")
        if HERO in str(chosen.get("label", "")):
            im = _trim(im)
        if pkg.get("kind") == "pages" and im.height > im.width:   # 直式文件取上半部
            im = im.crop((0, 0, im.width, round(im.width * THUMB[1] / THUMB[0])))
        ImageOps.pad(im, THUMB, color=(242, 242, 247)).save(d / "thumb.jpg", quality=85)
    pkg["thumb"] = "thumb.jpg"


def _finish_frames(batch, code, d, pkg, state, status, problem=None):
    pkg["problems"] = [p for p in pkg["problems"] if p not in (WAITING, NOT_CHECKED)] + ([problem] if problem else [])
    pkg.update(frames_state=state, status=status)
    store.save_package(batch, code, pkg)


COVERED = "有辨識不出來的姓名，已先把那個位置蓋掉"
BLOCKED = "有頁面的姓名沒遮乾淨，那一頁先擋住，文字照常看得到"


def _inside(box, quad) -> bool:
    """塗掉的框有一半以上落在這個文字範圍裡。"""
    xs, ys = [p[0] for p in quad], [p[1] for p in quad]
    w = min(box[2], max(xs)) - max(box[0], min(xs))
    h = min(box[3], max(ys)) - max(box[1], min(ys))
    return w > 0 and h > 0 and w * h >= 0.5 * (box[2] - box[0]) * (box[3] - box[1])


def _block_page(path: Path):
    with Image.open(path) as im:
        size = im.size
    page = Image.new("RGB", size, (209, 209, 214))
    draw = ImageDraw.Draw(page)
    text = "這一頁有姓名沒遮乾淨，先擋住"
    font = _font(max(16, min(48, size[0] // 20)))
    draw.text(((size[0] - draw.textlength(text, font=font)) / 2, size[1] / 2 - font.size), text,
              fill=(28, 28, 30), font=font)
    page.save(path, quality=88)


def _cross_check(path: Path, lines: list, found: list, names, extra) -> str | None:
    """原文有姓名的行，畫面上要塗到同樣多處。沒塗到的：知道位置就蓋那一塊，不知道就擋整頁。"""
    named = [x for x in lines if redact.NAME_MARK in x["t"]]
    # 姓名剛好斷在兩行：整頁接起來看才找得到，位置不明
    whole = redact.mask("".join(x["t"] for x in lines), names, extra).count(redact.NAME_MARK)
    split = max(0, whole - sum(x["t"].count(redact.NAME_MARK) for x in lines))
    spare = list(found)
    areas, unplaced = {}, split
    for x in named:
        if x["q"]:
            key = tuple(map(tuple, x["q"]))
            areas[key] = areas.get(key, 0) + 1
        else:
            unplaced += 1
    cover = []
    for quad, need in areas.items():
        hits = [b for b in spare if _inside(b, quad)][:need]
        for b in hits:
            spare.remove(b)
        if len(hits) < need:
            cover.append(quad)
    if unplaced > len(spare):
        _block_page(path)
        return BLOCKED
    if not cover:
        return None
    with Image.open(path) as im:
        page = im.convert("RGB")
    draw = ImageDraw.Draw(page)
    pad = max(3, page.width // 200)
    for quad in cover:
        points = [(px * page.width, py * page.height) for px, py in quad]
        draw.polygon(points, fill=(40, 40, 40))
        draw.line(points + points[:1], fill=(40, 40, 40), width=pad * 2)
    page.save(path, quality=88)
    return COVERED


def redact_frames(batch: str, code: str, names, extra=()) -> dict:
    """本機呼叫：遮文字與逐字稿、OCR 塗掉畫面上的姓名。OCR 不可用就擋住圖片。"""
    with store.work_lock(batch, code) as d:
        pkg = store.load_package(batch, code)
        if pkg.get("frames_state") in (None, "none"):
            return pkg
        for s in list(pkg.get("transcript") or []) + list(pkg.get("text") or []):
            for key in ("text", "label", "prompt"):
                if key in s:
                    s[key] = redact.mask(s[key], names, extra)
        for f in pkg.get("frames") or []:
            if "label" in f:
                f["label"] = redact.mask(f["label"], names, extra)
        for lines in (pkg.get("frame_lines") or {}).values():
            for x in lines:
                x["t"] = redact.mask(x["t"], names, extra)
        if not pkg.get("frames"):  # 只有文字：遮完就能放行
            _finish_frames(batch, code, d, pkg, "redacted", "ready")
            return pkg
        shutil.rmtree(d / "frames", ignore_errors=True)
        (d / "sheet.jpg").unlink(missing_ok=True)
        (d / "thumb.jpg").unlink(missing_ok=True)
        pkg.pop("thumb", None)
        (d / "frames").mkdir()
        pairs = [(d / "raw_frames" / (f["id"] + ".jpg"), d / f["file"]) for f in pkg["frames"]]
        if redact.redact_images(pairs, names) is None:
            shutil.rmtree(d / "frames", ignore_errors=True)
            _finish_frames(batch, code, d, pkg, "unchecked", "needs_review", NOT_CHECKED)
        else:
            notes = []
            for f, (_, out) in zip(pkg["frames"], pairs):
                lines = (pkg.get("frame_lines") or {}).get(f["id"])
                found = redact.last_boxes.pop(str(out), [])
                if lines:
                    notes.append(_cross_check(out, lines, found, names, extra))
            pkg["problems"] = [p for p in pkg["problems"] if p not in (COVERED, BLOCKED)]
            pkg["problems"] += [n for n in dict.fromkeys(notes) if n]
            _sheet(d, pkg["frames"])
            _thumb(d, pkg)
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
        _thumb(d, pkg)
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
    pkg.update(adapter="text", view="text")
    if answers is not None:
        pkg.update(qids=qids, unread_qids=sorted(unread), qids_unclear=unclear)
    if not segments:
        problems.append("抽不到任何文字")
    pkg.update(status="ready" if segments else "unreadable", text=segments, problems=problems,
               metrics={"segments": len(segments), "chars": sum(len(re.sub(r"\s", "", s["text"])) for s in segments),
                        "images": images, "page_count": None, "duration": None})
    return pkg
