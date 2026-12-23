"""文件：docx、doc、pdf。文字分段，每頁另轉成圖（評得到版面）。"""
import io
import shutil

from PIL import Image as Pil

from . import Adapter, Content, Image, LinkRule, Section, broken_file, locked_office_file
from . import _office

MAX_PAGE_IMAGES = 30
LONG_SIDE = 1280
MIN_IMAGE = 80        # 比這個小的內嵌圖多半是項目符號、裝飾
NO_LAYOUT = "沒看到版面（這台電腦轉不出整頁畫面），只看文字和文件裡的圖片"


def _count(content: Content, n: int):
    """學生放進去的圖片數（不是整頁畫面）。"""
    content.metrics["images"] = content.metrics.get("images", 0) + n


def big_enough(blob: bytes) -> bool:
    try:
        with Pil.open(io.BytesIO(blob)) as im:
            return min(im.size) >= MIN_IMAGE
    except Exception:  # noqa: BLE001
        return True


def embedded(blob: bytes, page, content: Content):
    try:
        with Pil.open(io.BytesIO(blob)) as im:
            if min(im.size) < MIN_IMAGE:
                return
        content.images.append(Image(path=blob, page=page))
    except Exception:  # noqa: BLE001  wmf/emf 之類
        content.problems.append("文件裡有圖片打不開")


def docx_text(path, content: Content, with_images: bool):
    import docx
    from docx.oxml.ns import qn

    document = docx.Document(str(path))
    fallback = "{http://schemas.openxmlformats.org/markup-compatibility/2006}Fallback"
    seen = set()
    for el in document.element.body.iter(qn("w:p"), qn("a:blip")):
        if any(a.tag == fallback for a in el.iterancestors()):
            continue
        if el.tag == qn("a:blip"):
            rid = el.get(qn("r:embed"))
            part = document.part.related_parts.get(rid)
            if part is not None and big_enough(part.blob):
                _count(content, 1)
            if with_images and part is not None and rid not in seen:
                seen.add(rid)
                embedded(part.blob, None, content)
            continue
        # 文字方塊是巢在段落裡的段落：只取自己的文字
        text = "".join(t.text or "" for t in el.iter(qn("w:t"))
                       if next(t.iterancestors(qn("w:p"))) is el).strip()
        if text:
            content.sections.append(Section(text=text))


def _pdf_pictures(page) -> int:
    """頁面裡的圖片物件數；蓋滿整頁的是底圖或掃描頁，不算。"""
    import pypdfium2.raw as raw

    width, height = page.get_size()
    n = 0
    for obj in page.get_objects(filter=[raw.FPDF_PAGEOBJ_IMAGE]):
        left, bottom, right, top = obj.get_bounds() if hasattr(obj, "get_bounds") else obj.get_pos()
        w, h = right - left, top - bottom
        if w * h < 0.95 * width * height and min(w, h) >= 36:
            n += 1
    return n


def _pdf_lines(page) -> list:
    """頁面文字層的每一行和位置。依內容順序分行，疊在一起的兩段字不會混在一起。"""
    textpage = page.get_textpage()
    width, height = page.get_size()
    if page.get_rotation():
        width, height = height, width  # 轉過的頁面座標對不上，只留文字
    lines, chars, box = [], [], None

    def flush():
        nonlocal chars, box
        text = "".join(chars).strip()
        if text:
            quad = None
            if box and not page.get_rotation():
                x0, y0, x1, y1 = box[0] / width, 1 - box[3] / height, box[2] / width, 1 - box[1] / height
                quad = [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]
            lines.append({"text": text, "quad": quad})
        chars, box = [], None

    for i in range(textpage.count_chars()):
        ch = textpage.get_text_range(i, 1)
        if ch in ("\r", "\n", ""):
            flush()
            continue
        if ch.isspace():
            chars.append(ch)
            continue
        left, bottom, right, top = textpage.get_charbox(i, loose=True)
        if box:
            size = max(top - bottom, box[3] - box[1])
            if abs((top + bottom) - (box[1] + box[3])) > size or not -size <= left - box[2] <= 3 * size:
                flush()
        chars.append(ch)
        box = [left, bottom, right, top] if box is None else [
            min(box[0], left), min(box[1], bottom), max(box[2], right), max(box[3], top)]
    flush()
    return lines


