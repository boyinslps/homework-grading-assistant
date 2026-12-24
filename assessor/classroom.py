"""用本機自己的 Google 授權讀 Classroom 與雲端硬碟（規格第 13 節）。全部唯讀。

回傳含真實姓名，只給本機的匯入程式用，MCP 程序不可 import。
"""
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import adapters, connections, sources
from .common import AssessorError

API = "https://classroom.googleapis.com/v1"
DRIVE = "https://www.googleapis.com/drive/v3"
MAX_BYTES = 500 * 1024 * 1024
GOOGLE_DOC = "application/vnd.google-apps.document"
EXPORT_PDF = ("application/vnd.google-apps.presentation", "application/vnd.google-apps.drawing")


def _get(url: str) -> dict:
    try:
        status, data = sources._http("GET", url, {"Authorization": "Bearer " + connections.access_token()})
    except OSError:
        raise AssessorError("連不上 Google，請檢查網路") from None
    if status != 200 or not isinstance(data, dict):
        if status in (401, 403):
            where = "到評分平台重新授權" if connections.google_borrowed() else "到設定重新按「連接 Google」"
            raise AssessorError("Google 不讓讀（授權不足或過期），請" + where)
        raise AssessorError("讀取 Google Classroom 失敗（狀態 %d）" % status)
    return data


def _paged(url: str, key: str, **params) -> list:
    out, token = [], None
    while True:
        query = dict(params, **({"pageToken": token} if token else {}))
        data = _get(url + "?" + urllib.parse.urlencode(query))
        out += data.get(key) or []
        token = data.get("nextPageToken")
        if not token:
            return out


def _id(value) -> str:
    return urllib.parse.quote(str(value), safe="")


def courses() -> list[dict]:
    rows = _paged(API + "/courses", "courses", courseStates="ACTIVE", teacherId="me", pageSize=100)
    return [{"id": c["id"], "name": " ".join(x for x in (c.get("name"), c.get("section")) if x)} for c in rows]


def coursework(course_id: str) -> list[dict]:
    rows = _paged(API + "/courses/%s/courseWork" % _id(course_id), "courseWork", pageSize=100)
    return [{"id": w["id"], "title": w.get("title", ""), "updated": w.get("updateTime")} for w in rows]


def students(course_id: str) -> dict:
    """{userId: 顯示姓名}"""
    rows = _paged(API + "/courses/%s/students" % _id(course_id), "students", pageSize=100)
    return {s["userId"]: ((s.get("profile") or {}).get("name") or {}).get("fullName", "") for s in rows}


def submissions(course_id: str, coursework_id: str) -> list[dict]:
    """[{user, state, updated, files:[{id,title}], links:[網址], texts:[簡答文字]}]"""
    url = API + "/courses/%s/courseWork/%s/studentSubmissions" % (_id(course_id), _id(coursework_id))
    out = []
    for s in _paged(url, "studentSubmissions", pageSize=100):
        files, links, texts = [], [], []
        for a in (s.get("assignmentSubmission") or {}).get("attachments") or []:
            if a.get("driveFile"):
                files.append({"id": a["driveFile"].get("id"), "title": a["driveFile"].get("title", "")})
            elif a.get("link"):
                links.append(a["link"].get("url", ""))
            elif a.get("youTubeVideo"):
                links.append(a["youTubeVideo"].get("alternateLink", ""))
        answer = (s.get("shortAnswerSubmission") or {}).get("answer")
        if answer:
            texts.append(answer)
        out.append({"user": s.get("userId"), "state": s.get("state"), "updated": s.get("updateTime"),
                    "files": files, "links": links, "texts": texts})
    return out


def file_info(file_id: str) -> dict:
    return _get(DRIVE + "/files/%s?%s" % (_id(file_id), urllib.parse.urlencode(
        {"fields": "id,name,mimeType,modifiedTime,size,md5Checksum", "supportsAllDrives": "true"})))


def _save(url: str, dest: Path):
    request = urllib.request.Request(url, headers={"Authorization": "Bearer " + connections.access_token()})
    deadline, size = time.monotonic() + 600, 0
    try:
        with sources._open(request, 120) as response, open(dest, "wb") as f:
            while chunk := response.read(1 << 20):
                size += len(chunk)
                if size > MAX_BYTES or time.monotonic() > deadline:
                    raise AssessorError("雲端硬碟的檔案太大")
                f.write(chunk)
    except (OSError, urllib.error.URLError):
        raise AssessorError("雲端硬碟的檔案下載失敗（可能沒有權限）") from None


def download(info: dict, outdir: Path, stem: str):
    """回傳 (檔案路徑|None, 文字|None, 問題|None)。檔名一律用 stem，不沿用學生取的名字。"""
    mime, fid = info.get("mimeType", ""), _id(info["id"])
    if mime == GOOGLE_DOC:
        dest = outdir / (stem + ".export")
        _save(DRIVE + "/files/%s/export?mimeType=text%%2Fplain" % fid, dest)
        text = dest.read_bytes().decode("utf-8-sig", "replace")
        # 文字之外另匯出 PDF，才看得到圖片和版面（有路徑又有文字＝路徑只拿來看畫面）
        pdf = outdir / (stem + ".pdf")
        try:
            _save(DRIVE + "/files/%s/export?mimeType=application%%2Fpdf" % fid, pdf)
            with open(pdf, "rb") as f:
                if f.read(4) != b"%PDF":
                    raise AssessorError("不是 PDF")
        except AssessorError:
            pdf.unlink(missing_ok=True)
            return None, text, "有 Google 文件匯出不了版面，只讀文字（圖片和版面沒有看）"
        return pdf, text, None
    if mime in EXPORT_PDF:
        dest = outdir / (stem + ".pdf")
        _save(DRIVE + "/files/%s/export?mimeType=application%%2Fpdf" % fid, dest)
        return dest, None, None
    if mime.startswith("application/vnd.google-apps."):
        return None, None, "有 Google 表單、試算表之類的附件讀不了"
    ext = Path(info.get("name") or "").suffix.lower()
    if not adapters.for_path("x" + ext):
        from .adapters._build import format_problem
        return None, None, format_problem("x" + ext)
    if int(info.get("size") or 0) > MAX_BYTES:
        return None, None, "雲端硬碟的檔案太大"
    dest = outdir / (stem + ext)
    _save(DRIVE + "/files/%s?alt=media&supportsAllDrives=true" % fid, dest)
    return dest, None, None
