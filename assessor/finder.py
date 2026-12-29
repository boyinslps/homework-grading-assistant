"""所有作業來源的統一入口（規格第 13、14 節）：指定資料夾、Google Classroom、評分平台、學習單資料庫。

本模組會碰到姓名與檔名，只在工作程序與本機頁面使用，MCP 程序不可 import。
sources()／assignments()／prepare() 的回傳不含姓名、座號、檔名、路徑；unmatched() 只給老師頁面。
"""
import hashlib
import json
import os
import re
import tempfile
import time
import urllib.request
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from functools import partial
from pathlib import Path

from . import adapters, api, classroom, connections, fetch, ingest, intake, rubric, sources as readers, store, redact
from .adapters import _build, _office
from .common import AssessorError, batch_dir, data_root, locked, now, read_json, work_dir, write_bytes, write_json
from .dpapi import crypt
from .intake import NO_CLASS, canon_class, compact, find_class, nfkc, number, parse_person

NAMES = {"folder": "指定資料夾", "classroom": "Google Classroom", "platform": "評分平台", "firebase": "學習單資料庫"}
UNMATCHED = "認不出.bin"
PENDING_LINKS = "待抓.bin"   # [{code, key, url, format}]，加密；網址不出這台電腦
CACHE_SECONDS = 600
DRAFT = "只有存檔"
build = partial(_build.build, redact_now=False)   # 畫面塗抹交給 prepare 的背景執行緒
OCR_JOBS = 3
NEED_GOOGLE = "需要先連接 Google，或請學生改放檔案"
LINK_UNREAD = "另外附了一個作品連結還沒抓，不可當成沒做"
SHORT_FAILED = "有 canva.link 短網址打不開，不可當成沒交"
NOT_FETCHED = "有交作品連結但作品還沒抓到，不可當成沒交或沒做"
_HAN = "㐀-鿿"


# ---------- Classroom／評分平台 ----------

def _remote_items(module_courses, module_coursework) -> list[dict]:
    courses = module_courses()
    with ThreadPoolExecutor(6) as pool:
        lists = list(pool.map(lambda c: _quiet(module_coursework, c["id"]), courses))
    out = []
    for course, works in zip(courses, lists):
        cls = find_class(course["name"])[0]
        for w in works:
            out.append({"title": w.get("title", ""), "classes": [cls or course["name"]], "count": None,
                        "updated": w.get("updated"), "search": "%s %s" % (w.get("title", ""), course["name"]),
                        "ref": {"course": course["id"], "work": w["id"], "course_name": course["name"]}})
    return out


def _quiet(func, *args) -> list:
    try:
        return func(*args)
    except AssessorError:
        return []


# ---------- 學習單資料庫 ----------

def _page_title(url: str) -> str:
    if not str(url).startswith(("https://", "http://127.0.0.1")):
        return ""
    try:
        with readers._open(urllib.request.Request(url), 6) as response:
            html = response.read(20000).decode("utf-8", "replace")
    except (OSError, ValueError):
        return ""
    m = re.search(r"<title[^>]*>([^<]{1,120})</title>", html, re.I)
    return " ".join(m.group(1).split()) if m else ""


def _worksheets() -> list[dict]:
    """[{id,title,url,category}]：評分平台的 worksheets.json 加上資料庫 worksheets 集合裡登記的（平台那份常常不完整）。"""
    data = None
    directory = connections.platform_dir()
    if directory:
        data = read_json_quiet(directory / "worksheets.json")
    data = data or readers.platform_get("/worksheets.json")
    listed = [w for w in (data or {}).get("worksheets") or [] if w.get("id")]
    try:
        stored = readers.firebase_worksheets()
    except Exception:  # noqa: BLE001  資料庫讀不到時，至少給平台那份
        if not listed:
            raise
        stored = []
    known = {w["id"]: w for w in listed}
    for w in stored:
        if w["id"] in known:
            known[w["id"]].setdefault("title", w["title"])
        else:
            listed.append(w)
    return listed


def read_json_quiet(path: Path):
    try:
        return json.loads(path.read_text("utf-8-sig"))
    except (OSError, ValueError):
        return None


