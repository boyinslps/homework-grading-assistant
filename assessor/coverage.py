"""缺漏核對：回報「評完了」之前跑一次，確認每個座號都有交代。

    python -m assessor.coverage g5-script-doc

每一班的每個座號（學生名單 ∪ Classroom 帳號）一定落在一類；「可以補」的要是零才算通過。
只輸出班級、座號、代號與件數，不輸出姓名。這支程式會開姓名對照表取座號，所以 MCP 程序不可 import。

made by 資訊老師黃博胤
"""
import collections
import json
import re
import sys

from . import api, holdout, roster, sources, store

# 哪些評分標準的內容，學生也可能只存在學習單裡。課次比對用欄位裡的年級班級座號，不靠文件名稱：
# 六年級上的是 g5 的課，照「年級＝課程」去猜名稱會整個年級查不到。
SAVED_LESSONS = {"g5-script-doc": re.compile(r"g\d-L(0[7-9]|1[0-3])")}

SCRIPT_LINE = re.compile(r"（(?:開頭|主體|行動呼籲)）[^\S\n]*[：:]?[^\S\n]*[^\s：:\"\\]")
NUMBERED = re.compile(r"\s*(?:第\s*\d+\s*句|\d+\s*[.、．])\s*(?:（[^）]*）)?\s*[：:]?(.*)$")
SOURCE_LINE = re.compile(r"來源(?:網址)?[^\S\n]*[：:][^\S\n]*\S")


def count_lines(text: str) -> int:
    """有寫字的台詞句數。空白範本、關鍵字行、同一個字連打（9999、uuuu）不算。"""
    n = 0
    for line in str(text).splitlines():
        m = NUMBERED.match(line)
        rest = m.group(1).strip() if m else ""
        body = re.sub(r"^（[^）]*）\s*", "", rest)
        n += len(set(body)) > 1 and not rest.startswith("關鍵字")
    return n


def richer(work: dict, saved: dict) -> list[str]:
    """已評的作品，學習單裡有沒有它沒有的東西（只在那一項沒拿滿分時算）。"""
    out = []
    if work.get("lines_short") and count_lines(saved["script"]) > count_lines(work["text"]):
        out.append("缺句")
    if work.get("source_short") and saved.get("src") and not SOURCE_LINE.search(work["text"]):
        out.append("缺來源")
    return out


def classify(listed: set, accounts: set, works: dict, saved: dict, held=frozenset()) -> dict:
    """listed＝名單座號；accounts＝Classroom 座號；works＝{座號: {judged,text,…}}；saved＝{座號: {script,src}}。"""
    out = collections.defaultdict(list)
    for seat in sorted(listed | accounts | set(works) | set(saved) | set(held)):
        work, has = works.get(seat), saved.get(seat)
        if seat in held and work is None and not has:  # 移出後才出現內容的，照樣要列出來
            out["暫時移出"].append(seat)
            continue
        if work is None:
            key = "沒交・學習單有台詞（可以補）" if has else "沒交・也沒有台詞"
        elif not work["judged"]:
            key = "空白・學習單有台詞（可以補）" if has else "空白・也沒有台詞"
        elif has and "缺句" in richer(work, has):
            key = "已評・學習單比較完整（可以補）"
        elif has and richer(work, has):  # 來源常有貼錯的，要人看過才算
            key = "已評・學習單有填來源（請老師看算不算）"
        else:
            key = "已評"
        out[key].append(seat)
        if seat not in listed:
            out["名單沒有這個座號"].append(seat)
    return dict(out)


def _query(collection: str, fields) -> list[dict]:
    token = sources._token()
    rows = sources._request(token, "POST", sources.DOCS_URL + ":runQuery", {"structuredQuery": {
        "from": [{"collectionId": collection}], "select": {"fields": [{"fieldPath": f} for f in fields]}}})
    return [sources._fields(r["document"]) for r in rows if r.get("document")]


def _who(row) -> tuple[str, int] | None:
    try:
        grade, cls, seat = (int(str(row.get(k)).strip()) for k in ("grade", "className", "studentId"))
    except ValueError:
        return None
    return "%d%02d" % (grade, cls), seat


