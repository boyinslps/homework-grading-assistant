"""計分與證據查證。分數只由這裡算；Agent 交來的任何分數欄位都不讀。"""
import re
import unicodedata

from .common import AssessorError
from .rubric import max_score

PENDING, DONE = "待確認", "完成"
_MAX_COMMENT = 600


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(s)))


def _seconds(v):
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    m = re.fullmatch(r"(\d{1,3}):([0-5]\d(\.\d+)?)", str(v).strip())
    return int(m.group(1)) * 60 + float(m.group(2)) if m else None


def check_one(ev, package: dict) -> str | None:
    """回傳 None 表示查得到；否則回傳原因。一則證據裡給的每個欄位都要成立。"""
    if not isinstance(ev, dict) or not set(ev) & {"time", "frame", "page", "segment", "quote"}:
        return "證據格式不對"
    metrics = package.get("metrics") or {}
    # 段落編號（id）與 at（題號、頁、角色名…）都能指；同一個 at 可能有多段
    segments = {}
    for s in package.get("text") or []:
        for key in {str(k) for k in (s.get("id"), s.get("at")) if k is not None}:
            segments[key] = segments[key] + "\n" + s["text"] if key in segments else s["text"]
    if "time" in ev:
        t, dur = _seconds(ev["time"]), metrics.get("duration")
        if t is None or dur is None or not 0 <= t <= dur + 0.5:
            return "時間不在片長內"
    if "frame" in ev:
        if package.get("frames_state") not in ("redacted", "released") \
                or ev["frame"] not in [f["id"] for f in package.get("frames") or []]:
            return "沒有這張影格"
    if "page" in ev:
        n = metrics.get("page_count")
        if not isinstance(ev["page"], int) or not n or not 1 <= ev["page"] <= n:
            return "沒有這一頁"
    if "segment" in ev and str(ev["segment"]) not in segments:
        return "沒有這個段落編號"
    if "quote" in ev:
        q = _norm(ev["quote"])
        if len(q.replace("〔姓名〕", "")) < 2:
            return "引文太短"
        if "segment" in ev:
            pool = [segments[str(ev["segment"])]]
        else:  # 只比學生寫的內容，不比題幹
            pool = [s["text"] for s in (package.get("text") or []) + (package.get("transcript") or [])]
        if not any(q in _norm(s) for s in pool):
            return "引文不在作品裡"
    return None


def check_evidence(evidence, package) -> str | None:
    if isinstance(evidence, dict):
        evidence = [evidence]
    if not isinstance(evidence, list) or not evidence:
        return "沒有附證據"
    for ev in evidence:
        why = check_one(ev, package)
        if why:
            return why
    return None


def ask_text(value, title: str) -> str:
    """規準標了 ask 的項目選到時，給老師看的一句話。"""
    return value if isinstance(value, str) else "「%s」請看一下" % title


def level_points(points: int, level: int) -> int:
    """等級項目的得分：配分 × 等級 ÷ 4，四捨五入、0.5 進位。正式計分與頁面預估共用。"""
    return (points * level * 2 + 4) // 8


def _text(v) -> str:
    return str(v or "").strip()[:_MAX_COMMENT]


def _auto(item, package):
    rule = item["rule"]
    value = (package.get("metrics") or {}).get(rule["metric"])
    if value is None:
        return None, "量不到 " + str(rule["metric"])
    if "equals" in rule:
        ok = value == rule["equals"]
    else:
        ok = not ("min" in rule and value < rule["min"]) and not ("max" in rule and value > rule["max"])
    return (item["points"] if ok else 0), "%s = %s" % (rule["metric"], value)


def _answer_state(item, rubric, package) -> str | None:
    """規準項目有 qid、且該題沒有任何作答文字時：'blank'＝確定沒作答；'unread'＝有內容沒讀到。其餘 None。
    整份文件（沒有分題）一律 None。"""
    qid = item.get("qid")
    asked = package.get("qids")
    if not qid or asked is None or any(s.get("qid") == qid for s in package.get("text") or []):
        return None
    if qid in (package.get("unread_qids") or []):
        return "unread"
    if package.get("qids_unclear"):
        return None
    # 題號沒出現時，要有別題對得上才算沒作答；整份規準都對不上代表套錯規準，不可全給 0
    if qid in asked or any(i.get("qid") in asked for i in rubric["items"]):
        return "blank"
    return None