def _firebase_items() -> list[dict]:
    sheets = _worksheets()
    classes = [c["class_name"] for c in readers.firebase_classes()]
    cache_path = data_root() / "學習單標題.json"
    titles = read_json(cache_path, {})
    wanted = [w for w in sheets if not w.get("title") and w.get("url") and w["id"] not in titles]
    with ThreadPoolExecutor(8) as pool:
        for w, title in zip(wanted, pool.map(lambda w: _page_title(w["url"]), wanted)):
            if title:
                titles[w["id"]] = title
    if wanted:
        write_json(cache_path, titles)
    ours = {r["id"].lower(): r["title"] for r, _ in rubric.available().values()}
    out = []
    for w in sheets:
        title = w.get("title") or titles.get(w["id"]) or ours.get(str(w["id"]).lower()) or w["id"]
        out.append({"title": title, "classes": classes, "count": None, "updated": None,
                    "search": " ".join([title, str(w.get("category") or ""), str(w["id"]),
                                        ours.get(str(w["id"]).lower(), "")]),
                    "ref": {"worksheet": w["id"]}})
    return out


# ---------- 對外：來源與作業清單 ----------

def sources() -> list[dict]:
    """[{id,name,ready,hint}]"""
    google, running, firebase = connections.google_connected(), connections.platform_running(), \
        connections.firebase_ready()
    rows = [("folder", True, ""),
            ("classroom", google, "到老師頁面的設定填 Google 用戶端 ID 與密鑰，按「連接 Google」"),
            ("platform", running, "先開啟評分平台，並在它的設定按「授權 Google」"),
            ("firebase", firebase, "到老師頁面的設定填學習單資料庫的金鑰檔位置")]
    return [{"id": i, "name": NAMES[i], "ready": ready, "hint": "" if ready else hint} for i, ready, hint in rows]


def _key(source: str, ref: dict) -> str:
    ident = {k: v for k, v in ref.items() if k != "course_name"}
    raw = source + json.dumps(ident, sort_keys=True, ensure_ascii=False)
    return "%s-%s" % (source[:2], hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12])


def _list_source(source: str, refresh: bool) -> list[dict]:
    if source == "folder":
        return intake.items()
    cache_path = data_root() / "作業快取.json"
    cached = read_json(cache_path, {}).get(source)
    if cached and not refresh and time.time() - cached["at"] < CACHE_SECONDS:
        return cached["items"]
    if source == "classroom":
        items = _remote_items(classroom.courses, classroom.coursework)
    elif source == "platform":
        items = _remote_items(readers.classroom_courses, readers.classroom_coursework)
    else:
        items = _firebase_items()
    with locked(data_root() / ".finder.lock"):
        cache = read_json(cache_path, {})
        cache[source] = {"at": time.time(), "items": items}
        write_json(cache_path, cache)
    return items


def _available() -> list[str]:
    out = ["folder"]
    if connections.google_connected():
        out.append("classroom")
    elif connections.platform_running():
        out.append("platform")
    if connections.firebase_ready():
        out.append("firebase")
    return out


_SYNONYMS = (("查核", "查證"), ("短片", "影片"), ("視頻", "影片"), ("投影片", "簡報"))
_FILLER = re.compile("幫我|麻煩|請你|請|評分|評量|評一下|評|批改|改一下|打分數|打分|分數|一下|的|作業|作品|那份|那個|這份|"
                     "年級|班級|班|看看|看|給|和|跟")
_LESSON = re.compile(r"第\s*([0-9一二三四五六七八九十]{1,3})\s*(?:節|課|週|堂)|(?<![a-z])l\s*0*([0-9]{1,2})(?![0-9])")
_GRADE = re.compile(r"([一二三四五六1-6])\s*(?:年級|上|下)|(?<![a-z])g([1-6])(?![0-9])")


def _norm(text: str) -> str:
    s = nfkc(text).lower()
    for old, new in _SYNONYMS:
        s = s.replace(old, new)
    return s


def _lessons(text: str) -> set:
    return {number(a or b) for a, b in _LESSON.findall(text)}


def _grades(text: str) -> set:
    return {number(a or b) for a, b in _GRADE.findall(text)}


