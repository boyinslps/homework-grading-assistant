"""來源讀取：全部用假的 HTTP 回應、假金鑰、虛構姓名。"""
import json
import subprocess
import sys
import traceback
import urllib.error
from io import BytesIO
from urllib.parse import parse_qs, urlparse

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from assessor import api, sources, store
from assessor.common import AssessorError

from conftest import NAME, OTHER, ROOT

TOKEN = "假權杖-SECRET-TOKEN"
PRIVATE = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PEM = PRIVATE.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption()).decode()


class Response(BytesIO):
    """每次只吐 5 個位元組，中文一定會被切在中間。"""
    status = 200

    def read(self, n=-1):
        return super().read(5)


def fv(v):
    if v is None:
        return {"nullValue": None}
    if isinstance(v, bool):
        return {"booleanValue": v}
    if isinstance(v, int):
        return {"integerValue": str(v)}
    if isinstance(v, dict):
        return {"mapValue": {"fields": {k: fv(x) for k, x in v.items()}}}
    if isinstance(v, list):
        return {"arrayValue": {"values": [fv(x) for x in v]}}
    return {"stringValue": v}


def document(path, data):
    return {"name": "projects/p/databases/(default)/documents/" + path, "fields": {k: fv(v) for k, v in data.items()}}


def submission(seat, final=True, **answers):
    base = {"sel": "C ‧ 繪畫比賽投票（LINE 訊息）", "url": "https://www.mygopen.com/x.html", "tool": "使用的工具：以圖搜圖",
            "desc": "章魚有三顆心臟的訊息", "res": None}
    base.update(answers)
    return document("submissions/w__6-20-%s" % seat, {
        "worksheetId": "g5-L05-fri", "grade": 6, "className": 20, "studentId": int(seat), "answers": base,
        "qtexts": {"desc": "原始內容描述"}, "parts": {"sel": "C"}, "checkpoint": {"final": final},
        "submittedAt": "2026-12-01T00:00:00Z"})


class World:
    def __init__(self):
        self.calls, self.down, self.fail = [], False, None
        self.students = [("40", NAME), ("41", OTHER), ("42", "陳假想")]
        self.subs = [submission("40"), submission("41", final=False), submission("7")]
        self.classroom = {"ok": True, "submissions": [
            {"userId": "u1", "state": "TURNED_IN", "docs": [{"id": "d1", "text": "我的標題\n查核結果是錯誤"}]},
            {"userId": "u2", "state": "CREATED", "docs": [{"id": "d2", "text": "草稿內容"}]},
            {"userId": "u3", "state": "TURNED_IN", "docs": [{"id": "d3", "text": "不認識"}]},
            {"userId": "u4", "state": "TURNED_IN", "docs": []}]}
        self.names = {"u1": NAME, "u2": " ".join(OTHER), "u3": "查無此人", "u4": "陳假想"}

    def open(self, request, timeout):
        url = urlparse(request.full_url)
        query = parse_qs(url.query)
        body = request.data.decode() if request.data else ""
        self.calls.append((request.get_method(), request.full_url, body, dict(request.headers)))
        if self.down:
            raise urllib.error.URLError("refused")
        if self.fail and self.fail in request.full_url:
            raise urllib.error.HTTPError(request.full_url, 401, "no", {}, BytesIO(("伺服器原文 " + TOKEN).encode()))
        return Response(json.dumps(self.route(url, query, body), ensure_ascii=False).encode("utf-8"))

    def route(self, url, query, body):
        path = url.path
        if url.netloc == "oauth2.googleapis.com":
            return {"access_token": TOKEN}
        if path.endswith("/documents/courses"):
            return {"documents": [document("courses/g6-c20", {}), document("courses/teacher-x", {})]}
        if path.endswith("/g6-c20/students"):
            index = int(query.get("pageToken", ["0"])[0])  # 一頁一人
            page = {"documents": [document("courses/g6-c20/students/s%d" % index, {
                "name": self.students[index][1], "seatNo": int(self.students[index][0])})]}
            if index + 1 < len(self.students):
                page["nextPageToken"] = str(index + 1)
            return page
        if path.endswith(":runQuery"):
            return [{"document": s} for s in self.subs] + [{"readTime": "x"}]
        if path == "/api/google/courses":
            return {"ok": True, "courses": [{"id": "c1", "name": "資訊", "section": "虛構班"}]}
        if path == "/api/classroom/coursework":
            return {"ok": True, "courseWork": [{"id": "w1", "title": "查證文件"}]}
        if path == "/api/classroom/students":
            return {"ok": True, "students": [{"userId": k, "name": v} for k, v in self.names.items()]}
        if path == "/api/classroom/doc-texts":
            return self.classroom
        raise AssertionError(path)


@pytest.fixture
def world(tmp_path, monkeypatch):
    key = tmp_path / "假金鑰.json"
    key.write_text(json.dumps({"client_email": "bot@example.test", "private_key": PEM}), "utf-8")
    monkeypatch.setenv(sources.KEY_ENV, str(key))
    monkeypatch.setattr(sources, "CONFIG_PATH", tmp_path / "沒有.json")
    w = World()
    monkeypatch.setattr(sources, "_open", w.open)
    return w


def test_classes_and_pagination(world):
    assert sources.firebase_classes() == [{"class_name": "620", "label": "6年20班"}]
    result = sources.fetch_firebase("g5-L05-fri", "620")
    assert [p["name"] for p in result["roster"]] == [NAME, OTHER, "陳假想"]


