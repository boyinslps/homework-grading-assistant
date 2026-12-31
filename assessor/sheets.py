"""學習單底稿：照原本的樣子顯示題目，填進學生的答案。底稿由 tools/做題目底稿.py 產生，只留本機。"""
from __future__ import annotations

import json
import re

from .common import data_root

SELF_CHECK = {"chk", "tconf"}  # 打勾自評：不顯示也不評
_PROBLEM = re.compile(r"^題目 (\S+) (?:沒有作答內容|有讀不懂的作答格式)$")
_cache: dict = {}


def _load(path) -> dict:
    stamp = path.stat().st_mtime_ns
    if _cache.get(path, (None,))[0] != stamp:
        try:
            data = json.loads(path.read_text("utf-8"))
        except (OSError, ValueError):
            data = {}
        _cache[path] = (stamp, data if isinstance(data, dict) else {})
    return _cache[path][1]


def for_title(title: str) -> dict | None:
    """作業名稱對得上哪一份底稿；沒有就回 None，照舊用文字顯示。"""
    for path in sorted((data_root() / "題目底稿").glob("[!_]*.json")):
        sheet = _load(path)
        if sheet.get("cards") and any(t and t in title for t in sheet.get("titles") or []):
            return sheet
    return None


def drop_self_checks(package: dict, title: str) -> dict:
    """拿掉打勾自評的題目；不動存起來的作品包。"""
    hidden = SELF_CHECK | set((for_title(title) or {}).get("self") or [])
    if not hidden & set(package.get("qids") or []):
        return package
    out = dict(package)
    out["qids"] = [q for q in package["qids"] if q not in hidden]
    out["text"] = [s for s in package.get("text") or [] if s.get("qid") not in hidden]
    out["problems"] = [p for p in package.get("problems") or [] if not ((m := _PROBLEM.match(str(p))) and m.group(1) in hidden)]
    return out


def only_self_checks(package: dict, title: str) -> bool:
    """拿掉打勾自評後什麼都沒有：當成空白，不給分。"""
    kept = drop_self_checks(package, title)
    return kept is not package and not kept["text"] and not kept.get("frames") and not kept.get("unread_qids")