def _score(query: str, item: dict) -> float | None:
    """寬鬆比對；不相關回傳 None。"""
    q = _norm(query)
    title = _norm(item.get("search") or item["title"])
    classes = item.get("classes") or []
    score = 0.0
    want_class, matched = find_class(q)
    if not want_class:  # 「示範班」之類自由命名的班級
        named = [c for c in classes if len(c) >= 2 and c != NO_CLASS and _norm(c) in q]
        if named:
            want_class, matched = max(named, key=len), _norm(max(named, key=len))
    if want_class:
        normalized = {canon_class(c) for c in classes}
        if classes and canon_class(want_class) not in normalized and normalized != {NO_CLASS}:
            return None
        score += 2 if canon_class(want_class) in normalized else 0
        q = q.replace(matched, " ")
    lessons = _lessons(q)
    if lessons:
        have = _lessons(title)
        if have and not lessons & have:
            return None
        score += 3 if have else 0
        q = _LESSON.sub(" ", q)
    grades = _grades(q)
    if not grades and want_class and re.fullmatch(r"[1-6][0-9]{2}", want_class):
        grades = {int(want_class[0])}
    have = _grades(title)
    if grades and have:
        score += 1 if grades & have else -2
    q = _FILLER.sub(" ", _GRADE.sub(" ", q))
    words = re.findall("[%s]+|[a-z0-9]+" % _HAN, q)
    grams = [w[i:i + 2] for w in words for i in range(max(1, len(w) - 1))]
    if grams:
        squeezed = re.sub(r"\s+", "", title)
        hit = sum(g in squeezed for g in grams) / len(grams)
        if not hit:
            return None
        score += 4 * hit
    elif not (want_class or lessons or grades):
        return 0.0
    return score


def assignments(query: str = "", source: str | None = None, refresh: bool = False) -> list[dict]:
    """[{key,source,title,classes,count,updated}]；一個來源壞掉不影響其他。"""
    wanted = [source] if source else _available()
    found, index = [], {}
    for name in wanted:
        if name not in NAMES:
            raise AssessorError("沒有這個來源")
        try:
            items = _list_source(name, refresh)
        except Exception:  # noqa: BLE001  一個來源壞掉不影響其他
            continue
        for item in items:
            key = _key(name, item["ref"])
            index[key] = dict(item, source=name)
            score = _score(query, item) if str(query or "").strip() else 0.0
            if score is not None:
                found.append((score, item.get("updated") or "", {
                    "key": key, "source": name, "title": item["title"], "classes": item["classes"],
                    "count": item["count"], "updated": item.get("updated")}))
    path = data_root() / "作業索引.json"
    with locked(data_root() / ".finder.lock"):
        saved = read_json(path, {})
        saved.update(index)
        write_json(path, saved)
    found.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return [x[2] for x in found]


def _lookup(key: str) -> dict:
    path = data_root() / "作業索引.json"
    item = read_json(path, {}).get(str(key))
    if not item:
        assignments(refresh=True)
        item = read_json(path, {}).get(str(key))
    if not item:
        raise AssessorError("找不到這份作業，請重新找一次")
    return item


# ---------- 讀取：每個來源回傳 (units, roster, unmatched, notes) ----------
# unit = {class_name, seat, name, fp, link, load(tmp)->{files,texts,notes} | answers, source, submitted_at}

def _digest(*parts) -> str:
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def _roster_for(class_name: str) -> list[dict]:
    from . import roster  # 只在匯入程序裡載入；MCP 程序不可碰姓名
    out = [r for r in intake.inbox_rosters() if r["class_name"] == class_name] + roster.rows(class_name)
    if connections.firebase_ready() and re.fullmatch(r"[1-6][0-9]{2}", class_name):
        try:
            out += [r for r in readers._roster(readers._token(), class_name) if r["name"]]
        except AssessorError:
            pass
    return out


def _account(display: str, class_name: str, roster: list[dict]) -> dict:
    """Classroom 帳號的顯示名稱 → 班級座號姓名。沒有座號的給固定的假座號。"""
    person = parse_person(display, class_name, roster)
    if person and person["class_name"] == class_name:
        return {"class_name": class_name, "seat": person["seat"],
                "name": person["name"] or re.sub(r"^[0-9\s_\-.號]+", "", nfkc(display))}
    name = re.sub(r"^[0-9\s_\-.號]+", "", nfkc(display)) or nfkc(display)
    return {"class_name": class_name, "seat": "無" + hashlib.sha256(name.encode("utf-8")).hexdigest()[:4],
            "name": name}


