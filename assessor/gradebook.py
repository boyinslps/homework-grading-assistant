"""成績計算：分評量次數的平常、定期，和單一成績。算法照臺南市成績系統（研究/成績系統接軌.md）。

含姓名，只給老師的本機頁面用，MCP 程序不可 import。
資料在 data/學期成績/成績冊.json（只有座號和分數，沒有姓名）。

made by 資訊老師黃博胤
"""
import math
import re

from . import api, roster
from .common import AssessorError, data_root, locked, read_json, write_json
from .intake import nfkc

STAGES = ("第一次", "第二次", "第三次")
EXAM = "定期"


def _path():
    return data_root() / "學期成績" / "成績冊.json"


def _load() -> dict:
    cfg = read_json(_path(), {}) or {}
    cfg.setdefault("ratio", None)  # 平常占的百分比；老師填之前不算
    cfg.setdefault("classes", {})
    return cfg


def _round(value: float) -> float:
    """小數 2 位、逢 5 進位（成績系統的做法；Python 的 round() 不一樣）。"""
    frac, whole = math.modf(value * 100)
    if abs(frac) >= 0.5:
        whole += math.copysign(1, frac)
    return whole / 100


def _mean(pairs) -> float | None:
    """[(分數, 權重)] 的加權平均；沒有分數的不算。"""
    pairs = [(v, w) for v, w in pairs if v is not None and w > 0]
    return sum(v * w for v, w in pairs) / sum(w for _, w in pairs) if pairs else None


def _number(value, low=0, high=100) -> float | None:
    """空白回傳 None；超出範圍就丟錯。"""
    text = nfkc(str("" if value is None else value)).strip()
    if not text:
        return None
    try:
        n = float(text)
    except ValueError:
        raise AssessorError("分數要是數字") from None
    if not low <= n <= high:
        raise AssessorError(f"要在 {low} 到 {high} 之間")
    return int(n) if n == int(n) else n


def combine(usual, exam, ratio) -> float | None:
    """平常、定期照比例；某一邊沒有分數就只用另一邊。比例還沒填回傳 None。"""
    if ratio is None:
        return None
    top, bottom = 0.0, 0
    for value, weight in ((usual, ratio), (exam, 100 - ratio)):
        if value is not None:
            top += _round(value * weight)
            bottom += weight
    return _round(top / bottom) if bottom else None


def _books(cls: str, load=api.list_works_with_identity) -> dict:
    """{批次: {title, scores:{座號: 已確認分數}, waiting}}：這一班有作品的作業。"""
    out = {}
    for b in api.list_batches():
        try:
            works = [w for w in load(b["id"]) if w["class_name"] == cls]
        except Exception:  # noqa: BLE001  一份壞掉不影響其他份
            continue
        if not works:
            continue
        title = re.sub(r"[（(]\s*%s\s*班?[）)]$" % re.escape(cls), "", b["title"]).strip()
        out[b["id"]] = {"title": title,
                        "scores": {str(w["seat"]): w["final"] for w in works if w.get("confirmed") and w.get("final") is not None},
                        "waiting": sum(bool(w.get("has_work") and not w.get("confirmed")) for w in works),
                        "names": {str(w["seat"]): w["name"] for w in works}}
    return out


def _classes(load=api.list_works_with_identity) -> list[str]:
    found = set(roster.load())
    for b in api.list_batches():
        try:
            found.update(w["class_name"] for w in load(b["id"]))
        except Exception:  # noqa: BLE001
            pass
    return sorted(c for c in found if c)


