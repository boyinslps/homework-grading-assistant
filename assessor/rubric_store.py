"""擬評分標準、確認、修改、指定到作業、白話條列。不碰姓名與對照表，MCP 可直接 import。

擬稿格式（越簡單越好）：
    [{"name": "內容", "points": 10, "look": ["有寫出具體的例子", "有自己的想法"]},
     {"name": "至少 2 個角色", "points": 5, "auto": {"metric": "sprites", "min": 2}}]   # 程式自己算
id 與格式由這裡補；配分加總不必是 100（會換算到 80～100）。
"""
import secrets

from . import adapters, rubric, store
from .common import AssessorError, batch_dir, rubrics_dir, write_json

LENIENT = "給分從寬：學生有寫、意思對就給分，錯字、句子不完整、排版不漂亮不扣分。"
SCALE = {"min": 80, "max": 100}
DOCS = {"report", "text", "pages", "image", "docx", "pdf", "pptx", "slides", "document"}  # 彼此可共用標準
# ---------- 轉接器 ----------

def metric_names(kind: str) -> dict:
    """{數據鍵: 中文名}，auto 項目能用的。kind="any" 或 "report" 時是全部。"""
    return adapters.declared_metrics(None if kind in ("any", "report") else kind)


def guide(kind: str) -> str:
    a = adapters.get(kind)
    return a.guide if a else ""


def kinds() -> set:
    return {"any", "report"} | set(adapters.available())


def compatible(rubric_kind: str, batch_kind: str | None) -> bool:
    return rubric_kind == "any" or batch_kind in (None, "any", rubric_kind) or {rubric_kind, batch_kind} <= DOCS


# ---------- 擬稿 ----------

def _new_id(prefix: str) -> str:
    return prefix + secrets.token_hex(4)  # 隨機：刪掉的項目不會和新項目撞號、沾到老師的改分


def _strings(v) -> list[str]:
    if isinstance(v, str):
        v = v.splitlines()
    return [str(x).strip() for x in v or [] if str(x).strip()]


def _points(v) -> int:
    if v is None or v == "":
        return 10
    try:
        n = int(float(v) + 0.5)
    except (TypeError, ValueError, OverflowError):
        raise AssessorError("配分要是數字") from None
    if n < 0:
        raise AssessorError("配分不可是負數")
    return n