def _collect_classroom(item: dict, class_name: str):
    ref = item["ref"]
    names = classroom.students(ref["course"])
    roster = _roster_for(class_name)
    accounts = {u: _account(n, class_name, roster) for u, n in names.items() if n.strip()}
    units, unmatched_names, seen = [], [], set()
    for sub in classroom.submissions(ref["course"], ref["work"]):
        done = sub["state"] in ("TURNED_IN", "RETURNED")
        if not (sub["files"] or sub["links"] or sub["texts"]):
            continue
        person = accounts.get(sub["user"])
        if not person or (person["class_name"], person["seat"]) in seen:
            unmatched_names.append(names.get(sub["user"]) or "（沒有姓名的帳號）")
            continue
        seen.add((person["class_name"], person["seat"]))
        infos, notes = [], [] if done else [DRAFT + "：Classroom 還沒按繳交"]
        files, links = list(sub["files"]), []
        canva = None   # (學生交的連結, 要下載的網址)
        for url in sub["links"]:
            long = fetch.expand_short(url)
            if long is None:
                notes.append(SHORT_FAILED)
                canva = (url, url)   # 內建下載器用瀏覽器仍可能打得開
                continue
            if intake.CANVA_LINK.match(long):
                canva = (url, long)
            url = long
            found = adapters.match_link(url)
            if found and found[1].platform == "google":
                files.append({"id": found[2]})
            else:
                links.append(url)
        if files and connections.google_drive_missing():
            notes.append("沿用的授權沒有雲端硬碟讀取權限，附件讀不到；請到評分平台重新授權")
        for f in files:
            try:
                infos.append(classroom.file_info(f["id"]))
            except AssessorError:
                notes.append("有雲端附件沒有權限讀")
        design = [u for u in links if adapters.match_link(u)]
        if len(design) < len(links):
            notes.append("有認不得的連結沒有讀")

        def load(tmp, infos=infos, texts=sub["texts"], notes=notes):
            files, pictures, body, problems = [], [], list(texts), list(notes)
            for i, info in enumerate(infos):
                try:
                    path, text, why = classroom.download(info, tmp, "a%02d" % i)
                except AssessorError as e:
                    path, text, why = None, None, str(e)
                if path:
                    (files if text is None else pictures).append(path)
                if text is not None:
                    body.append(text)
                if why:
                    problems.append(why)
            return {"files": files, "pictures": pictures, "texts": body, "notes": problems}

        only_link = None
        if design and not infos and not sub["texts"]:
            only_link = canva[1] if canva and canva[1] in design else design[0]
        if design and not only_link and not canva:
            notes.append(LINK_UNREAD)
        units.append(dict(person, source="classroom", link=only_link, canva=canva, load=load,
                          submitted_at=sub["updated"],
                          fp=_digest([(i["id"], i.get("modifiedTime")) for i in infos], sub["texts"], sub["links"],
                                     done)))
    return units, list(accounts.values()) + roster, unmatched_names, []


def _collect_platform(item: dict, class_name: str):
    ref = item["ref"]
    rows = readers.platform_submissions(ref["course"], ref["work"])
    roster = _roster_for(class_name)
    listed = readers._platform("/api/classroom/students?courseId=" + ref["course"]).get("students") or []
    accounts = [_account(s["name"], class_name, roster) for s in listed if str(s.get("name") or "").strip()]
    units, unmatched_names, seen = [], [], set()
    for row in rows:
        if not row["texts"] and not row["notes"]:
            continue
        person = _account(row["name"], class_name, roster) if row["name"].strip() else None
        if not person or (person["class_name"], person["seat"]) in seen:
            unmatched_names.append(row["name"] or "（沒有姓名的帳號）")
            continue
        seen.add((person["class_name"], person["seat"]))
        notes = list(row["notes"]) + ["文件裡的圖片沒有讀（評分平台只給純文字）"]
        if row["state"] not in ("TURNED_IN", "RETURNED"):
            notes.append(DRAFT + "：Classroom 還沒按繳交")
        units.append(dict(person, source="platform", link=None, fp=_digest(row["texts"], notes),
                          load=lambda tmp, t=row["texts"], n=notes: {"files": [], "texts": t, "notes": n}))
    return units, accounts + roster, unmatched_names, []


def _collect_folder(item: dict, class_name: str):
    units, roster, unknown, notes = intake.collect(item, class_name)
    for unit in units:
        _folder_link(unit)
    return units, roster, unknown, notes


def _folder_link(unit: dict):
    """文字檔或網頁捷徑裡的 Canva 連結：只有連結＝連結作品；另有內容＝內容照讀，並註明作品還沒抓。"""
    files = unit["load"](None)["files"]
    texts = [f for f in files if f.suffix.lower() in (".txt", ".md", ".url")]
    body = ""
    for f in texts:
        with open(f, "rb") as handle:
            body += handle.read(100_000).decode("utf-8-sig", "replace") + "\n"
    found = intake.CANVA_LINK.findall(body)
    if not found:
        return
    url = fetch.expand_short(found[-1])
    rest = intake.CANVA_LINK.sub("", re.sub(r"(?im)^(\[InternetShortcut\]|URL=).*$", lambda m: ""
                                            if m.group(1).startswith("[") else m.group(0)[4:], body))
    only = len(texts) == len(files) and not rest.strip()
    unit["canva"] = (found[-1], url or found[-1])
    if url and only:
        unit["link"] = url
        return
    notes = [] if url else [SHORT_FAILED]
    kept = [] if only else [f for f in files if f.suffix.lower() != ".url"]
    unit["load"] = lambda tmp: {"files": kept, "texts": [], "notes": notes}


