"""轉接器：docx、pdf、pptx、圖片、txt 轉成作品包。虛構姓名。
整個檔預設不開 Office（退回文字＋內嵌圖）；有 ASSESSOR_TEST_OFFICE=1 才實際用 PowerPoint／Word 轉。"""
import os
import zipfile

import docx
import pytest
from PIL import Image, ImageDraw
from pptx import Presentation
from pptx.util import Inches

from assessor import adapters, api, fetch, ingest, store
from assessor.adapters import _build, check

from conftest import CLASS, NAME, SEAT


@pytest.fixture(autouse=True)
def no_office(monkeypatch):
    if os.environ.get("ASSESSOR_TEST_OFFICE") != "1":
        monkeypatch.setenv("ASSESSOR_NO_OFFICE", "1")


def picture(path, size=(400, 300)):
    im = Image.new("RGB", size, (227, 243, 253))
    ImageDraw.Draw(im).rectangle((40, 40, 200, 160), fill=(30, 41, 59))
    im.save(path)
    return path


def make_docx(path, image):
    d = docx.Document()
    d.add_paragraph("姓名：%s" % NAME)
    d.add_paragraph("章魚有三顆心臟。")
    d.add_table(rows=1, cols=1).rows[0].cells[0].text = "以圖搜圖"
    d.add_picture(str(image), width=Inches(3))
    d.save(path)
    return path


def make_pptx(path, image):
    p = Presentation()
    for n in (1, 2):
        s = p.slides.add_slide(p.slide_layouts[1])
        s.shapes.title.text = "第%d張" % n
        s.placeholders[1].text = NAME + "製作"
    s.shapes.add_picture(str(image), Inches(1), Inches(4), width=Inches(2))
    s.notes_slide.notes_text_frame.text = "備忘稿內容"
    p.save(path)
    return path


def make_pdf(path):
    pages = [Image.new("RGB", (600, 800), "white") for _ in range(2)]
    pages[0].save(path, save_all=True, append_images=pages[1:])
    return path


@pytest.fixture
def work(env):
    batch = store.create_batch("虛構", None, kind="any")
    codes, names, extra = api.register_people(batch, [{"class_name": CLASS, "seat": SEAT, "name": NAME}])
    return batch, codes[0], names, extra


def test_docx_text_and_embedded_image(work, tmp_path):
    batch, code, names, extra = work
    path = make_docx(tmp_path / (NAME + ".docx"), picture(tmp_path / "p.png"))
    pkg = _build.build(batch, code, [path], names, extra)
    assert pkg["kind"] == pkg["adapter"] == "pages"
    text = [s["text"] for s in pkg["text"]]
    assert "章魚有三顆心臟。" in text and "以圖搜圖" in text and NAME not in "".join(text)
    assert [f["id"] for f in pkg["frames"]] == ["f01"] and pkg["status"] == "needs_review"  # 沒有 OCR
    api.release_frames(batch, code)
    assert store.load_package(batch, code)["status"] == "ready"
    if os.environ.get("ASSESSOR_NO_OFFICE") == "1":
        assert any("沒看到版面" in p for p in pkg["problems"])


def test_pptx_slides_notes_and_metrics(work, tmp_path):
    batch, code, names, extra = work
    path = make_pptx(tmp_path / "deck.pptx", picture(tmp_path / "p.png"))
    pkg = _build.build(batch, code, [path], names, extra)
    assert pkg["kind"] == "slides" and pkg["metrics"]["page_count"] == 2 and pkg["metrics"]["images"] == 1
    assert any(s["text"] == "備忘稿內容" and s["label"] == "備忘稿" and s["page"] == 2 for s in pkg["text"])
    assert NAME not in str(pkg["text"]) and pkg["frames"]


