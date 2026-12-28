"""學期成績（規格見 docs/學期成績_規格.md）。含姓名，只給老師的本機頁面用，MCP 程序不可 import。

資料在 data/學期成績/：設定.json（配分）、快照.json（評分平台成績，只讀抓回來的）、手改.json。
分數算法和 web/app.js 的 semTotal 是同一套，改一邊要改另一邊。
"""
import json
import math
import re
import time
from contextlib import contextmanager
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from . import api, export, rubric, sources, store
from .common import AssessorError, data_root, locked, now, write_json

ORIGINS = ("teacher", "confirmed", "platform", "assistant", "calc", "none")
_BROKEN = "學期成績的檔案「%s」讀不懂，請先修好再試"


# ---------- 檔案 ----------

def folder() -> Path:
    return data_root() / "學期成績"


@contextmanager
def _lock():
    with locked(folder() / "寫入.lock"):
        yield


def _read(name: str, default):
    path = folder() / name
    for i in range(50):
        try:
            data = json.loads(path.read_text("utf-8-sig"))
            break
        except FileNotFoundError:
            return default
        except PermissionError:
            if i == 49:
                raise
            time.sleep(0.05)
        except ValueError:
            raise AssessorError(_BROKEN % name) from None
    if not isinstance(data, dict):
        raise AssessorError(_BROKEN % name)
    return data


def _number(value) -> float | int | None:
    """有限的數字（整數值回傳 int）；其他回傳 None。"""
    if isinstance(value, bool):
        return None
    try:
        n = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(n):
        return None
    return int(n) if n == int(n) else n


def _steps(value) -> list | None:
    """評分平台分數的分段換算；沒設定就照原分。"""
    if not value:
        return None
    rubric.check_steps(value)
    return value


def load_config() -> dict:
    """沒有設定檔時回傳空的設定。"""
    raw = _read("設定.json", {})
    missing = raw.get("missing") or {}
    cap = _number(raw.get("cap"))
    try:
        groups = [{"id": str(g["id"]), "title": str(g.get("title") or g["id"]),
                   "classes": [str(c) for c in g.get("classes") or []],
                   "columns": [{"id": str(c["id"]), "title": str(c.get("title") or c["id"]),
                                "weight": max(0, _number(c.get("weight")) or 0),
                                "include": c.get("include") is not False,
                                "batches": {str(k): str(v) for k, v in (c.get("batches") or {}).items() if v},
                                "worksheet": str(c["worksheet"]) if c.get("worksheet") else None,
                                "calc": c.get("calc") is True,
                                "regrade": c.get("regrade") is True, "steps": _steps(c.get("steps"))} for c in g.get("columns") or []]}
                  for g in raw.get("groups") or []]
    except (KeyError, TypeError, AttributeError):
        raise AssessorError(_BROKEN % "設定.json") from None
    return {"groups": groups,
            "missing": {"mode": "score" if missing.get("mode") == "score" else "skip",
                        "score": max(0, _number(missing.get("score")) or 0)},
            "cap": cap if cap and cap > 0 else 100}


def save_config(cfg: dict):
    with _lock():
        write_json(folder() / "設定.json", cfg)


def update_column(group_id: str, column_id: str, weight=None, include=None):
    with _lock():
        cfg = load_config()
        column = next((c for g in cfg["groups"] if g["id"] == group_id for c in g["columns"] if c["id"] == column_id), None)
        if not column:
            raise AssessorError("找不到這個作業欄")
        if weight is not None:
            n = _number(weight)
            if n is None or not 0 <= n <= 10000:
                raise AssessorError("配分要是 0 以上的數字")
            column["weight"] = n
        if include is not None:
            column["include"] = include is True
        write_json(folder() / "設定.json", cfg)


def set_missing(mode: str, score=None):
    with _lock():
        cfg = load_config()
        if mode not in ("skip", "score"):
            raise AssessorError("格式不對")
        cfg["missing"]["mode"] = mode
        if score is not None:
            n = _number(score)
            if n is None or not 0 <= n <= cfg["cap"]:
                raise AssessorError("分數超出範圍")
            cfg["missing"]["score"] = n
        write_json(folder() / "設定.json", cfg)


def _group_of(cfg: dict, class_name: str) -> dict:
    group = next((g for g in cfg["groups"] if class_name in g["classes"]), None)
    if not group:
        raise AssessorError("設定裡沒有這個班級")
    return group