def _collect_firebase(item: dict, class_name: str):
    sheet = item["ref"]["worksheet"]
    fetched = readers.fetch_firebase(sheet, class_name)
    units = [{"class_name": i["class_name"], "seat": i["seat"], "name": i["name"], "source": "firebase",
              "source_id": i.get("source_id"), "submitted_at": i.get("submitted_at"), "link": None,
              "answers": i["answers"], "fp": _digest(i["answers"])} for i in fetched["items"]]
    for unit in units:  # 交了 Canva 作品的：文字照讀，抓下來的作品併進同一件
        if links := intake.canva_links(unit["answers"]):
            art = intake.works_file(class_name, sheet, unit["seat"], links[-1])
            unit.update(has_link=True, artwork=art, fp=_digest(
                unit["answers"], "link", art and [art.stat().st_size, art.stat().st_mtime_ns]))
    roster = [p for p in fetched["roster"] if p["seat"] and p["name"]]
    nameless = [s for s in fetched["skipped"] if s["reason"] != "沒有繳交"]
    notes = ["有 %d 筆繳交對不到名單，沒有讀" % len(nameless)] if nameless else []
    return units, roster, [], notes


_COLLECT = {"folder": _collect_folder, "classroom": _collect_classroom, "platform": _collect_platform,
            "firebase": _collect_firebase}


# ---------- prepare ----------

def _pick_class(item: dict, class_name) -> str:
    classes = item.get("classes") or []
    if str(class_name or "").strip():
        want = canon_class(class_name)
        for c in classes:
            if canon_class(c) == want or nfkc(class_name) == nfkc(c):
                return canon_class(c)
        if classes:
            raise AssessorError("這份作業沒有這個班。有的班級：" + "、".join(classes))
        return want
    if len(classes) == 1:
        return canon_class(classes[0])
    if not classes:
        return NO_CLASS
    raise AssessorError("這份作業有好幾個班，要指定班級：" + "、".join(classes[:30]))


def _batch_kind(units: list[dict], title: str) -> str:
    if units and "answers" in units[0]:
        return "report"
    counts = {}
    for u in units:
        if u["link"]:
            adapter = adapters.match_link(u["link"])[0]
            kinds = {adapter.id if adapter.fetch else "video" if re.search("影片|短片", title) else "pages"}
        elif u["source"] == "folder":
            kinds = {a.id for f in u["load"](None)["files"] if (a := adapters.for_path(f))}
        else:
            kinds = set()
        kind = min(kinds, key=_build._rank) if kinds else ("video" if re.search("影片|短片", title) else "text")
        counts[kind] = counts.get(kind, 0) + 1
    return max(counts, key=lambda k: (counts[k], -_build._rank(k))) if counts else "text"


def _find_batch(key: str, class_name: str) -> str | None:
    for info in store.batches():
        source = info.get("source") or {}
        if source.get("key") == key and source.get("class_name") == class_name:
            return info["id"]
    return None


def _load(batch: str, code: str) -> dict | None:
    d = work_dir(batch, code, must_exist=False)
    return store.load_package(batch, code) if (d / "package.json").is_file() else None


def _from_link(batch: str, code: str, unit: dict, names, extra, kind: str):
    """作品只有連結：轉接器能自己抓就抓，不能的（Canva）記成待抓。"""
    adapter, rule, design = adapters.match_link(unit["link"], kind)
    d = work_dir(batch, code, must_exist=False)
    d.mkdir(parents=True, exist_ok=True)
    if rule.platform == "google":
        if not connections.google_connected():
            build(batch, code, [], names, extra, notes=[NEED_GOOGLE])
            return
        with tempfile.TemporaryDirectory(dir=d) as tmp:
            try:
                path, text, why = classroom.download(classroom.file_info(design), Path(tmp), "link")
            except AssessorError as e:
                path, text, why = None, None, str(e)
            build(batch, code, [path] if path and text is None else [], names, extra,
                  texts=[text] if text else [], notes=[why] if why else [],
                  pictures=[path] if path and text is not None else [])
        return
    if adapter.fetch:
        with tempfile.TemporaryDirectory(dir=d) as tmp:
            try:
                files = adapter.fetch(unit["link"], adapters.Context(Path(tmp), 180, adapter.hosts))
                build(batch, code, files, names, extra, adapter_id=adapter.id)
            except Exception as e:  # noqa: BLE001
                why = str(e) if isinstance(e, AssessorError) else "連結的作品抓不下來，請改放檔案"
                build(batch, code, [], names, extra, notes=[why])
        return
    pkg = ingest.new_package(code, "video" if kind == "video" else adapter.id,
                             {"platform": rule.platform or rule.host, "design_id": design})
    pkg.update(adapter=pkg["kind"], view="video" if kind == "video" else adapter.view,
               problems=["尚未取得作品檔案（要從連結匯出）"])
    with store.work_lock(batch, code):
        store.save_package(batch, code, pkg)


