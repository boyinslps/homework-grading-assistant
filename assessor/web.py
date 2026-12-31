"""老師本機頁面（規格第 8 節）。只給老師這台電腦用，MCP 程序不可 import。

python -m assessor.web [--open]
"""
import argparse
import hashlib
import hmac
import importlib
import json
import os
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

from . import anchors, api, export, gradebook, plan, roster, rubric, semester, sheets, store, scoring, twins
from .common import FRAME_RE, ROOT, AssessorError, data_root, rubrics_dir

HOST, PORT = "127.0.0.1", 8795
WEB_DIR = Path(__file__).with_name("web")
# 靜態檔明確清單
STATIC = {"/": ("index.html", "text/html; charset=utf-8"),
          "/app.js": ("app.js", "text/javascript; charset=utf-8"),
          "/app.css": ("app.css", "text/css; charset=utf-8"),
          "/motion-ui.js": ("motion-ui.js", "text/javascript; charset=utf-8"),
          "/vendor/motion.min.js": ("vendor/motion.min.js", "text/javascript; charset=utf-8"),
          "/fonts/fonts.css": ("fonts/fonts.css", "text/css; charset=utf-8")}
# 字型檔也是明確清單：啟動時照資料夾列出，不接受其他路徑；內容不會變，讓瀏覽器留著
FONTS = {"/fonts/" + f.name: f for f in (WEB_DIR / "fonts").glob("*.woff2")}
KEEP = [("Cache-Control", "public, max-age=31536000, immutable")]
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; img-src 'self' data:; media-src 'self'; "
       "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
MAX_JSON = 2 * 1024 * 1024
MAX_VIDEO = 500 * 1024 * 1024
NO_SOURCES = "讀取功能還沒安裝（assessor.sources）。可以先用檔案匯入。"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


class HttpError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def _sources(name: str):
    """延遲 import：另一個模組還沒裝好時，其他功能照常。"""
    try:
        return getattr(importlib.import_module("assessor.sources"), name)
    except (ImportError, AttributeError):
        raise AssessorError(NO_SOURCES) from None


def _optional(module: str):
    """另一位同事的模組還沒裝好（或壞掉）時回傳 None，其他功能照常。"""
    try:
        return importlib.import_module("assessor." + module)
    except Exception:  # noqa: BLE001
        return None


def _need(module: str, name: str):
    func = getattr(_optional(module), name, None)
    if not func:
        raise AssessorError("這個功能還沒安裝好")
    return func


def _field(body: dict, key: str, required: bool = True) -> str:
    value = str(body.get(key) if body.get(key) is not None else "").strip()
    if required and not value:
        raise AssessorError("有欄位沒填")
    return value


# ---------- 解析貼上的清單 ----------

_SEP = r"[\s,，、]+"


def parse_roster(text: str) -> list[dict]:
    rows = []
    for n, line in enumerate(str(text).lstrip("\ufeff").splitlines(), 1):
        if not line.strip():
            continue
        parts = re.split(_SEP, line.strip(), maxsplit=2)
        if len(parts) < 3 or not re.search(r"\d", parts[1]):
            if n == 1 and "座號" in line:  # 貼上時帶到標題列
                continue
            raise AssessorError("第 %d 行格式不對，要是「班級 座號 姓名」" % n)
        rows.append({"class_name": parts[0], "seat": parts[1], "name": parts[2].strip()})
    if not rows:
        raise AssessorError("沒有可匯入的內容")
    return rows


def parse_links(text: str) -> list[dict]:
    rows = []
    for n, line in enumerate(str(text).splitlines(), 1):
        if not line.strip():
            continue
        m = re.search(r"https?://\S+", line)
        head = [p for p in re.split(_SEP, line[:m.start()].strip(), maxsplit=2) if p] if m else []
        if len(head) < 2:
            raise AssessorError("第 %d 行格式不對，要是「班級 座號 連結」" % n)
        rows.append({"line": n, "class_name": head[0], "seat": head[1],
                     "name": head[2] if len(head) > 2 else None, "url": m.group(0)})
    if not rows:
        raise AssessorError("沒有可匯入的內容")
    return rows


# ---------- 題目名稱 ----------

QUESTION_NAMES = {"sel": "選的訊息", "url": "查核網址", "tool": "使用的搜尋工具", "desc": "原始內容描述",
                  "res": "查核結果", "fact": "正確資訊", "why": "為什麼會流傳", "risk": "相信的後果"}
QUESTION_ORDER = ("sel", "url", "tool", "desc", "res", "fact", "why", "risk")
_PROBLEMS = ((re.compile(r"^題目 (\S+) 沒有作答內容$"), "「%s」沒有寫"),
             (re.compile(r"^題目 (\S+) 有讀不懂的作答格式$"), "「%s」有讀不懂的內容"))


def question_name(qid: str, titles: dict) -> str:
    return titles.get(qid) or QUESTION_NAMES.get(qid) or "其他題目"


def friendly(problems, titles: dict) -> list[str]:
    """只改顯示的字：題號換成題目名稱，不動存起來的作品包。"""
    out = []
    for text in problems or []:
        for pattern, template in _PROBLEMS:
            m = pattern.match(text)
            if m:
                text = template % question_name(m.group(1), titles)
                break
        out.append(text)
    return out


def sections(package: dict, titles: dict) -> list[dict] | None:
    """分題作品照題目分組，沒寫的題目也列出；整份文件（沒有題號）回傳 None。"""
    asked = package.get("qids")
    if asked is None:
        return None
    qids = list(dict.fromkeys(asked))
    # 規準題號全部對不上代表套錯規準，不把整份規準的題目列成沒寫
    if not package.get("qids_unclear") and set(titles) & set(qids):
        qids += [q for q in titles if q not in qids]
    qids.sort(key=lambda q: QUESTION_ORDER.index(q) if q in QUESTION_ORDER else len(QUESTION_ORDER))
    out = []
    for qid in qids:
        segments = [s for s in package.get("text") or [] if s.get("qid") == qid]
        empty = None
        if not segments:
            empty = "有圖片或內容沒讀到" if qid in (package.get("unread_qids") or []) else "沒有寫"
        out.append({"qid": qid, "title": question_name(qid, titles), "prompt": segments[0].get("prompt", "") if segments else "",
                    "segments": segments, "empty": empty})
    return out


# ---------- 佇列與總覽 ----------

def group_of(w: dict) -> str:
    """check 要你看、ok 沒問題、wait 還沒評完、done 已確認、missing 沒交。"""
    if not w.get("has_work"):
        return "missing"
    if w.get("confirmed"):
        return "done"
    if w.get("label") in ("待評", "處理中"):
        return "wait"
    only_saved = any(str(p).startswith("只有存檔") for p in w.get("problems") or [])
    return "ok" if w.get("label") == "待老師確認" and not only_saved else "check"


def draft_only(w: dict) -> bool:
    """分數沒問題，只是學生存了檔沒按繳交（仍要逐份確認，但不算要檢查）。"""
    return w.get("label") == "待老師確認" and any(str(p).startswith("只有存檔") for p in w.get("problems") or [])


def platform_ready() -> bool:
    """評分平台資料夾接好了沒（送成績只需要資料夾，平台不用開著）。"""
    folder = export.platform_dir()
    return bool(folder and folder.is_dir())


