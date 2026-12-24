"""作業來源讀取（Firebase、Classroom）。只給老師的本機頁面用，MCP 程序不可 import。

回傳含真實姓名座號。Firebase 只讀：本模組只有「列出文件」與「runQuery 查詢」兩種請求。
錯誤訊息一律是固定句子，不放金鑰、權杖、路徑或伺服器原文。
"""
import base64
import json
import os
import re
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from .common import ROOT, AssessorError

PROJECT = os.environ.get("ASSESSOR_FIREBASE_PROJECT") or "pcclass-94300"   # 預設是作者的學習單資料庫
DOCS_URL = "https://firestore.googleapis.com/v1/projects/%s/databases/(default)/documents" % PROJECT
TOKEN_URL = "https://oauth2.googleapis.com/token"
SCOPE = "https://www.googleapis.com/auth/datastore"
PLATFORM = "http://127.0.0.1:8780"
CONFIG_PATH = ROOT / "config.json"
KEY_ENV = "ASSESSOR_FIREBASE_KEY"
DRAFT_ONLY = "只有存檔"
QID_ORDER = ("sel", "url", "tool", "desc", "res", "fact", "why", "risk")
PROMPTS = {"sel": "學生選的訊息", "url": "學生貼的查核網址"}
_COURSE = re.compile(r"g([1-9])-c(\d{1,2})")


# ---------- HTTP ----------

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # 不讓帶權杖的請求被轉走
        return None


def _open(request, timeout):
    handlers = [_NoRedirect]
    if request.full_url.startswith((PLATFORM, "http://127.0.0.1")):
        handlers.append(urllib.request.ProxyHandler({}))
    return urllib.request.build_opener(*handlers).open(request, timeout=timeout)


def _read_all(response) -> bytes:
    """收齊全部位元組才解碼，避免中文在分段處被切斷。"""
    chunks = []
    while True:
        chunk = response.read(65536)
        if not chunk:
            return b"".join(chunks)
        chunks.append(chunk)


def _http(method, url, headers=None, body=None, timeout=60):
    """回傳 (狀態碼, JSON 或 None)。連不上時丟 OSError。"""
    request = urllib.request.Request(url, data=body, headers=headers or {}, method=method)
    try:
        with _open(request, timeout) as response:
            status, raw = response.status, _read_all(response)
    except urllib.error.HTTPError as e:
        status, raw = e.code, _read_all(e) if e.fp else b""
    try:
        return status, json.loads(raw.decode("utf-8"))
    except ValueError:
        return status, None


# ---------- Firebase ----------

def _config_path() -> Path:
    return Path(os.environ["ASSESSOR_CONFIG"]) if os.environ.get("ASSESSOR_CONFIG") else CONFIG_PATH


def _key() -> dict:
    path = os.environ.get(KEY_ENV)
    if not path:
        try:
            path = json.loads(_config_path().read_text("utf-8-sig")).get("firebase_key_path")
        except (OSError, ValueError, AttributeError):
            path = None
    if not path:
        raise AssessorError("還沒設定 Firebase 金鑰位置（config.json 的 firebase_key_path）")
    try:
        with open(path, "rb") as f:
            key = json.loads(f.read().decode("utf-8-sig"))
        if not key["client_email"] or not key["private_key"]:
            raise ValueError
    except Exception:  # noqa: BLE001  原始錯誤含路徑或金鑰內容
        raise AssessorError("讀不到 Firebase 金鑰檔，請檢查 config.json 的路徑") from None
    return key


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _jwt(key: dict) -> str:
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding

    now = int(time.time())
    head = {"alg": "RS256", "typ": "JWT"}
    claim = {"iss": key["client_email"], "scope": SCOPE, "aud": TOKEN_URL, "iat": now, "exp": now + 3000}
    signing = ".".join(_b64(json.dumps(x).encode("utf-8")) for x in (head, claim))
    try:
        private = serialization.load_pem_private_key(key["private_key"].encode("ascii"), password=None)
        signature = private.sign(signing.encode("ascii"), padding.PKCS1v15(), hashes.SHA256())
    except Exception:  # noqa: BLE001
        raise AssessorError("Firebase 金鑰格式不對，無法簽章") from None
    return signing + "." + _b64(signature)