def _values(answers):
    for a in answers:
        value = a.get("answer") if isinstance(a, dict) else None
        yield from value if isinstance(value, list) else [value]


def _with_artwork(batch: str, code: str, unit: dict, text: dict, names, extra) -> dict:
    """學習單的文字答案＋抓下來的作品，合成一件。"""
    if not unit["artwork"]:
        text["problems"].append(NOT_FETCHED)
        only_link = not any(intake.CANVA_LINK.sub("", str(v)).strip() for v in _values(unit["answers"])
                            if v is not None)
        if only_link:
            text["status"] = "unreadable"
        return text
    pkg = build(batch, code, [unit["artwork"]], names, extra)
    segments = [dict(s) for s in text["text"] + pkg["text"]]
    for i, seg in enumerate(segments, 1):
        seg["at"] = "s%02d" % i
    pkg.update({k: text[k] for k in ("qids", "unread_qids", "qids_unclear") if k in text})
    pkg["problems"] = list(dict.fromkeys([p for p in text["problems"] if p != "抽不到任何文字"] + pkg["problems"]))
    pkg["text"] = segments
    if segments:
        pkg["metrics"].update(segments=len(segments), chars=sum(len("".join(s["text"].split())) for s in segments))
        if pkg["status"] == "unreadable":
            pkg.update(status="ready", frames_state="none")
    pkg["content_id"] = _digest(pkg.get("content_id"), text["text"])
    return pkg


def _process(batch: str, code: str, unit: dict, names, extra, kind: str):
    if "answers" in unit:
        pkg = ingest.build_text(code, names, extra, answers=unit["answers"])
        work_dir(batch, code, must_exist=False).mkdir(parents=True, exist_ok=True)
        if unit.get("has_link"):
            pkg = _with_artwork(batch, code, unit, pkg, names, extra)
        with store.work_lock(batch, code):
            store.save_package(batch, code, pkg)
    elif unit["link"] and not unit.get("art"):
        _from_link(batch, code, unit, names, extra, kind)
    else:
        d = work_dir(batch, code, must_exist=False)
        d.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=d) as tmp:
            got = {"files": [], "texts": [], "notes": []} if unit["link"] else unit["load"](Path(tmp))
            files, problems = list(got["files"]), list(got["notes"])
            if unit.get("art"):      # 抓下來的作品和文字、附件併成一件
                files.append(unit["art"])
            elif unit.get("canva"):
                problems.append(LINK_UNREAD)
            build(batch, code, files, names, extra, texts=got["texts"], notes=problems,
                  pictures=got.get("pictures", ()))
    with store.work_lock(batch, code):
        pkg = store.load_package(batch, code)
        pkg["source_fp"] = unit["fp"]
        store.save_package(batch, code, pkg)


def _match_rubric(item: dict, key: str) -> str | None:
    ref, title = item["ref"], compact(item["title"])
    refs = {key, *(str(ref[k]) for k in ("folder", "work", "worksheet") if ref.get(k))}
    lowered = {r.lower() for r in refs}
    best = []
    for r, _ in rubric.available().values():
        if lowered & {str(x).lower() for x in r.get("assignment_ids") or []}:
            return r["id"]
        if r["id"].lower() == str(ref.get("worksheet", "")).lower():
            return r["id"]
        match = r.get("match") or []
        hits = [len(compact(m)) for m in ([match] if isinstance(match, str) else match)
                if compact(m) and compact(m) in title]
        if compact(r["title"]) == title:
            hits.append(len(title))
        if hits:
            best.append((max(hits), r["id"]))
    return max(best)[1] if best else None