def set_score(class_name: str, seat: str, column_id: str, score):
    """老師手改一格；score=None 代表恢復原本的分數。"""
    cfg = load_config()
    if column_id not in [c["id"] for c in _group_of(cfg, class_name)["columns"]]:
        raise AssessorError("找不到這個作業欄")
    seat = sources._seat(seat)
    if not seat:
        raise AssessorError("沒有座號")
    n = None
    if score is not None:
        n = _number(score)
        if n is None or not 0 <= n <= cfg["cap"]:
            raise AssessorError("分數要是 0 到 %s" % cfg["cap"])
    with _lock():
        edits = _read("手改.json", {})
        cells = edits.setdefault(class_name, {}).setdefault(seat, {})
        if n is None:
            cells.pop(column_id, None)
        else:
            cells[column_id] = {"score": n, "at": now()}
        write_json(folder() / "手改.json", edits)


# ---------- 評分平台快照（Firestore 只讀） ----------

def _answered(value) -> bool:
    """對照評分平台 teacher.html 的 isAnswered。"""
    if value is None or value is False:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (int, float)):
        return value is True or value != 0
    if isinstance(value, list):
        return any(_answered(v) for v in value)
    if isinstance(value, dict):
        return any(_answered(v) for v in value.values())
    return True


def _part(sub: dict, key: str) -> dict:
    value = sub.get(key)
    return value if isinstance(value, dict) else {}


def _open_answers(sub: dict) -> dict:
    out = dict(_part(sub, "openAnswers"))
    for q, v in _part(sub, "bonusAnswers").items():
        out.setdefault(q, v.get("given") if isinstance(v, dict) else v)
    return out


def _has_content(sub: dict) -> bool:
    values = list(_part(sub, "answers").values()) + list(_open_answers(sub).values())
    for key in ("scoreAnswers", "experienceAnswers"):
        values += [v.get("given") for v in _part(sub, key).values() if isinstance(v, dict)]
    return any(_answered(v) for v in values)


def _stamp(sub: dict) -> float:
    text = str(sub.get("submittedAt") or "")
    try:
        return time.mktime(time.strptime(text[:19], "%Y-%m-%dT%H:%M:%S"))
    except (ValueError, OverflowError):
        return 0


def _class_shape(subs: list[dict]) -> tuple[dict, set]:
    """（題號→題型, 加分題）：對照 teacher.html 的 currentQtypes／bonusSet（只看近期繳交）。"""
    bonus = {str(q) for s in subs for q in s.get("bonusQids") or []}
    recent = sorted((s for s in subs if not s.get("manual")), key=_stamp, reverse=True)
    types, counts, n = {}, {}, 0
    if recent:
        cut = _stamp(recent[0]) - 3 * 86400
        for sub in recent:
            if _stamp(sub) and _stamp(sub) < cut:
                continue
            n += 1
            own = _part(sub, "qtypes")
            for answers, fallback in ((_part(sub, "scoreAnswers"), "score"), (_part(sub, "experienceAnswers"), "experience"),
                                      (_open_answers(sub), None)):
                for q in answers:
                    types.setdefault(q, "open" if fallback is None else own.get(q) or fallback)
                    counts[q] = counts.get(q, 0) + 1
    return {q: t for q, t in types.items() if counts[q] >= n * 0.3}, bonus


def _passed(record, experience: bool) -> bool:
    if not isinstance(record, dict):
        return False
    if record.get("isCorrect"):
        return True
    given = record.get("given")
    return bool(experience and record.get("correct") in (None, "", []) and isinstance(given, (str, int, float))
                and not isinstance(given, bool) and _answered(given))


