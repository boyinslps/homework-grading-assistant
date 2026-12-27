"""畫面上的姓名一定要蓋住：辨識讀不到時，靠原文交叉檢查。虛構姓名。"""
import os

import docx
import pytest
from PIL import Image, ImageChops, ImageDraw
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.util import Emu, Pt

from assessor import api, ingest, redact, store
from assessor.adapters import _build, _office
from conftest import LOCAL_OCR

NAME = "王測明"
BOX = (7315200, 1097280)


# ---------- 交叉檢查的規則（不用 Office、不用 OCR） ----------

def quad(x0, y0, x1, y1):
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]


def check(tmp_path, lines, found):
    path = tmp_path / "p.jpg"
    Image.new("RGB", (800, 450), "white").save(path)
    note = ingest._cross_check(path, lines, found, [NAME], ())
    with Image.open(path) as im:
        return note, im.convert("RGB")


def line(text, q):
    return {"t": redact.mask(text, [NAME]), "q": q}


def test_enough_hits_leaves_page_alone(tmp_path):
    note, im = check(tmp_path, [line("作者 " + NAME, quad(.1, .5, .9, .7))], [[.1, .52, .4, .6]])
    assert note is None and im.getextrema()[0][0] == 255


def test_missed_name_with_position_covers_only_that_box(tmp_path):
    note, im = check(tmp_path, [line(NAME + "做的", quad(.1, .5, .5, .7)), line("標題", quad(.1, .1, .9, .2))], [])
    assert note == ingest.COVERED
    assert max(im.getpixel((240, 270))) < 60 and min(im.getpixel((400, 60))) > 240


def test_missed_name_without_position_blocks_the_page(tmp_path):
    note, im = check(tmp_path, [line(NAME, None)], [])
    assert note == ingest.BLOCKED and im.getpixel((5, 5)) != (255, 255, 255)


def test_name_broken_over_two_lines_blocks_the_page(tmp_path):
    note, _ = check(tmp_path, [line("王測", quad(.1, .1, .5, .2)), line("明", quad(.1, .2, .5, .3))], [])
    assert note == ingest.BLOCKED


def test_page_without_name_is_untouched(tmp_path):
    note, im = check(tmp_path, [line("章魚有三顆心臟", quad(.1, .1, .9, .2))], [])
    assert note is None and im.getextrema()[0][0] == 255


# ---------- 六種情況實際轉畫面、辨識、塗抹 ----------

real = pytest.mark.skipif(os.environ.get("ASSESSOR_TEST_OFFICE") != "1" or not redact.ocr_available(),
                          reason="要實際開 PowerPoint 並有 OCR")


def text(slide, x, y, value, size=40, color=None, turn=0):
    box = slide.shapes.add_textbox(Emu(x), Emu(y), Emu(BOX[0]), Emu(BOX[1]))
    box.rotation = turn
    run = box.text_frame.paragraphs[0].add_run()
    run.text, run.font.size = value, Pt(size)
    if color:
        run.font.color.rgb = RGBColor(*color)


def deck(path, name):
    """name=None：同樣版面但沒有姓名那一行，用來找出姓名的筆畫在哪些像素。"""
    p = Presentation()
    p.slide_width, p.slide_height = Emu(12191695), Emu(6858000)
    cases = ["一 正常", "二 和標題疊字", "三 被圖蓋一半", "四 顏色很淡", "五 歪斜", "六 字很小"]
    for i, title in enumerate(cases):
        s = p.slides.add_slide(p.slide_layouts[6])
        text(s, 731520, 365760, title)
        if i == 1:
            if name:
                text(s, 868680, 502920, name + "做的")
            continue
        if name:
            x = 2743200 if i == 4 else 914400
            text(s, x, 2743200, "作者 " + name, size={4: 44, 5: 7}.get(i, 40),
                 color=(225, 225, 225) if i == 3 else None, turn=38 if i == 4 else 0)
        if i == 2:
            s.shapes.add_shape(1, Emu(731520), Emu(3246120), Emu(BOX[0]), Emu(1371600))
    p.save(path)
    return path


