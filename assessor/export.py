"""匯出 Excel 與 Word（規格第 9 節）。含姓名，只給老師本機用。"""
import importlib
import json
import os
import re
import time
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from . import api
from .common import ROOT, AssessorError
from .scoring import DONE

SIGN = "made by 資訊老師黃博胤"
AUTHOR = "資訊老師黃博胤"
FONT = "微軟正黑體"
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
_RESULT = {"yes": "做到", "no": "沒做到", "unsure": "不確定", None: ""}


def export_dir() -> Path:
    return Path(os.environ.get("ASSESSOR_EXPORT") or ROOT / "匯出")


def _clean(value) -> str:
    return _CONTROL.sub("", str(value if value is not None else ""))


# ---------- Excel ----------

def put_value(cell, value):
    """字串一律當純文字，不讓 = 開頭變公式。"""
    if isinstance(value, str):
        text = _clean(value)
        cell.value = text
        cell.data_type = "s"
        if text.lstrip().startswith(("=", "+", "-", "@")):
            cell.quotePrefix = True
    else:
        cell.value = value


def _sheet(ws, header, rows, widths):
    for r, values in enumerate([header, *rows], 1):
        for c, value in enumerate(values, 1):
            cell = ws.cell(r, c)
            put_value(cell, value)
            cell.alignment = Alignment(vertical="top", wrap_text=True)
            if r == 1:
                cell.font = Font(bold=True, color="1E293B")
                cell.fill = PatternFill("solid", fgColor="E3F3FD")
    for i, width in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = width
    ws.freeze_panes = "A2"


def _status(row) -> str:
    if row["confirmed"]:
        return "已確認"
    return "未繳" if not row["has_work"] else "未確認（%s）" % row["label"]


def _write_excel(data, path):
    scored = [i for i in data["rubric"]["items"] if i["mode"] != "feedback"]
    titles = {i["id"]: i["title"] for i in data["rubric"]["items"]}
    wb = Workbook()
    ws = wb.active
    ws.title = "總表"
    header = ["班級", "座號", "姓名", *["%s（%d）" % (i["title"], i["max"]) for i in scored],
              "分數", "原始分", "原始滿分", "待確認", "狀態", "做到什麼", "可以改的地方"]
    rows, detail = [], []
    for row in data["rows"]:
        items = {i["id"]: i for i in row["items"]}
        who = [row["class_name"], row["seat"], row["name"]]
        rows.append([*who, *[items.get(i["id"], {}).get("points") for i in scored], row["final"], row["total"], row["max"],
                     "、".join(titles.get(p, p) for p in row["pending"]), _status(row),
                     row["praise"], row["suggestion"]])
        for item in row["items"]:
            points = None if item["mode"] == "feedback" else item.get("points")
            detail.append([*who, item["title"], "", points, item["max"], item["status"], item.get("comment") or ""])
            for check in item.get("checks") or []:
                result = _RESULT.get(check.get("result"), "")
                note = "；".join(x for x in (check.get("problem"), check.get("comment")) if x and x != result)
                detail.append([*who, item["title"], check.get("label") or check["desc"], check["points"], check["max"],
                               result, note])
    _sheet(ws, header, rows, [9, 6, 12, *[16] * len(scored), 7, 8, 9, 20, 20, 40, 40])
    _sheet(wb.create_sheet("逐項明細"), ["班級", "座號", "姓名", "項目", "檢核點", "得分", "配分", "狀態", "評語"],
           detail, [9, 6, 12, 22, 40, 7, 7, 10, 60])
    compare = api.comparison(data["batch"]["id"])
    _sheet(wb.create_sheet("老師與機器人比較"),
           ["班級", "座號", "姓名", "老師分數", "機器人分數", "差距", "老師理由", "沒看機器人就評"],
           [[x["class_name"], x["seat"], x["name"], x["teacher"], x["robot"], x["gap"], x["reason"],
             "是" if x["blind"] else "否"] for x in compare["rows"]], [9, 6, 12, 10, 12, 6, 50, 16])
    wb.properties.creator = AUTHOR
    wb.save(path)


# ---------- Word ----------

def _font(style_or_run, size=None):
    font = style_or_run.font
    font.name = FONT
    fonts = style_or_run.element.get_or_add_rPr().get_or_add_rFonts()
    for key in ("w:eastAsia", "w:ascii", "w:hAnsi", "w:cs"):
        fonts.set(qn(key), FONT)
    if size:
        font.size = Pt(size)


