"""共用：檔案 → 各轉接器的 Content → 合併 → 遮蔽、編號、寫作品包。

names=None 表示這個程序拿不到名單（抓檔角色）：內容先存起來但擋住，等本機的 redact_frames 遮完才放行。
"""
import hashlib
import io
import os
import shutil
import tempfile
import unicodedata
from pathlib import Path

from PIL import Image as Pil
from PIL import ImageOps

from . import Content, Context, Section, for_path, get
from .. import ingest, redact, store
from ..common import AssessorError

MAX_IMAGES = 40        # 每件作品最多幾張圖（含影片影格）
MAX_SECTIONS = 600
MAX_SECTION_CHARS = 2000
LONG_SIDE = 1280
# 一件作品混好幾種時，kind 取排在前面的；圖片與純文字排最後
PRIORITY = ("video", "slides", "pages")
LAST = ("image", "text")
READ_TIMEOUT = 600.0

SAVE_AS = {".odt": "docx", ".pages": "docx 或 PDF", ".rtf": "docx", ".key": "pptx 或 PDF", ".heic": "jpg",
           ".webp": "png", ".gif": "png", ".bmp": "png", ".avi": "mp4", ".wmv": "mp4", ".mkv": "mp4",
           ".xls": "PDF", ".xlsx": "PDF", ".sb2": "sb3", ".psd": "PNG 或 PDF", ".ai": "PNG 或 PDF",
           ".pub": "PDF", ".numbers": "PDF"}


def _pieces(text: str) -> list[str]:
    """盡量在換行處切成每段不超過 MAX_SECTION_CHARS 字；沒有換行才硬切。"""
    out = []
    while len(text) > MAX_SECTION_CHARS:
        cut = text.rfind("\n", 1, MAX_SECTION_CHARS) + 1 or MAX_SECTION_CHARS
        out.append(text[:cut])
        text = text[cut:]
    return [p for p in [*out, text] if p.strip()]


def format_problem(path) -> str | None:
    """有轉接器認得回傳 None；否則回傳給老師看的一句話（不含檔名）。"""
    if for_path(path):
        return None
    ext = Path(path).suffix.lower()
    if ext in SAVE_AS:
        return "%s 這裡打不開，請學生另存成 %s" % (ext, SAVE_AS[ext])
    return "%s 這裡打不開，請學生改交 PDF 或圖片" % (ext or "沒有副檔名的檔案")


def fingerprint(paths=(), texts=()) -> str:
    h = hashlib.sha256()
    for p in sorted(paths, key=lambda x: Path(x).name):
        with open(p, "rb") as f:
            h.update(hashlib.file_digest(f, "sha256").digest())
    for t in texts:
        h.update(hashlib.sha256(str(t).encode("utf-8")).digest())
    return h.hexdigest()


def _rank(kind: str) -> int:
    if kind in PRIORITY:
        return PRIORITY.index(kind)
    return len(PRIORITY) + (1 + LAST.index(kind) if kind in LAST else 0)


def read_all(paths, tmp: Path, adapter_id: str | None = None):
    """回傳 (合併後的 Content, 用到的轉接器 id 清單)。一個轉接器失敗不影響其他。"""
    groups, merged = {}, Content()
    for path in sorted((Path(p) for p in paths), key=lambda p: p.name):
        adapter = get(adapter_id) if adapter_id else for_path(path)
        if adapter:
            groups.setdefault(adapter.id, []).append(path)
        else:
            merged.problems.append(format_problem(path))
    order = sorted(groups, key=lambda k: (_rank(k), k))
    offset = 0
    for i, key in enumerate(order):
        adapter = get(key)
        work = tmp / ("a%d" % i)
        work.mkdir(parents=True, exist_ok=True)
        try:
            content = adapter.read(groups[key], Context(work, READ_TIMEOUT, adapter.hosts))
        except AssessorError as e:
            merged.problems.append(str(e))
            continue
        except Exception:  # noqa: BLE001  原始訊息可能含路徑
            merged.problems.append("%s打不開，請學生重交" % adapter.name)
            continue
        items = list(content.sections) + list(content.images)
        pages = [x.page for x in items if x.page]
        for x in items:
            if x.page:
                x.page += offset
        offset += max(pages, default=0)
        merged.sections += content.sections
        merged.images += content.images
        merged.problems += content.problems
        for k, v in content.metrics.items():
            if k in ("page_count", "images") and isinstance(v, int) and isinstance(merged.metrics.get(k), int):
                merged.metrics[k] += v
            elif merged.metrics.get(k) is None:
                merged.metrics[k] = v
        if content.video and not merged.video:
            merged.video, merged.transcript = content.video, content.transcript
    merged.problems = list(dict.fromkeys(merged.problems))
    return merged, order


