"""讀某班學習單裡交的影片連結，產生一頁清單（只有座號，沒有姓名）。只讀資料庫，不寫入。

用法：python tools/抓影片連結.py 501 [--學習單 g5-L12-fri] [--不開啟]
"""
import argparse
import html
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from assessor import finder                      # noqa: E402
from assessor.common import data_root            # noqa: E402

LINK = re.compile(r"https://(?:canva\.link|www\.canva\.com/design)/[A-Za-z0-9_\-/?=&%.]+")


def collect(sheet: str, class_name: str):
    """回傳 ({座號: 最後一個連結}, [繳交了但沒有連結的座號])。"""
    found, empty = {}, []
    for item in finder.readers.fetch_firebase(sheet, class_name)["items"]:
        links = LINK.findall(" ".join(str(a.get("answer", "")) for a in item["answers"]))
        if links:
            found[int(item["seat"])] = links[-1]
        else:
            empty.append(int(item["seat"]))
    return found, sorted(empty)


def page(class_name, found, empty) -> str:
    rows = "".join('<li><span>%02d 號</span><a href="%s" target="_blank" rel="noopener">開啟作品</a></li>'
                   % (seat, html.escape(url, quote=True)) for seat, url in sorted(found.items()))
    missing = "、".join("%d 號" % s for s in empty)
    return """<!doctype html><html lang="zh-Hant"><meta charset="utf-8"><meta name="author" content="資訊老師黃博胤">
<title>%(c)s 影片連結</title>
<style>body{font-family:"Microsoft JhengHei",sans-serif;background:#FBF1DE;color:#1e293b;max-width:520px;margin:32px auto;padding:0 16px}
ul{list-style:none;padding:0}li{display:flex;justify-content:space-between;padding:10px 14px;margin:6px 0;background:#E3F3FD;border-radius:10px}
a:visited{color:#7c6f9c}footer{text-align:right;font-size:12px}</style>
<h1>%(c)s 影片連結（%(n)d 件）</h1>
<p>每件：開啟作品 → 檔案 → 下載 → MP4。全部放進同一個資料夾，檔名保留座號（例如 50101 開頭）。</p>
<ul>%(rows)s</ul>%(empty)s<footer>made by 資訊老師黃博胤</footer></html>""" % {
        "c": html.escape(class_name), "n": len(found), "rows": rows,
        "empty": "<p>有繳交但沒有連結：%s</p>" % missing if missing else ""}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("class_name")
    p.add_argument("--學習單", dest="sheet", help="不給就自動選：五上 L12 一般版或週五版")
    p.add_argument("--不開啟", dest="quiet", action="store_true")
    a = p.parse_args()
    sheets = [a.sheet] if a.sheet else ["g5-L12", "g5-L12-fri"]
    best = max((collect(s, a.class_name) for s in sheets), key=lambda r: len(r[0]))
    if not best[0]:
        sys.exit("%s 在 %s 沒有找到影片連結" % (a.class_name, "、".join(sheets)))
    out = data_root() / "影片連結" / ("%s.html" % re.sub(r"\W", "", a.class_name))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page(a.class_name, *best), encoding="utf-8")
    print("找到 %d 件，沒有連結 %d 件\n%s" % (len(best[0]), len(best[1]), out))
    if not a.quiet:
        os.startfile(out)


if __name__ == "__main__":
    main()