def calc_score(sub: dict, scoring: dict | None, qtypes: dict, bonus: set, questions=None):
    """全是客觀題的學習單換算成分數（teacher.html 的 calcScore）。有開放題或沒有可判的題目回傳 None。"""
    bonus = bonus | {str(q) for q in sub.get("bonusQids") or []}
    if any(q not in bonus for q in _open_answers(sub)) or \
            any(t == "open" and q not in bonus for q, t in qtypes.items()) or \
            any(isinstance(q, dict) and q.get("qid") and q["qid"] not in bonus for q in questions or []):
        return None
    scoring = scoring or {}
    base = _number(scoring.get("base"))
    base = base or 100
    deduction = _number(scoring.get("deduction"))
    deduction = 1 if scoring.get("deduction") is None else deduction or 0
    points = scoring.get("itemPoints") or {}

    def worth(q):
        return deduction if points.get(q) is None else _number(points[q]) or 0

    experience, own = _part(sub, "experienceAnswers"), _part(sub, "qtypes")
    combine = {**_part(sub, "scoreAnswers"), **experience}

    def is_experience(q):
        return q in experience or own.get(q) == "experience"

    qids = [q for q in combine if q not in bonus and not is_experience(q)]
    # 整題沒交的計分題照扣
    qids += [q for q, t in qtypes.items() if t not in ("open", "experience") and q not in combine
             and q not in bonus and own.get(q) not in ("open", "experience")]
    extra = sum(worth(q) for q in combine if q in bonus and _passed(combine[q], q in experience))
    extra += _number(sub.get("bonusScore")) or 0
    only_experience = not qids and any(q not in bonus for q in combine)
    if not qids and not only_experience and not extra:
        return None
    lost = sum(worth(q) for q in qids if not _passed(combine.get(q), q in experience))
    objective = max(0, base - lost) if qids or only_experience else 0
    return int(math.floor(objective + extra + 0.5))


def refresh_snapshot() -> dict:
    """重新讀評分平台。任何一步失敗都丟例外，舊快照原封不動。"""
    cfg = load_config()
    classes = [c for g in cfg["groups"] for c in g["classes"]]
    if not classes:
        raise AssessorError("還沒有學期成績的設定")
    token = sources._token()
    roster = {c: [{"seat": p["seat"], "name": p["name"]} for p in sources._roster(token, c)] for c in classes}

    wanted = {}  # 學習單 -> {班級: 要不要換算}
    for group in cfg["groups"]:
        for column in group["columns"]:
            sheet = column["worksheet"]
            if not sheet:
                continue
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,60}", sheet):
                raise AssessorError("作業代號格式不對")
            for class_name in group["classes"]:
                flags = wanted.setdefault(sheet, {})
                flags[class_name] = flags.get(class_name, False) or column["calc"]

    settings = {}
    if any(flag for flags in wanted.values() for flag in flags.values()):
        settings = {d["name"].rsplit("/", 1)[-1]: sources._fields(d) for d in sources._list(token, "worksheets")}

    scores = {}
    for sheet, flags in wanted.items():
        rows = sources._request(token, "POST", sources.DOCS_URL + ":runQuery", {"structuredQuery": {
            "from": [{"collectionId": "submissions"}],
            "where": {"fieldFilter": {"field": {"fieldPath": "worksheetId"}, "op": "EQUAL",
                                      "value": {"stringValue": sheet}}}}})
        subs = [sources._fields(r["document"]) for r in rows if r.get("document")]
        for class_name, calc in flags.items():
            grade, number = sources._class_parts(class_name)
            mine = [s for s in subs if _number(s.get("grade")) == grade and _number(s.get("className")) == number]
            qtypes, bonus = _class_shape(mine)
            by_seat = {}
            for sub in sorted(mine, key=_stamp):
                by_seat.setdefault(sources._seat(sub.get("studentId")), []).append(sub)
            found = {}
            for seat, history in by_seat.items():
                graded = [s for s in history if _number(s.get("totalScore")) is not None]
                if graded:
                    found[seat] = {"score": _number(graded[-1]["totalScore"]), "origin": "platform"}
                elif calc and _has_content(history[-1]):
                    sheet_cfg = settings.get(sheet) or {}
                    value = calc_score(history[-1], sheet_cfg.get("scoring"), qtypes, bonus, sheet_cfg.get("questions"))
                    if value is not None:
                        found[seat] = {"score": value, "origin": "calc"}
            scores.setdefault(sheet, {})[class_name] = found

    snapshot = {"read_at": now(), "scores": scores, "roster": roster}
    with _lock():
        write_json(folder() / "快照.json", snapshot)
    return {"read_at": snapshot["read_at"]}


# ---------- 計算 ----------

def round1(value: float) -> float:
    """四捨五入到小數 1 位（和頁面、Excel 的 ROUND 一致）。"""
    return math.floor(value * 10 + 0.5 + 1e-9) / 10


def _mean(values: list) -> float | None:
    return round1(sum(values) / len(values)) if values else None


