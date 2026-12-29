"""臺南市成績處理系統「輸入階段成績」畫面：讀取與依座號填入。

只給本機老師頁面用；MCP 程序禁止 import（read(include_names=True) 會回傳姓名）。
不按儲存、不連網、不碰帳密。填入前一定先取消「3分鐘自動存檔」，填完不勾回，由老師核對後自己按儲存。
注意：就算取消了，換班級或階段很可能仍會把填入的分數存檔上傳。

made by 資訊老師黃博胤
"""
import json
import re
import subprocess
import sys
from pathlib import Path

from . import roster
from .common import AssessorError, data_root
from .identity_write import write_map

_SCRIPT = Path(__file__).with_name("esscore_grid.ps1")


def _run(request: dict) -> dict:
    try:
        done = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(_SCRIPT)],
            input=json.dumps(request).encode("ascii"), capture_output=True, timeout=180,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        result = json.loads(done.stdout.decode("utf-8-sig"))
    except (OSError, ValueError, subprocess.TimeoutExpired):  # 原始輸出可能含姓名，不往外帶
        raise AssessorError("讀不到成績系統畫面") from None
    if not result.get("ok") and not result.get("failed"):
        raise AssessorError(result.get("error") or "讀不到成績系統畫面")
    return result


def read(include_names: bool = False, pid: int | None = None) -> dict:
    """回傳 {context, quizMode（「記錄平常成績」有沒有勾，看不到是 None）, autoSave（自動存檔有沒有勾）, columns, rows:[{seat, 階段, 平常, 定期, 單一成績, 學期成績, name?}（依階段只有其中幾欄）]}。"""
    return _run({"action": "read", "includeNames": include_names, "pid": pid})


def options(pid: int | None = None) -> list:
    """畫面上各下拉選單的選項（班級科目、階段別），不含學生資料。"""
    return _run({"action": "options", "pid": pid})["options"]


def select(*choices: str, include_names: bool = False, pid: int | None = None) -> dict:
    """自動選下拉選單再讀取，例如 select("401", "第一次")；每個字串要剛好對到一個選項。

    已經選在那一項就不重選。實測：沒按儲存就換班，填入的分數仍然保留（3分鐘自動存檔取消時也是），
    所以要當作換班就會存檔；填錯要把那一格清掉再換班。
    """
    return _run({"action": "select", "choices": list(choices), "includeNames": include_names, "pid": pid})


def import_roster(pid: int | None = None) -> dict:
    """逐班切換，把座號和姓名併進加密主名單（roster.bin）。回傳只含各班人數。

    結束後畫面停在原本的班級。執行前要先儲存畫面上的分數。
    """
    current = read(pid=pid)["context"].split(" | ")
    boxes = options(pid=pid)
    classes = next((b for b in boxes if any(re.match(r"\d{3}:", x) for x in b)), [])
    stages = next((b for b in boxes if b is not classes), [])
    if not classes or len(stages) < 2:
        raise AssessorError("畫面上沒有班級科目或階段別可以選，請打開「輸入階段成績」畫面")
    stage = next((s for s in stages[1:] if s in current), stages[1])
    found = {}
    for item in classes:
        if not (m := re.match(r"(\d{3}):", item)) or m[1] in found:  # 同班多科只讀一次
            continue
        rows = select(item, stage, include_names=True, pid=pid)["rows"]
        people = {r["seat"]: r["name"] for r in rows if r.get("name")}
        if not people or people in found.values():  # 讀到上一班的舊畫面就停，不寫入
            raise AssessorError("%s 班的名單讀得不對，全部沒有寫入" % m[1])
        found[m[1]] = people
    saved = roster.load()
    saved.update(found)
    data_root().mkdir(parents=True, exist_ok=True)
    write_map(roster._path(), {"classes": saved})
    back = next((x for x in classes[1:] if x in current), None)
    if back:
        select(back, stage, pid=pid)
    return {k: len(v) for k, v in found.items()}


def fill(scores: dict, column: str, context: str, overwrite: bool = False, dry_run: bool = False,
         pid: int | None = None) -> dict:
    """寫入前先取消「3分鐘自動存檔」並確認，取消不了就整批不填、丟 AssessorError；dry_run 不動勾選框。

    回傳另含 autoSaveWasOn（填之前是否勾著）和 reminder（要顯示給老師的提醒）。

    column 是「平常」「定期」或「單一成績」（單一成績階段才有）。scores = {座號: 分數}。context 用 read() 回傳的值，班級或階段換過就不寫。

    回傳各類座號清單：filled, same, conflict（已有別的分數且沒要覆蓋）, noScore, notInGrid, failed。
    """
    return _run({"action": "fill", "scores": {str(k): v for k, v in scores.items()}, "column": column,
                 "context": context, "overwrite": overwrite, "dryRun": dry_run, "pid": pid})


if __name__ == "__main__":  # 只印筆數，不印姓名和分數
    try:
        if sys.argv[1:] == ["名單"]:
            counts = import_roster()
            print("各班人數：", counts)
            raise SystemExit("共 %d 班 %d 人，已加密存到本機" % (len(counts), sum(counts.values())))
        data = select(*sys.argv[1:]) if sys.argv[1:] else read()
    except AssessorError as error:
        raise SystemExit(str(error)) from None
    print("畫面：", data["context"])
    print("欄位：", "、".join(data["columns"]))
    print("學生列數：", len(data["rows"]))
    print("自動存檔：", {True: "勾著", False: "沒勾", None: "看不到"}[data.get("autoSave")])
    print("記錄平常成績：", {True: "開著", False: "沒開", None: "看不到"}[data.get("quizMode")])
    for name in (n for n in ("平常", "定期", "單一成績", "學期成績") if n in data["columns"]):
        print("%s 有值：%d" % (name, sum(1 for row in data["rows"] if row.get(name))))
