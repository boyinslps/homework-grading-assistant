"""指定資料夾來源（規格第 13 節）：認班級、認人、讀名單。只讀，不改不搬老師的檔案。

本模組會碰到姓名與檔名，只給 finder 用，MCP 程序不可 import。
"""
import csv
import hashlib
import io
import re
import time
import unicodedata
from pathlib import Path

from . import connections
from .adapters import _build
from .common import AssessorError, batch_dir, read_json, write_json

NO_CLASS = "未分班"
_HAN = "㐀-鿿"
_NOT_NAME = re.compile("行動|作業|報告|查證|查核|文件|作品|學習|影片|簡報|封面|心得|海報|版|第|草稿|定稿|修改|完成|分享")
SKIP_FILES = re.compile(r"^(~\$|\.)|^(desktop\.ini|thumbs\.db)$|\.(lnk|tmp|ini|db|part)$", re.I)
_CN = {c: i for i, c in enumerate("零一二三四五六七八九")}


# ---------- 文字解析 ----------

def nfkc(text) -> str:
    return unicodedata.normalize("NFKC", str(text or "")).strip()


def number(text: str) -> int | None:
    if text.isdigit():
        return int(text)
    if "十" in text:
        tens, _, ones = text.partition("十")
        return (_CN.get(tens, 1) if tens else 1) * 10 + (_CN.get(ones, 0) if ones else 0)
    return _CN.get(text)


_CLASS_PATTERNS = (
    re.compile(r"(?<![0-9])([1-6一二三四五六])\s*年級?\s*([0-9]{1,2}|[一二三四五六七八九十]{1,3})\s*班"),
    re.compile(r"(?<![0-9-])([1-6])([0-2][0-9])(?![0-9-])"),
    re.compile(r"(?<![0-9-])([0-9]-[0-9]{1,2})(?![0-9-])"),
)


def find_class(text: str):
    """回傳 (正規化班級, 比對到的字串)；找不到是 (None, "")。502、五年二班、5年02班 都是 "502"。"""
    s = nfkc(text)
    for i, pattern in enumerate(_CLASS_PATTERNS):
        m = pattern.search(s)
        if not m:
            continue
        if i == 2:
            return m.group(1), m.group(0)
        grade, cls = number(m.group(1)), number(m.group(2))
        if grade and cls:
            return "%d%02d" % (grade, cls), m.group(0)
    return None, ""


CANVA_LINK = re.compile(r"https://(?:canva\.link|(?:www\.)?canva\.com/design)/[A-Za-z0-9_\-/?=&%.]+")
# 學習單裡交 Canva 作品的：代號 → (資料夾名稱, 要下載的格式)
WORK_SHEETS = {"g4-L08": ("旅遊手冊", "pdf"), "g5-L12": ("行動影片", "mp4"), "g5-L12-fri": ("行動影片", "mp4")}


def canva_links(answers: list[dict]) -> list[str]:
    return CANVA_LINK.findall(" ".join(str(a.get("answer", "")) for a in answers))


def default_sheets(class_name: str) -> list[str]:
    return [s for s in WORK_SHEETS if s[1] == str(class_name)[:1]]


def works_folder(class_name: str, sheet: str) -> Path:
    """下載回來的作品放這裡。"""
    title = WORK_SHEETS[sheet][0] if sheet in WORK_SHEETS else "作品 " + sheet
    return connections.inbox() / ("%s %s" % (class_name, title))


# 每個下載資料夾有一個 .links.json：{檔名主幹: 下載時用的連結雜湊}。連結換了就重抓。
def link_id(url: str) -> str:
    return hashlib.sha256(str(url).encode("utf-8")).hexdigest()


def current_work(folder: Path, stem: str, url: str) -> Path | None:
    """這個連結已經抓下來的檔案；沒抓過或連結換了回 None。沒有紀錄的檔案（老師自己放的）照用。"""
    found = next((p for p in (folder / (stem + e) for e in (".mp4", ".pdf")) if p.is_file()), None)
    if not found or (read_json(folder / ".links.json", {}) or {}).get(stem) not in (None, link_id(url)):
        return None
    return found


def record_work(folder: Path, stem: str, url: str, path: str):
    """新檔下載成功之後才呼叫：記下連結，拿掉舊的另一種格式。"""
    for ext in (".mp4", ".pdf"):
        if (old := folder / (stem + ext)) != Path(path):
            old.unlink(missing_ok=True)
    record = read_json(folder / ".links.json", {}) or {}
    record[stem] = link_id(url)
    write_json(folder / ".links.json", record)


def works_file(class_name: str, sheet: str, seat, url: str) -> Path | None:
    if not str(seat).isdigit():
        return None
    return current_work(works_folder(class_name, sheet), "%s%02d" % (class_name, int(seat)), url)


def batch_works(batch: str) -> Path:
    """Classroom、資料夾來源的連結作品下載到批次裡（只在本機 data）。"""
    return batch_dir(batch) / "artwork"