def _save_unmatched(batch: str, names: list[str]):
    path = batch_dir(batch) / UNMATCHED
    if names:
        write_bytes(path, crypt(json.dumps(names, ensure_ascii=False).encode("utf-8"), "CryptProtectData"))
    else:
        path.unlink(missing_ok=True)


def unmatched(batch: str) -> list[str]:
    """認不出是誰的檔名（或帳號名稱）。含姓名，只給老師頁面。"""
    path = batch_dir(batch) / UNMATCHED
    if not path.is_file():
        return []
    return json.loads(crypt(path.read_bytes(), "CryptUnprotectData").decode("utf-8"))


def canva_pending(batch: str) -> list[dict]:
    """這批還沒抓的 Canva 作品 [{code, key, url, format}]。含學生的連結，只給本機下載程式。"""
    path = batch_dir(batch) / PENDING_LINKS
    if not path.is_file():
        return []
    return json.loads(crypt(path.read_bytes(), "CryptUnprotectData").decode("utf-8"))


def _attach_works(batch: str, item: dict, units, codes) -> int:
    """把已經抓下來的作品掛到各件上；沒抓的記進待抓清單，回傳件數。"""
    folder, pending = intake.batch_works(batch), []
    for unit, code in zip(units, codes):
        if not unit.get("canva"):
            continue
        key, url = unit["canva"]
        art = unit["art"] = intake.current_work(folder, code, key)
        if art:
            unit["fp"] = _digest(unit["fp"], intake.link_id(key), art.stat().st_size, art.stat().st_mtime_ns)
        else:
            pending.append({"code": code, "key": key, "url": url, "format": intake.work_format(item["title"])})
    path = batch_dir(batch) / PENDING_LINKS
    if pending:
        write_bytes(path, crypt(json.dumps(pending, ensure_ascii=False).encode("utf-8"), "CryptProtectData"))
    else:
        path.unlink(missing_ok=True)
    return len(pending)


def _mark_render_failed(batch, code):
    with store.work_lock(batch, code):
        pkg = _load(batch, code)
        if pkg is not None:
            pkg["render_failed"] = True
            store.save_package(batch, code, pkg)


def _read_units(batch, units, codes, names, extra, kind, notes, deadline) -> int:
    """讀進還沒讀的作品，回傳剩幾件。轉檔在這個執行緒做，畫面塗抹同時在背景做。"""
    remaining = done = 0
    jobs = []
    start = {k: list(v) for k, v in _office.stats.items()}
    todo = []   # (順位, unit, code)：沒讀過的先做，上次轉不出畫面的有空再重試
    for unit, code in zip(units, codes):
        old = _load(batch, code)
        fresh = old is not None and old.get("source_fp") == unit["fp"]
        if not fresh or old.get("frames_state") == "waiting":
            todo.append((0, unit, code))
        elif old.get("render_failed"):
            todo.append((1, unit, code))
    try:
        with ThreadPoolExecutor(OCR_JOBS) as pool:
            for retry, unit, code in sorted(todo, key=lambda t: t[0]):
                old = _load(batch, code)
                fresh = not retry and old is not None and old.get("source_fp") == unit["fp"]
                if done and time.monotonic() > deadline:
                    remaining += not retry
                    continue
                if not fresh:
                    failed = sum(a - b for a, b in _office.stats.values())
                    try:
                        _process(batch, code, unit, names, extra, kind)
                    except AssessorError as e:
                        notes.append(str(e))
                    if sum(a - b for a, b in _office.stats.values()) > failed:
                        _mark_render_failed(batch, code)
                done += 1
                if (_load(batch, code) or {}).get("frames_state") == "waiting":
                    busy = [j for j in jobs if not j.done()]
                    if len(busy) >= OCR_JOBS:
                        wait(busy, return_when=FIRST_COMPLETED)
                    jobs.append(pool.submit(ingest.redact_frames, batch, code, names, extra))
    finally:
        _office.close()
    for action, what, program in (("slides", "簡報畫面", "PowerPoint"), ("word", "文件版面", "Word")):
        tried, ok = (now - then for now, then in zip(_office.stats[action], start[action]))
        if tried >= 2 and not ok and not _office.soffice():
            notes.append("%s全部轉不出來，請確認 %s 能開啟" % (what, program))
    if jobs:
        redact.shutdown()   # 讀完就把辨識程式收掉，不佔記憶體
    for job in jobs:
        if job.exception():
            notes.append("有作品的畫面沒處理完，再讀一次就好")
    return remaining