def _split(points: int, n: int) -> list[int]:
    return [points // n + (1 if i < points % n else 0) for i in range(n)]


def _checklist(item_id, title, points, look, old=()) -> dict:
    """old：原本的 checks；句子沒改的沿用 id 與短句。"""
    by_text = {}
    for c in old:
        for key in (c["desc"], c.get("label")):
            if key:
                by_text[key] = c
    checks = []
    for text, pts in zip(look, _split(points, len(look))):
        prev = by_text.get(text)
        if prev and prev["id"] not in [c["id"] for c in checks]:
            checks.append(dict(prev, points=pts))
        else:
            checks.append({"id": _new_id("c"), "desc": text, "points": pts})
    return {"id": item_id, "title": title, "mode": "checklist", "points": points, "checks": checks}


def _auto_rule(spec, kind: str) -> dict:
    names = metric_names(kind)
    if not isinstance(spec, dict):
        raise AssessorError('自動項目的寫法是 {"metric": "數據名", "min": 2}（也可用 max 或 equals）')
    metric = str(spec.get("metric") or "")
    metric = next((k for k, n in names.items() if n == metric), metric)  # 寫中文名也認得
    if metric not in names:
        raise AssessorError("沒有這個可自動算的數據。可用的有：" + "、".join("%s（%s）" % (k, n) for k, n in names.items()))
    rule = {k: spec[k] for k in ("min", "max", "equals") if spec.get(k) is not None}
    numbers = all(isinstance(v, (int, float)) for k, v in rule.items() if k != "equals")
    if not rule or not numbers:
        raise AssessorError("自動項目要給 min、max（數字）或 equals（可以是 true／false）")
    return {"metric": metric, **rule}


def _simple_items(items, kind: str) -> tuple[list[dict], list[str]]:
    if not isinstance(items, list) or not items or not all(isinstance(x, dict) for x in items):
        raise AssessorError('items 要是清單，每項像 {"name": "內容", "points": 10, "look": ["要看什麼"]}')
    rows = []
    for it in items:
        title = str(it.get("name") or it.get("title") or "").strip()
        if not title:
            raise AssessorError("每一項都要有名稱（name）")
        rows.append((title, _points(it.get("points")), _strings(it.get("look")), it))
    problems = []
    if any(look and pts < len(look) for _, pts, look, it in rows if not (it.get("auto") or it.get("levels"))):
        rows = [(t, max(p, 1) * 10, look, it) for t, p, look, it in rows]
        problems.append("有些項目的配分比要看的句子少，已把全部配分乘以 10（比例不變）")
    out = []
    for title, pts, look, it in rows:
        item_id = _new_id("i")
        if it.get("auto"):
            out.append({"id": item_id, "title": title, "mode": "auto", "points": pts,
                        "rule": _auto_rule(it["auto"], kind)})
        elif it.get("levels"):
            out.append({"id": item_id, "title": title, "mode": "levels", "points": pts,
                        "levels": {str(k): str(v) for k, v in dict(it["levels"]).items()},
                        **({"ask": {str(k): v for k, v in it["ask"].items()}} if isinstance(it.get("ask"), dict) else {})})
        elif pts == 0:
            out.append({"id": item_id, "title": title, "mode": "feedback", "points": 0})
        else:
            made = _checklist(item_id, title, pts, look or [title])
            if it.get("ask"):
                for c in made["checks"]:
                    c["ask"] = it["ask"]
            out.append(made)
    if not any(i["points"] for i in out):
        raise AssessorError("至少要有一項有配分")
    if not any(i["mode"] == "feedback" for i in out):
        out.append({"id": "advice", "title": "回饋", "mode": "feedback", "points": 0})
    return out, problems


def _kind(kind) -> str:
    if kind not in kinds():
        raise AssessorError("kind 只能是 " + "、".join(sorted(kinds())))
    return kind


def _found(rubric_id: str):
    found = rubric.available().get(rubric_id)
    if not found:
        raise AssessorError("找不到這份評分標準")
    return found


def draft(title, kind, items, context="", match=None, scale=True) -> dict:
    """存成草稿（status "draft"），回傳 {"id", "problems"}。草稿也能拿來評。"""
    title = str(title or "").strip()
    if not title:
        raise AssessorError("評分標準要有名稱")
    kind = _kind(kind or "any")
    rows, problems = _simple_items(items, kind)
    context = str(context or "").strip()
    if "從寬" not in context:
        context = (context + "\n" + LENIENT).strip()
    r = {"id": _new_id("u-"), "title": title, "version": 1, "kind": kind, "status": "draft", "draft": True,
         "match": [title] if match is None else _strings(match), "context": context, "items": rows}
    if scale:
        r["scale"] = dict(SCALE)
    write_json(rubrics_dir() / (r["id"] + ".json"), rubric.validate(r))
    return {"id": r["id"], "problems": problems}


def approve(rubric_id: str) -> dict:
    """老師說可以了。不改雜湊，已評過的作品不必重評。"""
    r, path = _found(rubric_id)
    if "status" not in r and "draft" in r:
        r["hash_draft"] = r["draft"]
    r.update(status="approved", draft=False)
    write_json(path, r)
    return {"id": rubric_id, "status": "approved"}


# ---------- 看與改 ----------

def _status(r) -> str:
    return r.get("status") or ("draft" if r.get("draft") else "approved")


def _look(item, kind="any") -> list[str]:
    if item["mode"] == "checklist":
        return [c["desc"] for c in item["checks"]]
    if item["mode"] == "levels":
        return ["%s 級：%s" % (k, item["levels"][k]) for k in "43210" if k in item["levels"]]
    if item["mode"] == "auto":
        rule = item["rule"]
        yes_no = {True: "是", False: "否"}
        words = "、".join("%s %s" % (w, yes_no[rule[k]] if isinstance(rule[k], bool) else rule[k])
                         for k, w in (("min", "至少"), ("max", "最多"), ("equals", "要是")) if k in rule)
        return ["程式自動算「%s」：%s" % (metric_names(kind).get(rule["metric"], rule["metric"]), words)]
    return []


def view(rubric_id: str) -> dict:
    """頁面編輯用：{id,title,kind,status,context,match,items:[{id,title,points,mode,look}]}。"""
    r, _ = _found(rubric_id)
    return {"id": r["id"], "title": r["title"], "kind": r["kind"], "status": _status(r),
            "context": r.get("context", ""), "match": r.get("match", []), "scale": r.get("scale"),
            "items": [{"id": i["id"], "title": i["title"], "points": i["points"], "mode": i["mode"],
                       "look": _look(i, r["kind"])} for i in r["items"]]}


def _merge(old_items, items, kind) -> list[dict]:
    """items 是完整清單（view 的格式）；沒列到的項目刪掉。沒改的項目原樣保留。"""
    if not isinstance(items, list) or not items or not all(isinstance(x, dict) for x in items):
        raise AssessorError("items 要是清單")
    by_id = {i["id"]: i for i in old_items}
    out, used = [], set()
    for it in items:
        old = by_id.get(it.get("id"))
        if old is None or old["id"] in used:
            out.append(_simple_items([it], kind)[0][0])
            continue
        used.add(old["id"])
        title = str(it.get("title") or it.get("name") or old["title"]).strip()
        points = _points(it["points"]) if "points" in it else old["points"]
        look = _strings(it["look"]) if "look" in it else _look(old, kind)
        if old["mode"] == "feedback":
            out.append(dict(old, title=title))
        elif it.get("auto"):
            out.append({"id": old["id"], "title": title, "mode": "auto", "points": points,
                        "rule": _auto_rule(it["auto"], kind)})
        elif look == _look(old, kind) and (old["mode"] != "checklist" or points == old["points"]):
            out.append(dict(old, title=title, points=points))
        else:
            sentences = look or [title]
            if points < len(sentences):
                raise AssessorError("有一項要看的句子有 %d 句，配分至少要 %d 分" % (len(sentences), len(sentences)))
            out.append(_checklist(old["id"], title, points, sentences, old.get("checks") or ()))
    if not any(i["points"] for i in out):
        raise AssessorError("至少要有一項有配分")
    return out


def _refit(new: dict, old: dict) -> None:
    """刪項目或改配分後原始滿分會變：分段點照比例搬過去，換算分不動，兩端固定在 min 和 max。"""
    steps = (new.get("scale") or {}).get("steps")
    was, total = rubric.max_score(old), rubric.max_score(new)
    if not steps or was == total:
        return
    lo, hi = new["scale"]["min"], new["scale"]["max"]
    fitted = [[0, lo]]
    for x, y in steps[1:-1]:
        x = (2 * x * total + was) // (2 * was)  # 0.5 進位
        if fitted[-1][0] < x < total:  # 擠到同一分的分段點併掉
            fitted.append([x, y])
    new["scale"] = dict(new["scale"], steps=fitted + [[total, hi]])


def update(rubric_id: str, changes: dict) -> dict:
    """changes 可含 title, context, match, assignment_ids, kind, items。
    內容有變，用這份標準評過的作品會自動變「需重評」；老師改過的分數保留。回傳 {"id", "changed": 要不要重評}。"""
    r, path = _found(rubric_id)
    if set(changes) - {"title", "context", "match", "assignment_ids", "kind", "items"}:
        raise AssessorError("不能改的欄位")
    new = dict(r)
    for key in ("title", "context"):
        if key in changes:
            new[key] = str(changes[key]).strip()
    for key in ("match", "assignment_ids"):
        if key in changes:
            new[key] = _strings(changes[key])
    if "kind" in changes:
        new["kind"] = _kind(changes["kind"])
    if "items" in changes:
        new["items"] = _merge(r["items"], changes["items"], new["kind"])
        _refit(new, r)
    changed = rubric.digest(new) != rubric.digest(r)
    if changed:
        new["version"] = r["version"] + 1
    write_json(path, rubric.validate(new))
    return {"id": rubric_id, "changed": changed}


def set_steps(r: dict, points: list) -> None:
    """換算分段點 [[原始分, 成績], …]，頭尾自動補上最低與最高。只動換算，逐項判斷不用重做。"""
    total = rubric.max_score(r)
    scale = r.get("scale") or dict(SCALE)
    if not isinstance(points, list) or not all(isinstance(p, (list, tuple)) and len(p) == 2 for p in points):
        raise AssessorError("steps 要像 [[15, 90], [21, 95]]，每組是 [原始分, 成績]")
    ends = [[0, scale["min"]], [total, scale["max"]]]
    middle = sorted([list(p) for p in points if p[0] not in (0, total)], key=lambda p: p[0])
    r["scale"] = dict(scale, steps=[ends[0], *middle, ends[1]])


def revise(base_id: str, remove=None, add=None, title=None, match=(), context=None, in_place=False, steps=None) -> dict:
    """只說差別：拿掉 remove（名稱或 id）、加上 add；沒動到的項目原封不動。
    in_place=False 另存一份，不動原本的。新項目沒給配分就沿用被換掉那項的。回傳 {"id","problems"}。"""
    r, path = _found(base_id)
    items = list(r["items"])
    add = [dict(x) for x in add or [] if isinstance(x, dict)]
    scored = [i for i in items if i["mode"] != "feedback"]
    gone = []
    for want in _strings(remove):
        hit = [i for i in scored if want in (i["id"], i["title"])] \
            or [i for i in scored if want in i["title"] or i["title"] in want]
        if len(hit) != 1:
            raise AssessorError("分不出要拿掉哪一項。現在有：" + "、".join(i["title"] for i in scored))
        if hit[0] not in gone:
            gone.append(hit[0])
    names = [str(x.get("name") or x.get("title") or "").strip() for x in add]
    gone += [i for i in scored if i["title"] in names and i not in gone]  # 同名＝改那一項
    spare, made = list(gone), []
    for spec, name in zip(add, names):
        old = next((i for i in spare if i["title"] == name), spare[0] if spare else None)
        if old:
            spare.remove(old)
        if spec.get("points") in (None, ""):
            spec["points"] = old["points"] if old else 10
        if not (spec.get("auto") or spec.get("levels")) and _points(spec["points"]):
            spec["points"] = max(_points(spec["points"]), len(_strings(spec.get("look"))))
        new = _simple_items([spec], r["kind"]) if _points(spec["points"]) else None
        if not new:
            raise AssessorError("新加的項目要有配分")
        made.append((old, new[0][0]))
    for old, new in made:
        items.insert(items.index(old) if old else next(
            (n for n, i in enumerate(items) if i["mode"] == "feedback"), len(items)), new)
    items = [i for i in items if i not in gone]
    if not any(i["points"] for i in items):
        raise AssessorError("至少要有一項有配分")
    new = dict(r, items=items, title=str(title or r["title"]).strip(), match=_strings(match),
               status="draft", draft=True, version=r["version"] + 1 if in_place else 1)
    new.pop("hash_draft", None)
    _refit(new, r)
    if steps:
        set_steps(new, steps)
    if context:
        new["context"] = str(context).strip()
    if not in_place:
        new.pop("assignment_ids", None)
        new["id"] = _new_id("u-")
        path = rubrics_dir() / (new["id"] + ".json")
    write_json(path, rubric.validate(new))
    return {"id": new["id"], "problems": []}


def forget_match(title: str, keep: str) -> None:
    """同名作業只自動套最新指定的那份。只動自己擬的（u- 開頭）。"""
    for rid, (r, path) in rubric.available().items():
        if rid != keep and rid.startswith("u-") and title in r.get("match", []):
            write_json(path, dict(r, match=[m for m in r["match"] if m != title]))


def assign(batch: str, rubric_id: str) -> dict:
    """指定（或更換）一份作業用的標準。"""
    r, _ = _found(rubric_id)
    with store.batch_lock(batch):
        info = store.get_batch(batch)
        if not compatible(r["kind"], info.get("kind")):
            raise AssessorError("這份標準和作業的作品類型不合")
        info["rubric"] = r["id"]
        write_json(batch_dir(batch) / "batch.json", info)
    return {"batch": batch, "rubric": {"id": r["id"], "title": r["title"]}}


def plain(rubric_id: str) -> str:
    """老師看得懂的條列。"""
    r, _ = _found(rubric_id)
    lines = ["評分標準「%s」%s" % (r["title"], "（還沒確認）" if _status(r) == "draft" else "")]
    n = 0
    for i in r["items"]:
        if i["mode"] == "feedback":
            continue
        n += 1
        lines.append("%d. %s（%d 分）" % (n, i["title"], i["points"]))
        texts = [c.get("label") or c["desc"] for c in i["checks"]] if i["mode"] == "checklist" else _look(i, r["kind"])
        lines += ["   - " + t for t in texts if t != i["title"]]
    lines.append("有寫、意思對就給分。" + (
        "最後分數換算在 %d～%d 之間；沒交、讀不到、完全沒內容不給分。" % (r["scale"]["min"], r["scale"]["max"]) if "scale" in r else ""))
    return "\n".join(lines)