def built(tmp_path, source, label):
    batch = store.create_batch(label, None, kind="any")
    codes, names, extra = api.register_people(batch, [{"class_name": "6-20", "seat": 40, "name": NAME}])
    pkg = _build.build(batch, codes[0], [source], names, extra)
    return pkg, store.work_dir(batch, codes[0])


@real
def test_six_cases_no_name_ink_survives(env, tmp_path, monkeypatch):
    monkeypatch.setenv("ASSESSOR_OCR_PYTHON", LOCAL_OCR)
    monkeypatch.delenv("ASSESSOR_NO_OFFICE", raising=False)
    try:
        pkg, d = built(tmp_path, deck(tmp_path / "a.pptx", NAME), "遮名")
        blank, b = built(tmp_path, deck(tmp_path / "b.pptx", None), "對照")
    finally:
        _office.close()
    assert pkg["status"] == "ready" and len(pkg["frames"]) == 6
    for f in pkg["frames"]:
        with Image.open(d / "raw_frames" / (f["id"] + ".jpg")) as named, \
                Image.open(b / "raw_frames" / (f["id"] + ".jpg")) as plain, Image.open(d / f["file"]) as out:
            ink = ImageChops.difference(named.convert("L"), plain.convert("L")).point(lambda v: 255 if v > 24 else 0)
            visible = out.convert("L").point(lambda v: 255 if v > 90 else 0)   # 沒被蓋黑
            leaked = ImageChops.multiply(ink, visible).histogram()[255]
            total = ink.histogram()[255]
        assert leaked <= total * 0.03, (f["id"], leaked, total)   # 圖片壓縮雜點以內
    # 沒有姓名的簡報不受影響
    for f in blank["frames"]:
        with Image.open(b / "raw_frames" / (f["id"] + ".jpg")) as raw, Image.open(b / f["file"]) as out:
            assert ImageChops.difference(raw.convert("L"), out.convert("L")).point(
                lambda v: 255 if v > 40 else 0).getbbox() is None
    assert not [p for p in blank["problems"] if p in (ingest.COVERED, ingest.BLOCKED)]


@real
def test_word_pages_carry_line_positions(env, tmp_path, monkeypatch):
    monkeypatch.delenv("ASSESSOR_NO_OFFICE", raising=False)
    d = docx.Document()
    d.add_paragraph("作者 " + NAME)
    d.add_paragraph("章魚有三顆心臟。")
    d.save(tmp_path / "a.docx")
    try:
        pkg, _ = built(tmp_path, tmp_path / "a.docx", "文件")
    finally:
        _office.close()
    lines = [x for rows in pkg["frame_lines"].values() for x in rows]
    assert any(redact.NAME_MARK in x["t"] and x["q"] for x in lines) and NAME not in str(pkg["frame_lines"])
    assert not [p for p in pkg["problems"] if p in (ingest.COVERED, ingest.BLOCKED)]


@pytest.mark.parametrize("raw, expected", [
    ("我的查證\n50316林小假\n內容", "我的查證\n〔班級〕16〔姓名〕\n內容"),
    ("林小假   50310", "〔姓名〕   〔班級〕10"),
    ("503 16 林小假", "〔班級〕 16 〔姓名〕"),
    ("50316 這是一句很長的內容，不可以遮掉", "〔班級〕16 這是一句很長的內容，不可以遮掉"),
    ("第 503 頁有寫", "第 〔班級〕 頁有寫"),
])
def test_unlisted_name_next_to_seat_is_masked(raw, expected):
    from assessor import redact
    once = redact.mask(raw, ["王大明"], ["503"])
    assert once == expected and redact.mask(once, ["王大明"], ["503"]) == once