def work_format(title: str) -> str:
    if re.search("影片|短片", title):
        return "mp4"
    return "pdf" if re.search("手冊|簡報|海報|文件|報告", title) else "auto"


def canon_class(name) -> str:
    return find_class(name)[0] or nfkc(name)


def compact(text: str) -> str:
    return re.sub(r"[\s_\-·．.]+", "", nfkc(text)).casefold()


def _clean_name(rest: str) -> str:
    m = re.match("[%s]+" % _HAN, rest)
    if not m:
        return ""
    name = _NOT_NAME.split(m.group(0))[0]
    return name if 2 <= len(name) <= 4 else ""


def parse_person(label: str, folder_class: str | None, roster: list[dict]):
    """從檔名或顯示名稱認人，回傳 {class_name, seat, name}；認不出回傳 None（不猜）。"""
    s = nfkc(label)
    seat = cls = None
    name = ""
    if m := re.search(r"(?<![0-9])([0-9]-[0-9]{1,2})-([0-9]{1,2})(?![0-9])", s):
        cls, seat = m.group(1), m.group(2)
        name = _clean_name(s[m.end():].lstrip(" _-"))
    elif m := re.search(r"(?<![0-9])([1-6][0-9]{2})([0-9]{2})(?![0-9])", s):
        cls, seat = m.group(1), m.group(2)
        name = _clean_name(s[m.end():].lstrip(" _-"))
    elif m := re.match(r"([1-6][0-9]{2})[-_ ]+([0-9]{1,2})(?![0-9])", s):
        cls, seat = m.group(1), m.group(2)
        name = _clean_name(s[m.end():].lstrip(" _-"))
    elif m := re.match(r"(?:座號)?([0-9]{1,2})(?![0-9])\s*號?[_\-\s.、]*", s):
        seat = m.group(1)
        name = _clean_name(s[m.end():])
    if seat is not None:
        seat = str(int(seat))
        if seat == "0":
            return None

    in_class = [p for p in roster if not folder_class or p["class_name"] in (folder_class, "")]
    hits = [p for p in in_class if p["name"] and compact(p["name"]) in compact(s)]
    if hits:
        longest = max(len(p["name"]) for p in hits)
        people = {(p["class_name"] or folder_class or "", p["seat"]): p for p in hits if len(p["name"]) == longest}
        if seat is not None:
            people = {k: v for k, v in people.items() if k[1] == seat}
        if len(people) != 1:
            return None
        (c, seat_found), person = next(iter(people.items()))
        return {"class_name": c or cls or NO_CLASS, "seat": seat_found, "name": person["name"]}
    if seat is None:
        return None
    if folder_class and cls and cls != folder_class:
        if find_class(folder_class)[0]:  # 檔名的班級和資料夾的班級對不起來
            return None
        cls = None
    classes = {p["class_name"] for p in roster if p["class_name"]}
    cls = folder_class or cls or (next(iter(classes)) if len(classes) == 1 else NO_CLASS)
    listed = next((p for p in roster if p["class_name"] in (cls, "") and p["seat"] == seat), None)
    if listed and listed["name"]:
        if name and name != listed["name"]:
            return None
        name = listed["name"]
    return {"class_name": cls, "seat": seat, "name": name}


# ---------- 名單 ----------

def _is_roster(path: Path) -> bool:
    return "名單" in path.stem and path.suffix.lower() in (".xlsx", ".csv")


def _rows(path: Path) -> list[list[str]]:
    if path.suffix.lower() == ".xlsx":
        import openpyxl
        book = openpyxl.load_workbook(path, read_only=True, data_only=True)
        try:
            raw = [list(r) for sheet in book.worksheets for r in sheet.iter_rows(values_only=True)]
        finally:
            book.close()
    else:
        data = path.read_bytes()
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("cp950", "replace")
        raw = list(csv.reader(io.StringIO(text)))
    cell = lambda v: "" if v is None else str(int(v)) if isinstance(v, float) and v.is_integer() else nfkc(v)
    return [[cell(v) for v in row] for row in raw]


def read_roster(path: Path, folder_class: str | None) -> list[dict]:
    """班級、座號、姓名；有標題列或沒有都可以。"""
    try:
        rows = _rows(path)
    except Exception:  # noqa: BLE001  原始訊息含路徑
        raise AssessorError("名單檔打不開，請確認是 xlsx 或 csv 而且沒有在 Excel 裡開著") from None
    columns, out = {}, []
    for row in rows:
        if not columns and any("姓名" in c for c in row):
            for i, c in enumerate(row):
                for key, word in (("name", "姓名"), ("seat", "座號"), ("class", "班")):
                    if word in c and key not in columns:
                        columns[key] = i
                        break
            continue
        if columns:
            get = lambda k: row[columns[k]] if k in columns and columns[k] < len(row) else ""
            cls, seat, name = get("class"), get("seat"), get("name")
        else:
            cls = seat = name = ""
            for c in filter(None, row):
                if re.fullmatch(r"[1-6][0-9]{4}", c):
                    cls, seat = c[:3], c[3:]
                elif re.fullmatch(r"[0-9]{1,2}號?", c) and not seat:
                    seat = c.rstrip("號")
                elif re.fullmatch("[%s·．]{2,8}" % _HAN, c) and "班" not in c and not name:
                    name = c
                elif not cls and find_class(c)[0]:
                    cls = c
        if re.fullmatch(r"[1-6][0-9]{4}", seat):
            cls, seat = cls or seat[:3], seat[3:]
        seat = seat.rstrip("號").strip()
        if seat.isdigit() and name:
            out.append({"class_name": canon_class(cls) or folder_class or "", "seat": str(int(seat)), "name": name})
    return out


