"""給本機頁面與匯出用的介面。本模組會解密對照表，MCP 程序（mcp_server）不可 import。

所有回傳含真實姓名座號的函式只能用在 127.0.0.1 的老師頁面與匯出檔。
輸入不合法時丟 common.AssessorError（訊息可直接顯示）。
"""
import re
from pathlib import Path

from . import fetch, ingest, redact, rubric, sheets, store
from .common import AssessorError, batch_dir, work_dir
from .identity import MAP_NAME, new_work_code
from .identity_read import read_map
from .identity_write import write_map

SOURCES = ("firebase", "classroom", "file", "folder", "platform")
_DESIGN = re.compile(r"canva\.com/design/([A-Za-z0-9_-]{8,20})", re.I)


# ---------- 內部 ----------

def _map_path(batch: str) -> Path:
    return batch_dir(batch) / MAP_NAME


def _mapping(batch: str) -> dict:
    return read_map(_map_path(batch))


def _names(mapping) -> list[str]:
    return [p["name"] for p in mapping["people"].values() if p["name"]]


def _extras(mapping) -> list[str]:
    out = []
    for p in mapping["people"].values():
        out += [p["class_name"], "%s-%s" % (p["class_name"], p["seat"])]
    return out


def _clean_person(class_name, seat, name) -> tuple[str, str, str]:
    class_name, seat = str(class_name or "").strip(), str(seat if seat is not None else "").strip()
    if seat.isdigit():
        seat = str(int(seat))
    if not class_name or not seat:
        raise AssessorError("班級與座號不可空白")
    return class_name, seat, str(name or "").strip()


def _register(mapping: dict, class_name, seat, name) -> str:
    """同一班級座號沿用同一代號。回傳代號。"""
    class_name, seat, name = _clean_person(class_name, seat, name)
    for code, p in mapping["people"].items():
        if (p["class_name"], p["seat"]) == (class_name, seat):
            if name:
                p["name"] = name
            return code
    code = new_work_code()
    mapping["people"][code] = {"class_name": class_name, "seat": seat, "name": name}
    return code


def _remask(batch: str, mapping: dict):
    """名單有新姓名時，把已存的作品重新遮一次。"""
    names, extra = _names(mapping), _extras(mapping)
    for code in store.codes(batch):
        redo_frames = False
        with store.work_lock(batch, code):
            pkg = store.load_package(batch, code)
            for seg in pkg.get("text") or []:
                seg["text"] = redact.mask(seg["text"], names, extra)
                for key in ("prompt", "label"):
                    if key in seg:
                        seg[key] = redact.mask(seg[key], names, extra)
            if pkg.get("frames_state") in ("redacted", "unchecked"):
                redo_frames = True
                pkg.update(status="pending", frames_state="waiting")
            elif pkg.get("transcript"):
                for s in pkg["transcript"]:
                    s["text"] = redact.mask(s["text"], names, extra)
            store.save_package(batch, code, pkg)
        if redo_frames:
            ingest.redact_frames(batch, code, names, extra)


def _save_mapping(batch: str, mapping: dict, old_names: set):
    write_map(_map_path(batch), mapping)
    if set(_names(mapping)) - old_names:
        _remask(batch, mapping)


# ---------- 批次與匯入 ----------

def create_batch(title: str, rubric_id: str) -> str:
    """title 只給老師看（不會進 MCP）。回傳批次代號 B-XXXXXX。"""
    return store.create_batch(title, rubric_id)


def list_rubrics() -> list[dict]:
    """[{id,title,kind,draft,qids}]；壞掉的規準檔不列。"""
    return [{"id": r["id"], "title": r["title"], "kind": r["kind"], "draft": bool(r.get("draft")),
             "qids": [i["qid"] for i in r["items"] if i.get("qid")]}
            for r, _ in rubric.available().values()]


def question_titles(rubric_id: str) -> dict:
    """{題號: 規準項目名稱}，照規準順序。"""
    found = rubric.available().get(rubric_id)
    return {i["qid"]: i["title"] for i in found[0]["items"] if i.get("qid")} if found else {}


def list_batches() -> list[dict]:
    """[{id,title,rubric,kind,created}]"""
    return store.batches()


