"""找出文字幾乎一樣的作品。MCP 的回報和老師頁面的提示共用。"""
import difflib
import re

from . import store


def pairs(batch: str) -> list[tuple]:
    """文字幾乎一樣的兩件 [(代號, 代號)]。大家都有的句子（範本、題目）不算，太短的不比。"""
    lines = {}
    for code in store.codes(batch):
        pkg = store.load_package(batch, code)
        rows = (re.sub(r"〔姓名〕|[\W_]", "", line)
                for s in pkg.get("text") or [] for line in str(s["text"]).splitlines())
        lines[code] = [x for x in rows if x]
    seen = {}
    for rows in lines.values():
        for x in set(rows):
            seen[x] = seen.get(x, 0) + 1
    common = {x for x, n in seen.items() if n >= max(3, len(lines) / 2)}
    body = {c: "".join(x for x in rows if x not in common)[:3000] for c, rows in lines.items()}
    body = [(c, t) for c, t in body.items() if len(t) >= 40]
    out = []
    for n, (a, x) in enumerate(body):
        for b, y in body[n + 1:]:
            m = difflib.SequenceMatcher(None, x, y, autojunk=False)
            if m.quick_ratio() >= 0.9 and m.ratio() >= 0.9:
                out.append((a, b))
    return out
