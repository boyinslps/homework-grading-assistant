"""獨立工作程序：需要解密對照表的事都在這裡做（規格第 14 節）。

python -m assessor.job <動作>：標準輸入一個 JSON，標準輸出一行 JSON（{"ok":true,"result":…} 或 {"ok":false,"error":…}）。
輸出不含姓名、座號、檔名、路徑。模組頂端不 import 任何本專案模組，動作裡才 import。
"""
import json
import os
import re
import sys

_PATH = re.compile(r"[A-Za-z]:[\\/]|\\\\|(?:[^\s/]+/){2,}")
_FILE = re.compile(r"\.(docx?|pdf|pptx?|odp|txt|md|mp4|mov|jpe?g|png|zip|xlsx|csv|json|sb3|stl|obj|glb|3mf)\b", re.I)
_SEAT = re.compile(r"\d+\s*號|(?<![\dA-Za-z-])\d{5}(?![\dA-Za-z-])")
HIDDEN = "有檔案需要老師看（打開老師頁面看清單）"


def scrub(text, names=()) -> str:
    """給 Agent 看的句子：像檔名、路徑的整句換掉；座號與姓名遮住。"""
    text = str(text)
    if _PATH.search(text) or _FILE.search(text):
        return HIDDEN
    if names:
        from . import redact
        text = redact.mask(text, list(names))
    return _SEAT.sub("某號", text)


def _names(batch) -> list[str]:
    from . import api
    return [w["name"] for w in api.list_works_with_identity(batch) if w["name"]]


def _pick(d, *keys) -> dict:
    return {k: d.get(k) for k in keys}


def _title(text) -> str:
    """作業、班級名稱可以給 Agent 看；萬一是路徑就藏掉。"""
    text = str(text or "")
    return HIDDEN if _PATH.search(text) else text


def do_find(p) -> dict:
    from . import finder
    sources = [{**_pick(s, "id", "name", "ready"), "hint": scrub(s.get("hint") or "")} for s in finder.sources()]
    query = p.get("query") or ""
    found = finder.assignments(query, p.get("source"))
    missing = None
    if not found and query:  # 班級對不上但作業名對得上：拿掉班級再找一次
        q = finder._norm(query)
        want, matched = finder.find_class(q)
        rest = q.replace(matched, " ").strip() if want else ""
        if rest:
            found = finder.assignments(rest, p.get("source"), False)
            missing = want if found else None
    out = [{"key": a["key"], "source": a.get("source"), "title": _title(a.get("title")),
            "classes": [_title(c) for c in a.get("classes") or []], "count": a.get("count"),
            "updated": a.get("updated")} for a in found[:5]]
    res = {"sources": sources, "assignments": out, "more": max(0, len(found) - 5)}
    if missing:
        first = out[0]
        res["沒有這個班"] = "沒有 %s，有 %s 的「%s」" % (missing, "、".join(first["classes"]) or "其他班", first["title"])
    return res


def do_prepare(p) -> dict:
    from . import finder
    r = finder.prepare(p["key"], p.get("class_name"), p.get("rubric_id"))
    names = _names(r["batch"])
    out = _pick(r, "batch", "works", "ready", "to_fetch", "unreadable", "not_submitted", "unmatched", "done", "total", "remaining",
                "canva_pending")
    out.update(title=_title(r.get("title")), class_name=_title(r.get("class_name")),
               rubric=_pick(r["rubric"], "id", "title") if r.get("rubric") else None,
               notes=list(dict.fromkeys(scrub(n, names) for n in r.get("notes") or []))[:8])
    about = r.get("description") or r.get("instructions")
    if about:
        out["作業說明"] = scrub(about, names)[:600]
    return out


def do_process(p) -> dict:
    from . import api
    return {"processed": len(api.process_pending(p["batch"]))}


def do_missing(p) -> dict:
    from . import api
    return {"not_submitted": sum(not w["has_work"] for w in api.list_works_with_identity(p["batch"]))}


def do_send(p) -> dict:
    from . import export
    r = export.to_platform(p["batch"])
    names = _names(p["batch"])
    out = {}
    for k, v in (r.items() if isinstance(r, dict) else ()):
        if k == "skipped" and isinstance(v, list):  # 名單裡的「誰」不帶出去，只給件數與原因
            out["skipped"] = len(v)
            out["skipped_reasons"] = sorted({scrub(x.get("reason") or "", names) for x in v if isinstance(x, dict)})
        elif isinstance(v, (bool, int)):
            out[k] = v
        elif isinstance(v, str) and scrub(v, names) != HIDDEN:  # 檔案路徑之類的不帶出去
            out[k] = scrub(v, names)
    return out


ACTIONS = {"find": do_find, "prepare": do_prepare, "process": do_process, "missing": do_missing, "send": do_send}


def run(action: str, payload: dict) -> dict:
    from .common import AssessorError
    try:
        return {"ok": True, "result": ACTIONS[action](payload)}
    except AssessorError as e:
        return {"ok": False, "error": scrub(e)}
    except Exception:  # noqa: BLE001  其他例外訊息可能含路徑或姓名
        return {"ok": False, "error": "內部錯誤"}


def main():
    # 標準輸出只留給最後那一行：其他模組與子程序印的東西一律改到標準錯誤
    out = os.dup(1)
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    payload = json.loads(sys.stdin.buffer.read().decode("utf-8") or "{}")
    line = json.dumps(run(sys.argv[1], payload)) + "\n"  # 預設 ensure_ascii，不受主控台編碼影響
    with os.fdopen(out, "wb") as f:
        f.write(line.encode("ascii"))


if __name__ == "__main__":
    main()