def calibrate(apply: bool = False) -> dict:
    """用主名單校準每份作業：名單外帳號併回座號、補上名單有而作業沒有的人。apply=False 只算數量。"""
    from . import roster
    master = roster.load()
    if not master:
        raise AssessorError("還沒有學生名單，請先匯入")
    total = dict.fromkeys(("merged", "removed", "added", "conflict", "unknown", "batches"), 0)
    for info in list_batches():
        batch = info["id"]
        with store.batch_lock(batch):
            mapping = _mapping(batch)
            old = set(_names(mapping))
            count = _calibrate_one(mapping["people"], master, set(store.codes(batch)))
            changed = count["merged"] + count["removed"] + count["added"] + count.pop("filled")
            if apply and changed:
                path = _map_path(batch)
                if path.is_file():
                    path.with_suffix(".bak").write_bytes(path.read_bytes())  # 校準前的對照表
                _save_mapping(batch, mapping, old)
        for key, value in count.items():
            total[key] += value
        total["batches"] += bool(changed)
    return total


def _calibrate_one(people: dict, master: dict, have: set) -> dict:
    count = dict.fromkeys(("merged", "removed", "added", "conflict", "unknown", "filled"), 0)
    classes = {p["class_name"] for p in people.values()} & set(master)
    seats = {(p["class_name"], p["seat"]): code for code, p in people.items()}
    for code, p in list(people.items()):
        cls = p["class_name"]
        if cls not in classes or p["seat"].isdigit():
            continue
        name = "".join(str(p.get("name") or "").split())
        hits = [s for s, n in master[cls].items() if n == name]
        if len(hits) != 1:
            count["unknown"] += 1
            continue
        target = seats.get((cls, hits[0]))
        if code not in have:  # 沒有作品的重複帳號
            del people[code]
            count["removed"] += 1
        elif target and target in have:  # 兩邊都有作品，留給老師看
            count["conflict"] += 1
        else:
            if target:
                del people[target]
            p["seat"] = hits[0]
            seats[(cls, hits[0])] = code
            count["merged"] += 1
    for cls in sorted(classes):
        for seat, name in master[cls].items():
            code = seats.get((cls, seat))
            if code not in people:
                _register({"people": people}, cls, seat, name)
                count["added"] += 1
            elif not people[code].get("name"):
                people[code]["name"] = name
                count["filled"] += 1
    return count


def import_roster(batch: str, rows: list[dict]) -> int:
    """rows=[{class_name, seat, name}]。回傳名單總人數。重複匯入沿用代號。"""
    with store.batch_lock(batch):
        mapping = _mapping(batch)
        old = set(_names(mapping))
        cleaned = [_clean_person(r.get("class_name"), r.get("seat"), r.get("name")) for r in rows]
        for row in cleaned:
            _register(mapping, *row)
        _save_mapping(batch, mapping, old)
        return len(mapping["people"])


def register_people(batch: str, people: list[dict], roster: list[dict] = ()) -> tuple[list, list, list]:
    """finder 匯入用。roster 與 people 是 [{class_name, seat, name, ...}]，name 可空白（只有座號的檔案）。
    people 可另帶 source、source_id、submitted_at、link、filename（只進加密對照表）。
    回傳 (people 各自的代號, 全部姓名, 其他要遮的字串)。"""
    with store.batch_lock(batch):
        mapping = _mapping(batch)
        old = set(_names(mapping))
        for r in roster:
            _register(mapping, r.get("class_name"), r.get("seat"), r.get("name"))
        codes = []
        for p in people:
            code = _register(mapping, p.get("class_name"), p.get("seat"), p.get("name"))
            mapping["people"][code].update({k: p[k] for k in ("source", "source_id", "submitted_at", "link",
                                                             "filename") if p.get(k) is not None})
            codes.append(code)
        _save_mapping(batch, mapping, old)
        return codes, _names(mapping), _extras(mapping)


def _person_with_name(mapping, class_name, seat, name) -> str:
    code = _register(mapping, class_name, seat, name)
    if not mapping["people"][code]["name"]:
        raise AssessorError("名單裡沒有這個座號的姓名；請先匯入名單或一起給姓名，否則無法遮蔽")
    return code