def test_query_is_limited_and_only_reads(world):
    sources.fetch_firebase("g5-L05-fri", "620")
    query = json.loads(next(b for m, u, b, _ in world.calls if u.endswith(":runQuery")))["structuredQuery"]
    got = {f["fieldFilter"]["field"]["fieldPath"]: list(f["fieldFilter"]["value"].values())[0]
           for f in query["where"]["compositeFilter"]["filters"]}
    assert got == {"worksheetId": "g5-L05-fri", "grade": "6", "className": "20"}
    for method, url, _, _ in world.calls:
        if "firestore" in url:
            assert method == "GET" or (method == "POST" and url.endswith(":runQuery"))


def test_jwt_is_signed_for_datastore(world):
    import base64
    sources.firebase_classes()
    jwt = parse_qs(world.calls[0][2])["assertion"][0]
    head, claim, sig = jwt.split(".")
    pad = lambda s: base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))
    PRIVATE.public_key().verify(pad(sig), (head + "." + claim).encode(), padding.PKCS1v15(),
                                __import__("cryptography").hazmat.primitives.hashes.SHA256())
    assert json.loads(pad(claim))["scope"].endswith("/auth/datastore")


def test_firebase_items_drafts_and_skipped(world):
    result = sources.fetch_firebase("g5-L05-fri", "620")
    first, second = result["items"]
    assert (first["class_name"], first["seat"], first["name"], first["source"]) == ("620", "40", NAME, "firebase")
    assert [a["qid"] for a in first["answers"]] == ["sel", "url", "tool", "desc", "res"]
    assert first["answers"][3]["answer"] == "章魚有三顆心臟的訊息" and first["answers"][3]["prompt"] == "原始內容描述"
    assert "note" not in first and second["note"] == "只有存檔"
    assert {(s["seat"], s["reason"]) for s in result["skipped"]} == {
        ("42", "沒有繳交"), ("7", "有繳交，但班級名單沒有這個座號")}


def test_firebase_items_import_and_draft_is_marked(world, monkeypatch):
    monkeypatch.delenv("ASSESSOR_RUBRICS")
    result = sources.fetch_firebase("g5-L05-fri", "620")
    b = api.create_batch("虛構班", "g5-l05-fri")
    api.import_roster(b, result["roster"])
    out = api.import_items(b, result["items"])
    assert any("只有存檔" in p for p in out[1]["problems"]) and not any("只有存檔" in p for p in out[0]["problems"])
    pkg = store.load_package(b, out[0]["code"])
    assert any(s["qid"] == "url" and "mygopen" in s["text"] for s in pkg["text"])
    assert "res" in pkg["qids"] and not any(s["qid"] == "res" for s in pkg["text"])


def test_classroom(world):
    assert sources.classroom_courses() == [{"id": "c1", "name": "資訊 虛構班"}]
    assert sources.classroom_coursework("c1") == [{"id": "w1", "title": "查證文件"}]
    result = sources.fetch_classroom("c1", "w1", "doc", "你的文件")
    assert [(i["seat"], i["source"], i.get("note")) for i in result["items"]] == [
        ("40", "classroom", None), ("41", "classroom", "只有存檔")]
    assert result["items"][0]["answers"][0] == {"qid": "doc", "prompt": "你的文件",
                                                "answer": ["我的標題\n查核結果是錯誤"]}
    reasons = [(s["seat"], s["reason"]) for s in result["skipped"]]
    assert ("", "名單對不到：查無此人") in reasons and ("42", "620 班：沒有附 Google 文件") in reasons
    assert len(result["roster"]) == 3


def test_classroom_same_name_is_not_guessed(world):
    world.students.append(("43", NAME))
    result = sources.fetch_classroom("c1", "w1", "doc", "文件", "620")
    assert [i["seat"] for i in result["items"]] == ["41"]
    assert any(s["reason"].startswith("同名") for s in result["skipped"])


def test_platform_down_or_unauthorized(world):
    world.down = True
    with pytest.raises(AssessorError, match="啟動評分平台"):
        sources.classroom_courses()
    world.down = False
    world.classroom = {"ok": False, "needReauth": True, "error": "x"}
    with pytest.raises(AssessorError, match="授權 Google"):
        sources.fetch_classroom("c1", "w1", "doc", "文件")


@pytest.mark.parametrize("fail", ["oauth2", "/students", ":runQuery"])
def test_secrets_never_leak(world, fail, tmp_path):
    ok = json.dumps(sources.fetch_firebase("g5-L05-fri", "620"), ensure_ascii=False)
    world.fail = fail
    with pytest.raises(AssessorError) as e:
        sources.fetch_firebase("g5-L05-fri", "620")
    blob = ok + "".join(traceback.format_exception(e.value))
    for secret in (TOKEN, "PRIVATE KEY", PEM.splitlines()[1], str(tmp_path), "假金鑰", "伺服器原文"):
        assert secret not in blob, secret


def test_bad_key_or_missing_config(world, tmp_path, monkeypatch):
    bad = tmp_path / "壞金鑰.json"
    bad.write_text(json.dumps({"client_email": "a", "private_key": "SECRET-NOT-PEM"}), "utf-8")
    for path in (str(bad), str(tmp_path / "不存在.json")):
        monkeypatch.setenv(sources.KEY_ENV, path)
        with pytest.raises(AssessorError) as e:
            sources.firebase_classes()
        blob = "".join(traceback.format_exception(e.value))
        assert "SECRET" not in blob and str(tmp_path) not in blob
    monkeypatch.delenv(sources.KEY_ENV)
    with pytest.raises(AssessorError, match="firebase_key_path"):
        sources.firebase_classes()


def test_mcp_process_never_imports_sources():
    script = ("import sys\nfrom assessor import mcp_server\n[mcp_server.build(r) for r in ('fetch','grade')]\n"
              "mcp_server.list_batches()\nprint([m for m in sys.modules if m.startswith('assessor.sources')])\n")
    out = subprocess.run([sys.executable, "-c", script], cwd=ROOT, capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"