def prepare(key: str, class_name: str | None = None, rubric_id: str | None = None) -> dict:
    """讀進作品並去識別。同一作業同一班再跑一次＝更新同一批次；時間到了會回 remaining>0，用同樣參數再呼叫。"""
    deadline = time.monotonic() + float(os.environ.get("ASSESSOR_PREPARE_SECONDS") or 45)
    item = _lookup(key)
    cls = _pick_class(item, class_name)
    if rubric_id:
        rubric.load(rubric_id)
    with locked(data_root() / (".prepare-%s.lock" % _digest(key, cls)[:12]), timeout=30):
        units, roster, unknown, notes = _COLLECT[item["source"]](item, cls)
        batch = _find_batch(key, cls)
        if not units and not unknown and not batch:
            raise AssessorError("這個班這份作業還沒有可以讀的作品")
        label = item["title"] if cls == NO_CLASS else "%s（%s）" % (item["title"], cls)
        if not batch:
            batch = store.create_batch(label, None, kind=_batch_kind(units, item["title"]))
        with store.batch_lock(batch):
            info = store.get_batch(batch)
            info["source"] = {"key": key, "type": item["source"], "class_name": cls, "title": item["title"],
                              "read_at": now()}
            write_json(batch_dir(batch) / "batch.json", info)
        kind = info.get("kind")
        codes, names, extra = api.register_people(batch, units, roster)
        _save_unmatched(batch, unknown)
        waiting = _attach_works(batch, item, units, codes)

        remaining = _read_units(batch, units, codes, names, extra, kind, notes, deadline)

        assigned = _assign(batch, item, key, rubric_id, notes)
    out = _summary(batch, item, cls, units, codes, roster, unknown, notes, remaining, assigned)
    out["canva_pending"] = waiting
    return out


def _assign(batch: str, item: dict, key: str, rubric_id, notes) -> dict | None:
    current = store.get_batch(batch).get("rubric")
    wanted = rubric_id or (None if current else _match_rubric(item, key))
    if wanted and wanted != current:
        from . import rubric_store
        try:
            rubric_store.assign(batch, wanted)
            current = wanted
        except AssessorError as e:
            if rubric_id:
                raise
            notes.append(str(e))
    found = rubric.available().get(current) if current else None
    return {"id": current, "title": found[0]["title"]} if found else None


def _summary(batch, item, cls, units, codes, roster, unknown, notes, remaining, assigned) -> dict:
    works = ready = to_fetch = unreadable = review = 0
    for code in set(codes):
        pkg = _load(batch, code)
        if not pkg:
            continue
        works += 1
        ready += pkg["status"] == "ready"
        unreadable += pkg["status"] == "unreadable"
        review += pkg["status"] == "needs_review"
        source = pkg.get("source") or {}
        to_fetch += bool(source.get("design_id")) and pkg["status"] == "pending" and pkg.get("frames_state") == "none"
    have = {(u["class_name"], u["seat"]) for u in units}
    listed = {(r["class_name"], r["seat"]) for r in roster if r["class_name"] == cls}
    notes = list(notes)
    missing = sum(bool(u.get("has_link") and not u.get("artwork")) for u in units)
    if missing:
        notes.insert(0, "有 %d 件交了作品連結但作品還沒抓到：先呼叫 fetch_class_works，再用同樣參數讀一次；"
                        "不可當成學生沒交" % missing)
    if review:
        notes.append("有 %d 件畫面上的姓名沒辦法自動檢查，要老師在頁面看過按放行" % review)
    nameless = sum(1 for u in units if not u["name"]
                   and not any(r["seat"] == u["seat"] and r["name"] for r in roster))
    if nameless:
        notes.append("有 %d 件不知道姓名，作品內文如果寫了名字會遮不到；在資料夾放「名單.xlsx」可以解決" % nameless)
    if unknown:
        notes.append("有 %d 個檔案或帳號認不出是誰，老師頁面看得到清單" % len(unknown))
    for code in set(codes):
        pkg = _load(batch, code)
        for p in (pkg or {}).get("problems") or []:
            if ("另存成" in p or "重交" in p or "拿掉密碼" in p) and p not in notes:
                notes.append(p)
    out = {"batch": batch, "title": item["title"], "class_name": cls, "works": works, "ready": ready,
           "to_fetch": to_fetch, "unreadable": unreadable, "not_submitted": len(listed - have),
           "unmatched": len(unknown), "rubric": assigned, "notes": list(dict.fromkeys(notes)),
           "total": len(units), "done": len(units) - remaining, "remaining": remaining}
    return out