def _counted(column: dict) -> bool:
    return column["include"] and column["weight"] > 0 and column["present"]


def _value(cell: dict, column: dict, missing: dict):
    """這一格拿來算的分數；不算回傳 None。"""
    if cell["score"] is not None:
        return cell["score"]
    if cell["state"] == "missing" and missing["mode"] == "score" and column["include"] and column["present"]:
        return missing["score"]
    return None


def total_of(cells: dict, columns: list, missing: dict) -> float | None:
    top, bottom = 0, 0
    for column in columns:
        value = _value(cells[column["id"]], column, missing) if _counted(column) else None
        if value is not None:
            top += value * column["weight"]
            bottom += column["weight"]
    return round1(top / bottom) if bottom else None


def _empty_work(batch: str, code: str) -> bool:
    """學生交了但裡面沒東西。讀不到（壞檔、只有圖片沒讀到）不算空白，要老師看。"""
    package = store.load_package(batch, code)
    if package.get("kind") == "video" or package.get("unread_qids") or package.get("transcript") \
            or package.get("frames") or package.get("raw_frames") \
            or any(str(s.get("text") or "").strip() or s.get("rows") for s in package.get("text") or []):
        return False
    if package.get("status") != "unreadable":
        return True
    # 分題作答全部空白也會標成讀不到；其他原因的讀不到不猜
    problems = package.get("problems") or []
    return bool((package.get("qids") or "文件是空白的" in str(problems)) and problems
                and all(re.search("沒有作答內容|抽不到任何文字|文件是空白的|只有存檔", str(p)) for p in problems))


def _from_batch(batch: str, row: dict) -> tuple[str, float | None]:
    """（"confirmed"|"assistant"|"asked"|"review"|"blank"|"none", 分數）。blank＝空白或沒寫，不給分。"""
    final = row.get("final")
    if (row.get("confirmed") or row.get("teacher_total") is not None) and final is not None:
        return "confirmed", final
    if _empty_work(batch, row["code"]):
        return "blank", None
    asked = final is not None and row.get("total") and row.get("label") == "有待確認"  # 分數算得出來，只是想請老師看一眼
    if asked:
        return "asked", final
    if row.get("pending") or row.get("label") in ("待評", "處理中", "讀不到", "畫面待放行", "需重評"):
        return "review", None
    if row.get("total") == 0:  # 一分都沒拿到：不可以因為換算而拿到起跳分
        return "blank", None
    return ("assistant", final) if final is not None else ("none", None)


class _Data:
    """一次匯出或畫一張表期間，每個批次只讀一次。"""

    def __init__(self):
        self.cfg = load_config()
        self.snapshot = _read("快照.json", {})
        self.edits = _read("手改.json", {})
        self.marks = _read("標記.json", {})  # {批次: {代號: 要老師看的原因}}
        self.batches = {}

    def people(self, batch: str, class_name: str) -> dict:
        """{座號: 批次裡的那一列}；批次不在了就是空的。"""
        if batch not in self.batches:
            try:
                self.batches[batch] = api.list_works_with_identity(batch)
            except AssessorError:
                self.batches[batch] = []
        want = export.grade_class(class_name)
        return {sources._seat(r["seat"]): r for r in self.batches[batch]
                if r["class_name"] == class_name or (want and export.grade_class(r["class_name"]) == want)}


def _cell(data: _Data, column: dict, class_name: str, seat: str, work: dict | None) -> dict:
    cap = data.cfg["cap"]

    def made(score, origin, state="ok", **more):
        score = None if score is None else min(max(score, 0), cap)
        return dict(score=score, origin=origin, state=state, **more)

    edit = _number(((data.edits.get(class_name) or {}).get(seat) or {}).get(column["id"], {}).get("score"))
    if edit is not None:
        return made(edit, "teacher")
    batch = column["batches"].get(class_name)
    origin, score = _from_batch(batch, work) if work and work.get("has_work") else ("none", None)
    if origin == "confirmed":
        return made(score, origin)
    mark = (data.marks.get(batch) or {}).get(work["code"]) if origin in ("assistant", "asked") else None
    look = dict(state="review", batch=batch, code=work["code"], reason=mark or "") if mark or origin == "asked" else {}
    origin = "assistant" if origin == "asked" else origin
    sheet = column["worksheet"]
    platform = ((((data.snapshot.get("scores") or {}).get(sheet) or {}).get(class_name) or {}).get(seat) or {}) if sheet else {}
    value = _number(platform.get("score"))
    if value is not None and column.get("steps"):
        value = rubric.along(column["steps"], value)
    if column.get("regrade") and origin == "assistant":  # 這一欄統一用助手的新標準，不用平台舊分數
        return made(score, origin, **look)
    if value is not None and platform.get("origin") == "platform":
        return made(value, "platform")
    if origin == "assistant":
        return made(score, origin, **look)
    if origin == "review" and not (value is not None and column["calc"]):  # 有客觀題分數可用就不必等
        return made(None, "none", "review", batch=batch, code=work["code"])
    if value is not None and column["calc"] and platform.get("origin") == "calc" and origin != "blank":
        return made(value, "calc")
    return made(None, "none", "missing")


