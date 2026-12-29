"""學生主名單：老師匯入的班級、座號、姓名，DPAPI 加密存在本機 data/roster.bin。

只有本機老師頁面與匯入程序可以用；MCP 程序禁止 import（姓名不可進到 AI）。
"""
import csv
import io
import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree

from .common import AssessorError, data_root
from .identity_read import read_map
from .identity_write import write_map
from .intake import nfkc

FORMATS = (".xlsx", ".xlsm", ".csv", ".tsv", ".txt", ".docx", ".ods")
_CLASS = re.compile(r"(?<![0-9])([1-6](?:0[1-9]|[1-9][0-9]))(?![0-9])")
_GRADE = "一二三四五六"


def _path() -> Path:
    return data_root() / "roster.bin"


def load() -> dict:
    """{班級: {座號: 姓名}}"""
    return read_map(_path()).get("classes") or {}


def _ods(path: Path):
    ns = "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}"
    with zipfile.ZipFile(path) as z:
        root = ElementTree.fromstring(z.read("content.xml"))
    for table in root.iter(ns + "table"):
        rows = []
        for row in table.iter(ns + "table-row"):
            cells = []
            for cell in row:
                repeat = min(int(cell.get(ns + "number-columns-repeated", "1")), 50)
                cells += ["".join(cell.itertext())] * repeat
            rows.append(cells)
        yield table.get(ns + "name") or "", rows


def _tables(path: Path):
    """逐張工作表回傳 (名稱, 列)。"""
    suffix = path.suffix.lower()
    if suffix in (".xlsx", ".xlsm"):
        import openpyxl
        book = openpyxl.load_workbook(path, read_only=True, data_only=True)
        try:
            return [(s.title, [list(r) for r in s.iter_rows(values_only=True)]) for s in book.worksheets]
        finally:
            book.close()
    if suffix == ".ods":
        return list(_ods(path))
    if suffix == ".docx":
        import docx
        return [("", [[c.text for c in r.cells] for r in t.rows]) for t in docx.Document(str(path)).tables]
    data = path.read_bytes()
    try:
        text = data.decode("utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp950", "replace")
    if suffix == ".csv":
        return [("", list(csv.reader(io.StringIO(text))))]
    return [("", [re.split(r"[\t,，]+|\s+", line.strip()) for line in text.splitlines()])]


def _cell(v) -> str:
    if v is None:
        return ""
    return str(int(v)) if isinstance(v, float) and v.is_integer() else nfkc(str(v)).strip()


def _class_in(text: str) -> str:
    text = nfkc(text)
    if m := re.search("([%s])年([0-9]{1,2})班" % _GRADE, text):
        return "%d%02d" % (_GRADE.index(m.group(1)) + 1, int(m.group(2)))
    if m := re.search(r"([1-6])\s*年\s*([0-9]{1,2})\s*班", text):
        return "%s%02d" % (m.group(1), int(m.group(2)))
    m = _CLASS.search(text)
    return m.group(1) if m else ""


def _header(row: list[str]) -> dict:
    found = {}
    for i, c in enumerate(row):
        c = c.replace(" ", "")
        for key, words in (("name", ("姓名", "學生姓名")), ("seat", ("座號",)), ("grade", ("年級",)),
                           ("class", ("班級", "班別", "班"))):
            if key not in found and any(w in c for w in words) and not (key == "class" and "座號" in c):
                found[key] = i
                break
    return found if "name" in found else {}


