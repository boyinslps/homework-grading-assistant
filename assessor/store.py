"""批次與作品的檔案儲存、狀態、判斷歷程、老師改分。本模組不碰姓名與對照表。

data/<批次>/batch.json
data/<批次>/works/<代號>/package.json, judgement.json, teacher.json, source.mp4, raw_frames/, frames/, sheet.jpg
"""
import hashlib
import json
from contextlib import contextmanager

from . import rubric as rubrics
from . import scoring
from .common import (BATCH_RE, CODE_RE, AssessorError, batch_dir, data_root, locked, now, read_json,
                     work_dir, write_json)
from .identity import new_batch_id

READABLE = ("ready", "needs_review")


def create_batch(title: str, rubric_id: str | None = None, kind: str | None = None) -> str:
    """rubric_id 可先不給（之後用 rubric_store.assign 指定）；kind 不給就用規準的。"""
    r = rubrics.load(rubric_id) if rubric_id else None
    bid = new_batch_id()
    write_json(data_root() / bid / "batch.json",
               {"id": bid, "title": str(title), "rubric": r["id"] if r else None,
                "kind": kind or (r["kind"] if r else "any"), "created": now()})
    return bid


def get_batch(batch: str) -> dict:
    return read_json(batch_dir(batch) / "batch.json")


def batches() -> list[dict]:
    root = data_root()
    if not root.is_dir():
        return []
    return [read_json(d / "batch.json") for d in sorted(root.iterdir())
            if BATCH_RE.fullmatch(d.name) and (d / "batch.json").is_file()]


def batch_rubric(batch: str) -> dict:
    """還沒指定標準的批次回傳空規準（items 是空的），清單與匯出照常能用。"""
    info = get_batch(batch)
    if not info.get("rubric"):
        return {"id": None, "title": "尚未指定評分標準", "version": 0, "kind": info["kind"], "items": [],
                "scale": {"min": 80, "max": 100}}
    return rubrics.load(info["rubric"])


def codes(batch: str) -> list[str]:
    d = batch_dir(batch) / "works"
    if not d.is_dir():
        return []
    return sorted(p.name for p in d.iterdir() if CODE_RE.fullmatch(p.name) and (p / "package.json").is_file())


@contextmanager
def work_lock(batch: str, code: str):
    d = work_dir(batch, code, must_exist=False)
    with locked(batch_dir(batch) / "locks" / (d.name + ".lock"), timeout=900):
        yield d


@contextmanager
def batch_lock(batch: str):
    """保護對照表的讀改寫。取得順序固定：batch_lock → work_lock。"""
    with locked(batch_dir(batch) / "locks" / "batch.lock", timeout=900):
        yield


def load_package(batch: str, code: str) -> dict:
    return read_json(work_dir(batch, code) / "package.json")


def save_package(batch: str, code: str, package: dict):
    """呼叫者要持有 work_lock。"""
    write_json(work_dir(batch, code, must_exist=False) / "package.json", package)