def render_pdf(path, ctx, content: Content, offset: int, with_text: bool) -> int:
    """PDF 的每頁轉圖（可另取文字），回傳頁數。"""
    import pypdfium2

    pdf = pypdfium2.PdfDocument(str(path))
    try:
        total = len(pdf)
        for i in range(total):
            number = offset + i + 1
            page = pdf[i]
            if with_text:
                _count(content, _pdf_pictures(page))
                chunk = ""
                for line in page.get_textpage().get_text_bounded().splitlines():
                    line = line.strip()
                    if chunk and len(chunk) + len(line) > 500:
                        content.sections.append(Section(text=chunk, page=number))
                        chunk = ""
                    chunk = (chunk + "\n" + line).strip()
                if chunk:
                    content.sections.append(Section(text=chunk, page=number))
            if len(content.images) < MAX_PAGE_IMAGES:
                width, height = page.get_size()
                target = ctx.tmp / ("page%03d.png" % (len(content.images) + 1))
                page.render(scale=LONG_SIDE / max(width, height, 1)).to_pil().save(target)
                content.images.append(Image(path=target, page=number, lines=_pdf_lines(page)))
            else:
                content.problems.append("頁數太多，後面的頁面沒有轉成圖")
    finally:
        pdf.close()
    return total


def _word_file(path, ctx, content: Content, offset: int, index: int) -> int:
    ext = path.suffix.lower()
    work = ctx.tmp / ("w%d" % index)
    work.mkdir()
    source = work / ("source" + ext)   # 用固定檔名開，Office 的最近使用清單不會留下學生檔名
    shutil.copyfile(path, source)
    with open(source, "rb") as f:
        head = f.read(4)
    pdf = None
    if not (ext == ".docx" and head != b"PK\x03\x04"):   # 加密或壞掉的 docx 不丟給 Word
        if _office.run("word", source, work, min(120, ctx.remaining())):
            pdf = work / "pages.pdf"
        else:
            pdf = _office.libre_pdf(source, work)
    text_source = work / "copy.docx" if ext == ".doc" else source
    if text_source.is_file():
        docx_text(text_source, content, with_images=pdf is None)
    elif ext == ".doc" and pdf is None:
        content.problems.append(".doc 這裡打不開，請學生另存成 docx 或 PDF")
        return 0
    if pdf is None:
        content.problems.append(NO_LAYOUT)
        return 0
    return render_pdf(pdf, ctx, content, offset, with_text=not text_source.is_file())


def read(paths, ctx) -> Content:
    content, pages = Content(), 0
    for i, path in enumerate(paths):
        ext = path.suffix.lower()
        try:
            if ext == ".pdf":
                pages += render_pdf(path, ctx, content, pages, with_text=True)
            else:
                pages += _word_file(path, ctx, content, pages, i)
        except Exception as e:  # noqa: BLE001  原始訊息含路徑
            password = "password" in str(e).lower() or (ext == ".docx" and locked_office_file(path))
            content.problems.append(broken_file(ext, password))
    content.metrics["page_count"] = pages or None
    content.metrics.setdefault("images", 0)
    content.problems = list(dict.fromkeys(content.problems))
    return content


ADAPTER = Adapter(
    id="pages", name="文件", extensions=(".docx", ".doc", ".pdf"), view="pages", read=read,
    links=(LinkRule(host="canva.com", pattern=r"/design/([A-Za-z0-9_-]{8,20})", platform="canva",
                    formats=("pdf", "pptx", "png")),
           LinkRule(host="docs.google.com", pattern=r"/document/(?:u/\d+/)?d/([A-Za-z0-9_-]{10,})", platform="google"),
           LinkRule(host="drive.google.com", pattern=r"/file/(?:u/\d+/)?d/([A-Za-z0-9_-]{10,})", platform="google")),
    metrics={"page_count": "頁數", "images": "圖片數"},
    guide="段落是文件文字（PDF 有頁碼）；圖片是整頁畫面或文件裡的插圖。掃描檔沒有文字段落，請看圖。")