def add_work_link(batch: str, class_name: str, seat, url: str, name: str | None = None) -> str:
    """登記作品連結（影片批次）。只有設計 ID 會給抓檔角色；原始連結只存在加密對照表。回傳代號。"""
    if store.get_batch(batch)["kind"] != "video":
        raise AssessorError("這個批次不是影片批次")
    url = str(url or "").strip()
    url = fetch.expand_short(url) or url
    with store.batch_lock(batch):
        mapping = _mapping(batch)
        old = set(_names(mapping))
        code = _person_with_name(mapping, class_name, seat, name)
        changed = mapping["people"][code].get("link") != url
        mapping["people"][code]["link"] = url
        _save_mapping(batch, mapping, old)
        m = _DESIGN.search(url)
        source = {"platform": "canva" if "canva." in url.lower() else "other", "design_id": m.group(1) if m else None}
        work_dir(batch, code, must_exist=False).mkdir(parents=True, exist_ok=True)
        with store.work_lock(batch, code) as d:
            pkg = None if not (d / "package.json").is_file() else store.load_package(batch, code)
            if pkg is None or changed:  # 換連結＝換作品：清掉舊影片，舊判斷會變「需重評」
                pkg = ingest.new_package(code, "video", source)
                if not source["design_id"]:
                    pkg["problems"].append("連結裡沒有設計 ID，請改用上傳影片檔")
                store.save_package(batch, code, pkg)
    return code


def add_work_file(batch: str, class_name: str, seat, path, name: str | None = None) -> str:
    """影片批次收 MP4；文字批次收 UTF-8 的 .txt/.md。立即處理（含遮蔽）。回傳代號。"""
    kind = store.get_batch(batch)["kind"]
    path = Path(path)
    if not path.is_file():
        raise AssessorError("找不到檔案")
    if kind != "video":
        if path.suffix.lower() not in (".txt", ".md"):
            raise AssessorError("文字批次只收 .txt 或 .md")
        try:
            body = path.read_text("utf-8-sig")
        except UnicodeDecodeError:
            raise AssessorError("檔案不是 UTF-8 文字") from None
        item = {"class_name": class_name, "seat": seat, "name": name, "source": "file", "document": body}
        return import_items(batch, [item])[0]["code"]
    with store.batch_lock(batch):
        mapping = _mapping(batch)
        old = set(_names(mapping))
        code = _person_with_name(mapping, class_name, seat, name)
        mapping["people"][code].update(filename=path.name, source="file")
        _save_mapping(batch, mapping, old)
        d = work_dir(batch, code, must_exist=False)
        d.mkdir(parents=True, exist_ok=True)
        with store.work_lock(batch, code):
            if not (d / "package.json").is_file():
                store.save_package(batch, code, ingest.new_package(code, "video"))
        names, extra = _names(mapping), _extras(mapping)
    ingest.ingest_video(batch, code, path)
    ingest.redact_frames(batch, code, names, extra)
    return code


def import_items(batch: str, items: list[dict]) -> list[dict]:
    """文字作業匯入。每筆 {class_name, seat, name, source: firebase|classroom|file, source_id, submitted_at,
    answers: [{qid, prompt, answer}] 或 document: str|{paragraphs, images}}。
    回傳 [{code, change: new|updated|unchanged, status, problems}]。
    內容有變時舊判斷自動變「需重評」、原確認失效；老師改過的分數保留。"""
    if store.get_batch(batch)["kind"] == "video":
        raise AssessorError("影片批次不能匯入文字作業")
    for it in items:
        _clean_person(it.get("class_name"), it.get("seat"), it.get("name"))
        if it.get("source") not in SOURCES:
            raise AssessorError("source 只能是 firebase、classroom 或 file")
        if (it.get("answers") is None) == (it.get("document") is None):
            raise AssessorError("answers 與 document 要剛好給一個")
    with store.batch_lock(batch):
        mapping = _mapping(batch)
        old = set(_names(mapping))
        codes = []
        for it in items:  # 先全部登記，遮蔽時才看得到同一批所有人的姓名
            code = _person_with_name(mapping, it.get("class_name"), it.get("seat"), it.get("name"))
            mapping["people"][code].update(source=it["source"], source_id=it.get("source_id"),
                                           submitted_at=it.get("submitted_at"))
            codes.append(code)
        _save_mapping(batch, mapping, old)
        names, extra = _names(mapping), _extras(mapping)
        out = []
        for code, it in zip(codes, items):
            pkg = ingest.build_text(code, names, extra, answers=it.get("answers"), document=it.get("document"))
            d = work_dir(batch, code, must_exist=False)
            d.mkdir(parents=True, exist_ok=True)
            with store.work_lock(batch, code):
                before = store.load_package(batch, code) if (d / "package.json").is_file() else None
                if before and store.content_hash(before) == store.content_hash(pkg):
                    change = "unchanged"
                else:
                    change = "updated" if before else "new"
                store.save_package(batch, code, pkg)
            out.append({"code": code, "change": change, "status": pkg["status"], "problems": pkg["problems"]})
    return out