def _settle(people: dict, roster: dict) -> dict:
    """帳號沒寫座號的人併回名單座號：姓名相同，或三個字以上只差一個字；那個座號要還沒有作品，而且只有一種可能。"""
    out = {s: r for s, r in people.items() if s in roster}
    others = {s: r for s, r in people.items() if s not in roster}

    def alike(a: str, b: str) -> bool:
        return a == b or (len(a) == len(b) >= 3 and sum(x != y for x, y in zip(a, b)) == 1)

    for same in (True, False):  # 先認完全相同的
        claims = {}
        for seat, row in others.items():
            name = re.sub(r"\s+", "", str(row.get("name") or ""))
            if not name or not row.get("has_work"):
                continue
            free = [s for s, n in roster.items() if not (out.get(s) or {}).get("has_work")
                    and (n == name if same else alike(name, n))]
            if len(free) == 1:
                claims.setdefault(free[0], []).append(seat)
        for seat, who in claims.items():
            if len(who) == 1:
                out[seat] = others.pop(who[0])
    return {**out, **others}


def _build(data: _Data, class_name: str) -> dict:
    cfg = data.cfg
    group = _group_of(cfg, class_name)
    works = {c["id"]: data.people(c["batches"][class_name], class_name) if class_name in c["batches"] else {}
             for c in group["columns"]}
    names = {}
    for p in (data.snapshot.get("roster") or {}).get(class_name) or []:
        names[sources._seat(p.get("seat"))] = str(p.get("name") or "")
    listed = set(names)
    if listed:
        roster = {s: re.sub(r"\s+", "", n) for s, n in names.items() if n}
        works = {c: _settle(people, roster) for c, people in works.items()}
    for people in works.values():
        for seat, row in people.items():
            if not names.get(seat):
                names[seat] = row.get("name") or ""
    for seat in data.edits.get(class_name) or {}:
        names.setdefault(seat, "")

    order = sorted(names, key=lambda s: (0, int(s), s) if s.isdigit() else (1, 0, s))
    rows = [{"seat": seat, "name": names[seat],
             "cells": {c["id"]: _cell(data, c, class_name, seat, works[c["id"]].get(seat)) for c in group["columns"]}}
            for seat in order]
    if listed:  # 名單外的帳號：完全沒有東西的（多半是重複帳號）不列
        rows = [r for r in rows if r["seat"] in listed
                or any(c["state"] != "missing" for c in r["cells"].values())]
        for r in rows:
            r["unlisted"] = r["seat"] not in listed
    columns = [{"id": c["id"], "title": c["title"], "weight": c["weight"], "include": c["include"],
                "present": any(r["cells"][c["id"]]["score"] is not None for r in rows)} for c in group["columns"]]
    for row in rows:
        row["total"] = total_of(row["cells"], columns, cfg["missing"])
        row["missing"] = sum(_counted(c) and row["cells"][c["id"]]["state"] == "missing" for c in columns)
    averages = {}
    for column in columns:
        values = [_value(r["cells"][column["id"]], column, cfg["missing"]) for r in rows]
        averages[column["id"]] = _mean([v for v in values if v is not None])
    return {"group": {"id": group["id"], "title": group["title"], "classes": group["classes"]},
            "class_name": class_name, "columns": columns, "rows": rows,
            "average": _mean([r["total"] for r in rows if r["total"] is not None]), "averages": averages}