def saved_scripts(lessons: re.Pattern) -> dict:
    """{(班, 座號): {script, src}}：存檔（讀取拿回用的）和繳交紀錄都看，取句數最多的那份。"""
    base = ["worksheetId", "grade", "className", "studentId"]
    found: dict = {}
    for collection, extra in (("studentWork", ["text", "data", "state"]), ("submissions", ["answers", "parts"])):
        for row in _query(collection, base + extra):
            key = _who(row)
            if not key or not lessons.fullmatch(str(row.get("worksheetId"))):
                continue
            text, src = _script_in([row.get(k) for k in extra])
            if text and count_lines(text) >= count_lines(found.get(key, {}).get("script", "")):
                found[key] = {"script": text, "src": src or found.get(key, {}).get("src", "")}
            elif src and key in found and not found[key]["src"]:
                found[key]["src"] = src
    return found


def _script_in(value) -> tuple[str, str]:
    """在任意巢狀的資料裡找台詞和來源。空值（None、「None」）不算有寫。"""
    lines, src = [], ""

    def walk(node, name=""):
        nonlocal src
        if isinstance(node, str):
            if node.lstrip()[:1] in ("{", "["):
                try:
                    return walk(json.loads(node), name)
                except ValueError:
                    pass
            if name == "src" and node.strip() not in ("", "None") and not src:
                src = node.strip()
            elif SCRIPT_LINE.search(node):
                lines.append(node)
        elif isinstance(node, dict):
            for k, v in node.items():
                walk(v, str(k))
        elif isinstance(node, list):
            for v in node:
                walk(v, name)

    walk(value)
    return max(lines, key=count_lines, default=""), src


def check(rubric_id: str) -> tuple[list[str], bool]:
    """回傳 (報告各行, 有沒有通過)。"""
    batches = [b for b in store.batches() if b.get("rubric") == rubric_id]
    if not batches:
        return ["沒有用這個評分標準的作業：%s" % rubric_id], False
    lessons = SAVED_LESSONS.get(rubric_id)
    scripts = saved_scripts(lessons) if lessons else {}
    master, lines, total, ok = roster.load(), [], collections.Counter(), True
    held = holdout.held()
    seen = set()
    for info in sorted(batches, key=lambda b: str((b.get("source") or {}).get("class_name"))):
        batch = info["id"]
        cls = str((info.get("source") or {}).get("class_name"))
        seen.add(cls)
        people, have, rule = api._mapping(batch)["people"], set(store.codes(batch)), store.batch_rubric(batch)
        works, accounts, noseat = {}, set(), []
        for code, p in people.items():
            seat = str(p.get("seat"))
            if not seat.isdigit():
                if code in have:
                    noseat.append(code + ("" if store.judgement_history(batch, code) else "（未評）"))
                continue
            accounts.add(int(seat))
            if code not in have:
                continue
            state = store.work_state(batch, code, rule)
            items = {i["id"]: (i["points"] or 0) < i["max"] for i in state["items"]}
            works[int(seat)] = {"judged": state["judged"], "lines_short": items.get("lines", False),
                                "source_short": items.get("plan", False),
                                "text": "\n".join(s["text"] for s in store.load_package(batch, code)["text"])}
        listed = {int(s) for s in master.get(cls) or {} if str(s).isdigit()}
        saved = {seat: v for (c, seat), v in scripts.items() if c == cls}
        groups = classify(listed, accounts, works, saved, {s for c, s in held if c == cls})
        lines.append("【%s】" % cls)
        for key in sorted(groups):
            total[key] += len(groups[key])
            if key != "已評":
                lines.append("  %s：%s" % (key, "、".join(map(str, groups[key]))))
            ok = ok and "（可以補）" not in key
        lines.append("  已評 %d 人" % len(groups.get("已評", [])))
        if noseat:
            lines.append("  沒座號的帳號（同一人可能有兩份，先查再決定）：%s" % "、".join(noseat))
            ok = ok and not any("未評" in n for n in noseat)
        if not listed:
            lines.append("  ⚠ 學生名單沒有這一班，缺交看不出來")
            ok = False
        if lessons and not saved:
            lines.append("  ⚠ 整班在學習單都查不到台詞：多半是查的地方不對，不是全班沒寫")
            ok = False
    grades = {c[0] for c in seen}
    for cls in sorted(c for c in master if c[:1] in grades and c not in seen):
        lines.append("【%s】⚠ 名單有這一班，但這份作業沒有讀進來" % cls)
        ok = False
    lines.append("合計：" + "，".join("%s %d" % kv for kv in sorted(total.items())))
    lines.append("通過：沒有可以補而沒補的" if ok else "未通過：上面標「可以補」「未評」或 ⚠ 的要先處理")
    return lines, ok


def main(argv=None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print(__doc__)
        return 2
    lines, ok = check(args[0])
    print("\n".join(lines))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