def _jpeg(source) -> bytes:
    """轉成 JPEG、縮到長邊以內、去掉中繼資料。"""
    with Pil.open(io.BytesIO(source) if isinstance(source, bytes) else source) as image:
        image = ImageOps.exif_transpose(image)
        if image.mode in ("RGBA", "LA", "P"):
            image = image.convert("RGBA")
            base = Pil.new("RGB", image.size, "white")
            base.paste(image, mask=image.getchannel("A"))
            image = base
        else:
            image = image.convert("RGB")
        image.thumbnail((LONG_SIDE, LONG_SIDE))
        out = io.BytesIO()
        image.save(out, "JPEG", quality=88)
    return out.getvalue()


def rows(pkg: dict) -> dict:
    """給頁面用：{段落編號: {"inactive": bool, "rows": [{"indent", "group", "text"}]}}。
    文字逐行取自作品包的 text（已遮蔽）。沒有積木版面的作品包回傳空的。"""
    layouts = pkg.get("rows") or {}
    out = {}
    for seg in pkg.get("text") or []:
        layout = layouts.get(seg.get("at"))
        if layout:
            out[seg["at"]] = {"inactive": layout["inactive"],
                              "rows": [dict(r, text=line.strip())
                                       for r, line in zip(layout["rows"], seg["text"].split("\n"))]}
    return out


def build(batch: str, code: str, paths, names=None, extra=(), texts=(), notes=(), adapter_id: str | None = None,
          redact_now: bool = True, pictures=()) -> dict:
    """把一個人的全部檔案（加上線上文字 texts）合成一件作品。同一代號重做會蓋掉舊內容；老師的分數在別的檔案。
    pictures：只取畫面、不取文字的檔案（文字已經在 texts，例如 Google 文件另匯出的 PDF）。
    names 不是 None 且 redact_now 時，寫完馬上做畫面塗抹。"""
    d = store.work_dir(batch, code, must_exist=False)
    d.mkdir(parents=True, exist_ok=True)
    paths = [Path(p) for p in paths]
    with tempfile.TemporaryDirectory(dir=d) as tmp:
        tmp = Path(tmp)
        content, used = read_all(paths, tmp, adapter_id)
        seen = []
        if pictures:
            shots, kinds = read_all(pictures, tmp / "pictures")
            content.images += shots.images
            content.problems += shots.problems
            for k, v in shots.metrics.items():
                if content.metrics.get(k) is None:
                    content.metrics[k] = v
            used = used or kinds
            seen = [hashlib.sha256(i.path if isinstance(i.path, bytes) else Path(i.path).read_bytes()).hexdigest()
                    for i in shots.images]
        for text in texts:
            content.sections.append(Section(text=str(text)))
        with store.work_lock(batch, code):
            old = store.load_package(batch, code) if (d / "package.json").is_file() else {}
            pkg = _write(d, code, content, used, paths, [*texts, *seen], list(notes), names, extra, old)
            store.save_package(batch, code, pkg)
    if names is not None and redact_now and pkg["frames_state"] == "waiting":
        pkg = ingest.redact_frames(batch, code, names, extra)
    return pkg