def table(class_name: str | None = None) -> dict:
    """頁面需要的整張表。沒有設定時 groups 是空的；class_name 不在設定裡就給第一班。"""
    data = _Data()
    cfg = data.cfg
    groups = [{"id": g["id"], "title": g["title"], "classes": g["classes"]} for g in cfg["groups"] if g["classes"]]
    out = {"groups": groups, "missing": cfg["missing"], "cap": cfg["cap"], "read_at": data.snapshot.get("read_at"),
           "class_name": None, "group": None, "columns": [], "rows": [], "average": None, "averages": {}}
    if groups:
        if not any(class_name in g["classes"] for g in groups):
            class_name = groups[0]["classes"][0]
        out.update(_build(data, class_name))
    return out


# ---------- Excel ----------

_EDGE = Side(style="thin", color="C8C8CE")


def _put(ws, row: int, col: int, value, bold=False, fill=None, align="center", border=True):
    cell = ws.cell(row, col)
    export.put_value(cell, value)
    cell.alignment = Alignment(horizontal=align, vertical="center", wrap_text=True)
    if bold:
        cell.font = Font(bold=True, color="1E293B")
    if fill:
        cell.fill = PatternFill("solid", fgColor=fill)
    if border:
        cell.border = Border(left=_EDGE, right=_EDGE, top=_EDGE, bottom=_EDGE)
    return cell


def _write_sheet(ws, view: dict, missing: dict):
    columns = [c for c in view["columns"] if c["include"]]
    first, lost = 3, 3 + len(columns)
    total = lost + 1
    a, b = get_column_letter(first), get_column_letter(max(first, lost - 1))
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=total)
    _put(ws, 1, 1, "%s 班 學期成績" % view["class_name"], True, border=False).font = Font(bold=True, size=14, color="1E293B")
    _put(ws, 2, 1, "權重", True, "EEF1F6")
    _put(ws, 2, 2, "", fill="EEF1F6")
    header = ["座號", "姓名", *[c["title"] for c in columns], "缺交", "學期成績"]
    for i, text in enumerate(header, 1):
        _put(ws, 3, i, text, True, "E3F3FD")
    for i, column in enumerate(columns):
        _put(ws, 2, first + i, column["weight"], True, "EEF1F6")
    for n, row in enumerate(view["rows"]):
        r = 4 + n
        _put(ws, r, 1, "名單外" if row.get("unlisted") else int(row["seat"]) if row["seat"].isdigit() else row["seat"])
        _put(ws, r, 2, row["name"], align="left")
        for i, column in enumerate(columns):
            _put(ws, r, first + i, _value(row["cells"][column["id"]], column, missing))
        _put(ws, r, lost, row["missing"])
        cell = _put(ws, r, total, None, True)
        if columns:
            scores = "%s%d:%s%d" % (a, r, b, r)
            weights = "$%s$2:$%s$2" % (a, b)
            cell.value = '=IFERROR(ROUND(SUMPRODUCT(%s,%s)/SUMIF(%s,"<>",%s),1),"")' % (weights, scores, scores, weights)
            cell.number_format = "0.0"
    _put(ws, 5 + len(view["rows"]), 1, export.SIGN, align="left", border=False).alignment = Alignment(wrap_text=False)
    widths = [7, 12, *[14] * len(columns), 7, 10]
    for i, width in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = width
    ws.row_dimensions[1].height = 24
    ws.row_dimensions[3].height = 34
    ws.freeze_panes = "C4"
    ws.print_title_rows = "1:3"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True


def export_semester(classes: list[str]) -> Path:
    """一班一張工作表。回傳檔案路徑。"""
    if not classes:
        raise AssessorError("沒有可匯出的班級")
    data = _Data()
    views = [_build(data, str(c)) for c in dict.fromkeys(classes)]
    wb = Workbook()
    wb.remove(wb.active)
    for view in views:
        _write_sheet(wb.create_sheet(re.sub(r"[\\/*?:\[\]]", "_", view["class_name"])[:31]), view, data.cfg["missing"])
    wb.properties.creator = export.AUTHOR
    out = export.export_dir()
    out.mkdir(parents=True, exist_ok=True)
    label = views[0]["class_name"] if len(views) == 1 else views[0]["group"]["title"]
    label = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", label).strip(" ._")[:30]
    path = out / ("學期成績_%s_%s.xlsx" % (label, time.strftime("%Y%m%d-%H%M%S")))
    try:
        wb.save(path)
    except PermissionError:
        raise AssessorError("檔案正在使用中，請先關閉後再匯出") from None
    return path
