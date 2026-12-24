"""自動抓某班學習單裡的 Canva 影片，下載到指定資料夾。

python tools/抓影片.py 登入            第一次（或登入過期時）做一次
python tools/抓影片.py 501 [--最多 2]  下載；下載過的會跳過
"""
import argparse
import csv
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from 抓影片連結 import collect                    # noqa: E402  這行會順便把專案根目錄放進 sys.path
from assessor import connections, finder          # noqa: E402
from assessor.common import data_root             # noqa: E402

SCRIPT = str(Path(__file__).with_name("canva_download.cjs"))
NODE = shutil.which("node") or r"C:\Users\Roki\tools\node\node.exe"


def main():
    p = argparse.ArgumentParser()
    p.add_argument("target", help="班級（例如 501），或「登入」")
    p.add_argument("--最多", dest="limit", type=int)
    p.add_argument("--學習單", dest="sheet")
    a = p.parse_args()
    profile = data_root() / "canva_profile"
    profile.mkdir(parents=True, exist_ok=True)
    if a.target == "登入":
        sys.exit(subprocess.call([NODE, SCRIPT, "login", str(profile)]))

    sheets = [a.sheet] if a.sheet else ["g5-L12", "g5-L12-fri"]
    sheet, (links, _) = max(((s, collect(s, a.target)) for s in sheets), key=lambda r: len(r[1][0]))
    if not links:
        sys.exit("沒有找到影片連結")
    folder = connections.inbox() / ("%s 行動影片" % a.target)
    folder.mkdir(parents=True, exist_ok=True)
    # 名單放在作業資料夾，評量時才能把畫面上的姓名遮掉
    roster = finder.readers.fetch_firebase(sheet, a.target)["roster"]
    with open(folder / "名單.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["班級", "座號", "姓名"])
        w.writerows([r["class_name"], r["seat"], r["name"]] for r in roster if r["seat"] and r["name"])

    jobs = [{"seat": s, "url": u, "out": str(folder / ("%s%02d.mp4" % (a.target, s)))}
            for s, u in sorted(links.items())]
    jobs = [j for j in jobs if not os.path.exists(j["out"])][:a.limit]
    print("要下載 %d 件，存到 %s" % (len(jobs), folder))
    if not jobs:
        return
    with tempfile.TemporaryDirectory() as tmp:
        listing = Path(tmp) / "jobs.json"
        listing.write_text(json.dumps(jobs), encoding="utf-8")
        code = subprocess.call([NODE, SCRIPT, "get", str(profile), str(listing)])
    print("完成 %d / %d 件" % (sum(os.path.exists(j["out"]) for j in jobs), len(jobs)))
    if code == 3:
        print("Canva 要求登入：請先執行「登入Canva.bat」")
    if code == 4:
        print("被 Canva 的真人檢查擋住，已停止")
    sys.exit(code)


if __name__ == "__main__":
    main()
