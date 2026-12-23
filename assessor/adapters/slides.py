"""簡報：pptx、ppt、odp。每張投影片一張整頁畫面圖，加文字與備忘稿。"""
import math
import shutil

from . import Adapter, Content, Image, LinkRule, Section, broken_file, locked_office_file
from . import _office
from .pages import embedded, render_pdf

NO_LAYOUT = "沒看到版面（這台電腦轉不出投影片畫面），只看文字和簡報裡的圖片"


EMU_PT = 12700


def _quad(shape, transforms, slide_w, slide_h) -> list | None:
    """文字框在投影片上的四個角（佔寬高比例）。字超出框的部分用字級估出來一起算。"""
    try:
        x, y, w, h = float(shape.left), float(shape.top), float(shape.width), float(shape.height)
    except TypeError:
        return None
    if getattr(shape, "has_text_frame", False) and shape.has_text_frame:
        frame = shape.text_frame
        wrap = frame.word_wrap is not False
        need_h, need_w = 0.0, 0.0
        for para in frame.paragraphs:
            sizes = [r.font.size for r in para.runs if r.font.size]
            size = float(max(sizes)) if sizes else 28.0 * EMU_PT
            length = sum(size if ord(c) > 0x2E7F else size * 0.55 for r in para.runs for c in r.text)
            rows = max(1, -(-length // max(w, size))) if wrap else 1
            need_h += rows * size * 1.2
            need_w = max(need_w, length)
        h = max(h, need_h + 91440)
        if not wrap and need_w > w:
            x, w = x - (need_w - w) / 2, need_w + (need_w - w) / 2
    points = [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]
    turn = float(getattr(shape, "rotation", 0.0) or 0.0)
    if turn:
        points = _rotate(points, x + w / 2, y + h / 2, turn)
    for transform in reversed(transforms):
        points = [transform(p) for p in points]
    return [[round(px / slide_w, 4), round(py / slide_h, 4)] for px, py in points]


def _rotate(points, cx, cy, degrees):
    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    return [(cx + (px - cx) * c - (py - cy) * s, cy + (px - cx) * s + (py - cy) * c) for px, py in points]


def _group_transform(group):
    """群組內座標 → 外層座標。"""
    xfrm = group._element.grpSpPr.xfrm
    off, ext, ch_off, ch_ext = xfrm.off, xfrm.ext, xfrm.chOff, xfrm.chExt
    sx, sy = ext.cx / (ch_ext.cx or 1), ext.cy / (ch_ext.cy or 1)
    turn = float(group.rotation or 0.0)

    def apply(point):
        px, py = off.x + (point[0] - ch_off.x) * sx, off.y + (point[1] - ch_off.y) * sy
        return _rotate([(px, py)], off.x + ext.cx / 2, off.y + ext.cy / 2, turn)[0] if turn else (px, py)

    return apply


def _parse(path, content: Content, offset: int, with_images: bool, lines: dict | None = None) -> dict:
    """讀 pptx 的文字、備忘稿與數據。"""
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE
    from pptx.oxml.ns import qn

    deck = Presentation(str(path))
    stats = {"pages": len(deck.slides), "images": 0, "animated": 0, "chars": 0}

    def add(text, page, label=""):
        content.sections.append(Section(at=label, text=text, page=page))
        stats["chars"] += len("".join(text.split()))

    def shown(shape, text, page, transforms):
        """畫面上看得到的字和它的位置。"""
        if lines is not None:
            try:
                quad = _quad(shape, transforms, deck.slide_width, deck.slide_height)
            except Exception:  # noqa: BLE001  算不出位置就當沒有位置
                quad = None
            lines.setdefault(page, []).extend({"text": t, "quad": quad} for t in text.split("\n") if t.strip())

    def walk(shapes, page, transforms=()):
        for shape in shapes:
            if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
                try:
                    inner = transforms + (_group_transform(shape),)
                except Exception:  # noqa: BLE001
                    inner = transforms
                walk(shape.shapes, page, inner)
                continue
            if shape.has_text_frame:
                text = "\n".join(t for t in ("".join(r.text for r in p.runs).strip()
                                             for p in shape.text_frame.paragraphs) if t)
                if text:
                    add(text, page)
                    shown(shape, text.replace("\v", "\n"), page, transforms)
            elif getattr(shape, "has_table", False) and shape.has_table:
                for row in shape.table.rows:
                    text = "｜".join(c.text.strip() for c in row.cells if c.text.strip())
                    if text:
                        add(text, page)
                        shown(shape, text, page, transforms)
            for blip in shape._element.iter(qn("a:blip")):
                rid = blip.get(qn("r:embed"))
                if rid:
                    stats["images"] += 1
                    if with_images:
                        try:
                            embedded(shape.part.related_part(rid).blob, page, content)
                        except KeyError:
                            pass

    for page, slide in enumerate(deck.slides, offset + 1):
        walk(slide.shapes, page)
        timing = slide._element.find(qn("p:timing"))
        if timing is not None and any(n.get("presetClass") for n in timing.iter(qn("p:cTn"))):
            stats["animated"] += 1
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None:
            note = slide.notes_slide.notes_text_frame.text.strip()
            if note:
                add(note, page, "備忘稿")
    return stats


def _one(path, ctx, content: Content, offset: int, index: int) -> dict:
    ext = path.suffix.lower()
    work = ctx.tmp / ("s%d" % index)
    work.mkdir()
    source = work / ("source" + ext)
    shutil.copyfile(path, source)
    with open(source, "rb") as f:
        head = f.read(4)
    if ext == ".pptx" and head != b"PK\x03\x04":
        raise ValueError("encrypted")
    shots, pdf = [], None
    if _office.run("slides", source, work, min(180, ctx.remaining())):
        shots = sorted(work.glob("p*.jpg"))
    if not shots:
        pdf = _office.libre_pdf(source, work)
    text_source = source if ext == ".pptx" else work / "copy.pptx"
    stats, lines = None, {}
    if text_source.is_file():
        stats = _parse(text_source, content, offset, with_images=not shots and pdf is None, lines=lines)
    if shots:
        content.images += [Image(path=p, page=offset + i, lines=lines.get(offset + i)) for i, p in enumerate(shots, 1)]
        return stats or {"pages": len(shots), "images": 0, "animated": 0, "chars": 0}
    if pdf is not None:
        pages = render_pdf(pdf, ctx, content, offset, with_text=stats is None)
        return stats or {"pages": pages, "images": 0, "animated": 0, "chars": 0}
    if stats is None:
        raise ValueError("unreadable")
    content.problems.append(NO_LAYOUT)
    return stats


def read(paths, ctx) -> Content:
    content = Content()
    total = {"pages": 0, "images": 0, "animated": 0, "chars": 0}
    for i, path in enumerate(paths):
        try:
            for k, v in _one(path, ctx, content, total["pages"], i).items():
                total[k] += v
        except Exception:  # noqa: BLE001
            ext = path.suffix.lower()
            if ext != ".pptx" and not _office.enabled():
                content.problems.append("%s 這裡打不開，請學生另存成 pptx 或 PDF" % ext)
            else:
                content.problems.append(broken_file(ext, ext == ".pptx" and locked_office_file(path)))
    content.metrics = {"page_count": total["pages"] or None, "images": total["images"],
                       "chars_per_page": round(total["chars"] / total["pages"], 1) if total["pages"] else None,
                       "animated_pages": total["animated"]}
    content.problems = list(dict.fromkeys(content.problems))
    return content


ADAPTER = Adapter(
    id="slides", name="簡報", extensions=(".pptx", ".ppt", ".odp"), view="pages", read=read,
    links=(LinkRule(host="docs.google.com", pattern=r"/presentation/(?:u/\d+/)?d/([A-Za-z0-9_-]{10,})",
                    platform="google"),),
    metrics={"page_count": "投影片數", "images": "圖片數", "chars_per_page": "每頁平均字數", "animated_pages": "有動畫的頁數"},
    guide="圖片是每張投影片的整頁畫面（page 是投影片號）；段落是投影片文字與備忘稿。看不到動畫與轉場的實際效果，只有數量。")
