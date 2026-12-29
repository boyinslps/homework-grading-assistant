"""規準載入、驗證、雜湊。"""
import hashlib
import json
import math
import re

from .common import AssessorError, rubrics_dir

MODES = ("auto", "checklist", "levels", "feedback")
_ID = re.compile(r"[A-Za-z0-9_-]{1,40}")


def _bad(msg):
    raise AssessorError("規準格式錯誤：" + msg)


def _int(v):
    return isinstance(v, int) and not isinstance(v, bool) and v >= 0


def check_steps(steps):
    """分段換算 [[原始分, 換算分], …]：原始分越來越大，換算分不能倒退。"""
    ok = isinstance(steps, list) and len(steps) >= 2 and all(
        isinstance(p, list) and len(p) == 2 and _int(p[0]) and _int(p[1]) for p in steps)
    if not ok or any(a[0] >= b[0] or a[1] > b[1] for a, b in zip(steps, steps[1:])):
        _bad("steps 要是由小到大的 [原始分, 換算分]")


def along(steps: list, value) -> int:
    """照分段換算，中間用直線接起來，0.5 進位；超出兩端就用端點。"""
    if value <= steps[0][0]:
        return steps[0][1]
    for (x0, y0), (x1, y1) in zip(steps, steps[1:]):
        if value <= x1:
            return math.floor(y0 + (y1 - y0) * (value - x0) / (x1 - x0) + 0.5 + 1e-9)
    return steps[-1][1]


def validate(r: dict) -> dict:
    if not isinstance(r, dict):
        _bad("不是物件")
    for key in ("id", "title", "version", "kind", "items"):
        if key not in r:
            _bad("缺少 " + key)
    if not _ID.fullmatch(str(r["id"])):
        _bad("id 只能用英數字、-、_")
    if not isinstance(r["items"], list) or not r["items"]:
        _bad("items 是空的")
    if "scale" in r:
        s = r["scale"]
        lo, hi = (s.get("min"), s.get("max")) if isinstance(s, dict) else (None, None)
        if not (_int(lo) and _int(hi) and lo < hi <= 100):
            _bad("scale 要是 0 到 100 的整數，且 min 小於 max")
        if "steps" in s:
            check_steps(s["steps"])
            total = sum(i["points"] for i in r["items"] if isinstance(i, dict) and _int(i.get("points")))
            if s["steps"][0] != [0, lo] or s["steps"][-1] != [total, hi]:
                _bad("steps 要從 [0, min] 到 [原始滿分, max]")
    for key in ("match", "assignment_ids"):
        if key in r and not (isinstance(r[key], list) and all(isinstance(x, str) and x.strip() for x in r[key])):
            _bad(key + " 要是文字清單")
    seen = set()
    for it in r["items"]:
        if not _ID.fullmatch(str(it.get("id", ""))) or it["id"] in seen:
            _bad("項目 id 缺少、重複或格式不對")
        seen.add(it["id"])
        mode, pts = it.get("mode"), it.get("points")
        if mode not in MODES or not _int(pts) or not it.get("title"):
            _bad("項目 %s 的 mode、points 或 title 不對" % it["id"])
        if "qid" in it and not (isinstance(it["qid"], str) and _ID.fullmatch(it["qid"])):
            _bad("項目 %s 的 qid 格式不對" % it["id"])
        if mode == "auto":
            rule = it.get("rule") or {}
            if not rule.get("metric") or not any(k in rule for k in ("min", "max", "equals")):
                _bad("項目 %s 缺少自動計分規則" % it["id"])
        elif mode == "checklist":
            checks = it.get("checks") or []
            ids = [c.get("id") for c in checks]
            if not checks or len(set(ids)) != len(ids) or not all(c.get("desc") and _int(c.get("points")) for c in checks):
                _bad("項目 %s 的 checks 不對" % it["id"])
            if sum(c["points"] for c in checks) != pts:
                _bad("項目 %s 的檢核點配分加總不等於 points" % it["id"])
            if any("label" in c and not (isinstance(c["label"], str) and c["label"].strip()) for c in checks):
                _bad("項目 %s 的 label 要是文字" % it["id"])
        elif mode == "levels":
            levels = set((it.get("levels") or {}).keys())
            if not (levels <= {"0", "1", "2", "3", "4"} and "4" in levels and len(levels) >= 2):
                _bad("項目 %s 的 levels 只能是 0 到 4，且要有 4（滿分）和至少另一級" % it["id"])
            if "ask" in it and not (isinstance(it["ask"], dict) and set(it["ask"]) <= levels):
                _bad("項目 %s 的 ask 要是 {等級: 問句或 true}" % it["id"])
        elif pts != 0:
            _bad("feedback 項目的 points 必須是 0")
    return r


def digest(r: dict) -> str:
    # label 只是給老師看的短句，不算進雜湊（加上它不讓舊判斷變「需重評」）
    # match、assignment_ids、status 只管自動配對與確認狀態，同樣不算
    if "status" in r:  # 草稿→確認會翻動 draft；hash_draft 是確認前雜湊裡用的值
        r = dict(r)
        r.pop("draft", None)
        if "hash_draft" in r:
            r["draft"] = r["hash_draft"]
    r = {k: v for k, v in r.items() if k not in ("status", "match", "assignment_ids", "hash_draft", "category")}
    r = dict(r, items=[dict(i, checks=[{k: v for k, v in c.items() if k != "label"} for c in i["checks"]])
                       if "checks" in i else i for i in r["items"]])
    return hashlib.sha256(json.dumps(r, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def _sha(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def item_digest(item: dict) -> str:
    """單一項目的指紋：沒變的項目保留原判斷。label 不算。"""
    if "checks" in item:
        item = dict(item, checks=[{k: v for k, v in c.items() if k != "label"} for c in item["checks"]])
    return _sha(item)


def base_digest(r: dict) -> str:
    """整份共用的判斷依據；變了就全部重評。"""
    return _sha([r.get("context", ""), r.get("reference")])


def max_score(r: dict) -> int:
    return sum(i["points"] for i in r["items"])


def final_max(r: dict) -> int:
    return r["scale"]["max"] if "scale" in r else max_score(r)


def final_score(r: dict, total: int) -> int | None:
    """換算分：min + (max-min) × 原始分 ÷ 原始滿分，整數運算、0.5 進位。沒有 scale 就是原始分。"""
    if "scale" not in r:
        return total
    lo, hi, full = r["scale"]["min"], r["scale"]["max"], max_score(r)
    if not full:
        return None
    if r["scale"].get("steps"):  # 有不適用的項目時滿分會變小，照比例對回去
        return along(r["scale"]["steps"], total * r["scale"]["steps"][-1][0] / full)
    return lo + (2 * (hi - lo) * total + full) // (2 * full)


def available() -> dict:
    """{規準 id: (內容, 檔案路徑)}；壞掉的檔案略過。"""
    out = {}
    for p in sorted(rubrics_dir().glob("*.json")):
        try:
            r = validate(json.loads(p.read_text("utf-8-sig")))
        except (ValueError, AssessorError, AttributeError, TypeError, KeyError):
            continue
        out[r["id"]] = (r, p)
    return out


def load(rubric_id: str) -> dict:
    found = available().get(rubric_id)
    if not found:
        raise AssessorError("找不到規準，或規準檔格式錯誤")
    return found[0]
