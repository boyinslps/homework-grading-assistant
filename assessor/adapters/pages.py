"""文件：docx、doc、pdf。文字分段，每頁另轉成圖（評得到版面）。"""
import io
import shutil

from PIL import Image as Pil

from . import Adapter, Content, Image, LinkRule, Section
from . import _office

MAX_PAGE_IMAGES = 30
LONG_SIDE = 1280
MIN_IMAGE = 80        # 比這個小的內嵌圖多半是項目符號、裝飾
NO_LAYOUT = "沒看到版面（這台電腦轉不出整頁畫面），只看文字和文件裡的圖片"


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
            if with_images and part is not None and rid not in seen:
                seen.add(rid)
                embedded(part.blob, None, content)
            continue
        # 文字方塊是巢在段落裡的段落：只取自己的文字
        text = "".join(t.text or "" for t in el.iter(qn("w:t"))
                       if next(t.iterancestors(qn("w:p"))) is el).strip()
        if text:
            content.sections.append(Section(text=text))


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
                content.images.append(Image(path=target, page=number))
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
        content.problems.append("有 .doc 檔讀不了，請另存成 docx 或 PDF")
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
        except Exception:  # noqa: BLE001  原始訊息含路徑
            content.problems.append("有一個 %s 檔打不開（可能損壞或有密碼）" % ext)
    content.metrics["page_count"] = pages or None
    content.problems = list(dict.fromkeys(content.problems))
    return content


ADAPTER = Adapter(
    id="pages", name="文件", extensions=(".docx", ".doc", ".pdf"), view="pages", read=read,
    links=(LinkRule(host="canva.com", pattern=r"/design/([A-Za-z0-9_-]{8,20})", platform="canva",
                    formats=("pdf", "pptx", "png")),
           LinkRule(host="docs.google.com", pattern=r"/document/(?:u/\d+/)?d/([A-Za-z0-9_-]{10,})", platform="google"),
           LinkRule(host="drive.google.com", pattern=r"/file/(?:u/\d+/)?d/([A-Za-z0-9_-]{10,})", platform="google")),
    metrics={"page_count": "頁數"},
    guide="段落是文件文字（PDF 有頁碼）；圖片是整頁畫面或文件裡的插圖。掃描檔沒有文字段落，請看圖。")
