"""測試專用：跑真正的 tools/抓作品.py，但學習單與 Canva 換成假的（正式程式沒有這個開關）。"""
import os
import runpy

from assessor import canva, finder

from canva_fake import MP4, PDF
from conftest import NAME, OTHER, ROOT


def fetch_firebase(sheet, class_name):
    def item(seat, name, answer):
        return {"class_name": class_name, "seat": str(seat), "name": name, "source_id": "虛構-%d" % seat,
                "submitted_at": None, "answers": [{"qid": "q1", "prompt": "作品連結", "answer": answer}]}

    items = []
    if sheet != "g5-L12-fri":
        items = [item(1, NAME, "https://canva.link/secretA"), item(2, OTHER, "https://canva.link/secretB"),
                 item(3, "陳假想", "我忘了貼")]
    return {"items": items, "skipped": [],
            "roster": [{"class_name": class_name, "seat": i["seat"], "name": i["name"]} for i in items]}


def download(jobs, report):
    state = os.environ.get("FAKE_STATE", "done")
    for job in jobs:
        if state != "done":
            return state
        if job["label"] == "%s 號" % os.environ.get("FAKE_FAIL"):
            report(job, False, "假的失敗 " + job["url"])
            continue
        ext = "pdf" if job["format"] == "pdf" else "mp4"
        job["file"] = "%s.%s" % (job["out"], ext)
        with open(job["file"], "wb") as f:
            f.write(PDF if ext == "pdf" else MP4)
        report(job, True, "")
    return state


finder.readers.fetch_firebase = fetch_firebase
canva.download = download

if __name__ == "__main__":
    runpy.run_path(str(ROOT / "tools" / "抓作品.py"), run_name="__main__")
