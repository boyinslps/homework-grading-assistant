import openpyxl
import pytest
from docx import Document
from docx.oxml.ns import qn

from assessor import api, export, store

from conftest import ANSWERS, CLASS, NAME, OTHER, judgement, report_item

EVIL = '=HYPERLINK("http://example.invalid","點我")'


@pytest.fixture(autouse=True)
def out(tmp_path, monkeypatch):
    monkeypatch.setenv("ASSESSOR_EXPORT", str(tmp_path / "out"))


def judged(batch, seat="40", name=NAME, confirm=True):
    code = api.import_items(batch, [report_item(ANSWERS, seat, name)])[0]["code"]
    store.submit_judgement(batch, code, judgement({"segment": "s01"}))
    if confirm:
        api.confirm_work(batch, code)
    return code


def test_excel_content_and_injection(report_batch):
    code = judged(report_batch)
    api.set_teacher_score(report_batch, code, "fb", comment="@SUM(A1:A9)")
    api.set_teacher_feedback(report_batch, code, praise=EVIL, suggestion="-1+1\x0b")
    api.confirm_work(report_batch, code)
    api.import_roster(report_batch, [{"class_name": CLASS, "seat": "1", "name": "+cmd|calc"}])
    wb = openpyxl.load_workbook(export.export_batch(report_batch)["excel"])
    cells = [c for ws in wb.worksheets for row in ws.iter_rows() for c in row]
    assert wb.sheetnames == ["總表", "逐項明細", "老師與機器人比較"]
    assert all(c.data_type != "f" for c in cells)
    risky = [c for c in cells if isinstance(c.value, str) and c.value.startswith(("=", "+", "-", "@"))]
    assert {c.value for c in risky} == {EVIL, "-1+1", "@SUM(A1:A9)", "+cmd|calc"}
    assert all(c.data_type == "s" and c.quotePrefix for c in risky)
    ws = wb["總表"]
    assert ws.freeze_panes == "A2"
    header = [c.value for c in ws[1]]
    rows = {r[header.index("座號")]: dict(zip(header, r)) for r in ws.iter_rows(min_row=2, values_only=True)}
    assert rows["40"]["姓名"] == NAME and rows["40"]["狀態"] == "已確認"
    assert rows["40"]["分數"] == rows["40"]["原始分"] == 38 and rows["40"]["原始滿分"] == 50  # 沒有 scale
    assert rows["40"]["檢核（30）"] == 20 and rows["41"]["狀態"] == "未繳" and rows["41"]["分數"] is None
    assert not any(isinstance(c.value, str) and code in c.value for c in cells)


def test_word_only_confirmed(report_batch):
    code = judged(report_batch)
    judged(report_batch, "41", OTHER, confirm=False)
    result = export.export_batch(report_batch)
    assert result["confirmed"] == 1 and result["total"] == 2
    doc = Document(result["word"])
    body = "\n".join([p.text for p in doc.paragraphs]
                     + [c.text for t in doc.tables for r in t.rows for c in r.cells])
    for wanted in (NAME, "40", "虛構六年級班", "分數　38", "部分做到", "做到什麼", "你有寫清楚", "可以改的地方", "再加一個例子"):
        assert wanted in body
    for banned in (OTHER, code, "s01", "待確認", "甲", "／50", "／30"):
        assert banned not in body
    assert doc.styles["Normal"].element.rPr.rFonts.get(qn("w:eastAsia")) == "微軟正黑體"
    assert doc.sections[0].footer.paragraphs[0].text == "made by 資訊老師黃博胤"


def test_one_page_each_and_none_confirmed(report_batch):
    judged(report_batch)
    judged(report_batch, "41", OTHER)
    doc = Document(export.export_batch(report_batch)["word"])
    assert [bool(p.paragraph_format.page_break_before) for p in doc.paragraphs if " 號" in p.text] == [False, True]
    for row in api.list_works_with_identity(report_batch):
        api.confirm_work(report_batch, row["code"], False)
    result = export.export_batch(report_batch)
    assert result["word"] is None and result["excel"].is_file()