def content_hash(package: dict) -> str:
    """作品內容的指紋；塗抹或放行不改變它，影片檔或文字變了才變。"""
    key = [package.get("content_id"), package.get("text"), package.get("transcript")]
    return hashlib.sha256(json.dumps(key, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def gradable(package: dict) -> str | None:
    """回傳 None 可評；否則回傳原因。"""
    status = package.get("status")
    if status == "unreadable":
        return "作品讀不到，不給分也不猜"
    if status == "pending":
        return "作品還沒處理好"
    if status == "needs_review":
        return "畫面姓名未檢查，等老師放行"
    return None if status == "ready" else "作品狀態不明"


def not_applicable(item: dict, package: dict) -> bool:
    """看版面的項目，遇到轉不出畫面的作品就不計分（不是學生的問題）。"""
    return (item.get("needs") == "layout" or "版面" in item["title"]) and item["mode"] != "feedback" \
        and any("沒看到版面" in str(p) for p in package.get("problems") or [])


def applicable(r: dict, package: dict, scored_by_teacher=()) -> tuple[dict, set]:
    """(只剩這件作品適用項目的規準, 不適用的項目 id)。老師自己給了分就照算。"""
    out = {i["id"] for i in r["items"] if not_applicable(i, package) and i["id"] not in scored_by_teacher}
    kept = [i for i in r["items"] if i["id"] not in out]
    if not any(i["points"] for i in kept):
        return r, set()
    return dict(r, items=kept), out


def submit_judgement(batch: str, code: str, judgement: dict) -> dict:
    r = batch_rubric(batch)
    if not r["items"]:
        raise AssessorError("這份作業還沒有評分標準")
    work_dir(batch, code)
    from . import anchors  # anchors 也用到 store
    held = anchors.settle(batch, code, judgement) if isinstance(judgement, dict) else None
    with work_lock(batch, code) as d:
        package = read_json(d / "package.json")
        why = gradable(package)
        if why:
            raise AssessorError(why)
        now_state = _state(d, package, r)
        # 老師先給總分、機器人還沒評過的作品，仍讓機器人評（之後要比較）
        if now_state["confirmed"] and not (now_state["teacher_total"] is not None and not now_state["judged"]):
            raise AssessorError("老師已確認這件作品，不接受重評")
        doc = read_json(d / "judgement.json", {"history": []})
        if doc["history"]:
            judgement = _carry(r, package, doc["history"][-1], judgement, now_state["redo"])
        used, skipped = applicable(r, package)
        result = scoring.score(used, package, judgement)
        for it in r["items"]:
            if it["id"] in skipped:
                result["items"].append({"id": it["id"], "title": it["title"], "mode": it["mode"], "points": 0,
                                        "max": 0, "status": scoring.DONE, "comment": "",
                                        "notes": ["沒看到版面，不計分"]})
        entry = {"no": len(doc["history"]) + 1, "at": now(), "rubric_hash": rubrics.digest(r),
                 "content_hash": content_hash(package), "base_hash": rubrics.base_digest(r),
                 "item_hashes": {i["id"]: rubrics.item_digest(i) for i in r["items"]},
                 "raw": judgement, "result": result, **({"anchor": held} if held else {})}
        doc["history"].append(entry)
        write_json(d / "judgement.json", doc)
    return result


def _redo(r: dict, chash: str, cur: dict | None) -> list[str]:
    """上次判斷之後，哪些項目要重新判斷。"""
    if not cur:
        return []
    scored = [i for i in r["items"] if i["mode"] != "feedback"]
    every = [i["id"] for i in scored]
    if cur["content_hash"] != chash:
        return every
    if "item_hashes" not in cur:  # 舊紀錄只有整份的指紋
        return every if cur["rubric_hash"] != rubrics.digest(r) else []
    if cur["base_hash"] != rubrics.base_digest(r):
        return every
    return [i["id"] for i in scored if cur["item_hashes"].get(i["id"]) != rubrics.item_digest(i)]


def _carry(r: dict, package: dict, prev: dict, judgement, redo: list[str]):
    """沒變的項目沿用上次的判斷。補評時以舊的為準；單純重交只補沒交的。"""
    if "item_hashes" not in prev or prev["content_hash"] != content_hash(package) \
            or not isinstance(judgement, dict) or not isinstance(prev.get("raw"), dict):
        return judgement
    keep = {i["id"] for i in r["items"] if i["id"] not in redo
            and prev["item_hashes"].get(i["id"]) == rubrics.item_digest(i)}
    old = {str(x.get("id")): x for x in prev["raw"].get("items") or [] if isinstance(x, dict)}
    new = {str(x.get("id")): x for x in judgement.get("items") or [] if isinstance(x, dict)}
    for item_id in keep & set(old):
        if redo or item_id not in new:
            new[item_id] = old[item_id]
    fb = {k: v for k, v in (judgement.get("feedback") or {}).items() if v} \
        if isinstance(judgement.get("feedback"), dict) else {}
    before = prev["raw"].get("feedback") if isinstance(prev["raw"].get("feedback"), dict) else {}
    return dict(judgement, items=list(new.values()), feedback={**before, **fb})


def judgement_history(batch: str, code: str) -> list[dict]:
    return read_json(work_dir(batch, code) / "judgement.json", {"history": []})["history"]


def _teacher(d) -> dict:
    return read_json(d / "teacher.json", {"scores": {}, "praise": None, "suggestion": None,
                                          "confirmed": None, "history": []})


def _state(d, package, r) -> dict:
    """合併 Agent 判斷與老師改分（老師優先）。"""
    history = read_json(d / "judgement.json", {"history": []})["history"]
    cur = history[-1] if history else None
    teacher = _teacher(d)
    chash, rhash = content_hash(package), rubrics.digest(r)
    used, skipped = applicable(r, package, {k for k, v in teacher["scores"].items() if v.get("points") is not None})
    redo = [i for i in _redo(r, chash, cur) if i not in skipped]
    stale = bool(redo)
    machine = {i["id"]: i for i in cur["result"]["items"]} if cur else {}
    items, pending, asks = [], [], []
    for it in r["items"]:
        row = dict(machine.get(it["id"]) or {"id": it["id"], "points": 0 if it["mode"] == "feedback" else None,
                                              "status": scoring.DONE if it["mode"] == "feedback" else scoring.PENDING,
                                              "comment": "", "notes": []})
        row.update(title=it["title"], mode=it["mode"], max=it["points"], source="agent" if it["id"] in machine else None,
                   comment_source="agent" if it["id"] in machine else None)
        if it["id"] in redo:
            row["status"] = scoring.PENDING
        over = teacher["scores"].get(it["id"])
        if over:
            if over.get("comment") is not None:
                row.update(comment=over["comment"], comment_source="teacher")
            if over.get("points") is not None:
                row.update(points=over["points"], source="teacher",
                           status=scoring.PENDING if over["points"] > it["points"] else scoring.DONE)
        if row.get("checks"):  # 給老師看的短句用目前規準的
            labels = {c["id"]: c["label"] for c in it.get("checks") or [] if c.get("label")}
            row["checks"] = [dict(c, label=labels[c["id"]]) if c["id"] in labels else c for c in row["checks"]]
        # 選到標了 ask 的等級：分數照算，但列給老師決定；老師改過分或需重評就不再問
        if it["id"] in skipped:
            for k in ("checks", "level", "ask", "evidence"):
                row.pop(k, None)
            row.update(points=0, max=0, status=scoring.DONE, notes=["沒看到版面，不計分"])
        if row.get("ask") and (it["id"] in redo or (over and over.get("points") is not None)):
            del row["ask"]
        if row.get("ask") and row["status"] == scoring.DONE:
            asks.append(it["id"])
            row.update(status=scoring.PENDING, notes=list(row["notes"]) + ["要你決定：" + row["ask"]])
        if row["status"] == scoring.PENDING:
            pending.append(it["id"])
        items.append(row)

    def pick(key):
        if teacher.get(key) is not None:
            return teacher[key]
        return cur["result"][key] if cur else ""

    overall = teacher.get("overall")  # 老師直接給的總分，優先於一切
    robot = cur["result"] if cur else None
    c = teacher.get("confirmed")
    confirmed = bool(c) and c["content_hash"] == chash and c["rubric_hash"] == rhash \
        and c["judgement_no"] == (cur["no"] if cur else 0)
    blocked = [p for p in pending if p not in asks]  # 擋住分數與確認的只有真的沒定案的
    if confirmed:
        for row in items:
            if row["id"] in asks:
                row["status"] = scoring.DONE
        pending, asks = blocked, []
    if overall and not confirmed:
        label = "需重評" if overall["content_hash"] != chash else "待老師確認"
    elif package.get("status") == "unreadable" and not teacher["scores"] and not overall:
        label = "讀不到"
    elif confirmed:
        label = "已確認"
    elif stale:
        label = "需重評"
    elif not cur:
        label = {"pending": "處理中", "needs_review": "畫面待放行", "unreadable": "讀不到"}.get(package.get("status"), "待評")
    else:
        label = "有待確認" if pending else "待老師確認"
    total = sum(i["points"] or 0 for i in items)
    # 換算分：分數還不能定的情況一律不給
    scorable = (cur or teacher["scores"]) and not blocked and label != "需重評" and package.get("status") != "unreadable"
    held = (cur.get("anchor") if cur else None) or {}

    def near(score):  # 和錨點比過的，分數落在錨點定的範圍
        if score is None or not held:
            return score
        score = score if held["lo"] is None else max(score, held["lo"])
        return score if held["hi"] is None else min(score, held["hi"])

    touched = any(v.get("points") is not None for v in teacher["scores"].values())  # 老師改過分就照老師的
    scaled = rubrics.final_score(used, total) if scorable else None
    final = overall["score"] if overall else scaled if touched else near(scaled)
    robot_final = near(rubrics.final_score(used, min(robot["total"], rubrics.max_score(used)))) if robot else None
    return {"items": items, "pending": pending, "total": total,
            "ask": [{"id": i["id"], "title": i["title"], "question": i["ask"]} for i in items if i["id"] in asks],
            "teacher_total": overall["score"] if overall else None,
            "teacher_reason": overall["reason"] if overall else "",
            "teacher_blind": overall["blind"] if overall else None,
            "robot_total": robot["total"] if robot else None, "robot_final": robot_final,
            "robot_pending": len(robot["pending"]) if robot else 0,
            "anchor": bool(teacher.get("anchor")), "anchored": bool(held) and not overall and not touched,
            "final": final, "final_max": rubrics.final_max(r),
            "scale": r.get("scale"), "max": rubrics.max_score(used), "redo": redo, "skipped": sorted(skipped), "praise": pick("praise"), "suggestion": pick("suggestion"),
            "stale": stale, "judged": bool(cur), "confirmed": confirmed, "label": label,
            "judgement_no": cur["no"] if cur else 0}


def work_state(batch: str, code: str, r: dict | None = None) -> dict:
    """一次看很多件時把規準 r 傳進來，免得每件都重讀一次全部規準檔。"""
    d = work_dir(batch, code)
    return _state(d, read_json(d / "package.json"), r or batch_rubric(batch))


def set_teacher_score(batch: str, code: str, item_id: str, points=None, comment=None):
    """points=None 且 comment=None 代表撤銷這一項的改分。改分後需重新確認。"""
    r = batch_rubric(batch)
    item = next((i for i in r["items"] if i["id"] == item_id), None)
    if not item:
        raise AssessorError("規準沒有這個項目")
    if points is not None and (isinstance(points, bool) or not isinstance(points, int) or not 0 <= points <= item["points"]):
        raise AssessorError("分數要是 0 到該項配分之間的整數")
    work_dir(batch, code)
    with work_lock(batch, code) as d:
        t = _teacher(d)
        if points is None and comment is None:
            t["scores"].pop(item_id, None)
        else:
            t["scores"][item_id] = {"points": points, "comment": comment}
        t["history"].append({"at": now(), "item": item_id, "points": points, "comment": comment})
        t["confirmed"] = None
        write_json(d / "teacher.json", t)


def set_teacher_total(batch: str, code: str, score: int | None, reason: str = "", blind: bool = False):
    """老師直接給總分（0～100）；score=None 代表清除。blind：評的時候沒看到機器人分數。改過需重新確認。"""
    if score is not None and (isinstance(score, bool) or not isinstance(score, int) or not 0 <= score <= 100):
        raise AssessorError("總分要是 0 到 100 的整數")
    work_dir(batch, code)
    with work_lock(batch, code) as d:
        t = _teacher(d)
        old = t.get("overall")
        if score is None:
            t["overall"] = None
        else:
            # 給過分數之後就看得到機器人結果了，之後改分不算「沒看就評」
            if old and old["score"] == score:
                blind = old["blind"]
            elif any(h.get("overall") is not None for h in t["history"]):
                blind = False
            t["overall"] = {"score": score, "reason": str(reason or "").strip()[:200], "blind": bool(blind),
                            "content_hash": content_hash(read_json(d / "package.json")), "at": now()}
        t["history"].append({"at": now(), "overall": score, "reason": reason})
        t["confirmed"] = None
        write_json(d / "teacher.json", t)


def set_teacher_feedback(batch: str, code: str, praise: str | None = None, suggestion: str | None = None):
    """None 代表不改該欄。改過需重新確認。"""
    work_dir(batch, code)
    with work_lock(batch, code) as d:
        t = _teacher(d)
        for key, val in (("praise", praise), ("suggestion", suggestion)):
            if val is not None:
                t[key] = str(val)
        t["history"].append({"at": now(), "praise": praise, "suggestion": suggestion})
        t["confirmed"] = None
        write_json(d / "teacher.json", t)


def confirm_work(batch: str, code: str, confirmed: bool = True, expected_no: int | None = None):
    """expected_no：老師畫面上看到的判斷次數；和現在不同就不確認（同一把鎖內比對）。"""
    r = batch_rubric(batch)
    work_dir(batch, code)
    with work_lock(batch, code) as d:
        package = read_json(d / "package.json")
        t = _teacher(d)
        if confirmed:
            state = _state(d, package, r)
            if expected_no is not None and state["judgement_no"] != expected_no:
                raise AssessorError("內容剛剛有更新，請重新看過再確認")
            if not r["items"] and state["teacher_total"] is None:
                raise AssessorError("這份作業還沒有評分標準，請先給分或指定標準")
            asked = {a["id"] for a in state["ask"]}
            if set(state["pending"]) - asked and state["teacher_total"] is None:
                raise AssessorError("還有待確認的項目：%s（先改分或重評）"
                                    % "、".join(i["title"] for i in state["items"]
                                                if i["id"] in state["pending"] and i["id"] not in asked))
            t["confirmed"] = {"at": now(), "content_hash": content_hash(package), "rubric_hash": rubrics.digest(r),
                              "judgement_no": state["judgement_no"]}
        else:
            t["confirmed"] = None
        t["history"].append({"at": now(), "confirmed": bool(confirmed)})
        write_json(d / "teacher.json", t)