_works_cache: dict = {}
_works_lock = threading.Lock()


def _signature(*paths) -> str:
    """檔案有沒有變：只看名稱、時間、大小。Windows 上列目錄就帶這些資訊，不用逐一打開。"""
    digest, stack = hashlib.sha1(), [str(p) for p in paths]
    while stack:
        path = stack.pop()
        try:
            with os.scandir(path) as entries:
                for e in sorted(entries, key=lambda x: x.name):
                    if e.is_dir(follow_symlinks=False):
                        if e.name not in ("files", "frames", "preview", "shots"):
                            stack.append(e.path)
                    elif e.name.endswith((".json", ".bin")):
                        st = e.stat()
                        digest.update(f"{e.path}|{st.st_mtime_ns}|{st.st_size};".encode("utf-8", "replace"))
        except NotADirectoryError:
            st = os.stat(path)
            digest.update(f"{path}|{st.st_mtime_ns}|{st.st_size};".encode("utf-8", "replace"))
        except OSError:
            pass
    return digest.hexdigest()


def _works(batch: str) -> list:
    """list_works_with_identity 的記憶版：這份作業、名單、評分標準都沒動就不重讀。只放在記憶體。"""
    with _works_lock:
        key = (str(data_root()), batch)
        sig = _signature(data_root() / batch, data_root() / "roster.bin", rubrics_dir())
        hit = _works_cache.get(key)
        if not hit or hit[0] != sig:
            hit = _works_cache[key] = (sig, api.list_works_with_identity(batch))
        return hit[1]


def _warm():
    """開起來就先在背景讀一次，老師點進去時不用等。"""
    try:
        overview()
        for grade in plan.GRADES:
            plan_view(grade)
    except Exception:  # noqa: BLE001  預讀失敗不影響使用
        pass


def overview() -> dict:
    out = []
    categories = {r["id"]: r.get("category") for r, _ in rubric.available().values()}
    for info in api.list_batches():
        review, classes = 0, set()
        try:
            counts = dict.fromkeys(("check", "ok", "wait", "done", "missing"), 0)
            for w in _works(info["id"]):
                group = group_of(w)
                counts[group] += 1
                review += group == "check" and not draft_only(w)
                classes.add(w["class_name"])
        except Exception:  # noqa: BLE001  一份壞掉不影響其他份
            counts = None
        out.append({"id": info["id"], "title": info["title"], "created": info.get("created"), "counts": counts,
                    "review": review, "classes": sorted(classes),
                    "category": categories.get(info.get("rubric")) or "其他", "rubric": info.get("rubric")})
    out.sort(key=lambda b: str(b["created"]), reverse=True)
    return {"batches": out, "platform": platform_ready(), "root": str(ROOT)}


def report() -> dict:
    """成績概覽：{classes: {班: {books: 每份作業的人數狀況, students: 每人每份的分數}}}。"""
    classes = {}
    for b in overview()["batches"]:
        try:
            works = _works(b["id"])
        except Exception:  # noqa: BLE001  一份壞掉不影響其他份
            continue
        for w in works:
            cls = classes.setdefault(w["class_name"], {"books": {}, "students": {}})
            book = cls["books"].setdefault(b["id"], {"id": b["id"], "title": b["title"], "category": b["category"],
                                                     "check": 0, "ok": 0, "wait": 0, "done": 0, "missing": 0, "scores": []})
            group = "ok" if group_of(w) == "check" and draft_only(w) else group_of(w)
            book[group] += 1
            if group == "done" and w.get("final") is not None:
                book["scores"].append(w["final"])
            student = cls["students"].setdefault((str(w["seat"]), w["name"]), {"seat": w["seat"], "name": w["name"], "cells": {}})
            student["cells"][b["id"]] = {"code": w["code"], "group": group, "final": None if group in ("wait", "missing") else w.get("final")}
    out = {}
    for name in sorted(classes):
        books = list(classes[name]["books"].values())
        for book in books:
            scores = book.pop("scores")
            book["average"] = round(sum(scores) / len(scores), 1) if scores else None
        books.sort(key=lambda x: (x["category"], x["title"]))
        students = sorted(classes[name]["students"].values(), key=lambda s: (not str(s["seat"]).isdigit(), str(s["seat"]).zfill(6)))
        out[name] = {"books": books, "students": students}
    return {"classes": out}


def plan_view(grade: str) -> dict:
    """某年級的作業總表：作業表裡設定的，加上已經建立的。"""
    books, classes = {}, set()
    for b in overview()["batches"]:
        mine = [c for c in b["classes"] if len(c) == 3 and c[0] == grade]
        if not mine:
            continue
        classes.update(mine)
        title = b["title"]
        for c in mine:
            title = title.replace("（%s）" % c, "")
        row = books.setdefault(title.strip(), {"title": title.strip(), "rubric_id": b["rubric"] or "", "classes": set(),
                                               "batch": b["id"], "planned": False})
        row["classes"].update(mine)
    saved = {r["title"] for r in plan.rows(grade)}
    for title, row in books.items():  # 出過、有評分標準的作業自動列進作業表，老師不用逐筆加
        if title not in saved and row["rubric_id"]:
            try:
                plan.save(grade, title, row["rubric_id"])
            except AssessorError:  # 標準檔已經不在了：畫面上照列，老師重選
                pass
    for r in plan.rows(grade):
        row = books.setdefault(r["title"], {"title": r["title"], "classes": set(), "batch": None})
        row.update(rubric_id=r["rubric_id"], planned=True)
    return {"grade": grade, "classes": sorted(classes),
            "rows": [dict(r, classes=sorted(r["classes"])) for _, r in sorted(books.items())],
            "rubrics": [{"id": r["id"], "title": r["title"], "items": [{"title": i["title"], "points": i["points"]} for i in r["items"]]}
                        for r, _ in rubric.available().values()]}


def _plan(server, b):
    plan.save(_field(b, "grade"), _field(b, "title"), str(b.get("rubric_id") or ""), b.get("remove") is True)
    return {"ok": True}


def pulse() -> str:
    """資料有沒有變：只看檔案時間與大小，不讀內容。"""
    digest = hashlib.sha1()
    for root, pattern in ((data_root(), "*.json"), (data_root(), "*.bin"), (rubrics_dir(), "*.json")):
        if not root.is_dir():
            continue
        for f in sorted(root.rglob(pattern)):
            try:
                st = f.stat()
            except OSError:
                continue
            digest.update(("%s %d %d\n" % (f.relative_to(root), st.st_mtime_ns, st.st_size)).encode("utf-8"))
    return digest.hexdigest()


def adapter_list() -> list:
    try:
        return list(_need("adapters", "registry")().values())
    except Exception:  # noqa: BLE001
        return []


def metric_list(package: dict) -> list[dict]:
    """[{name, value}]；沒有中文名稱的數據不顯示。"""
    names = {"duration": "長度（秒）", "chars": "字數", "segments": "段落數", "pages": "頁數"}
    # 有轉接器的作品只列它自己宣告的數據（字數、段數那些通用數字在圖片和簡報上是雜訊）
    own = next((a for a in adapter_list() if a.id == package.get("adapter")), None)
    if own:
        names = dict(own.metrics)
    names.update(package.get("metric_names") or {})
    return [{"name": names[k], "value": "有" if v is True else "沒有" if v is False else v}
            for k, v in (package.get("metrics") or {}).items() if k in names and isinstance(v, (int, float, str))]