def _para(doc, text, size=12, bold=False, before=0, after=6):
    p = doc.add_paragraph()
    fmt = p.paragraph_format
    fmt.space_before, fmt.space_after = Pt(before), Pt(after)
    run = p.add_run(_clean(text))
    run.bold = bold
    run.font.size = Pt(size)
    return p


def _level(item) -> str:
    points = item["points"] or 0
    return "做到" if points >= item["max"] else "部分做到" if points > 0 else "還沒做到"


def _write_word(title, rows, path):
    doc = Document()
    normal = doc.styles["Normal"]
    _font(normal, 12)
    normal.font.color.rgb = RGBColor(0x1E, 0x29, 0x3B)
    lang = normal.element.get_or_add_rPr().makeelement(qn("w:lang"), {qn("w:eastAsia"): "zh-TW"})
    normal.element.rPr.append(lang)
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Cm(21), Cm(29.7)
    sec.left_margin = sec.right_margin = sec.top_margin = Cm(2)
    sec.bottom_margin = Cm(1.8)
    foot = sec.footer.paragraphs[0]
    foot.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    run = foot.add_run(SIGN)
    run.font.size = Pt(8)
    run.font.color.rgb = RGBColor(0x64, 0x74, 0x8B)

    for n, row in enumerate(rows):
        head = _para(doc, "%s 班 %s 號　%s" % (row["class_name"], row["seat"], row["name"]), 18, True)
        head.paragraph_format.page_break_before = n > 0
        _para(doc, title, 13)
        if row["final"] is not None:  # 只放換算分，學生不會看到兩套數字
            _para(doc, "分數　%d" % row["final"], 16, True, before=6, after=10)
        # 老師直接給總分時可能有沒定案的項目，那些不列
        scored = [i for i in row["items"] if i["mode"] != "feedback" and i["status"] == DONE]
        values = [("項目", "表現")] + [(i["title"], _level(i)) for i in scored]
        table = doc.add_table(rows=1, cols=2) if scored else None
        if table:
            table.style = "Table Grid"
        else:
            values = []
        for r, pair in enumerate(values):
            cells = table.rows[0].cells if r == 0 else table.add_row().cells
            for c, text in enumerate(pair):
                cells[c].width = Cm(12 if c == 0 else 4)
                cells[c].text = _clean(text)
                if r == 0:
                    cells[c].paragraphs[0].runs[0].bold = True
        for heading, key in (("做到什麼", "praise"), ("可以改的地方", "suggestion")):
            if str(row[key] or "").strip():
                _para(doc, heading, 14, True, before=14)
                _para(doc, row[key], 13)
    doc.core_properties.author = AUTHOR
    doc.core_properties.last_modified_by = AUTHOR
    doc.save(path)


# ---------- 評分平台（格式見 docs/評分平台匯入格式.md） ----------

_CN = {c: n for n, c in enumerate("一二三四五六七八九", 1)}
_CN["十"] = 10


def grade_class(text) -> tuple[int, int] | None:
    """「502」「5-2」「五年二班」→ (5, 2)；拆不出年級班級回傳 None。"""
    text = str(text or "").strip()
    text = re.sub(r"[一二三四五六七八九十]", lambda m: str(_CN[m.group()]), text)
    m = re.fullmatch(r"([1-6])(0[1-9]|1\d|20)班?", text) or re.fullmatch(r"([1-6])\D+?(\d{1,2})班?", text)
    if not m or not 1 <= int(m.group(2)) <= 20:
        return None
    return int(m.group(1)), int(m.group(2))


def platform_dir() -> Path | None:
    env = os.environ.get("ASSESSOR_PLATFORM_DIR")
    if env:
        return Path(env)
    try:
        connections = importlib.import_module("assessor.connections")
        if hasattr(connections, "platform_dir"):
            found = connections.platform_dir()
        else:
            found = connections.status().get("platform")
            found = found.get("path") if isinstance(found, dict) else None
    except Exception:  # noqa: BLE001  沒接平台
        return None
    return Path(found) if found else None


def _classroom_ids(batch) -> dict | None:
    """這份作業是從 Classroom 讀的話，回傳 {courseId, courseWorkId}，查不到就 None。"""
    source = batch.get("source") or {}
    if source.get("type") != "classroom":
        return None
    try:
        ref = importlib.import_module("assessor.finder")._lookup(source["key"])["ref"]
        return {"courseId": ref["course"], "courseWorkId": ref["work"]}
    except Exception:  # noqa: BLE001  查不到時平台讓老師自己選
        return None