def parse_rows(rows: list[list], default_class: str = "") -> tuple[list[tuple[str, str, str]], int]:
    """回傳 ([(班級, 座號, 姓名)], 看起來有姓名但讀不出班級座號的列數)。"""
    columns, out, skipped, current = {}, [], 0, default_class
    for raw in rows:
        row = [_cell(v) for v in raw]
        head = _header(row)
        if head:
            columns = head
            continue
        if not any(row):
            continue
        cls = seat = name = ""
        if columns:
            get = lambda k: row[columns[k]] if k in columns and columns[k] < len(row) else ""
            cls, seat, name, grade = get("class"), get("seat"), get("name"), get("grade")
            if grade and cls.isdigit() and len(cls) <= 2:
                grade = str(_GRADE.index(grade[0]) + 1) if grade[0] in _GRADE else grade[0]
                cls = "%s%02d" % (grade, int(cls))
            cls = _class_in(cls) or cls
        for c in filter(None, row):
            if re.fullmatch(r"[1-6][0-9]{4}", c) and not (cls and seat):
                cls, seat = cls or c[:3], seat or c[3:]
            elif not columns and re.fullmatch(r"[1-6](0[1-9]|[1-9][0-9])", c) and not cls:
                cls = c
            elif not columns and re.fullmatch(r"[0-9]{1,2}號?", c) and not seat:
                seat = c
            elif not columns and not name and re.fullmatch(r"[\u3400-\u9fff·．]{2,8}", c) and not re.search("班|年級|座號", c):
                name = c
        if not (seat or name) and _class_in(" ".join(row)):  # 「五年2班」這種分段標題
            current = _class_in(" ".join(row))
            continue
        seat = seat.rstrip("號")
        if re.fullmatch(r"[1-6][0-9]{4}", seat):
            cls, seat = cls or seat[:3], seat[3:]
        cls = cls or current
        name = re.sub(r"\s+", "", name)
        if name and cls and seat.isdigit() and int(seat):
            out.append((cls, str(int(seat)), name))
        elif name and seat:
            skipped += 1
    return out, skipped


def import_file(path: Path, filename: str = "") -> dict:
    """讀一個名單檔併進主名單：檔裡有的班級整班換新，其他班保留。回傳只含數量。"""
    path, filename = Path(path), filename or Path(path).name
    if path.suffix.lower() not in FORMATS:
        raise AssessorError("讀不了這種檔案。請另存成 xlsx、csv、ods、docx 或 txt")
    try:
        tables = _tables(path)
    except Exception:  # noqa: BLE001  原始訊息含路徑
        raise AssessorError("名單檔打不開，請確認沒有加密，也沒有在 Excel 裡開著") from None
    found, skipped = {}, 0
    for sheet, rows in tables:
        people, bad = parse_rows(rows, _class_in(sheet) or _class_in(Path(filename).stem))
        skipped += bad
        for cls, seat, name in people:
            found.setdefault(cls, {})[seat] = name
    if not found:
        raise AssessorError("找不到學生。表格要有班級、座號、姓名（班級也可以寫在工作表名稱）")
    classes = load()
    classes.update(found)
    data_root().mkdir(parents=True, exist_ok=True)
    write_map(_path(), {"classes": classes})
    return {"classes": len(found), "students": sum(map(len, found.values())), "skipped": skipped}


def rows(class_name: str) -> list[dict]:
    return [{"class_name": class_name, "seat": s, "name": n} for s, n in (load().get(class_name) or {}).items()]


def edit(class_name: str, seat: str, name: str, old_seat: str = "") -> dict:
    """老師在名單頁改一個人；name 空白＝刪掉 old_seat（或 seat）。回傳只含人數。"""
    cls, seat, name, old_seat = (nfkc(str(x or "")).strip() for x in (class_name, seat, name, old_seat))
    if not cls or not (seat or old_seat):
        raise AssessorError("要有班級和座號")
    if name and not (seat.isdigit() and 0 < int(seat) < 100):
        raise AssessorError("座號要是 1 到 99 的數字")
    seat = str(int(seat)) if seat.isdigit() else seat
    classes = load()
    people = classes.setdefault(cls, {})
    if name and seat != old_seat and seat in people:
        raise AssessorError(f"{cls} 班 {seat} 號已經有人了")
    people.pop(old_seat or seat, None)
    if name:
        people[seat] = name
    if not people:
        classes.pop(cls)
    data_root().mkdir(parents=True, exist_ok=True)
    write_map(_path(), {"classes": classes})
    return {"students": len(people)}