def inbox_rosters() -> list[dict]:
    root = connections.inbox()
    out = []
    for path in [*root.glob("*名單*"), *root.glob("*/*名單*"), *root.glob("*/*/*名單*")]:
        if _is_roster(path) and not path.name.startswith("~$"):
            parent = path.parent.name if path.parent.parent.parent == root else None
            try:
                out += read_roster(path, canon_class(parent) if parent else None)
            except AssessorError:
                pass
    return out


# ---------- 指定資料夾 ----------

def _files(folder: Path) -> list[Path]:
    return [p for p in sorted(folder.iterdir())
            if p.is_file() and not SKIP_FILES.search(p.name) and not _is_roster(p)]


def scan(folder: Path):
    """回傳 (people {(班,座號): {class_name,seat,name,files}}, roster, 認不出的 [(班|None, 相對路徑)])。"""
    root_rosters = [p for p in connections.inbox().glob("*名單*") if _is_roster(p)]
    roster = []
    for path in root_rosters + [p for p in folder.glob("*名單*") if _is_roster(p)]:
        roster += read_roster(path, None)
    subdirs = [d for d in sorted(folder.iterdir()) if d.is_dir() and not SKIP_FILES.search(d.name)]
    for d in subdirs:
        for path in d.glob("*名單*"):
            if _is_roster(path):
                roster += read_roster(path, canon_class(d.name))
    known = {p["class_name"] for p in roster}
    people, unknown = {}, []

    def take(label, files, cls):
        person = parse_person(label, cls, roster)
        if not person:
            unknown.extend((cls, str(f.relative_to(folder))) for f in files)
            return
        entry = people.setdefault((person["class_name"], person["seat"]), dict(person, files=[]))
        entry["name"] = entry["name"] or person["name"]
        entry["files"] += files

    def person_dir(d, cls):
        files = [p for p in sorted(d.rglob("*")) if p.is_file() and not SKIP_FILES.search(p.name)
                 and not _is_roster(p)]
        if files:
            take(d.name, files, cls)

    for f in _files(folder):
        take(f.stem, [f], None)
    for d in subdirs:
        # 班級資料夾要看得出是班級；看不出的當成「一個人的資料夾」，名字才不會被當班級名稱交出去
        if find_class(d.name)[0] or re.search("班|組|社|隊", d.name) or canon_class(d.name) in known:
            cls = canon_class(d.name)
            for f in _files(d):
                take(f.stem, [f], cls)
            for sub in sorted(x for x in d.iterdir() if x.is_dir() and not SKIP_FILES.search(x.name)):
                person_dir(sub, cls)
        else:
            person_dir(d, None)
    return people, roster, unknown


def items() -> list[dict]:
    out = []
    for folder in sorted(connections.inbox().iterdir()):
        if not folder.is_dir() or SKIP_FILES.search(folder.name):
            continue
        try:
            people, roster, unknown = scan(folder)
        except (OSError, AssessorError):
            continue
        files = [f for p in people.values() for f in p["files"]] + [folder / rel for _, rel in unknown]
        if not files:
            continue
        classes = sorted({k[0] for k in people} | {c for c, _ in unknown if c})
        latest = max(f.stat().st_mtime for f in files)
        out.append({"title": folder.name, "classes": [c for c in classes if c != NO_CLASS] or classes,
                    "count": len(people), "updated": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(latest)),
                    "ref": {"folder": folder.name}, "search": folder.name})
    return out


def collect(item: dict, class_name: str):
    folder = connections.inbox() / item["ref"]["folder"]
    if not folder.is_dir():
        raise AssessorError("收件匣裡找不到這份作業的資料夾了")
    people, roster, unknown = scan(folder)
    units = []
    for (cls, _), p in people.items():
        if cls != class_name:
            continue
        units.append({"class_name": cls, "seat": p["seat"], "name": p["name"], "source": "folder",
                      "fp": _build.fingerprint(p["files"]), "link": None,
                      "load": lambda tmp, files=p["files"]: {"files": files, "texts": [], "notes": []}})
    roster = [dict(r, class_name=r["class_name"] or class_name) for r in roster]
    unmatched_names = [rel for cls, rel in unknown if cls in (None, class_name)]
    return units, [r for r in roster if r["class_name"] == class_name], unmatched_names, []
