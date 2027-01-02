"""全虛構示範資料：程式複製在 app/，資料、標準、設定都在 scratchpad，碰不到真的資料。"""
import json, os, sys
from pathlib import Path
S = Path(__file__).resolve().parent
D = S / "demo"
for k, v in {"ASSESSOR_DATA": "data", "ASSESSOR_RUBRICS": "rubrics", "ASSESSOR_CONFIG": "config.json",
             "ASSESSOR_INBOX": "inbox", "ASSESSOR_EXPORT": "out"}.items():
    os.environ[k] = str(D / v)
os.environ["ASSESSOR_PLATFORM_CANDIDATES"] = ""
sys.path.insert(0, str(S / "app"))
from assessor import api, store, web, plan, anchors, gradebook

NAMES = "王小禾 陳大樹 林晴空 黃海星 張雲朵 李松果 吳米粒 劉星野 蔡青豆 楊山嵐 許月牙 鄭風鈴 謝麥田 郭小舟 洪柚子 周晨光 曾微風 邱石榴 賴竹青 徐白露 葉知秋 蘇暖陽 莊可可 呂青禾".split()

def lv(i, title, pts, text):
    return {"id": i, "title": title, "mode": "levels", "points": pts,
            "levels": {"0": "沒寫", "2": "有寫一部分", "4": text}, "look": [text]}

RUBRICS = {
    "volcano": ("自然 火山報告", "自然探究", [lv("form", "說清楚火山怎麼形成", 30, "說出板塊和岩漿的關係"),
        lv("case", "舉出真實例子", 30, "舉出一座真的火山和地點"), lv("src", "寫出資料來源", 40, "寫出在哪裡查到的")]),
    "check": ("查證小偵探", "資訊查證", [lv("who", "寫出是誰說的", 30, "寫出作者或單位"),
        lv("other", "查另一個來源", 40, "寫出第二個來源和查到什麼"), lv("judge", "說出自己的判斷", 30, "說出可信或不可信的理由")]),
    "script": ("短影片台詞文件", "影音製作", [lv("open", "開頭抓住注意", 30, "開頭有問題或驚喜"),
        lv("body", "內容具體", 40, "有具體的事例"), lv("act", "結尾行動呼籲", 30, "告訴觀眾可以怎麼做")]),
}
Q = [("q1", "火山是怎麼形成的？", "地球外面的板塊每年慢慢移動。海洋板塊鑽到另一塊板塊下面時，帶下去的水讓岩石熔化，變成岩漿往上升。"),
     ("q2", "舉一個真實的例子", "大屯火山群在台北市和新北市的交界，最高的是七星山，現在還看得到冒白煙的噴氣孔。"),
     ("q3", "你在哪裡查到的？", "大屯火山觀測站的網站，還有自然課本第五單元。")]
EV = ["帶下去的水讓岩石熔化，變成岩漿往上升", "大屯火山群在台北市和新北市的交界", "大屯火山觀測站的網站"]
QC = [("q1", "這則訊息是誰說的？", "文章寫的是「健康小站」編輯部，日期是三月十二日。"),
      ("q2", "你查到的另一個來源", "我查了衛生局的公告，沒有看到喝熱水可以治感冒的說法。"),
      ("q3", "你覺得可信嗎？為什麼？", "我覺得不太可信，因為只有一個網站這樣寫。")]
EVC = ["「健康小站」編輯部", "我查了衛生局的公告", "因為只有一個網站這樣寫"]
QS = [("q1", "開頭", "你知道睡覺的時候，大腦還在上班嗎？"),
      ("q2", "主體", "睡覺時大腦會整理今天學到的東西，睡不飽，隔天就容易忘記。"),
      ("q3", "行動呼籲", "今天晚上九點半，把平板放下，早點睡！")]
EVS = ["大腦還在上班嗎", "大腦會整理今天學到的東西", "把平板放下，早點睡"]
BOOKS = [("自然 火山報告", "volcano", Q, EV, ["501", "502"]), ("查證小偵探", "check", QC, EVC, ["501", "502", "601"]),
         ("短影片台詞文件", "script", QS, EVS, ["502", "601"])]

def seed():
    (D / "rubrics").mkdir(parents=True)
    for key, (title, cat, items) in RUBRICS.items():
        (D / "rubrics" / f"{key}.json").write_text(json.dumps({"id": key, "title": title, "category": cat, "version": 1,
            "kind": "report", "context": "看內容有沒有做到，錯字不扣分。", "scale": {"min": 80, "max": 100},
            "items": items + [{"id": "fb", "title": "給學生的話", "mode": "feedback", "points": 0}]}, ensure_ascii=False), "utf-8")
    ids = {}
    for title, key, qs, evs, classes in BOOKS:
        for cls in classes:
            b = api.create_batch(f"{title}（{cls}）", key)
            ids[(key, cls)] = b
            rows = [{"class_name": cls, "seat": str(n + 1), "name": name, "source": "firebase", "source_id": f"{cls}-{n}",
                     "submitted_at": "2026-12-20T10:00:00",
                     "answers": [{"qid": q, "prompt": p, "answer": a} for q, p, a in qs]} for n, name in enumerate(NAMES)]
            for i, made in enumerate(api.import_items(b, rows)):
                wait = key == "script" and cls == "601"
                if wait:
                    continue
                items = []
                for n, item in enumerate(RUBRICS[key][2]):
                    level = 2 if (i * 3 + n) % 7 == 0 else 4
                    e = {"id": item["id"], "level": level, "evidence": [{"segment": f"s{n+1:02d}", "quote": evs[n]}]}
                    if level == 2: e["comment"] = "寫到一部分，可以再具體一點"
                    if i in (1, 8) and n == 0 and (key, cls) == ("volcano", "502"):
                        e = {"id": item["id"], "unsure": True, "comment": "有提到岩漿，但沒說清楚板塊怎麼動"}
                    items.append(e)
                try:
                    store.submit_judgement(b, made["code"], {"items": items, "feedback": {
                        "praise": "你把查到的事和在哪裡查到的都寫出來了。", "suggestion": "下次再多舉一個例子。"}})
                except Exception as ex:
                    print("judge fail", key, cls, i, ex); raise
    return ids

if __name__ == "__main__":
    if not D.exists():
        ids = seed()
        print("seeded", len(ids))
    server = web.Server(8765)
    print("ready", flush=True)
    server.serve_forever()
