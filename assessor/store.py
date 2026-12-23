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


def create_batch(title: str, rubric_id: str) -> str:
    r = rubrics.load(rubric_id)
    bid = new_batch_id()
    write_json(data_root() / bid / "batch.json",
               {"id": bid, "title": str(title), "rubric": r["id"], "kind": r["kind"], "created": now()})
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
    return rubrics.load(get_batch(batch)["rubric"])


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


def submit_judgement(batch: str, code: str, judgement: dict) -> dict:
    r = batch_rubric(batch)
    work_dir(batch, code)
    with work_lock(batch, code) as d:
        package = read_json(d / "package.json")
        why = gradable(package)
        if why:
            raise AssessorError(why)
        if _state(d, package, r)["confirmed"]:
            raise AssessorError("老師已確認這件作品，不接受重評")
        result = scoring.score(r, package, judgement)
        doc = read_json(d / "judgement.json", {"history": []})
        entry = {"no": len(doc["history"]) + 1, "at": now(), "rubric_hash": rubrics.digest(r),
                 "content_hash": content_hash(package), "raw": judgement, "result": result}
        doc["history"].append(entry)
        write_json(d / "judgement.json", doc)
    return result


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
    stale = bool(cur) and (cur["content_hash"] != chash or cur["rubric_hash"] != rhash)
    machine = {i["id"]: i for i in cur["result"]["items"]} if cur else {}
    items, pending = [], []
    for it in r["items"]:
        row = dict(machine.get(it["id"]) or {"id": it["id"], "points": 0 if it["mode"] == "feedback" else None,
                                              "status": scoring.DONE if it["mode"] == "feedback" else scoring.PENDING,
                                              "comment": "", "notes": []})
        row.update(title=it["title"], mode=it["mode"], max=it["points"], source="agent" if it["id"] in machine else None)
        if stale and it["mode"] != "feedback":
            row["status"] = scoring.PENDING
        over = teacher["scores"].get(it["id"])
        if over:
            if over.get("comment") is not None:
                row["comment"] = over["comment"]
            if over.get("points") is not None:
                row.update(points=over["points"], source="teacher",
                           status=scoring.PENDING if over["points"] > it["points"] else scoring.DONE)
        if row["status"] == scoring.PENDING:
            pending.append(it["id"])
        items.append(row)

    def pick(key):
        if teacher.get(key) is not None:
            return teacher[key]
        return cur["result"][key] if cur else ""

    c = teacher.get("confirmed")
    confirmed = bool(c) and c["content_hash"] == chash and c["rubric_hash"] == rhash \
        and c["judgement_no"] == (cur["no"] if cur else 0)
    if package.get("status") == "unreadable" and not teacher["scores"]:
        label = "讀不到"
    elif confirmed:
        label = "已確認"
    elif stale:
        label = "需重評"
    elif not cur:
        label = {"pending": "處理中", "needs_review": "畫面待放行", "unreadable": "讀不到"}.get(package.get("status"), "待評")
    else:
        label = "有待確認" if pending else "待老師確認"
    return {"items": items, "pending": pending, "total": sum(i["points"] or 0 for i in items),
            "max": rubrics.max_score(r), "praise": pick("praise"), "suggestion": pick("suggestion"),
            "stale": stale, "judged": bool(cur), "confirmed": confirmed, "label": label,
            "judgement_no": cur["no"] if cur else 0}


def work_state(batch: str, code: str) -> dict:
    d = work_dir(batch, code)
    return _state(d, read_json(d / "package.json"), batch_rubric(batch))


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


def confirm_work(batch: str, code: str, confirmed: bool = True):
    r = batch_rubric(batch)
    work_dir(batch, code)
    with work_lock(batch, code) as d:
        package = read_json(d / "package.json")
        t = _teacher(d)
        if confirmed:
            state = _state(d, package, r)
            if state["pending"]:
                raise AssessorError("還有待確認的項目：%s（先改分或重評）" % "、".join(state["pending"]))
            t["confirmed"] = {"at": now(), "content_hash": content_hash(package), "rubric_hash": rubrics.digest(r),
                              "judgement_no": state["judgement_no"]}
        else:
            t["confirmed"] = None
        t["history"].append({"at": now(), "confirmed": bool(confirmed)})
        write_json(d / "teacher.json", t)