SKILLS = ROOT / "skills"


def skill_list() -> list:
    """skills/ 底下每個有 SKILL.md 的資料夾；名稱與說明取自檔頭。"""
    out = []
    for f in sorted(SKILLS.glob("*/SKILL.md")):
        try:
            lines = f.read_text("utf-8-sig").splitlines()
        except (OSError, UnicodeDecodeError):
            continue
        head = {}
        if lines and lines[0].strip() == "---":
            for line in lines[1:]:
                if line.strip() == "---":
                    break
                key, _, value = line.partition(":")
                head[key.strip()] = value.strip().strip("\"'")
        out.append({"id": f.parent.name, "name": head.get("name") or f.parent.name, "description": head.get("description", "")})
    return out


def skill_view(skill: str) -> dict:
    """一個技能的全文與參考檔。只認清單裡的技能，不拿網址上的字去組路徑。"""
    info = next((s for s in skill_list() if s["id"] == skill), None)
    if not info:
        raise HttpError(404, "找不到這個技能")
    base = (SKILLS / info["id"]).resolve()
    main = base / "SKILL.md"
    files = [main] + sorted(p for p in base.rglob("*.md") if p != main and p.resolve().is_relative_to(base))
    out = []
    for p in files:
        text = p.read_text("utf-8-sig", errors="replace").replace("\r\n", "\n")
        if p == main and text.startswith("---\n"):  # 檔頭已經顯示成名稱與說明
            text = text[4:].partition("\n---\n")[2] or text
            text = text.lstrip().removeprefix("# " + info["name"] + "\n")  # 視窗標題已經有名稱
        out.append({"title": "技能全文" if p == main else p.stem, "text": text.strip()})
    return {**info, "files": out}


FORMS = ROOT / "data" / "表件格式"  # 學校的空白表件只留本機
FORM_SKILL = "成果評鑑"
FORM_TYPES = (".docx", ".doc", ".odt", ".pdf", ".xlsx", ".xls", ".ods")


def form_save(name: str, filename: str, data: bytes, new: bool) -> dict:
    """把老師選的空白檔複製進表件格式；同名的表件或檔案都不覆蓋。"""
    clean = lambda t: re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", t).strip(" .")  # noqa: E731
    folder_name, file_name = clean(name)[:60].strip(" ."), clean(filename)
    if not folder_name:
        raise HttpError(400, "請填表件名稱")
    if Path(file_name).suffix.lower() not in FORM_TYPES or not Path(file_name).stem:
        raise HttpError(400, "請選 Word、Excel、ODF 或 PDF 檔")
    if not data:
        raise HttpError(400, f"「{file_name}」是空的")
    folder = FORMS / folder_name
    if new and folder.exists():
        raise HttpError(409, f"已經有「{folder_name}」，請換個名稱")
    if not new and not folder.is_dir():
        raise HttpError(404, "找不到這份表件")
    folder.mkdir(parents=True, exist_ok=True)
    try:
        with open(folder / file_name, "xb") as f:
            f.write(data)
    except FileExistsError:
        raise HttpError(409, f"已經有「{file_name}」") from None
    return {"id": folder_name}


def form_list() -> list:
    """表件格式底下一個資料夾一份表件；名稱、說明、用哪個技能可寫在 表件.json，沒寫就用資料夾名與成果評鑑。"""
    skills = {s["id"] for s in skill_list()}
    out = []
    for d in sorted(p for p in FORMS.glob("*") if p.is_dir()):
        files = sorted(f.name for f in d.iterdir() if f.is_file() and f.name != "表件.json" and not f.name.startswith(("~$", ".")))
        try:
            info = json.loads((d / "表件.json").read_text("utf-8-sig"))
        except (OSError, ValueError):
            info = {}
        if not isinstance(info, dict):
            info = {}
        skill = info.get("skill") if info.get("skill") in skills else FORM_SKILL
        out.append({"id": d.name, "name": str(info.get("name") or d.name), "note": str(info.get("note") or ""),
                    "files": files, "skill": skill, "path": d.relative_to(ROOT).as_posix() if d.is_relative_to(ROOT) else str(d)})
    return out


def settings_view() -> dict:
    out = {"sources": [], "detail": {}, "kinds": [], "links": [], "cloud": "", "skills": skill_list(), "folder": str(ROOT / "收件匣")}
    try:
        out["sources"] = _need("finder", "sources")()
    except Exception:  # noqa: BLE001
        pass
    try:
        status = _need("connections", "status")()
        out["detail"] = status if isinstance(status, dict) else {}
    except Exception:  # noqa: BLE001
        pass
    out["folder"] = str(folder_path())
    adapters = adapter_list()
    out["kinds"] = [{"name": a.name, "extensions": list(a.extensions)} for a in adapters]
    # 認得哪些連結照轉接器宣告的；有平台名就用平台名（canva → Canva），沒有就用種類名
    out["links"] = list(dict.fromkeys(r.platform.title() if r.platform else a.name for a in adapters for r in a.links))
    classroom = _optional("classroom")
    names = {"document": "文件", "presentation": "簡報"}
    found = [getattr(classroom, "GOOGLE_DOC", ""), *getattr(classroom, "EXPORT_PDF", ())]
    cloud = [names[m.rsplit(".", 1)[-1]] for m in found if m.rsplit(".", 1)[-1] in names]
    out["cloud"] = " Google " + "與".join(cloud) if cloud else ""
    return out


def folder_path() -> Path:
    try:
        return Path(_need("connections", "inbox")())
    except Exception:  # noqa: BLE001
        return ROOT / "收件匣"


# ---------- 資料 ----------

def batch_view(batch: str) -> dict:
    info = next((b for b in api.list_batches() if b["id"] == batch), None)
    if not info:
        raise AssessorError("找不到這份作業")
    r = next((x for x in api.list_rubrics() if x["id"] == info.get("rubric")), None)
    titles = api.question_titles(info.get("rubric"))
    works = api.list_works_with_identity(batch)
    for w in works:
        if w.get("problems"):
            w["problems"] = friendly(w["problems"], titles)
        w["group"] = group_of(w)
    try:
        unmatched = [str(x) for x in _need("finder", "unmatched")(batch)]
    except Exception:  # noqa: BLE001
        unmatched = []
    return {"batch": info, "works": works, "compare": api.comparison(batch), "qids": r["qids"] if r else [],
            "rubric_id": r["id"] if r else None, "rubric_title": r["title"] if r else "", "unmatched": unmatched}


def _as_question(label: str) -> str:
    return re.sub(r"嗎$", "", re.sub(r"[。？?！!，,、；;：:\s]+$", "", str(label))) + "嗎？"