def _blank_row(item, row):
    row.update(comment="", notes=["沒有作答"], points=0, status=DONE)
    if item["mode"] == "checklist":
        row["checks"] = [{"id": c["id"], "desc": c["desc"], "max": c["points"], "points": 0, "result": "no",
                          "problem": None, "evidence": None, "comment": ""} for c in item["checks"]]
    elif item["mode"] == "levels":
        row.update(level=0, evidence=None)
    return row


def score(rubric: dict, package: dict, judgement: dict) -> dict:
    """回傳 {items:[{id,title,mode,max,points,status,notes,comment,checks?,level?}], total, max, pending, praise, suggestion}。"""
    if not isinstance(judgement, dict):
        raise AssessorError("judgement 要是物件")
    raw = judgement.get("items", [])
    if isinstance(raw, dict):
        raw = [dict(v, id=k) for k, v in raw.items() if isinstance(v, dict)]
    if not isinstance(raw, list) or not all(isinstance(x, dict) for x in raw):
        raise AssessorError("judgement.items 格式不對")
    given = {str(x.get("id")): x for x in raw}
    unknown = set(given) - {i["id"] for i in rubric["items"]}
    if unknown:
        raise AssessorError("judgement 有規準裡沒有的項目 id")
    items = []
    for it in rubric["items"]:
        j = given.get(it["id"], {})
        row = {"id": it["id"], "title": it["title"], "mode": it["mode"], "max": it["points"], "points": 0,
               "status": DONE, "notes": [], "comment": _text(j.get("comment"))}
        answered = None if it["mode"] == "feedback" else _answer_state(it, rubric, package)
        if answered == "blank":  # Agent 交什麼都不採用
            items.append(_blank_row(it, row))
            continue
        if it["mode"] == "auto":
            pts, note = _auto(it, package)
            row["notes"] = [note]
            row["comment"] = ""
            row["points"], row["status"] = (pts, DONE) if pts is not None else (None, PENDING)
        elif it["mode"] == "checklist":
            answers = {str(c.get("id")): c for c in j.get("checks") or [] if isinstance(c, dict)}
            row["checks"] = []
            for c in it["checks"]:
                a = answers.get(c["id"], {})
                result = a.get("result")
                why = None
                if result == "yes":
                    why = check_evidence(a.get("evidence"), package)
                elif result != "no":
                    why = "不確定" if result == "unsure" else "沒有作答"
                pts = c["points"] if result == "yes" and not why else 0
                row["points"] += pts
                if why:
                    row["status"] = PENDING
                    row["notes"].append("%s：%s" % (c["id"], why))
                if result == "no" and c.get("ask"):
                    row["ask"] = ask_text(c["ask"], it["title"])
                row["checks"].append({"id": c["id"], "desc": c["desc"], "max": c["points"], "points": pts,
                                      "result": result if result in ("yes", "no", "unsure") else None,
                                      "problem": why, "evidence": a.get("evidence"),
                                      "comment": _text(a.get("comment"))})
        elif it["mode"] == "levels":
            level = j.get("level")
            if isinstance(level, str) and level in "01234" and level:
                level = int(level)
            if isinstance(level, int) and not isinstance(level, bool) and 0 <= level <= 4:
                why = check_evidence(j.get("evidence"), package) if str(level) in it["levels"] else "沒有這一級"
            else:
                why = "不確定" if level == "unsure" else "沒有作答"
            row.update(level=level, evidence=j.get("evidence"))
            if why:
                row.update(points=None, status=PENDING, notes=[why])
            else:
                row["points"] = level_points(it["points"], level)
                if (it.get("ask") or {}).get(str(level)):
                    row["ask"] = ask_text(it["ask"][str(level)], it["title"])
        if answered == "unread":
            row["status"] = PENDING
            row["notes"].append("這一題有圖片或內容沒讀到")
        items.append(row)
    fb = judgement.get("feedback") if isinstance(judgement.get("feedback"), dict) else {}
    return {"items": items, "total": sum(r["points"] or 0 for r in items), "max": max_score(rubric),
            "pending": [r["id"] for r in items if r["status"] == PENDING],
            "praise": _text(fb.get("praise")), "suggestion": _text(fb.get("suggestion"))}
