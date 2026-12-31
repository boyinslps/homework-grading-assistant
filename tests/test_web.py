import http.client
import json
import re
import sys
import threading
import types
from urllib.parse import urlencode

import pytest
from PIL import Image

from assessor import api, rubric, store, web
from assessor.common import AssessorError

from conftest import ANSWERS, CLASS, NAME, OTHER, SEAT, judgement


class Client:
    def __init__(self, server):
        self.server = server
        self.host = "127.0.0.1:%d" % server.server_port

    def raw(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=30)
        try:
            c.request(method, path, body, headers or {})
            r = c.getresponse()
            return r.status, dict(r.getheaders()), r.read()
        finally:
            c.close()

    def get(self, path, token=True, **headers):
        if token:
            headers.setdefault("X-Token", self.server.token)
        return self.raw("GET", path, headers=headers)

    def post(self, path, body, **headers):
        h = {"X-Token": self.server.token, "Origin": "http://" + self.host, "Content-Type": "application/json"}
        h.update(headers)
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        status, _, out = self.raw("POST", path, data, {k: v for k, v in h.items() if v is not None})
        return status, json.loads(out)

    def ok(self, path, body):
        status, data = self.post(path, body)
        assert status == 200, data
        return data


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("ASSESSOR_EXPORT", str(tmp_path / "out"))
    server = web.Server(0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield Client(server)
    server.shutdown()
    server.server_close()


def test_bound_to_loopback_and_headers(client):
    assert client.server.server_address[0] == "127.0.0.1"
    status, headers, body = client.get("/", token=False)
    assert status == 200 and client.server.token.encode() in body and b"__TOKEN__" not in body
    assert "資訊老師黃博胤".encode() in body
    assert "default-src 'none'" in headers["Content-Security-Policy"] and "unsafe" not in headers["Content-Security-Policy"]
    assert headers["X-Content-Type-Options"] == "nosniff"


def test_host_origin_token(client):
    assert client.get("/", Host="evil.example:80")[0] == 403
    assert client.get("/api/batches", Host="evil.example")[0] == 403
    assert client.get("/api/batches", token=False)[0] == 403
    assert client.get("/api/batches", **{"Sec-Fetch-Site": "cross-site"})[0] == 403
    body = {"title": "甲", "rubric": "t-report"}
    assert client.post("/api/create", body, Origin="http://evil.example")[0] == 403
    assert client.post("/api/create", body, Origin=None)[0] == 403
    assert client.post("/api/create", body, **{"X-Token": "bad"})[0] == 403
    assert client.post("/api/create", body, **{"Content-Type": "text/plain"})[0] == 415
    assert api.list_batches() == []


@pytest.mark.parametrize("path", ["/data/codes.json", "/../common.py", "/%2e%2e/common.py", "/web.py",
                                  "/app.js/../../api.py", "/index.html", "/config.json", "//etc/passwd"])
def test_only_listed_static_files(client, path):
    assert client.get(path)[0] == 404


def test_media_takes_no_paths(client, report_batch):
    for query in ({"batch": "..", "code": ".."}, {"batch": report_batch, "code": "..\\..\\x"},
                  {"batch": report_batch, "code": "W-AAAAAA", "id": "../x"}):
        for route in ("/media/video", "/media/frame"):
            assert client.get(route + "?" + urlencode(query))[0] in (400, 404)
    assert client.get("/download?id=..%2F..%2Fapi.py")[0] == 404


def test_video_range_and_release_needs_viewing(client):
    batch = api.create_batch("甲", "t-video")
    code = api.add_work_link(batch, CLASS, SEAT, "https://www.canva.com/design/DAFabcdefgh/view", NAME)
    d = store.work_dir(batch, code)
    (d / "source.mp4").write_bytes(bytes(range(100)))
    url = "/media/video?" + urlencode({"batch": batch, "code": code})
    status, headers, body = client.get(url, Range="bytes=10-19")
    assert (status, body, headers["Content-Range"]) == (206, bytes(range(10, 20)), "bytes 10-19/100")
    assert client.get(url, Range="bytes=90-")[2] == bytes(range(90, 100))
    assert client.get(url, Range="bytes=-5")[2] == bytes(range(95, 100))
    assert client.get(url, Range="bytes=200-")[0] == 416
    assert client.get(url)[2] == bytes(range(100))

    (d / "raw_frames").mkdir()
    Image.new("RGB", (8, 8)).save(d / "raw_frames" / "f01.jpg")
    pkg = store.load_package(batch, code)
    pkg.update(status="needs_review", frames_state="unchecked",
               frames=[{"id": "f01", "time": 1.0, "file": "frames/f01.jpg"}])
    store.save_package(batch, code, pkg)
    body = {"batch": batch, "code": code}
    status, data = client.post("/api/release", body)
    assert status == 400 and "原始影格" in data["error"]
    assert client.get("/media/frame?" + urlencode({**body, "id": "f01", "set": "raw"}))[2][:2] == b"\xff\xd8"
    client.ok("/api/release", body)
    assert store.load_package(batch, code)["status"] == "ready"


def test_full_flow(client):
    batch = client.ok("/api/create", {"title": "虛構班", "rubric": "t-report"})["batch"]
    client.ok("/api/roster", {"batch": batch, "text": f"班級\t座號\t姓名\n{CLASS} {SEAT} {NAME}\n{CLASS}\t41\t{OTHER}"})
    query = urlencode({"batch": batch, "class_name": CLASS, "seat": SEAT, "filename": "..\\..\\作品.txt"})
    status, data = client.post("/api/upload?" + query, ANSWERS[0]["answer"].encode("utf-8"))
    assert status == 200, data
    code = data["code"]
    bad = urlencode({"batch": batch, "class_name": CLASS, "seat": SEAT, "filename": "a.exe"})
    assert client.post("/api/upload?" + bad, b"x")[0] == 400

    store.submit_judgement(batch, code, judgement({"segment": "s01"}))
    view = json.loads(client.get("/api/batch?" + urlencode({"batch": batch}))[2])
    mine = next(w for w in view["works"] if w["code"] == code)
    assert mine["label"] == "待老師確認" and mine["judgement_no"] == 1
    client.ok("/api/save", {"batch": batch, "code": code, "items": [{"id": "chk", "points": 30, "comment": "好"}],
                            "praise": "<img src=x onerror=alert(1)>", "suggestion": None})
    stale = client.ok("/api/confirm", {"batch": batch, "works": [{"code": code, "judgement_no": 0}]})
    assert stale["done"] == 0 and stale["failed"]
    assert client.ok("/api/confirm", {"batch": batch, "works": [{"code": code, "judgement_no": 1}]})["done"] == 1
    out = client.ok("/api/export", {"batch": batch})
    assert out["confirmed"] == 1 and len(out["files"]) == 2
    status, headers, body = client.get("/download?" + urlencode({"id": out["files"][1]["id"]}), token=False)
    assert status == 200 and body[:2] == b"PK" and "attachment" in headers["Content-Disposition"]


@pytest.fixture
def fake_sources(monkeypatch):
    fake = types.ModuleType("assessor.sources")
    fake.calls = []
    monkeypatch.setitem(sys.modules, "assessor.sources", fake)
    monkeypatch.setattr(sys.modules["assessor"], "sources", fake, raising=False)
    return fake


def test_sources_missing(client, monkeypatch):
    monkeypatch.setitem(sys.modules, "assessor.sources", None)  # 模擬模組不存在
    status, data = client.post("/api/firebase_classes", {})
    assert status == 400 and "讀取功能還沒安裝" in data["error"]


def test_roster_imported_before_items_so_absent_names_are_masked(client, report_batch, fake_sources, monkeypatch):
    absent, noseat = "陳假想", "黃杜撰"   # 名單上有、但沒交作業
    order = []
    for name in ("import_roster", "import_items"):
        real = getattr(api, name)
        monkeypatch.setattr(api, name, lambda *a, _r=real, _n=name: (order.append(_n), _r(*a))[1])

    def fetch(worksheet_id, class_name):
        base = {"class_name": CLASS, "source": "firebase",
                "answers": [{"qid": "q1", "prompt": "題", "answer": f"我和{absent}、{noseat}一起查章魚。"}]}
        return {"items": [dict(base, seat="40", name=NAME), dict(base, seat="7", name="")],
                "skipped": [{"seat": "", "reason": "名單對不到"}],
                "roster": [{"class_name": CLASS, "seat": "9", "name": absent},
                           {"class_name": CLASS, "seat": "", "name": noseat}]}

    fake_sources.fetch_firebase = fetch
    got = client.ok("/api/fetch_firebase", {"batch": report_batch, "worksheet_id": "g5-L05-fri", "class_name": CLASS})
    assert order == ["import_roster", "import_items"]
    assert got["counts"]["new"] == 1 and [s["seat"] for s in got["skipped"]] == ["", "7"]
    code = store.codes(report_batch)[0]
    text = "".join(s["text"] for s in store.load_package(report_batch, code)["text"])
    assert absent not in text and noseat not in text and "章魚" in text
    assert any(w["seat"] == "9" and w["label"] == "未繳" for w in api.list_works_with_identity(report_batch))


def test_classroom_class_name_is_passed(client, report_batch, fake_sources):
    def fetch(course_id, coursework_id, qid, prompt, class_name=None):
        fake_sources.calls.append(class_name)
        return {"items": [], "skipped": [], "roster": []}

    fake_sources.fetch_classroom = fetch
    body = {"batch": report_batch, "course_id": "c", "coursework_id": "w", "qid": "doc", "prompt": ""}
    client.ok("/api/fetch_classroom", body)
    client.ok("/api/fetch_classroom", {**body, "class_name": "503"})
    assert fake_sources.calls == [None, "503"]


def test_questions_are_named_and_blank_ones_listed(client, env):
    r = {"id": "t-q", "title": "分題", "version": 1, "kind": "report", "items": [
        {"id": q, "qid": q, "title": t, "mode": "checklist", "points": 4,
         "checks": [{"id": "a", "desc": "有寫；答 yes 時引用那一行", "points": 4}]}
        for q, t in (("res", "查核結果"), ("why", "為什麼會流傳"), ("risk", "相信的後果"))]}
    path = env / "rubrics" / "q.json"
    path.write_text(json.dumps(r, ensure_ascii=False), "utf-8")
    batch = api.create_batch("虛構班", "t-q")
    answers = [{"qid": "sel", "prompt": "", "answer": "甲"}, {"qid": "why", "prompt": "為什麼？", "answer": ""},
               {"qid": "res", "prompt": "結果？", "answer": "是錯的"}]
    code = api.import_items(batch, [{"class_name": CLASS, "seat": SEAT, "name": NAME, "source": "firebase",
                                     "answers": answers}])[0]["code"]
    store.submit_judgement(batch, code, {"items": []})
    query = urlencode({"batch": batch, "code": code})
    view = json.loads(client.get("/api/work?" + query)[2])
    assert [(q["title"], q["empty"]) for q in view["sections"]] == [
        ("選的訊息", None), ("查核結果", None), ("為什麼會流傳", "沒有寫"), ("相信的後果", "沒有寫")]
    assert "「為什麼會流傳」沒有寫" in view["package"]["problems"]
    listed = json.loads(client.get("/api/batch?" + urlencode({"batch": batch}))[2])["works"][0]
    assert "「為什麼會流傳」沒有寫" in listed["problems"]
    assert "題目 why 沒有作答內容" in store.load_package(batch, code)["problems"]  # 作品包不改

    store.set_teacher_total(batch, code, 90)
    api.confirm_work(batch, code)
    r["items"][0]["checks"][0]["label"] = "有寫查核結果"
    path.write_text(json.dumps(r, ensure_ascii=False), "utf-8")
    state = api.get_judgement(batch, code)["state"]
    assert state["items"][0]["checks"][0]["label"] == "有寫查核結果"
    assert state["confirmed"] and not state["stale"]                  # 加 label 不會變成需重評
    r["items"][0]["checks"][0]["label"] = ""
    with pytest.raises(AssessorError):
        rubric.validate(r)


def test_logs_have_no_names(client, report_batch, capfd):
    client.post("/api/roster", {"batch": report_batch, "text": f"{CLASS} {NAME}"})
    client.get("/api/batch?batch=" + report_batch)
    captured = capfd.readouterr()
    assert NAME not in captured.out + captured.err


def test_queue_groups_and_overview(client, report_batch):
    code = api.import_items(report_batch, [{"class_name": CLASS, "seat": SEAT, "name": NAME, "source": "file",
                                            "answers": ANSWERS}])[0]["code"]
    group = lambda: next(w["group"] for w in web.batch_view(report_batch)["works"] if w["code"] == code)
    assert group() == "wait"
    before = web.pulse()
    store.submit_judgement(report_batch, code, judgement({"segment": "s01"}))
    assert web.pulse() != before and group() == "ok"
    status, _, body = client.get("/api/overview")
    counts = json.loads(body)["batches"][0]["counts"]
    assert status == 200 and counts == {"check": 0, "ok": 1, "wait": 0, "done": 0, "missing": 1}
    api.confirm_work(report_batch, code)
    assert group() == "done"
    assert web.group_of({"has_work": True, "label": "有待確認"}) == "check"
    assert web.group_of({"has_work": True, "label": "待老師確認", "problems": ["只有存檔，還沒繳交"]}) == "check"


def test_oauth_callback_only_exception(client, monkeypatch):
    seen = []
    fake = types.ModuleType("assessor.connections")
    fake.google_callback = seen.append
    monkeypatch.setitem(sys.modules, "assessor.connections", fake)
    cross = {"Sec-Fetch-Site": "cross-site"}
    status, headers, _ = client.get("/oauth/callback?code=c&state=s", token=False, **cross)
    assert status == 303 and headers["Location"] == "/#/settings" and seen == [{"code": "c", "state": "s"}]
    assert client.get("/", token=False, **cross)[0] == 403
    assert client.get("/oauth/callback", token=False, Host="evil.example")[0] == 403


def test_settings_and_rubric_routes_use_colleague_modules(client, monkeypatch, report_batch):
    calls = []
    finder = types.ModuleType("assessor.finder")
    finder.sources = lambda: [{"id": "folder", "name": "指定資料夾", "ready": True, "hint": ""}]
    finder.unmatched = lambda batch: ["不知道是誰.pdf"]
    conn = types.ModuleType("assessor.connections")
    conn.set_platform_dir = calls.append
    store_mod = types.ModuleType("assessor.rubric_store")
    store_mod.view = lambda i: {"id": i, "title": "甲", "status": "draft", "items": []}
    store_mod.update = lambda i, changes: calls.append((i, changes)) or {"id": i}
    store_mod.approve = calls.append
    for name, module in (("finder", finder), ("connections", conn), ("rubric_store", store_mod)):
        monkeypatch.setitem(sys.modules, "assessor." + name, module)
    assert json.loads(client.get("/api/settings")[2])["sources"][0]["ready"] is True
    assert web.batch_view(report_batch)["unmatched"] == ["不知道是誰.pdf"]
    assert json.loads(client.get("/api/rubric?id=t-report")[2])["status"] == "draft"
    client.ok("/api/set_platform", {"path": "D:\\平台"})
    client.ok("/api/rubric_update", {"id": "t-report", "changes": {"items": []}})
    client.ok("/api/rubric_approve", {"id": "t-report"})  # 老師在網頁看完可以直接確認
    assert calls == ["D:\\平台", ("t-report", {"items": []}), "t-report"]


def test_canva_routes(client, monkeypatch):
    calls, state = [], ["none"]
    conn = types.ModuleType("assessor.connections")
    conn.canva_connect = lambda: calls.append("connect")
    conn.canva_disconnect = lambda: calls.append("disconnect")
    conn.canva_state = lambda: state[0]
    monkeypatch.setitem(sys.modules, "assessor.connections", conn)
    client.ok("/api/canva_connect", {})
    for state[0] in ("connecting", "ok", "expired", "none"):
        assert json.loads(client.get("/api/canva_state")[2]) == {"state": state[0]}
    client.ok("/api/canva_disconnect", {})
    assert calls == ["connect", "disconnect"]
    assert client.get("/api/canva_state", token=False)[0] == 403
    assert client.post("/api/canva_disconnect", {}, **{"X-Token": "x"})[0] == 403


def test_page_words(client):
    page = client.get("/", token=False)[2].decode() + client.get("/app.js", token=False)[2].decode()
    strings = re.findall(r'"([^"\n]*[一-鿿][^"\n]*)"|`([^`\n]*[一-鿿][^`\n]*)`', page.split("const plain", 1)[1])
    shown = "\n".join(a or b for a, b in strings)
    for word in ("批次", "規準", "代號", "Firebase", "原始分", "權杖", "JSON"):
        assert word not in shown, word


def test_settings_kinds_come_from_adapters(client):
    v = web.settings_view()
    assert {"簡報", "Scratch 專案"} <= {k["name"] for k in v["kinds"]}
    assert {"Canva", "Scratch 專案"} <= set(v["links"]) and "Google" in v["cloud"]
    assert [m["name"] for m in web.metric_list({"adapter": "slides", "metrics": {"page_count": 3, "chars": 9}})] == ["投影片數"]


def test_decide_by_clicking(client, report_batch):
    """不確定的項目：給頁面各等級的分數，點完存成老師的分數後就能確認。"""
    code = api.import_items(report_batch, [{"class_name": CLASS, "seat": SEAT, "name": NAME, "source": "file",
                                            "answers": ANSWERS}])[0]["code"]
    j = judgement({"segment": "s01"})
    j["items"][0]["checks"][1] = {"id": "b", "result": "unsure"}
    j["items"][1] = {"id": "lv", "level": "unsure"}
    store.submit_judgement(report_batch, code, j)
    rows = {r["id"]: r for r in web.work_view(report_batch, code)["state"]["items"]}
    assert rows["chk"]["status"] == "待確認" and [c["id"] for c in rows["chk"]["checks"] if c["problem"]] == ["b"]
    assert [o["points"] for o in rows["lv"]["decide"]["questions"][0]["options"]] == [10, 8, 5, 3, 0]
    assert rows["chk"]["decide"]["base"] == 20 and [q["id"] for q in rows["chk"]["decide"]["questions"]] == ["b"]
    client.ok("/api/save", {"batch": report_batch, "code": code,
                            "items": [{"id": "chk", "points": 30, "comment": None}, {"id": "lv", "points": 8, "comment": None}]})
    state = web.work_view(report_batch, code)["state"]
    assert not [r for r in state["items"] if r["status"] == "待確認"] and state["final"] is not None
    assert client.ok("/api/confirm", {"batch": report_batch, "works": [{"code": code, "judgement_no": 1}]})["done"] == 1


def test_table_view_and_options_carry_final_score(client, report_batch, env):
    path = env / "rubrics" / "report.json"
    r = json.loads(path.read_text("utf-8"))
    r["scale"] = {"min": 80, "max": 100}
    r["items"][1]["checks"][1]["ask"] = True  # 沒做到要老師決定
    path.write_text(json.dumps(r, ensure_ascii=False), "utf-8")
    code = api.import_items(report_batch, [{"class_name": CLASS, "seat": SEAT, "name": NAME, "source": "file",
                                            "answers": ANSWERS}])[0]["code"]
    store.submit_judgement(report_batch, code, judgement({"segment": "s01"}))
    data = json.loads(client.get("/api/table?batch=" + report_batch)[2])
    row = next(x for x in data["rows"] if x["code"] == code)
    assert [c["id"] for c in data["columns"]] == ["len", "chk", "lv"] and row["thumb"] is None
    cell = row["items"]["chk"]
    assert cell["result"] == "要你決定" and cell["blocking"] is False and row["items"]["lv"]["result"] == "部分"
    total = row["total"]
    want = [rubric.final_score(r, total - cell["points"] + cell["decide"]["base"] + p) for p in (10, 0)]
    assert [o["final"] for o in cell["decide"]["questions"][0]["options"]] == want
    assert row["finals"][total] == row["final"] == rubric.final_score(r, total)
    missing = next(x for x in data["rows"] if not x["has_work"])
    assert {c["result"] for c in missing["items"].values()} == {"不適用"}
    assert [c["not_full"] for c in data["columns"]] == [sum(x["items"][c["id"]]["result"] in ("部分", "沒做到")
                                                           for x in data["rows"]) for c in data["columns"]]
    client.ok("/api/save", {"batch": report_batch, "code": code, "items": [{"id": "chk", "points": 30, "comment": None}]})
    row = next(x for x in web.table_view(report_batch)["rows"] if x["code"] == code)
    assert row["items"]["chk"]["result"] == "做到" and row["group"] == "ok" and row["final"] == want[0]
    assert client.get("/media/thumb?" + urlencode({"batch": report_batch, "code": code}))[0] == 404
    Image.new("RGB", (8, 8)).save(store.work_dir(report_batch, code) / "thumb.jpg")
    thumb = next(x for x in web.table_view(report_batch)["rows"] if x["code"] == code)["thumb"]
    assert client.get(thumb)[2][:2] == b"\xff\xd8"


def test_look_alikes_reach_the_page(client, report_batch, monkeypatch):
    opened = []
    monkeypatch.setattr(web.os, "startfile", opened.append, raising=False)
    said = [{"qid": "q1", "prompt": "你查到什麼？", "answer": "章魚有三顆心臟，兩顆把血送到鰓，一顆送到全身；游泳時大心臟會停下來，所以章魚喜歡用爬的移動。"}]
    codes = [api.import_items(report_batch, [{"class_name": CLASS, "seat": s, "name": n, "source": "file", "answers": said}])[0]["code"]
             for s, n in ((SEAT, NAME), ("41", OTHER))]
    rows = {x["code"]: x for x in web.table_view(report_batch)["rows"]}
    assert [t["seat"] for t in rows[codes[0]]["twins"]] == ["41"] and rows[codes[1]]["twins"][0]["code"] == codes[0]
    assert web.work_view(report_batch, codes[1])["twins"][0]["seat"] == SEAT
    assert client.ok("/api/open_export", {})["folder"] == str(opened[0])


def test_excerpt_for_deciding():
    package = {"text": [{"at": "s01", "qid": "q1", "text": "我覺得是真的，因為兩個網站都有寫。"}]}
    cited = web.excerpt(package, [{"segment": "s01", "quote": "兩個網站都有寫"}], "q1")
    assert cited == {"text": package["text"][0]["text"], "mark": "兩個網站都有寫"}
    # 機器人沒引句子就拿同一題的回答；只看圖、或沒有對應文字就不硬塞
    assert web.excerpt(package, None, "q1")["mark"] == package["text"][0]["text"]
    assert web.excerpt(package, [{"frame": "f01"}], "q1") is None
    assert web.excerpt(package, None, None) is None


def test_button_total_matches_saved_total_when_item_skipped(client, report_batch, env):
    """看不到版面的項目不計分：按鈕上的總分要和按下去之後存的一樣。"""
    path = env / "rubrics" / "report.json"
    r = json.loads(path.read_text("utf-8"))
    r["scale"] = {"min": 80, "max": 100}
    r["items"][2]["needs"] = "layout"  # lv
    path.write_text(json.dumps(r, ensure_ascii=False), "utf-8")
    code = api.import_items(report_batch, [{"class_name": CLASS, "seat": SEAT, "name": NAME, "source": "file",
                                            "answers": ANSWERS}])[0]["code"]
    package = store.load_package(report_batch, code)
    package["problems"] = ["沒看到版面（虛構）"]
    store.save_package(report_batch, code, package)
    j = judgement({"segment": "s01"})
    j["items"][0]["checks"][1] = {"id": "b", "result": "unsure"}
    del j["items"][1]  # 不計分的項目 Agent 拿不到，也不交
    store.submit_judgement(report_batch, code, j)
    row = next(x for x in web.table_view(report_batch)["rows"] if x["code"] == code)
    assert row["items"]["lv"] == {"result": "不適用"} and web.work_view(report_batch, code)["state"]["skipped"] == ["lv"]
    cell = row["items"]["chk"]
    for option in cell["decide"]["questions"][0]["options"]:
        client.ok("/api/save", {"batch": report_batch, "code": code, "items": [
            {"id": "chk", "points": cell["decide"]["base"] + option["points"], "comment": None}]})
        assert option["final"] is not None and store.work_state(report_batch, code)["final"] == option["final"]


@pytest.mark.parametrize("rid", ["general", "general-slides", "general-scratch"])
def test_generic_button_total_equals_saved_total(monkeypatch, rid):
    """決定面板每個按鈕上的總分，點下去存起來就是那個數字（每一項、每一級）。"""
    monkeypatch.delenv("ASSESSOR_RUBRICS")
    r = rubric.load(rid)
    b = store.create_batch("示範", rid)
    code = api.import_items(b, [{"class_name": "620", "seat": "30", "name": "王測明", "source": "file",
                                 "answers": [{"qid": "q1", "answer": "要節約用水。"}]}])[0]["code"]
    ev = [{"quote": "節約用水"}]
    scored = [i for i in r["items"] if i["mode"] != "feedback"]

    def answer(item, unsure):
        if item["mode"] == "levels":
            return {"id": item["id"], "level": "unsure" if unsure else 2, "evidence": ev}
        return {"id": item["id"], "checks": [{"id": c["id"], "result": "unsure" if unsure else "yes",
                                              "evidence": ev} for c in item["checks"]]}

    seen = 0
    for target in scored:
        store.submit_judgement(b, code, {"items": [answer(i, i is target) for i in scored]})
        state, package = store.work_state(b, code), store.load_package(b, code)
        web.decide_info(r, state, package)
        row = next(x for x in state["items"] if x["id"] == target["id"])
        questions = row["decide"]["questions"]
        if len(questions) != 1:  # 一次多題時頁面不預告總分
            continue
        for option in questions[0]["options"]:
            api.set_teacher_score(b, code, target["id"], row["decide"]["base"] + option["points"])
            assert store.work_state(b, code)["final"] == option["final"]
            seen += 1
        api.set_teacher_score(b, code, target["id"], None)
    assert seen >= 9  # 三個分級項目，每級都驗到


def test_skills_are_listed_from_folder(client, monkeypatch, tmp_path):
    """設定頁的技能：讀資料夾，新增就出現；只能看清單裡的。"""
    assert {"作品評量", "成果評鑑"} <= {s["name"] for s in web.settings_view()["skills"]}
    new = tmp_path / "skills" / "新技能"
    (new / "參考").mkdir(parents=True)
    (new / "SKILL.md").write_text("---\nname: 新的\ndescription: 說明: 含冒號\n---\n\n# 內容", "utf-8")
    (new / "參考" / "範例.md").write_text("範例文字", "utf-8")
    (tmp_path / "祕密.md").write_text("不能看", "utf-8")
    monkeypatch.setattr(web, "SKILLS", tmp_path / "skills")
    assert web.skill_list() == [{"id": "新技能", "name": "新的", "description": "說明: 含冒號"}]
    status, _, body = client.get("/api/skill?" + urlencode({"id": "新技能"}))
    assert status == 200
    assert json.loads(body)["files"] == [{"title": "技能全文", "text": "# 內容"}, {"title": "範例", "text": "範例文字"}]
    for bad in ("..", "../..", "", "沒有"):
        assert client.get("/api/skill?" + urlencode({"id": bad}))[0] == 404
    assert client.get("/api/skill?" + urlencode({"id": "新技能"}), token=False)[0] == 403


def test_forms_listed_from_folder(client, monkeypatch, tmp_path):
    """表件格式：一個資料夾一份表件，沒寫說明也能用；只能打開清單裡的。"""
    base = tmp_path / "表件格式"
    for name in ("甲表", "乙表"):
        (base / name).mkdir(parents=True)
        (base / name / "空白.docx").write_bytes(b"x")
    (base / "乙表" / "~$空白.docx").write_bytes(b"x")
    (base / "乙表" / "表件.json").write_text(json.dumps({"name": "乙", "note": "說明", "skill": "../不存在"}), "utf-8")
    opened = []
    monkeypatch.setattr(web, "FORMS", base)
    monkeypatch.setattr(web.os, "startfile", opened.append, raising=False)
    status, _, body = client.get("/api/forms")
    forms = {f["id"]: f for f in json.loads(body)["forms"]}
    assert status == 200 and set(forms) == {"甲表", "乙表"}
    assert (forms["甲表"]["name"], forms["甲表"]["skill"]) == ("甲表", "成果評鑑")
    assert (forms["乙表"]["name"], forms["乙表"]["skill"], forms["乙表"]["files"]) == ("乙", "成果評鑑", ["空白.docx"])
    web._open_forms(None, {"id": "甲表"})
    assert opened == [base / "甲表"]
    with pytest.raises(web.HttpError):
        web._open_forms(None, {"id": "../.."})
    assert client.get("/api/forms", token=False)[0] == 403


def test_form_added_from_page(client, monkeypatch, tmp_path):
    """新增表件：選的檔案複製進來，不覆蓋、跳不出資料夾。"""
    base = tmp_path / "表件格式"
    monkeypatch.setattr(web, "FORMS", base)
    add = lambda data=b"x", **q: client.post("/api/form_file?" + urlencode(q), data)  # noqa: E731
    assert add(name="觀課表", filename="甲.docx", new="1") == (200, {"id": "觀課表"})
    assert add(name="觀課表", filename="乙.pdf")[0] == 200
    assert web.form_list()[0]["files"] == ["乙.pdf", "甲.docx"]
    assert add(b"y", name="觀課表", filename="丙.docx", new="1")[0] == 409
    assert add(b"y", name="觀課表", filename="甲.docx")[0] == 409
    assert (base / "觀課表" / "甲.docx").read_bytes() == b"x"
    assert add(name="觀課表", filename="壞.exe")[0] == 400
    assert add(name=" ..", filename="甲.docx", new="1")[0] == 400
    assert add(b"", name="空", filename="甲.docx", new="1")[0] == 400
    assert add(name="../外面", filename="../甲.docx", new="1")[0] == 200
    assert not (tmp_path / "外面").exists()
    assert not list(tmp_path.glob("*.docx")) and not list(base.glob("*.docx"))