def _questions(rule: dict, row: dict) -> tuple[int, list]:
    """(不必問的部分已得幾分, 要老師回答的題目)；這一項的分數＝前者＋各題所選 points 的和。"""
    asked = row.get("ask")
    rules = {c["id"]: c for c in rule.get("checks") or []}
    open_checks = [c for c in row.get("checks") or []
                   if c.get("problem") or (asked and c["result"] == "no" and rules.get(c["id"], {}).get("ask"))]
    if open_checks:
        ids = {c["id"] for c in open_checks}
        out = []
        for c in open_checks:
            custom = rules.get(c["id"], {}).get("ask")
            out.append({"id": c["id"], "text": custom if not c.get("problem") and isinstance(custom, str)
                        else _as_question(c.get("label") or c["desc"]),
                        "problem": c.get("problem"), "result": c.get("result"), "comment": c.get("comment"),
                        "evidence": c.get("evidence"),
                        "options": [{"text": "有做到", "points": c["max"]}, {"text": "沒做到", "points": 0}]})
        return sum(c["points"] for c in row["checks"] if c["id"] not in ids), out
    if rule.get("mode") == "levels":
        custom = (rule.get("ask") or {}).get(str(row.get("level"))) if asked else None
        return 0, [{"id": "level", "text": "「%s」做到哪一級？" % row["title"], "evidence": row.get("evidence"),
                    "comment": custom if isinstance(custom, str) else None,
                    "options": [{"text": rule["levels"][str(n)], "points": scoring.level_points(rule["points"], n)}
                                for n in (4, 3, 2, 1, 0) if str(n) in rule["levels"]]}]
    if row.get("points") is None:
        return 0, []
    return 0, [{"id": "keep", "text": "「%s」照機器人的分數嗎？" % row["title"], "evidence": row.get("evidence"),
                "options": [{"text": "照這個分數", "points": row["points"]}]}]


EXCERPT = 90  # 決定面板引的原句最多幾個字


def excerpt(package: dict, evidence, qid) -> dict | None:
    """要老師決定時，拿給他看的學生原句（已遮名的作品文字）：{text, mark}。
    先用機器人引的那一段；沒引就用同一題的回答。只看圖、看影片或沒有對應文字時回傳 None。"""
    segments = [s for s in package.get("text") or [] if s.get("text") and "rows" not in s]
    listed = evidence if isinstance(evidence, list) else [evidence] if isinstance(evidence, dict) else []
    text, quote = "", ""
    for ev in (e for e in listed if isinstance(e, dict)):
        said = str(ev.get("quote") or "")
        found = next((s for s in segments if "segment" in ev and s.get("at") == ev["segment"]), None) \
            or next((s for s in segments if said and said in s["text"]), None)
        if found:
            text, quote = found["text"], said if said in found["text"] else found["text"]
            break
    if not text:
        if listed or not qid:  # 有引圖或影片時間，硬塞文字反而誤導
            return None
        text = " ".join(s["text"] for s in segments if s.get("qid") == qid)
    if len(text) > EXCERPT:
        start = max(0, min(text.find(quote) - 20, len(text) - EXCERPT)) if quote else 0
        text = ("…" if start else "") + text[start:start + EXCERPT] + ("…" if start + EXCERPT < len(text) else "")
        quote = quote[:EXCERPT] if quote[:EXCERPT] in text else ""
    return {"text": text, "mark": quote or text} if text else None


def decide_info(r: dict, state: dict, package: dict) -> None:
    """給「直接點答案」用。分數換算全在這裡（scoring／rubric 的共用函式），頁面只查表：
    finals[加總]＝換算總分；要決定的項目附 decide={base, questions}，每個選項的 final 是只改這一題時的總分。"""
    # 換算總分要用「這件作品適用的項目」當標準，才會和存下去的一樣（看不到版面的項目不計分）
    used = store.applicable(r, package, {i["id"] for i in state["items"] if i.get("source") == "teacher"})[0]
    finals = [rubric.final_score(used, n) for n in range(rubric.max_score(used) + 1)]
    state["finals"] = finals
    rules = {i["id"]: i for i in r["items"]}
    blocked = set(state["pending"]) - {a["id"] for a in state["ask"]}
    for row in state["items"]:
        rule = rules.get(row["id"]) or {}
        row["qid"] = rule.get("qid")
        if row["status"] != scoring.PENDING:
            continue
        base, questions = _questions(rule, row)
        rest = state["total"] - (row["points"] or 0)
        alone = not (blocked - {row["id"]}) and package.get("status") != "unreadable" and not state["stale"]
        for q in questions:
            q["excerpt"] = excerpt(package, q.get("evidence"), rule.get("qid"))
            for o in q["options"]:
                at = rest + base + o["points"]
                o["final"] = finals[at] if alone and len(questions) == 1 and 0 <= at < len(finals) else None
        row["decide"] = {"base": base, "questions": questions}


# ---------- 整體檢視 ----------

def look_alikes(batch: str) -> dict:
    """{代號: [和它內容幾乎一樣的代號]}。"""
    out = {}
    for a, b in twins.pairs(batch):
        out.setdefault(a, []).append(b)
        out.setdefault(b, []).append(a)
    return out


def _result(row: dict) -> str:
    if row["status"] == scoring.PENDING:
        return "要你決定"
    if row["points"] >= row["max"]:
        return "做到"
    return "部分" if row["points"] else "沒做到"


def table_view(batch: str) -> dict:
    """整班一次給：每人一列、每個評分項目一格。"""
    r = store.batch_rubric(batch)
    columns = [{"id": i["id"], "title": i["title"], "max": i["points"], "not_full": 0}
               for i in r["items"] if i["mode"] != "feedback"]
    rows = []
    works = api.list_works_with_identity(batch)
    people, alike = {w["code"]: w for w in works}, look_alikes(batch)
    for w in works:
        row = {k: w.get(k) for k in ("code", "class_name", "seat", "name", "has_work", "label", "judgement_no",
                                     "final", "final_max", "teacher_total", "confirmed")}
        row.update(group=group_of(w), confirmed=bool(w.get("confirmed")), thumb=None,
                   only_saved=any(str(p).startswith("只有存檔") for p in w.get("problems") or []),
                   items={c["id"]: {"result": "" if w["has_work"] else "不適用"} for c in columns})
        row["twins"] = _named(people, alike.get(w["code"]))
        rows.append(row)
        if not w["has_work"]:
            continue
        if api.media_paths(batch, w["code"]).get("thumb"):
            row["thumb"] = "/media/thumb?" + urlencode({"batch": batch, "code": w["code"]})
        state, package = store.work_state(batch, w["code"], r), store.load_package(batch, w["code"])
        by_teacher = any(i.get("source") == "teacher" for i in state["items"])
        if state["label"] == "需重評" or not (state["judged"] or by_teacher) \
                or (package.get("status") == "unreadable" and not by_teacher):
            continue
        decide_info(r, state, package)
        row.update(total=state["total"], finals=state["finals"])
        for item in state["items"]:
            if item["id"] not in row["items"]:
                continue
            if item["id"] in state["skipped"]:
                row["items"][item["id"]] = {"result": "不適用"}
                continue
            cell = {"result": _result(item), "points": item["points"], "max": item["max"]}
            if "decide" in item:
                cell["decide"] = item["decide"]
                cell["blocking"] = item["id"] not in {a["id"] for a in state["ask"]}
            row["items"][item["id"]] = cell
    for c in columns:
        c["not_full"] = sum(x["items"][c["id"]]["result"] in ("部分", "沒做到") for x in rows)
    return {"columns": columns, "rows": rows}


def _named(people: dict, codes) -> list[dict]:
    return [{"code": c, "class_name": people[c]["class_name"], "seat": people[c]["seat"]} for c in codes or [] if c in people]