def test_pdf_pages_become_images(work, tmp_path):
    batch, code, names, extra = work
    pkg = _build.build(batch, code, [make_pdf(tmp_path / "a.pdf")], names, extra)
    assert [f["page"] for f in pkg["frames"]] == [1, 2] and pkg["metrics"]["page_count"] == 2
    assert pkg["text"] == [] and all(f["time"] is None for f in pkg["frames"])
    api.release_frames(batch, code)
    with Image.open(store.work_dir(batch, code) / "frames" / "f01.jpg") as im:
        assert max(im.size) == 1280
    assert (store.work_dir(batch, code) / "sheet.jpg").is_file()


def test_several_files_become_one_work(work, tmp_path):
    batch, code, names, extra = work
    image = picture(tmp_path / "海報.png")
    (tmp_path / "心得.txt").write_text("我的心得", "utf-8")
    (tmp_path / "舊檔.xls").write_bytes(b"x")
    (tmp_path / "壞掉.pdf").write_bytes(b"not a pdf")
    pkg = _build.build(batch, code, [image, tmp_path / "心得.txt", tmp_path / "舊檔.xls", tmp_path / "壞掉.pdf"],
                       names, extra)
    assert pkg["text"][0]["text"] == "我的心得" and pkg["frames"]
    assert any("另存成 PDF" in p for p in pkg["problems"]) and any("打不開" in p for p in pkg["problems"])
    assert str(tmp_path) not in str(pkg) and "舊檔" not in str(pkg)


def test_nothing_readable(work, tmp_path):
    batch, code, names, extra = work
    (tmp_path / "空.txt").write_text("", "utf-8")
    pkg = _build.build(batch, code, [tmp_path / "空.txt"], names, extra)
    assert pkg["status"] == "unreadable" and pkg["frames"] == [] and pkg["content_id"] is None


def test_registry_and_links():
    assert {"video", "pages", "slides", "image", "text"} <= set(adapters.available())
    assert not adapters.broken()
    adapter, rule, design = adapters.match_link("https://www.canva.com/design/DAFake12345/view", "video")
    assert adapter.id == "video" and design == "DAFake12345" and rule.formats[0] == "mp4"
    assert adapters.match_link("https://evil.example/design/DAFake12345") is None


def test_check_tool(tmp_path, capsys):
    assert check.main([str(make_pptx(tmp_path / "d.pptx", picture(tmp_path / "p.png")))]) == 0
    assert "通過" in capsys.readouterr().out


@pytest.mark.parametrize("ext, kind", [(".pdf", "pages"), (".png", "image"), (".zip", "image"), (".pptx", "slides")])
def test_fetched_files_stay_blocked_until_masked(tmp_path, monkeypatch, env, ext, kind):
    batch = store.create_batch("虛構", None, kind="pages")
    codes, names, extra = api.register_people(batch, [{"class_name": CLASS, "seat": SEAT, "name": NAME}])
    pkg = ingest.new_package(codes[0], "pages", {"platform": "canva", "design_id": "DAFake12345"})
    store.work_dir(batch, codes[0], must_exist=False).mkdir(parents=True)
    store.save_package(batch, codes[0], pkg)
    assert fetch.list_pending(batch)[0]["formats"][0] == "pdf"
    image = picture(tmp_path / "p.png")
    if ext == ".pdf":
        src = make_pdf(tmp_path / "s.pdf")
    elif ext == ".pptx":
        src = make_pptx(tmp_path / "s.pptx", image)
    elif ext == ".zip":
        src = tmp_path / "s.zip"
        with zipfile.ZipFile(src, "w") as z:
            z.write(image, "2.png")
            z.write(image, "../1.png")
    else:
        src = image
    monkeypatch.setattr(fetch, "download", lambda url, dest, *a, **k: dest.write_bytes(src.read_bytes()))
    got = fetch.fetch_submit(batch, codes[0], "https://export-download.canva.com/x")
    assert got["kind"] == kind and got["status"] == "pending" and got["frames_state"] == "waiting"
    assert fetch.list_pending(batch) == []
    assert api.process_pending(batch) == [codes[0]]
    done = store.load_package(batch, codes[0])
    assert done["status"] == "needs_review" and NAME not in str(done["text"])