def _entry(row, person, qids):
    where = grade_class(row["class_name"])
    if not where:
        return "班級看不出年級和班"
    if not str(row["seat"]).isdigit():
        return "沒有座號"
    if row["final"] is None:
        return "沒有分數"
    source_id = str(person.get("source_id") or "")
    sheet = source_id.split("__")[0] if person.get("source") == "firebase" and "__" in source_id else None
    scores, details = {}, {}
    for item in row["items"]:
        if item["mode"] == "feedback" or item.get("points") is None:
            continue
        key = qids.get(item["id"]) or item["id"]
        scores[key] = item["points"]
        details[key] = {"mode": "checklist", "title": item["title"], "points": item["max"],
                        "note": item.get("comment") or "", "confirmed": True,
                        "checks": [{"desc": c.get("label") or c["desc"], "pts": c["max"],
                                    "ok": c.get("result") == "yes", "ev": ""} for c in item.get("checks") or []]}
    feedback = "\n".join("%s：%s" % (head, str(row[key]).strip()) for head, key in
                         (("做到什麼", "praise"), ("可以改的地方", "suggestion")) if str(row[key] or "").strip())
    return {"grade": where[0], "className": where[1], "seat": int(row["seat"]), "worksheetId": sheet,
            "classroom": None, "aiScore": row["final"], "aiMax": 100, "aiScores": scores, "aiDetails": details,
            "aiFlags": [], "aiFeedback": _clean(feedback)}


def to_platform(batch: str) -> dict:
    """把老師已確認的成績寫進評分平台的 grade-inbox。回傳 {count, skipped:[{who, reason}], file}。"""
    base = platform_dir()
    if not base or not base.is_dir():
        raise AssessorError("還沒連接評分平台，請先到「設定」連接")
    data = api.export_data(batch)
    people = {w["code"]: w for w in api.list_works_with_identity(batch)}
    try:
        items = api.store.batch_rubric(batch).get("items") or []
    except AssessorError:
        items = []
    qids = {i["id"]: i.get("qid") for i in items}
    classroom = _classroom_ids(data["batch"])
    entries, skipped = [], []
    for row in data["rows"]:
        if not row["confirmed"]:
            continue
        entry = _entry(row, people.get(row["code"], {}), qids)
        if isinstance(entry, str):
            skipped.append({"who": "%s 班 %s 號" % (row["class_name"], row["seat"]), "reason": entry})
            continue
        entry["classroom"] = classroom
        entries.append(entry)
    if not entries:
        raise AssessorError("沒有可以送出的成績：要先確認作品" if not skipped else
                            "沒有可以送出的成績：%s" % skipped[0]["reason"])
    inbox = base / "grade-inbox"
    inbox.mkdir(exist_ok=True)
    name = "%s.json" % data["batch"]["id"]
    body = {"format": "grade-inbox/1", "source": "通用作業評量助手", "batch": data["batch"]["id"],
            "title": data["batch"]["title"], "createdAt": time.strftime("%Y-%m-%dT%H:%M:%S"), "entries": entries}
    tmp = inbox / (name + ".tmp")
    tmp.write_text(json.dumps(body, ensure_ascii=False, indent=1), "utf-8")
    tmp.replace(inbox / name)
    return {"count": len(entries), "skipped": skipped, "file": name}


# ---------- 入口 ----------

def export_batch(batch: str) -> dict:
    """回傳 {excel: Path, word: Path|None, confirmed, total}。沒有已確認的作品就不做 Word。"""
    data = api.export_data(batch)
    out = export_dir()
    out.mkdir(parents=True, exist_ok=True)
    title = data["batch"]["title"]
    stem = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", title).strip(" ._")[:40] or batch
    stem = "%s_%s_%s" % (stem, batch, time.strftime("%Y%m%d-%H%M%S"))
    confirmed = [r for r in data["rows"] if r["confirmed"]]
    excel = out / (stem + "_成績.xlsx")
    word = out / (stem + "_回饋單.docx") if confirmed else None
    try:
        _write_excel(data, excel)
        if word:
            _write_word(title, confirmed, word)
    except PermissionError:
        raise AssessorError("檔案正在使用中，請先關閉後再匯出") from None
    return {"excel": excel, "word": word, "confirmed": len(confirmed), "total": len(data["rows"])}