def add_blocks(package: dict) -> None:
    """程式類作品：有積木版面的段落附上 rows=[{indent, group, text}] 與 inactive（任何轉接器都可提供）。"""
    try:
        layouts = _need("adapters._build", "rows")(package)
    except Exception:  # noqa: BLE001  沒有版面就照文字顯示
        return
    for segment in package.get("text") or []:
        if segment.get("at") in layouts:
            segment.update(layouts[segment["at"]])


def work_view(batch: str, code: str) -> dict:
    data = api.get_judgement(batch, code)
    media = api.media_paths(batch, code)
    people = {w["code"]: w for w in api.list_works_with_identity(batch)}
    person = people.get(code, {})
    pkg = data["package"]
    info = store.get_batch(batch)
    titles = api.question_titles(info.get("rubric"))
    pkg = sheets.drop_self_checks(pkg, info.get("title") or "")
    extra = {f["id"]: f for f in pkg.get("frames") or []}
    listed = lambda key: [{"id": i, "time": t, "label": extra.get(i, {}).get("label") or "",
                           "page": extra.get(i, {}).get("page")} for i, t, _ in media[key]]
    r = store.batch_rubric(batch)
    decide_info(r, data["state"], pkg)
    levels = {i["id"]: i.get("levels") or {} for i in r["items"]}
    for row in data["state"]["items"]:  # 沒拿滿時，拿到的那一級怎麼寫的就是原因
        desc = levels.get(row["id"], {}).get(str(row.get("level")))
        if isinstance(desc, str) and (row.get("points") or 0) < row["max"]:
            row["level_desc"] = desc
    add_blocks(pkg)
    view = pkg.get("view") or {"video": "video", "text": "text", "pages": "pages"}.get(pkg.get("kind"), "gallery")
    return {"sections": sections(pkg, titles), "sheet": bool(sheets.for_title(info.get("title") or "")), "code": code, "state": data["state"],
            "twins": _named(people, look_alikes(batch).get(code)),
            "person": {k: person.get(k) for k in ("class_name", "seat", "name")},
            "package": dict({k: pkg.get(k) for k in ("kind", "status", "text", "transcript", "frames_state", "title")},
                            view=view, metrics=metric_list(pkg), problems=friendly(pkg.get("problems"), titles)),
            "media": {"video": bool(media["video"]), "raw_frames": listed("raw_frames"), "frames": listed("frames")}}


def import_fetched(batch: str, fetched: dict) -> dict:
    """來源讀回來的東西匯入批次。沒有姓名可遮蔽的人列入略過，不影響其他人。"""
    # 一定要先匯入班級名單再匯入作品：沒交作業同學的姓名才遮得到
    roster = []
    for p in fetched.get("roster") or []:
        class_name, name = str(p.get("class_name") or "").strip(), str(p.get("name") or "").strip()
        seat = str(p.get("seat") if p.get("seat") is not None else "").strip()
        if not seat and name:  # 沒有座號的人也要遮得到姓名
            seat = "無" + hashlib.sha256(name.encode("utf-8")).hexdigest()[:4]
        if class_name and seat:
            roster.append({"class_name": class_name, "seat": seat, "name": name})
    if roster:
        api.import_roster(batch, roster)
    named = {(w["class_name"], w["seat"]) for w in api.list_works_with_identity(batch) if w["name"]}
    items, skipped = [], [{"seat": str(s.get("seat", "")), "reason": str(s.get("reason", ""))}
                          for s in fetched.get("skipped") or []]
    for item in fetched.get("items") or []:
        seat = str(item.get("seat") if item.get("seat") is not None else "").strip()
        seat = str(int(seat)) if seat.isdigit() else seat
        class_name = str(item.get("class_name") or "").strip()
        if not seat or not class_name:
            skipped.append({"seat": seat, "reason": "沒有班級或座號"})
        elif not str(item.get("name") or "").strip() and (class_name, seat) not in named:
            skipped.append({"seat": seat, "reason": "名單沒有姓名，請先匯入名單"})
        else:
            items.append(item)
    counts = {"new": 0, "updated": 0, "unchanged": 0}
    for result in api.import_items(batch, items) if items else []:
        counts[result["change"]] += 1
    return {"counts": counts, "skipped": skipped}


def confirm(batch: str, works: list, confirmed: bool = True) -> dict:
    """works=[{code, judgement_no}]：畫面上看到的那一版才確認，中途重評的不算。"""
    done, failed = 0, []
    for w in works:
        try:
            code = str(w.get("code"))
            seen = w.get("judgement_no")
            api.confirm_work(batch, code, confirmed, seen if isinstance(seen, int) else -1)
            done += 1
        except AssessorError as e:
            failed.append({"code": str(w.get("code")), "reason": str(e)})
    return {"done": done, "failed": failed}


# ---------- 伺服器 ----------

class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False  # Windows 上開著會讓兩個程式搶同一個埠

    def __init__(self, port: int = PORT):
        super().__init__((HOST, port), Handler)
        self.token = secrets.token_urlsafe(32)
        self.hosts = {"%s:%d" % (h, self.server_port) for h in (HOST, "localhost")}
        self.downloads = {}  # 隨機 id -> (路徑, 類型)
        self.seen_raw = {}  # (批次, 代號) -> 看過的原始影格