def _token() -> str:
    body = urllib.parse.urlencode({"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                                   "assertion": _jwt(_key())}).encode("ascii")
    try:
        status, data = _http("POST", TOKEN_URL, {"Content-Type": "application/x-www-form-urlencoded"}, body)
    except OSError:
        raise AssessorError("連不上 Google，請檢查網路") from None
    token = data.get("access_token") if isinstance(data, dict) else None
    if status != 200 or not token:
        raise AssessorError("Google 不接受這把金鑰（換不到權杖），請確認金鑰有效、電腦時間正確")
    return token


def _request(token, method, url, payload=None):
    headers = {"Authorization": "Bearer " + token, "Content-Type": "application/json"}
    body = None if payload is None else json.dumps(payload).encode("utf-8")
    try:
        status, data = _http(method, url, headers, body)
    except OSError:
        raise AssessorError("連不上 Firebase，請檢查網路") from None
    if status != 200 or data is None:
        raise AssessorError("Firebase 讀取失敗（狀態 %d）" % status)
    return data


def _list(token, path, **params) -> list[dict]:
    docs, page = [], None
    while True:
        query = dict(params, pageSize=300, **({"pageToken": page} if page else {}))
        data = _request(token, "GET", "%s/%s?%s" % (DOCS_URL, path, urllib.parse.urlencode(query)))
        docs += data.get("documents") or []
        page = data.get("nextPageToken")
        if not page:
            return docs


def _value(v):
    if "mapValue" in v:
        return {k: _value(x) for k, x in (v["mapValue"].get("fields") or {}).items()}
    if "arrayValue" in v:
        return [_value(x) for x in v["arrayValue"].get("values") or []]
    if "integerValue" in v:
        return int(v["integerValue"])
    for key in ("stringValue", "booleanValue", "doubleValue", "timestampValue"):
        if key in v:
            return v[key]
    return None


def _fields(doc) -> dict:
    return {k: _value(v) for k, v in (doc.get("fields") or {}).items()}


def _seat(v) -> str:
    s = str(v if v is not None else "").strip()
    return str(int(s)) if s.isdigit() else s


def _class_parts(class_name) -> tuple[int, int]:
    m = re.fullmatch(r"([1-9])(\d{2})", str(class_name or ""))
    if not m or not int(m.group(2)):
        raise AssessorError("班級要寫成三位數，例如 503")
    return int(m.group(1)), int(m.group(2))


def _classes(token) -> list[dict]:
    out = []
    for doc in _list(token, "courses", showMissing="true"):
        m = _COURSE.fullmatch(doc["name"].rsplit("/", 1)[-1])
        if m:
            grade, cls = int(m.group(1)), int(m.group(2))
            out.append({"class_name": "%d%02d" % (grade, cls), "label": "%d年%d班" % (grade, cls)})
    return sorted(out, key=lambda c: c["class_name"])


def _roster(token, class_name) -> list[dict]:
    grade, cls = _class_parts(class_name)
    out = []
    for doc in _list(token, "courses/g%d-c%d/students" % (grade, cls)):
        f = _fields(doc)
        out.append({"class_name": str(class_name), "seat": _seat(f.get("seatNo")),
                    "name": str(f.get("name") or "").strip()})
    return sorted(out, key=lambda p: (len(p["seat"]), p["seat"]))


def firebase_classes() -> list[dict]:
    return _classes(_token())


def _answers(sub: dict) -> list[dict]:
    """buildPayload 的欄位：answers[qid]；題型分類在 openAnswers／scoreAnswers／experienceAnswers；parts.sel、parts.url。"""
    def part(key):
        v = sub.get(key)
        return v if isinstance(v, dict) else {}

    values = dict(part("answers"))
    for key in ("openAnswers", "scoreAnswers", "experienceAnswers", "bonusAnswers"):
        for qid, v in part(key).items():
            if isinstance(v, dict):
                v = v.get("given")
            if values.get(qid) in (None, ""):
                values[qid] = v
    for qid in ("sel", "url"):
        if values.get(qid) in (None, "") and part("parts").get(qid):
            values[qid] = part("parts")[qid]
    order = [q for q in QID_ORDER if q in values] + sorted(q for q in values if q not in QID_ORDER)
    texts = part("qtexts")
    return [{"qid": q, "prompt": texts.get(q) or PROMPTS.get(q, ""), "answer": values[q]} for q in order]


def fetch_firebase(worksheet_id: str, class_name: str) -> dict:
    """讀一個班的一份學習單。回傳 {items, skipped, roster}；roster 給呼叫端匯入名單，遮蔽才含沒交的同學。"""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,60}", str(worksheet_id or "")):
        raise AssessorError("作業代號格式不對")
    grade, cls = _class_parts(class_name)
    token = _token()
    roster = _roster(token, class_name)

    def equal(field, value):
        return {"fieldFilter": {"field": {"fieldPath": field}, "op": "EQUAL", "value": value}}

    rows = _request(token, "POST", DOCS_URL + ":runQuery", {"structuredQuery": {
        "from": [{"collectionId": "submissions"}],
        "where": {"compositeFilter": {"op": "AND", "filters": [
            equal("worksheetId", {"stringValue": worksheet_id}),
            equal("grade", {"integerValue": str(grade)}),
            equal("className", {"integerValue": str(cls)})]}}}})

    latest = {}
    for row in rows:
        doc = row.get("document")
        if not doc:
            continue
        sub = _fields(doc)
        sub["_id"] = doc["name"].rsplit("/", 1)[-1]
        seat = _seat(sub.get("studentId"))
        if seat not in latest or str(sub.get("submittedAt") or "") > str(latest[seat].get("submittedAt") or ""):
            latest[seat] = sub

    items, skipped, listed = [], [], set()
    for person in roster:
        seat = person["seat"]
        listed.add(seat)
        sub = latest.get(seat)
        if not person["name"]:
            skipped.append({"seat": seat, "reason": "名單沒有姓名，無法遮蔽"})
        elif sub is None:
            skipped.append({"seat": seat, "reason": "沒有繳交"})
        else:
            item = dict(person, source="firebase", source_id=sub["_id"], submitted_at=sub.get("submittedAt"),
                        answers=_answers(sub))
            checkpoint = sub.get("checkpoint")
            if isinstance(checkpoint, dict) and checkpoint.get("final") is False:
                item["note"] = DRAFT_ONLY
                item["answers"].append({"note": DRAFT_ONLY + "：學生還沒正式繳交"})
            items.append(item)
    skipped += [{"seat": s, "reason": "有繳交，但班級名單沒有這個座號"} for s in latest if s not in listed]
    return {"items": items, "skipped": skipped, "roster": roster}


# ---------- Classroom（經由評分平台本機服務） ----------

def _platform(path, payload=None, timeout=60) -> dict:
    body = None if payload is None else json.dumps(payload).encode("utf-8")
    try:
        status, data = _http("POST" if payload is not None else "GET", PLATFORM + path,
                             {"Content-Type": "application/json"}, body, timeout)
    except OSError:
        raise AssessorError("連不上評分平台。請先啟動評分平台（127.0.0.1:8780）再試一次") from None
    if not isinstance(data, dict):
        raise AssessorError("評分平台的回應讀不懂（狀態 %d）" % status)
    if status != 200 or not data.get("ok"):
        if data.get("needReauth") or "授權" in str(data.get("error")):
            raise AssessorError("評分平台還沒有 Google 授權。請到評分平台「設定」按「授權 Google」")
        raise AssessorError("評分平台讀取 Classroom 失敗，請在評分平台按「測試連線」檢查")
    return data


def classroom_courses() -> list[dict]:
    data = _platform("/api/google/courses")
    return [{"id": c["id"], "name": " ".join(x for x in (c.get("name"), c.get("section")) if x)}
            for c in data.get("courses") or []]


def classroom_coursework(course_id: str) -> list[dict]:
    data = _platform("/api/classroom/coursework?" + urllib.parse.urlencode({"courseId": course_id}))
    return [{"id": w["id"], "title": w.get("title", "")} for w in data.get("courseWork") or []]


def platform_submissions(course_id: str, coursework_id: str) -> list[dict]:
    """[{name, state, texts:[str], notes}]，經由評分平台讀 Google 文件。不需要 Firebase 金鑰。"""
    names = {s["userId"]: s.get("name", "") for s in _platform(
        "/api/classroom/students?" + urllib.parse.urlencode({"courseId": course_id})).get("students") or []}
    out = []
    for sub in _platform("/api/classroom/doc-texts",
                         {"courseId": course_id, "courseWorkId": coursework_id}, 600).get("submissions") or []:
        docs = sub.get("docs") or []
        texts = [str(d["text"]) for d in docs if "text" in d]
        notes = []
        if docs and len(texts) < len(docs):
            notes.append("有附件讀不到")
        if any(d.get("truncated") for d in docs):
            notes.append("文件太長，只讀到前面一段")
        out.append({"name": names.get(sub.get("userId")) or "", "state": sub.get("state"), "texts": texts,
                    "notes": notes})
    return out


def platform_get(path: str) -> dict | None:
    """讀評分平台的靜態 JSON；沒開就回 None。"""
    try:
        status, data = _http("GET", PLATFORM + path, timeout=3)
    except OSError:
        return None
    return data if status == 200 and isinstance(data, dict) else None


def firebase_worksheets() -> list[dict]:
    """[{id, title}]：worksheets 集合裡登記的學習單。"""
    return [{"id": d["name"].rsplit("/", 1)[-1], "title": str(_fields(d).get("title") or "")}
            for d in _list(_token(), "worksheets", showMissing="true")]


def _name_key(name) -> str:
    return re.sub(r"[\s_\-]+", "", unicodedata.normalize("NFKC", str(name or ""))).casefold()


def fetch_classroom(course_id: str, coursework_id: str, qid: str, prompt: str, class_name: str | None = None) -> dict:
    """讀一份作業的 Google 文件。用姓名比對 Firebase 班級名單（class_name 可限定班級），對不到不猜。"""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", str(qid or "")):
        raise AssessorError("題號格式不對")
    if not course_id or not coursework_id:
        raise AssessorError("要先選課程與作業")
    names = {s["userId"]: s.get("name", "") for s in _platform(
        "/api/classroom/students?" + urllib.parse.urlencode({"courseId": course_id})).get("students") or []}
    submissions = _platform("/api/classroom/doc-texts",
                            {"courseId": course_id, "courseWorkId": coursework_id}, 600).get("submissions") or []
    token = _token()
    classes = [class_name] if class_name else [c["class_name"] for c in _classes(token)]
    rosters = {c: _roster(token, c) for c in classes}
    by_name = {}
    for people in rosters.values():
        for p in people:
            if p["name"]:
                by_name.setdefault(_name_key(p["name"]), []).append(p)

    items, skipped, matched = [], [], {}
    for sub in submissions:
        shown = names.get(sub.get("userId")) or "（無姓名）"
        hits = by_name.get(_name_key(shown), [])
        if len(hits) != 1:
            why = "同名不只一人" if hits else "名單對不到"
            skipped.append({"seat": "", "reason": "%s：%s" % (why, shown)})
            continue
        matched.setdefault((hits[0]["class_name"], hits[0]["seat"]), []).append((hits[0], sub))

    for (cls, seat), found in matched.items():
        if len(found) > 1:
            skipped.append({"seat": seat, "reason": "%s 班：Classroom 有兩個帳號對到同一人" % cls})
            continue
        person, sub = found[0]
        docs = sub.get("docs") or []
        readable = [d for d in docs if "text" in d]
        if not readable:
            reason = "；".join(str(d.get("error", "")) for d in docs) or "沒有附 Google 文件"
            skipped.append({"seat": seat, "reason": "%s 班：%s" % (cls, reason)})
            continue
        answers = [{"qid": qid, "prompt": prompt, "answer": [d["text"] for d in readable]},
                   {"note": "文件裡的圖片沒有讀進來（只讀純文字）", "image_qid": qid}]
        if any(d.get("truncated") for d in readable):
            answers.append({"note": "文件太長，只讀到前面一段"})
        if len(readable) < len(docs):
            answers.append({"note": "有附件讀不到"})
        item = dict(person, source="classroom", source_id=",".join(str(d.get("id")) for d in readable),
                    submitted_at=None, answers=answers)
        if sub.get("state") not in ("TURNED_IN", "RETURNED"):
            item["note"] = DRAFT_ONLY
            answers.append({"note": DRAFT_ONLY + "：Classroom 還沒按繳交"})
        items.append(item)
    used = {i["class_name"] for i in items} | ({class_name} if class_name else set())
    return {"items": items, "skipped": skipped,
            "roster": [p for c in sorted(used) for p in rosters.get(c, [])]}