def view(cls: str = "", stage: str = "", load=api.list_works_with_identity) -> dict:
    """load：讀一份作業的作品；網頁傳有記憶的版本，沒改過的作業不重讀。"""
    cfg, classes = _load(), _classes(load)
    cls = cls if cls in classes else (classes[0] if classes else "")
    stage = stage if stage in STAGES else STAGES[0]
    mine = cfg["classes"].get(cls) or {}
    books = _books(cls, load)
    names = {}
    for b in books.values():
        names.update(b["names"])
    names.update(roster.load().get(cls) or {})
    ratio = cfg["ratio"]

    def value(seat, item, st):
        if item["kind"] == "work":
            return (books.get(item["ref"]) or {}).get("scores", {}).get(seat)
        return ((mine.get("scores") or {}).get(st) or {}).get(seat, {}).get(item["id"])

    rows = []
    for seat in sorted(names, key=lambda s: (not s.isdigit(), s.zfill(6))):
        per = {}
        for st in STAGES:
            items = (mine.get("items") or {}).get(st) or []
            usual = _mean([(value(seat, i, st), i["weight"]) for i in items])
            usual = None if usual is None else _round(usual)
            exam = ((mine.get("scores") or {}).get(st) or {}).get(seat, {}).get(EXAM)
            per[st] = {"usual": usual, "exam": exam, "total": combine(usual, exam, ratio)}
        # 學期成績：各次的平常、定期分別平均，再乘比例（不是各次成績的平均）
        usual_all, exam_all = (_mean([(per[st][k], 1) for st in STAGES]) for k in ("usual", "exam"))
        semester = combine(usual_all, exam_all, ratio)
        single = (mine.get("single") or {}).get(seat)
        now = per[stage]
        rows.append({"seat": seat, "name": names[seat],
                     "scores": {i["id"]: value(seat, i, stage) for i in (mine.get("items") or {}).get(stage) or []},
                     "usual": now["usual"], "exam": now["exam"], "total": now["total"],
                     "terms": {st: per[st]["total"] for st in STAGES},
                     "usual_all": None if usual_all is None else _round(usual_all),
                     "exam_all": None if exam_all is None else _round(exam_all),
                     "computed": semester, "single": single,
                     "final": semester if single is None else _round(single)})
    items = [dict(i, waiting=(books.get(i.get("ref")) or {}).get("waiting", 0)) for i in (mine.get("items") or {}).get(stage) or []]
    used = {i.get("ref") for st in STAGES for i in (mine.get("items") or {}).get(st) or []}
    return {"classes": classes, "class_name": cls, "stages": list(STAGES), "stage": stage, "ratio": ratio,
            "items": items, "rows": rows,
            "books": [{"id": k, "title": b["title"]} for k, b in books.items() if k not in used]}


FILL = {"平常": "usual", "定期": "exam", "單一成績": "final"}


def to_fill(cls: str, stage: str, column: str) -> dict:
    """要填到成績系統的 {座號: 分數}；沒有分數的不列。"""
    if column not in FILL:
        raise AssessorError("只能填平常、定期或單一成績")
    data = view(cls, stage)
    if data["class_name"] != cls:
        raise AssessorError("找不到這一班")
    return {r["seat"]: r[FILL[column]] for r in data["rows"] if r[FILL[column]] is not None and r["seat"].isdigit()}


def change(op: str, cls: str = "", stage: str = "", item: str = "", seat: str = "", value="") -> dict:
    """老師在成績計算頁改一件事。"""
    with locked(_path().with_suffix(".lock")):
        cfg = _load()
        if op == "ratio":
            n = _number(value)
            if n is None:
                raise AssessorError("平常比例要填 0 到 100")
            cfg["ratio"] = n
        else:
            if stage not in STAGES or cls not in _classes():
                raise AssessorError("找不到這一班或這個階段")
            _change_class(cfg["classes"].setdefault(cls, {}), op, cls, stage, item, seat, value)
        write_json(_path(), cfg)
    return {}


def _change_class(mine, op, cls, stage, item, seat, value):
    items = mine.setdefault("items", {}).setdefault(stage, [])
    scores = mine.setdefault("scores", {}).setdefault(stage, {})

    def put(box, key, n):
        box.pop(key, None) if n is None else box.__setitem__(key, n)

    if op in ("add_work", "add_quiz"):
        title = str(value or "").strip()
        if op == "add_work":
            book = _books(cls).get(item)
            if not book:
                raise AssessorError("找不到這份作業")
            title = book["title"]
        if not title:
            raise AssessorError("要有名稱")
        used = {i["id"] for i in items}
        key = next(f"i{n}" for n in range(1, len(used) + 2) if f"i{n}" not in used)
        items.append({"id": key, "title": title[:40], "kind": op[4:], "ref": item if op == "add_work" else "", "weight": 1})
    elif op == "remove":
        items[:] = [i for i in items if i["id"] != item]
        for box in scores.values():
            box.pop(item, None)
    elif op == "item_weight":
        for i in items:
            if i["id"] == item:
                i["weight"] = _number(value, 0, 100) or 0
    elif op == "score":
        if item != EXAM and item not in {i["id"] for i in items if i["kind"] == "quiz"}:
            raise AssessorError("這一欄不能手打")
        put(scores.setdefault(seat, {}), item, _number(value))
    elif op == "paste":
        if item != EXAM and item not in {i["id"] for i in items if i["kind"] == "quiz"}:
            raise AssessorError("這一欄不能貼上")
        found = []
        for line in nfkc(str(value)).splitlines():
            if not line.strip():
                continue
            parts = re.split(r"[\s,，、]+", line.strip())
            if len(parts) != 2 or not parts[0].isdigit():
                raise AssessorError("每一列要是「座號 分數」，例如：3 85。整批都沒有寫入")
            found.append((str(int(parts[0])), _number(parts[1])))
        if not found:
            raise AssessorError("沒有可以貼上的分數")
        for who, n in found:
            put(scores.setdefault(who, {}), item, n)
    elif op == "single":
        put(mine.setdefault("single", {}), seat, _number(value))
    else:
        raise AssessorError("格式不對")