class Handler(BaseHTTPRequestHandler):
    server_version = "assessor"
    sys_version = ""
    timeout = 120

    def log_message(self, *args):  # 網址可能含姓名以外的個資，一律不記
        pass

    # ----- 共用 -----

    def _headers(self, status, ctype, length, extra=()):
        self.send_response(status)
        for key, value in (("Content-Type", ctype), ("Content-Length", str(length)),
                           ("Content-Security-Policy", CSP), ("X-Content-Type-Options", "nosniff"),
                           ("X-Frame-Options", "DENY"), ("Referrer-Policy", "no-referrer"),
                           ("Cross-Origin-Resource-Policy", "same-origin"),
                           *([] if any(k == "Cache-Control" for k, _ in extra) else [("Cache-Control", "no-store")]),
                           *extra):
            self.send_header(key, value)
        self.end_headers()

    def _send(self, status, body: bytes, ctype, extra=()):
        self._headers(status, ctype, len(body), extra)
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, obj, status=200):
        if os.environ.get("ASSESSOR_HIDE_NAMES"):
            obj = hide_names(obj)
        self._send(status, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _file(self, path: Path, ctype: str, extra=()):
        """支援單一 Range，影片才能跳秒。"""
        size = path.stat().st_size
        start, end, status = 0, size - 1, 200
        m = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range", "").strip())
        if m and (m.group(1) or m.group(2)):
            if m.group(1):
                start = int(m.group(1))
                end = min(int(m.group(2)), size - 1) if m.group(2) else size - 1
            else:
                start = max(size - int(m.group(2)), 0)
            if start > end or start >= size:
                return self._send(416, b"", ctype, [("Content-Range", "bytes */%d" % size)])
            status = 206
            extra = [*extra, ("Content-Range", "bytes %d-%d/%d" % (start, end, size))]
        left = end - start + 1
        self._headers(status, ctype, left, [("Accept-Ranges", "bytes"), *extra])
        if self.command == "HEAD":
            return
        with open(path, "rb") as f:
            f.seek(start)
            while left > 0:
                chunk = f.read(min(left, 256 * 1024))
                if not chunk:
                    break
                self.wfile.write(chunk)
                left -= len(chunk)

    def _handle(self, func):
        try:
            if self.headers.get("Host", "") not in self.server.hosts:
                raise HttpError(403, "拒絕連線")
            url = urlsplit(self.path)
            # Google 授權完成後是從別的網站導回來；那一頁只收授權結果（connections 用 state 核對）
            if url.path != "/oauth/callback" and self.headers.get("Sec-Fetch-Site", "none") not in ("same-origin", "none"):
                raise HttpError(403, "拒絕連線")
            query = {k: v[0] for k, v in parse_qs(url.query).items()}
            func(url.path, query)
        except HttpError as e:
            self.close_connection = True
            self._json({"error": str(e)}, e.status)
        except AssessorError as e:
            self.close_connection = True
            self._json({"error": str(e)}, 400)
        except (ConnectionError, TimeoutError):  # 瀏覽器跳秒時會中斷舊的連線
            self.close_connection = True
        except Exception as e:  # noqa: BLE001  只記類型，訊息可能含姓名或路徑
            print("錯誤：" + type(e).__name__, flush=True)
            self.close_connection = True
            try:
                self._json({"error": "發生錯誤（%s）" % type(e).__name__}, 500)
            except OSError:
                pass

    def do_GET(self):
        self._handle(self._get)

    do_HEAD = do_GET

    def do_POST(self):
        self._handle(self._post)

    def _token_ok(self) -> bool:
        given = self.headers.get("X-Token", "").encode("utf-8", "replace")
        return hmac.compare_digest(given, self.server.token.encode())

    def _oauth(self, q):
        try:
            _need("connections", "google_callback")(q)
        except AssessorError as e:
            return self._send(400, ("連接沒有成功：%s\n回到老師頁面的「設定」再按一次「連接 Google」。" % e).encode("utf-8"),
                              "text/plain; charset=utf-8")
        self._headers(303, "text/plain", 0, [("Location", "/#/settings")])

    # ----- 讀 -----

    def _get(self, path, q):
        if path in STATIC:
            name, ctype = STATIC[path]
            body = (WEB_DIR / name).read_bytes()
            if name == "index.html":
                body = body.replace(b"__TOKEN__", self.server.token.encode())
                body = body.replace(b"__ICONS__", (WEB_DIR / "icons" / "icons.svg").read_bytes())
            return self._send(200, body, ctype)
        if path in FONTS:
            return self._file(FONTS[path], "font/woff2", KEEP)
        if path == "/oauth/callback":
            return self._oauth(q)
        batch, code = q.get("batch", ""), q.get("code", "")
        if path == "/media/frame":
            fid, raw = q.get("id", ""), q.get("set") == "raw"
            found = api.media_paths(batch, code)["raw_frames" if raw else "frames"]
            target = next((p for i, _, p in found if i == fid), None) if FRAME_RE.fullmatch(fid) else None
            if not target:
                raise HttpError(404, "找不到影格")
            self._file(target, "image/jpeg")
            if raw:
                self.server.seen_raw.setdefault((batch, code), set()).add(fid)
            return
        if path == "/media/thumb":
            thumb = api.media_paths(batch, code).get("thumb")
            if not thumb:
                raise HttpError(404, "沒有縮圖")
            return self._file(thumb, "image/jpeg")
        if path == "/media/video":
            video = api.media_paths(batch, code)["video"]
            if not video:
                raise HttpError(404, "沒有影片")
            return self._file(video, "video/mp4")
        if path == "/download":
            found = self.server.downloads.get(q.get("id", ""))
            if not found or not found[0].is_file():
                raise HttpError(404, "找不到檔案")
            target, ctype = found
            from urllib.parse import quote
            return self._file(target, ctype,
                              [("Content-Disposition", "attachment; filename*=UTF-8''" + quote(target.name))])
        if path.startswith("/api/"):
            if not self._token_ok():
                raise HttpError(403, "頁面已過期，請重新整理")
            if path == "/api/rubrics":
                return self._json(api.list_rubrics())
            if path == "/api/batches":
                return self._json(api.list_batches())
            if path == "/api/batch":
                return self._json(batch_view(batch))
            if path == "/api/table":
                return self._json(table_view(batch))
            if path == "/api/work":
                return self._json(work_view(batch, code))
            if path == "/api/gradebook":
                return self._json(gradebook.view(q.get("cls", ""), q.get("stage", ""), _works))
            if path == "/api/plan":
                return self._json(plan_view(q.get("grade", "")))
            if path == "/api/report":
                return self._json(report())
            if path == "/api/overview":
                return self._json(overview())
            if path == "/api/semester":
                return self._json(semester.table(q.get("class") or None))
            if path == "/api/roster":
                return self._json({"classes": roster.load()})
            if path == "/api/pulse":
                return self._json({"stamp": pulse()})
            if path == "/api/canva_state":
                return self._json({"state": _need("connections", "canva_state")()})
            if path == "/api/settings":
                return self._json(settings_view())
            if path == "/api/sheet":
                sheet = sheets.for_title(store.get_batch(batch).get("title") or "") or {}
                return self._json({k: sheet.get(k) for k in ("css", "cards")})
            if path == "/api/forms":
                return self._json({"forms": form_list()})
            if path == "/api/skill":
                return self._json(skill_view(q.get("id", "")))
            if path == "/api/rubric":
                return self._json(_need("rubric_store", "view")(q.get("id", "")))
        raise HttpError(404, "沒有這個頁面")

    # ----- 寫 -----

    def _post(self, path, q):
        origin = self.headers.get("Origin", "")
        if origin not in {"http://" + h for h in self.server.hosts} or not self._token_ok():
            raise HttpError(403, "頁面已過期，請重新整理")
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            raise HttpError(411, "缺少長度") from None
        if length < 0:
            raise HttpError(400, "長度不對")
        if path == "/api/upload":
            return self._upload(q, length)
        if path == "/api/roster_file":
            return self._roster_file(q, length)
        if path == "/api/form_file":
            if length > 20 * 1024 * 1024:
                raise HttpError(413, "表件檔超過 20 MB")
            return self._json(form_save(q.get("name", ""), q.get("filename", ""), self.rfile.read(length), q.get("new") == "1"))
        if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
            raise HttpError(415, "格式不對")
        if length > MAX_JSON:
            raise HttpError(413, "內容太大")
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8"))
        except ValueError:
            raise HttpError(400, "格式不對") from None
        action = ACTIONS.get(path)
        if not action or not isinstance(body, dict):
            raise HttpError(404, "沒有這個功能")
        self._json(action(self.server, body))

    def _roster_file(self, q, length):
        if length > 20 * 1024 * 1024:
            raise HttpError(413, "名單檔太大")
        name = q.get("filename", "")
        suffix = Path(name).suffix.lower()
        if suffix not in roster.FORMATS:
            raise HttpError(400, "請用 xlsx、csv、ods、docx 或 txt")
        data = self.rfile.read(length)
        tmp = Path(tempfile.mkdtemp(prefix="assessor-"))
        try:
            target = tmp / ("roster" + suffix)
            target.write_bytes(data)
            result = roster.import_file(target, Path(name).name)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        self._json(result)

    def _upload(self, q, length):
        if length > MAX_VIDEO:
            raise HttpError(413, "檔案超過 500 MB")
        name = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", q.get("filename", "")).strip(" .")[-80:]
        if Path(name).suffix.lower() not in (".mp4", ".txt", ".md"):
            raise HttpError(400, "只收 MP4、txt、md")
        tmp = Path(tempfile.mkdtemp(prefix="assessor-"))
        try:
            target = tmp / name
            with open(target, "wb") as f:
                left = length
                while left > 0:
                    chunk = self.rfile.read(min(left, 256 * 1024))
                    if not chunk:
                        raise HttpError(400, "上傳中斷")
                    f.write(chunk)
                    left -= len(chunk)
            code = api.add_work_file(q.get("batch", ""), q.get("class_name", ""), q.get("seat", ""), target)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        self._json({"code": code})


# ---------- 寫入動作 ----------

def _create(server, b):
    return {"batch": api.create_batch(_field(b, "title"), _field(b, "rubric"))}


def _roster(server, b):
    return {"count": api.import_roster(_field(b, "batch"), parse_roster(b.get("text", "")))}


def _calibrate(server, b):
    return api.calibrate(b.get("apply") is True)


def _links(server, b):
    batch = _field(b, "batch")
    done, failed = 0, []
    for row in parse_links(b.get("text", "")):
        try:
            api.add_work_link(batch, row["class_name"], row["seat"], row["url"], row["name"])
            done += 1
        except AssessorError as e:
            failed.append({"line": row["line"], "reason": str(e)})
    return {"done": done, "failed": failed}


def _process(server, b):
    return {"done": len(api.process_pending(_field(b, "batch"), retry_unchecked=b.get("retry") is True))}


def _release(server, b):
    batch, code = _field(b, "batch"), _field(b, "code")
    ids = {i for i, _, _ in api.media_paths(batch, code)["raw_frames"]}
    if not ids <= server.seen_raw.get((batch, code), set()):
        raise AssessorError("請先看過每一張原始影格")
    api.release_frames(batch, code)
    return {}


def _save(server, b):
    """一次存改分、評語與給學生的兩句話。"""
    batch, code = _field(b, "batch"), _field(b, "code")
    overall = b.get("overall")
    if isinstance(overall, dict):
        api.set_teacher_total(batch, code, overall.get("score"), overall.get("reason") or "", overall.get("blind") is True)
    for it in b.get("items") or []:
        api.set_teacher_score(batch, code, str(it.get("id")), it.get("points"), it.get("comment"))
    if b.get("praise") is not None or b.get("suggestion") is not None:
        api.set_teacher_feedback(batch, code, b.get("praise"), b.get("suggestion"))
    return {}


def _anchor(server, b):
    anchors.set_anchor(_field(b, "batch"), _field(b, "code"), b.get("on") is True)
    return {}


def _confirm(server, b):
    works = b.get("works")
    if not isinstance(works, list) or not all(isinstance(w, dict) for w in works):
        raise AssessorError("格式不對")
    return confirm(_field(b, "batch"), works, b.get("confirmed") is not False)


def _firebase_classes(server, b):
    return {"classes": _sources("firebase_classes")()}


def _fetch_firebase(server, b):
    batch = _field(b, "batch")
    fetched = _sources("fetch_firebase")(_field(b, "worksheet_id"), _field(b, "class_name"))
    return import_fetched(batch, fetched)


def _courses(server, b):
    return {"courses": _sources("classroom_courses")()}


def _coursework(server, b):
    return {"coursework": _sources("classroom_coursework")(_field(b, "course_id"))}


def _fetch_classroom(server, b):
    batch = _field(b, "batch")
    fetched = _sources("fetch_classroom")(_field(b, "course_id"), _field(b, "coursework_id"),
                                          _field(b, "qid"), _field(b, "prompt", False),
                                          class_name=_field(b, "class_name", False) or None)
    return import_fetched(batch, fetched)


def _export(server, b):
    result = export.export_batch(_field(b, "batch"))
    files = []
    for key, ctype in (("excel", XLSX), ("word", DOCX)):
        if result[key]:
            fid = secrets.token_urlsafe(16)
            server.downloads[fid] = (result[key], ctype)
            files.append({"id": fid, "name": result[key].name})
    return {"files": files, "folder": str(export.export_dir()),
            "confirmed": result["confirmed"], "total": result["total"]}


def _open_export(server, b):
    folder = export.export_dir()
    folder.mkdir(parents=True, exist_ok=True)
    os.startfile(folder)  # noqa: S606  只開匯出資料夾
    return {"folder": str(folder)}


def _open_folder(server, b):
    folder = folder_path()
    folder.mkdir(parents=True, exist_ok=True)
    os.startfile(folder)  # noqa: S606  只開設定好的收件匣
    return {"folder": str(folder)}


def _open_forms(server, b):
    """打開表件格式資料夾，或其中一份；只認清單裡的，不拿網頁傳來的字去組路徑。"""
    folder = FORMS
    if b.get("id"):
        found = next((f["id"] for f in form_list() if f["id"] == b["id"]), None)
        if not found:
            raise HttpError(404, "找不到這份表件")
        folder = FORMS / found
    folder.mkdir(parents=True, exist_ok=True)
    os.startfile(folder)  # noqa: S606
    return {"folder": str(folder)}


def _set_folder(server, b):
    _need("connections", "set_folder")(_field(b, "path"))
    return {}


def _set_platform(server, b):
    _need("connections", "set_platform_dir")(_field(b, "path"))
    return {}


def _set_key(server, b):
    _need("connections", "set_firebase_key")(_field(b, "path"))
    return {}


def _google_connect(server, b):
    if b.get("client_id") or b.get("secret"):
        _need("connections", "set_google_client")(_field(b, "client_id"), _field(b, "secret"))
    return {"url": _need("connections", "google_auth_url")()}


def _google_disconnect(server, b):
    _need("connections", "google_disconnect")()
    return {}


def _canva_connect(server, b):
    _need("connections", "canva_connect")()
    return {}


def _canva_disconnect(server, b):
    _need("connections", "canva_disconnect")()
    return {}


def _rubric_update(server, b):
    changes = b.get("changes")
    if not isinstance(changes, dict):
        raise AssessorError("格式不對")
    result = _need("rubric_store", "update")(_field(b, "id"), changes)
    return result if isinstance(result, dict) else {}


def _rubric_assign(server, b):
    _need("rubric_store", "assign")(_field(b, "batch"), _field(b, "id"))
    return {}


def _roster_edit(server, b):
    if os.environ.get("ASSESSOR_HIDE_NAMES"):
        raise AssessorError("姓名隱藏模式下不能改名單，避免把遮罩存成姓名")
    return roster.edit(*(str(b.get(k) or "") for k in ("class_name", "seat", "name", "old_seat")))


def _rubric_approve(server, b):
    _need("rubric_store", "approve")(_field(b, "id"))
    return {}


def _esscore_roster(server, b):
    counts = _need("esscore", "import_roster")()  # 只回各班人數
    return {"classes": len(counts), "students": sum(counts.values())}


def _gradebook(server, b):
    return gradebook.change(*(str("" if b.get(k) is None else b.get(k)) for k in ("op", "class_name", "stage", "item", "seat", "value")))


_ESS = threading.Lock()  # 成績系統一次只做一件事


@contextmanager
def _grade_system():
    if not _ESS.acquire(blocking=False):
        raise AssessorError("成績系統正在處理上一個動作，請等一下")
    try:
        yield
    finally:
        _ESS.release()


def _fill_target(b) -> tuple[str, str, str]:
    cls, stage, column = (_field(b, k) for k in ("class_name", "stage", "column"))
    return cls, "單一成績" if column == "單一成績" else stage, column


def _esscore_preview(server, b):
    """切到那一班和階段，回傳每個座號的原值和新值；不寫入任何成績。"""
    cls, stage, column = _fill_target(b)
    scores = gradebook.to_fill(cls, _field(b, "stage"), column)
    if not scores:
        raise AssessorError("這一欄還沒有任何分數可以填")
    with _grade_system():
        data = _need("esscore", "select")(cls, stage)
        found = _need("esscore", "fill")(scores, column, data["context"], overwrite=b.get("overwrite") is True, dry_run=True)
    old = {r["seat"]: r.get(column) or "" for r in data["rows"]}
    return {"context": data["context"], "scores": scores,
            "rows": [{"seat": s, "old": old.get(s, ""), "new": scores[s]} for s in found["filled"]],
            "same": len(found["same"]), "conflict": len(found["conflict"]), "missing": len(found["notInGrid"])}


def _esscore_fill(server, b):
    """老師看過預覽按確認後才呼叫。畫面換過班級或階段就不寫。"""
    column, scores = _field(b, "column"), b.get("scores")
    if column not in gradebook.FILL or not isinstance(scores, dict) or not scores or not all(
            str(k).isdigit() and type(v) in (int, float) and 0 <= v <= 100 for k, v in scores.items()):
        raise AssessorError("格式不對")
    with _grade_system():
        done = _need("esscore", "fill")(scores, column, _field(b, "context"), overwrite=b.get("overwrite") is True)
    return {"filled": len(done["filled"]), "failed": done["failed"], "conflict": len(done["conflict"]),
            "reminder": done.get("reminder") or "", "error": done.get("error") or ""}


HIDDEN = "（姓名隱藏）"
_names_cache = [0.0, []]


def _known_names() -> list:
    if time.monotonic() - _names_cache[0] > 60 or not _names_cache[1]:
        found = {n for seats in roster.load().values() for n in seats.values()}
        for b in api.list_batches():
            try:
                found.update(w["name"] for w in api.list_works_with_identity(b["id"]))
            except Exception:  # noqa: BLE001  一份壞掉不影響其他份
                pass
        names = {str(n).strip() for n in found if n and len(str(n).strip()) >= 2}
        _names_cache[:] = [time.monotonic(), sorted(names, key=len, reverse=True)]
    return _names_cache[1]


def hide_names(obj):
    """讓 AI 看畫面試用時用（環境變數 ASSESSOR_HIDE_NAMES=1）：回給頁面的內容裡，名單上的姓名一律遮掉。"""
    if isinstance(obj, dict):
        return {k: hide_names(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [hide_names(v) for v in obj]
    if isinstance(obj, str):
        for name in _known_names():
            if name in obj:
                obj = obj.replace(name, HIDDEN)
    return obj


def _to_platform(server, b):
    return export.to_platform(_field(b, "batch"))


def _semester_column(server, b):
    semester.update_column(_field(b, "group"), _field(b, "column"), b.get("weight"), b.get("include"))
    return {}


def _semester_missing(server, b):
    semester.set_missing(_field(b, "mode"), b.get("score"))
    return {}


def _semester_score(server, b):
    semester.set_score(_field(b, "class_name"), _field(b, "seat"), _field(b, "column"), b.get("score"))
    return {}


def _semester_refresh(server, b):
    return semester.refresh_snapshot()


def _semester_export(server, b):
    classes = b.get("classes")
    if not isinstance(classes, list):
        raise AssessorError("格式不對")
    path = semester.export_semester([str(c) for c in classes])
    fid = secrets.token_urlsafe(16)
    server.downloads[fid] = (path, XLSX)
    return {"files": [{"id": fid, "name": path.name}], "folder": str(export.export_dir())}


ACTIONS = {"/api/calibrate": _calibrate, "/api/semester_column": _semester_column, "/api/semester_missing": _semester_missing,
           "/api/semester_score": _semester_score, "/api/semester_refresh": _semester_refresh,
           "/api/semester_export": _semester_export, "/api/open_export": _open_export, "/api/open_folder": _open_folder, "/api/open_forms": _open_forms, "/api/set_folder": _set_folder, "/api/set_platform": _set_platform,
           "/api/set_key": _set_key, "/api/google_connect": _google_connect,
           "/api/google_disconnect": _google_disconnect,
           "/api/canva_connect": _canva_connect, "/api/canva_disconnect": _canva_disconnect, "/api/rubric_update": _rubric_update,
           "/api/rubric_assign": _rubric_assign,
           "/api/roster_edit": _roster_edit, "/api/gradebook": _gradebook, "/api/plan": _plan, "/api/esscore_preview": _esscore_preview,
           "/api/esscore_fill": _esscore_fill, "/api/esscore_roster": _esscore_roster, "/api/rubric_approve": _rubric_approve,
           "/api/to_platform": _to_platform, "/api/create": _create, "/api/roster": _roster, "/api/links": _links, "/api/process": _process,
           "/api/release": _release, "/api/save": _save, "/api/anchor": _anchor, "/api/confirm": _confirm,
           "/api/firebase_classes": _firebase_classes, "/api/fetch_firebase": _fetch_firebase,
           "/api/classroom_courses": _courses, "/api/classroom_coursework": _coursework,
           "/api/fetch_classroom": _fetch_classroom, "/api/export": _export}


def close_old(port: int) -> bool:
    """關掉佔著這個埠的舊老師介面。只關指令列是 -m assessor.web 的程式，別的軟體不動。"""
    script = ("Get-NetTCPConnection -LocalPort %d -State Listen -ErrorAction SilentlyContinue | ForEach-Object {"
              " $p = Get-CimInstance Win32_Process -Filter \"ProcessId=$($_.OwningProcess)\";"
              " if ($p.CommandLine -match '-m assessor\\.web( |$)') { Stop-Process -Id $p.ProcessId -Force; $p.ProcessId } }") % port
    try:
        done = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                              capture_output=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return bool(done.stdout.strip())


def _listen(port: int, replace: bool):
    """replace：老師雙擊啟動檔時，先把舊的那個關掉再開，才會用到最新的程式。"""
    try:
        return Server(port)
    except OSError:
        if not (replace and close_old(port)):
            raise
    for _ in range(20):
        time.sleep(0.25)
        try:
            return Server(port)
        except OSError:
            pass
    return Server(port)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--open", action="store_true", help="啟動後開瀏覽器")
    ap.add_argument("--port", type=int, default=PORT, help="測試用；Google 授權固定回到 8795")
    args = ap.parse_args()
    url = "http://%s:%d/" % (HOST, args.port)
    try:
        server = _listen(args.port, args.open)
    except OSError:
        print("%d 埠已被使用。老師介面可能已經開著：%s" % (args.port, url))
        raise SystemExit(1) from None
    print("老師介面：%s\n關掉這個視窗就停止。" % url, flush=True)
    if args.open:
        threading.Timer(0.5, webbrowser.open, [url]).start()
    threading.Thread(target=_warm, daemon=True).start()
    with server:
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