def test_images_metric_counts_only_what_student_inserted(work, tmp_path):
    batch, code, names, extra = work
    p = Presentation()
    p.slides.add_slide(p.slide_layouts[1]).shapes.title.text = "沒有插圖"
    p.save(tmp_path / "plain.pptx")
    assert _build.build(batch, code, [tmp_path / "plain.pptx"], names, extra)["metrics"]["images"] == 0
    # PDF：整頁掃描不算，頁面裡放的一張圖算
    assert _build.build(batch, code, [make_pdf(tmp_path / "scan.pdf")], names, extra)["metrics"]["images"] == 0
    import pypdfium2 as pdfium
    pdf = pdfium.PdfDocument.new()
    page = pdf.new_page(600, 800)
    obj = pdfium.PdfImage.new(pdf)
    obj.load_jpeg(_jpeg(tmp_path / "in.jpg"))
    obj.set_matrix(pdfium.PdfMatrix().scale(200, 150).translate(100, 300))
    page.insert_obj(obj)
    page.gen_content()
    pdf.save(tmp_path / "one.pdf")
    assert _build.build(batch, code, [tmp_path / "one.pdf"], names, extra)["metrics"]["images"] == 1
    docx_path = make_docx(tmp_path / "a.docx", picture(tmp_path / "p.png"))
    assert _build.build(batch, code, [docx_path], names, extra)["metrics"]["images"] == 1


def _jpeg(path):
    Image.new("RGB", (200, 150), (30, 41, 59)).save(path)
    return str(path)


def test_unopenable_files_say_why_one_by_one(work, tmp_path):
    batch, code, names, extra = work
    files = {"a.psd": b"8BPS", "b.docx": b"broken", "c.pdf": b"broken", "d.docx": b"\xd0\xcf\x11\xe0" + b"0" * 64,
             "e.png": b"broken"}
    for name, data in files.items():
        (tmp_path / name).write_bytes(data)
    pkg = _build.build(batch, code, [tmp_path / n for n in files], names, extra)
    assert pkg["status"] == "unreadable"
    for expected in (".psd 這裡打不開，請學生另存成 PNG 或 PDF", "Word 檔壞掉了，請學生重交", "PDF 壞掉了，請學生重交",
                     "Word 檔有密碼，請學生拿掉密碼再交", "圖片檔壞掉了，請學生重交"):
        assert expected in pkg["problems"], (expected, pkg["problems"])


def test_thumb_and_sheet_follow_page_count(work, tmp_path):
    batch, code, names, extra = work
    p = Presentation()
    for n in range(3):
        p.slides.add_slide(p.slide_layouts[1]).shapes.title.text = "第%d張" % n
    p.save(tmp_path / "three.pptx")
    pkg = _build.build(batch, code, [picture(tmp_path / "1.png"), picture(tmp_path / "2.png"),
                                     picture(tmp_path / "3.png")], names, extra)
    assert "thumb" not in pkg          # 姓名還沒處理好，不給縮圖
    api.release_frames(batch, code)
    d = store.work_dir(batch, code)
    assert store.load_package(batch, code)["thumb"] == "thumb.jpg"
    with Image.open(d / "thumb.jpg") as im:
        assert im.size == (480, 300)
    with Image.open(d / "sheet.jpg") as im:
        assert im.width == 1536 and im.height < 450     # 三張排一列，沒有空列


def test_long_text_is_split_not_cut():
    """超長網址不會把後面的內容擠掉；姓名剛好落在切點也遮得到。"""
    from assessor.adapters import _build

    text = "來源：https://example.test/" + "a" * 2500 + "\n台詞：章魚有三顆心臟\n" + "字" * 1950 + "王小明" + "尾" * 100
    pieces = _build._pieces(text)
    assert "".join(pieces) == text and all(len(p) <= _build.MAX_SECTION_CHARS for p in pieces)
    assert any("台詞：章魚有三顆心臟" in p for p in pieces)
    assert _build._pieces("短") == ["短"]