# ---------- 影格 ----------

def process_pending(batch: str, retry_unchecked: bool = False) -> list[str]:
    """抓檔角色下載的影片要在這裡塗抹姓名後，評分角色才看得到。老師頁面重新整理或按鈕時呼叫。"""
    mapping = _mapping(batch)
    wanted = ("waiting", "unchecked") if retry_unchecked else ("waiting",)
    done = []
    for code in store.codes(batch):
        if store.load_package(batch, code).get("frames_state") in wanted:
            ingest.redact_frames(batch, code, _names(mapping), _extras(mapping))
            done.append(code)
    return done


def release_frames(batch: str, code: str):
    """只放行「畫面姓名未檢查」的作品。呼叫前頁面要讓老師看過 media_paths()["raw_frames"]。"""
    ingest.release_frames(batch, code)


def media_paths(batch: str, code: str) -> dict:
    """{video: Path|None, raw_frames: [(id,time,Path)], frames: [(id,time,Path)], sheet: Path|None, thumb: Path|None}。只給本機頁面。"""
    d = work_dir(batch, code)
    pkg = store.load_package(batch, code)
    pick = lambda sub: [(f["id"], f["time"], d / sub / (f["id"] + ".jpg")) for f in pkg.get("frames") or []
                        if (d / sub / (f["id"] + ".jpg")).is_file()]
    return {"video": d / "source.mp4" if (d / "source.mp4").is_file() else None,
            "raw_frames": pick("raw_frames"), "frames": pick("frames"),
            "sheet": d / "sheet.jpg" if (d / "sheet.jpg").is_file() else None,
            "thumb": d / "thumb.jpg" if (d / "thumb.jpg").is_file() else None}


# ---------- 批改與匯出 ----------

def list_works_with_identity(batch: str) -> list[dict]:
    """名單上每個人一列（依班級、座號排序）；has_work=False 代表沒交。"""
    have = set(store.codes(batch))
    r = store.batch_rubric(batch)
    final_max = rubric.final_max(r)
    title = store.get_batch(batch).get("title") or ""
    out = []
    for code, p in _mapping(batch)["people"].items():
        row = {"code": code, "has_work": code in have, "label": "未繳", "final": None, "final_max": final_max,
               "judgement_no": 0, "teacher_total": None, "teacher_reason": "", "teacher_blind": None,
               "robot_total": None, "robot_final": None, "robot_pending": 0, "anchor": False, **p}
        if code in have:
            pkg, st = store.load_package(batch, code), store.work_state(batch, code, r)
            row.update(kind=pkg["kind"], status=pkg["status"], problems=pkg["problems"],
                       frames_state=pkg.get("frames_state"), label=st["label"], total=st["total"], max=st["max"],
                       pending=st["pending"], confirmed=st["confirmed"], stale=st["stale"], final=st["final"],
                       judgement_no=st["judgement_no"],
                       **{k: st[k] for k in ("teacher_total", "teacher_reason", "teacher_blind", "robot_total",
                                             "robot_final", "robot_pending", "anchor")})
            if row["label"] == "待評" and sheets.only_self_checks(pkg, title):  # 跟抽不到文字的空白作品同一種處理
                row["label"] = "讀不到"
        out.append(row)
    return sorted(out, key=lambda r: (r["class_name"], int(r["seat"]) if r["seat"].isdigit() else 0, r["seat"]))


def get_judgement(batch: str, code: str) -> dict:
    """{package, state:{items,total,max,pending,praise,suggestion,label,confirmed,stale,...}, history:[...]}。
    state.items 是老師改分蓋過 Agent 之後的結果，source 欄是 "agent"/"teacher"/None。"""
    return {"package": store.load_package(batch, code), "state": store.work_state(batch, code),
            "history": store.judgement_history(batch, code)}


def set_teacher_score(batch: str, code: str, item_id: str, points=None, comment=None):
    """points 為整數；points 與 comment 都是 None 代表撤銷改分。"""
    store.set_teacher_score(batch, code, item_id, points, comment)


def set_teacher_total(batch: str, code: str, score: int | None, reason: str = "", blind: bool = False):
    """老師直接給總分（0～100 整數），就是最後分數；None 代表清除。"""
    store.set_teacher_total(batch, code, score, reason, blind)


