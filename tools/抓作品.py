"""抓某班學習單裡交的 Canva 作品（影片、手冊、簡報、海報），下載到收件匣。只讀資料庫，不寫入。

python tools/抓作品.py 501 [--最多 2] [--學習單 g5-L12-fri] [--格式 pdf]；下載過的會跳過。
平常由 Claude 的 fetch_class_works 呼叫。畫面只印座號與件數；進度檔只有件數，沒有姓名座號網址。
"""
import argparse
import csv
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from assessor import canva, connections, finder, intake               # noqa: E402
from assessor.common import AssessorError, data_root, try_lock, write_json  # noqa: E402

EXIT = {"done": 0, "no_links": 0, "need_login": 3, "blocked": 4, "busy": 5, "error": 1}


def collect(sheet: str, class_name: str):
    """回傳 ({座號: 最後一個連結}, 繳交了但沒有連結的件數, 名單, 學習單代號)。"""
    fetched = finder.readers.fetch_firebase(sheet, class_name)
    found, empty = {}, 0
    for item in fetched["items"]:
        links = intake.canva_links(item["answers"])
        if links:
            found[int(item["seat"])] = links[-1]
        else:
            empty += 1
    return found, empty, fetched["roster"], sheet


def worksheet_jobs(a, status):
    """回傳 (下載資料夾, jobs)；沒有連結回 (None, [])。"""
    sheets = [a.sheet] if a.sheet else intake.default_sheets(a.class_name)
    if not sheets:
        raise AssessorError("這個年級要指定是哪一份學習單")
    links, empty, roster, sheet = max((collect(s, a.class_name) for s in sheets), key=lambda r: len(r[0]))
    status["no_link"] = empty
    if not links:
        return None, []
    folder = intake.works_folder(a.class_name, sheet)
    folder.mkdir(parents=True, exist_ok=True)
    # 名單放在作業資料夾，評量時才能把畫面上的姓名遮掉
    with open(folder / "名單.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["班級", "座號", "姓名"])
        w.writerows([r["class_name"], r["seat"], r["name"]] for r in roster if r["seat"] and r["name"])
    status["title"] = folder.name
    want = a.file_format or intake.WORK_SHEETS.get(sheet, ("", "auto"))[1]
    return folder, [{"label": "%d 號" % s, "url": u, "key": u, "out": str(folder / ("%s%02d" % (a.class_name, s))),
                     "format": want} for s, u in sorted(links.items())]


def batch_jobs(batch):
    """Classroom、資料夾來源這一批還沒抓的連結。"""
    pending = finder.canva_pending(batch)
    folder = intake.batch_works(batch)
    if not pending:
        return None, []
    folder.mkdir(parents=True, exist_ok=True)
    return folder, [{"label": p["code"], "url": p["url"], "key": p["key"], "out": str(folder / p["code"]),
                     "format": p["format"]} for p in pending]


def fetch(a, status, save):
    folder, jobs = batch_jobs(a.batch) if a.batch else worksheet_jobs(a, status)
    if not jobs:
        status["state"] = "done" if a.batch else "no_links"
        return
    pending = [j for j in jobs if not intake.current_work(folder, Path(j["out"]).name, j["key"])]
    status.update(total=len(jobs), skipped=len(jobs) - len(pending), remaining=len(pending))
    save()
    todo = pending[:a.limit]
    print("要下載 %d 件" % len(todo))
    if not todo:
        status["state"] = "done"
        return
    if connections.canva_state() != "ok":
        status["state"] = "need_login"
        return

    def report(job, ok, why):
        if ok:  # 新檔好了才換掉舊的
            intake.record_work(folder, Path(job["out"]).name, job["key"], job["file"])
        status["ok" if ok else "failed"] += 1
        status["remaining"] -= 1
        print("%s %s" % (job["label"], "完成" if ok else "失敗：" + why), flush=True)
        save()

    with try_lock(connections.canva_lock()) as free:
        if not free or connections.canva_profile_busy():
            raise AssessorError("Canva 視窗還開著，關掉後再試一次")
        status["state"] = canva.download(todo, report)
    if status["state"] == "need_login":
        connections.canva_mark_expired()


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("class_name", nargs="?", help="班級，例如 501")
    p.add_argument("--批次", dest="batch", help="抓 Classroom／收件匣這一批的連結")
    p.add_argument("--最多", dest="limit", type=int)
    p.add_argument("--學習單", dest="sheet", help="不給就照年級選：四上旅遊手冊、五上行動影片")
    p.add_argument("--格式", dest="file_format", choices=("mp4", "pdf"), help="不給就照學習單")
    a = p.parse_args(argv)
    if not (a.class_name or a.batch):
        p.error("要給班級或批次")
    with try_lock(data_root() / ".works.lock") as got:
        if not got:
            print("已經有一個下載在跑，等它做完")
            sys.exit(EXIT["busy"])
        status = {"run": os.environ.get("ASSESSOR_RUN", ""), "state": "running",
                  "total": 0, "ok": 0, "failed": 0, "skipped": 0, "remaining": 0, "no_link": 0}

        def save():
            write_json(data_root() / "works.json", status)

        save()
        try:
            fetch(a, status, save)
        except AssessorError as e:  # 這種訊息不含姓名與路徑
            status.update(state="error", message=str(e))
        except Exception as e:  # noqa: BLE001
            status.update(state="error", message="下載程式發生錯誤")
            print("錯誤類型：" + type(e).__name__)
        save()
        print("成功 %(ok)d、失敗 %(failed)d、略過（之前下載過）%(skipped)d、還沒下載 %(remaining)d" % status)
        if status["state"] == "need_login":
            print("要先登入 Canva：到設定頁按「連接 Canva」")
        elif status["state"] == "blocked":
            print("被 Canva 的真人檢查擋住，已停止")
        elif status["state"] == "no_links":
            print("沒有找到作品連結")
        elif status["state"] == "error":
            print(status["message"])
        sys.exit(EXIT[status["state"]])


if __name__ == "__main__":
    main()