def _write(d: Path, code, content, used, paths, texts, notes, names, extra, old) -> dict:
    kind = used[0] if used else "text"
    adapter = get(kind)
    pkg = ingest.new_package(code, kind, old.get("source"))
    pkg.update(adapter=kind, view=adapter.view if adapter else "text")
    if old.get("source_fp"):  # 抓回檔案後，同一個連結再讀一次不可蓋掉
        pkg["source_fp"] = old["source_fp"]
    for name in ("raw_frames", "frames"):
        shutil.rmtree(d / name, ignore_errors=True)
    for name in ("sheet.jpg", "thumb.jpg", "source.mp4"):
        (d / name).unlink(missing_ok=True)

    mask = (lambda s: redact.mask(str(s), names, extra)) if names is not None else str
    layouts = {}
    problems = list(dict.fromkeys(notes + content.problems))
    segments = []
    parts = []
    for section in content.sections:
        text, _ = ingest._strip_images(str(section.text or ""))
        if len(text) > MAX_SECTION_CHARS and not section.rows:  # 長文分段讀完；先遮姓名再切，名字才不會被切開
            parts += [(section, piece) for piece in _pieces(mask(text))]
        elif text:
            parts.append((section, text))
    for section, text in parts:
        if len(segments) >= MAX_SECTIONS:
            problems.append("文字太多，後面的沒有讀")
            break
        if len(text) > MAX_SECTION_CHARS:
            text = text[:MAX_SECTION_CHARS]
            problems.append("有一段文字太長，只讀前面一部分")
        seg = {"at": "s%02d" % (len(segments) + 1), "text": mask(text)}
        if section.at:
            seg["label"] = mask(section.at)
        if section.page:
            seg["page"] = section.page
        segments.append(seg)
        # 積木版面只存縮排和類別，文字到要用時才從已遮蔽的 text 取（之後補遮姓名也不會漏），也不會傳給評審
        original = str(section.text)
        if section.rows and len(section.rows) == len(original.split("\n")) and original.strip().startswith(text):
            layouts[seg["at"]] = {"inactive": bool(section.inactive),
                                  "rows": [{"indent": int(r.get("indent") or 0), "group": str(r.get("group") or "")}
                                           for r in section.rows[:len(text.split("\n"))]]}

    if layouts:
        pkg["rows"] = layouts
    if content.video:
        os.replace(content.video, d / "source.mp4")
        pkg["transcript"] = content.transcript
        if names is not None and content.transcript:
            for s in content.transcript:
                s["text"] = mask(s["text"])

    frames, frame_lines = [], {}
    if len(content.images) > MAX_IMAGES:
        problems.append("圖片太多，只看前 %d 張" % MAX_IMAGES)
    for image in content.images[:MAX_IMAGES]:
        fid = "f%02d" % (len(frames) + 1)
        try:
            if image.time is not None:  # 影片影格已是縮好的 JPEG，原樣保留
                data = image.path if isinstance(image.path, bytes) else Path(image.path).read_bytes()
            else:
                data = _jpeg(image.path)
        except Exception:  # noqa: BLE001
            problems.append("圖片檔壞掉了，請學生重交")
            continue
        (d / "raw_frames").mkdir(exist_ok=True)
        (d / "raw_frames" / (fid + ".jpg")).write_bytes(data)
        frame = {"id": fid, "time": image.time, "file": "frames/%s.jpg" % fid}
        if image.page:
            frame["page"] = image.page
        if image.label:
            frame["label"] = mask(image.label)
        if image.lines:
            frame_lines[fid] = [{"t": mask(unicodedata.normalize("NFKC", x["text"])), "q": x["quad"]}
                                for x in image.lines]
        frames.append(frame)
    if frame_lines:
        pkg["frame_lines"] = frame_lines

    metrics = dict(content.metrics)
    metrics.setdefault("duration", None)
    metrics.setdefault("page_count", None)
    if kind in ("pages", "slides", "text"):
        metrics.setdefault("images", 0)   # 只算學生放進去的圖；整頁畫面不算
    if segments or kind != "video":
        metrics["segments"] = len(segments)
        metrics["chars"] = sum(len("".join(s["text"].split())) for s in segments)
    readable = bool(frames) or bool(segments)
    content_id = None
    if not readable:
        problems = problems or ["抽不到任何文字或畫面"]
        metrics, state, status = {}, "none", "unreadable"
    else:
        state = "waiting" if frames or names is None else "none"
        status = "pending" if state == "waiting" else "ready"
        if state == "waiting":
            problems.append(ingest.WAITING)
        if content.video and len(paths) == 1 and not texts:  # 舊批次的影片指紋算法
            with open(d / "source.mp4", "rb") as f:
                content_id = hashlib.file_digest(f, "sha256").hexdigest()
        else:
            content_id = fingerprint(paths, texts)
    pkg.update(text=segments, frames=frames, metrics=metrics, problems=problems, frames_state=state,
               status=status, content_id=content_id)
    return pkg