def comparison(batch: str) -> dict:
    """老師給過總分的作品和機器人比較（含姓名，只給本機頁面與匯出）。
    {rows:[{class_name,seat,name,code,teacher,robot,diff,gap,reason,blind,robot_total,robot_pending}],
     count, compared, mean_gap, mean_diff}。diff = 老師 - 機器人；差距大的排前面。"""
    rows = []
    for w in list_works_with_identity(batch):
        if w["teacher_total"] is None:
            continue
        diff = None if w["robot_final"] is None else w["teacher_total"] - w["robot_final"]
        rows.append({"class_name": w["class_name"], "seat": w["seat"], "name": w["name"], "code": w["code"],
                     "teacher": w["teacher_total"], "robot": w["robot_final"], "diff": diff,
                     "gap": None if diff is None else abs(diff), "reason": w["teacher_reason"],
                     "blind": w["teacher_blind"], "robot_total": w["robot_total"], "robot_pending": w["robot_pending"]})
    rows.sort(key=lambda x: -1 if x["gap"] is None else x["gap"], reverse=True)
    both = [x["diff"] for x in rows if x["diff"] is not None]
    return {"rows": rows, "count": len(rows), "compared": len(both),
            "mean_gap": round(sum(map(abs, both)) / len(both), 1) if both else None,
            "mean_diff": round(sum(both) / len(both), 1) if both else None}


def calibration(batch: str) -> dict:
    """調整規準用：只有代號、兩邊分數、機器人逐項判斷、老師理由（已遮姓名），不含姓名座號班級。"""
    result = comparison(batch)
    mapping = _mapping(batch)
    names, extra = _names(mapping), _extras(mapping)
    rows = []
    for x in result.pop("rows"):
        history = store.judgement_history(batch, x["code"])
        items = history[-1]["result"]["items"] if history else []
        rows.append({k: x[k] for k in ("code", "teacher", "robot", "diff", "gap", "blind", "robot_total",
                                       "robot_pending")})
        rows[-1]["reason"] = redact.mask(x["reason"], names, extra)
        rows[-1]["items"] = [{"id": i["id"], "title": i["title"], "status": i["status"], "points": i["points"],
                              "max": i["max"], "level": i.get("level"),
                              "checks": [{k: c[k] for k in ("id", "desc", "result", "points", "max")}
                                         for c in i.get("checks") or []]} for i in items]
    return {"batch": batch, "rubric": store.get_batch(batch)["rubric"], **result, "rows": rows}


def set_teacher_feedback(batch: str, code: str, praise: str | None = None, suggestion: str | None = None):
    """改回饋單上的「做到什麼」「可以改的地方」。"""
    store.set_teacher_feedback(batch, code, praise, suggestion)


def confirm_work(batch: str, code: str, confirmed: bool = True, expected_no: int | None = None):
    """有待確認項目時不能確認。expected_no 是畫面上看到的 judgement_no，中途重評就不確認。"""
    store.confirm_work(batch, code, confirmed, expected_no)


def export_data(batch: str) -> dict:
    """匯出用彙整。{batch, rubric:{id,title,draft,max,items:[{id,title,mode,max}]}, rows:[...]}。
    rows 每人一列：class_name, seat, name, code, has_work, label, confirmed, total, max, final, final_max, pending, items, praise,
    suggestion, problems。Word 只能用 confirmed=True 的列；回饋單不要放 code。
    寫 Excel 時，任何以 = + - @ 開頭的字串要當純文字（姓名、評語、回饋都算）。"""
    info, r = store.get_batch(batch), store.batch_rubric(batch)
    rows = []
    for p in list_works_with_identity(batch):
        row = {k: p.get(k) for k in ("class_name", "seat", "name", "code", "has_work", "label")}
        row.update(confirmed=False, total=None, max=None, final=None, final_max=p["final_max"], pending=[], items=[],
                   praise="", suggestion="",
                   problems=p.get("problems", []))
        if p["has_work"]:
            st = store.work_state(batch, p["code"])
            row.update({k: st[k] for k in ("confirmed", "max", "final", "pending", "items", "praise", "suggestion")})
            row["total"] = st["total"] if st["judged"] or any(i.get("source") for i in st["items"]) else None
        rows.append(row)
    return {"batch": info, "rows": rows,
            "rubric": {"id": r["id"], "title": r["title"], "draft": bool(r.get("draft")),
                       "max": sum(i["points"] for i in r["items"]),
                       "items": [{"id": i["id"], "title": i["title"], "mode": i["mode"], "max": i["points"]}
                                 for i in r["items"]]}}
