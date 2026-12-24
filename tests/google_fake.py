"""假的 Google（授權、Classroom、雲端硬碟）與假的評分平台，跑在本機隨機埠。"""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from urllib.parse import parse_qs, urlparse

import docx

from conftest import NAME, OTHER

SECRET, REFRESH = "假密鑰-SECRET", "假更新權杖-REFRESH"


def docx_bytes(*lines) -> bytes:
    d = docx.Document()
    for line in lines:
        d.add_paragraph(line)
    out = BytesIO()
    d.save(out)
    return out.getvalue()


class Fake:
    def __init__(self):
        self.posts, self.access, self.downloads = [], 0, []
        self.modified = "2026-12-01T00:00:00Z"
        self.files = {
            "doc1": {"mimeType": "application/vnd.google-apps.document", "name": NAME + " 的文件",
                     "text": "姓名：%s\r\n章魚有三顆心臟。" % NAME},
            "up1": {"mimeType": "application/octet-stream", "name": NAME + ".docx",
                    "data": docx_bytes("上傳的 Word 檔，作者是" + NAME)},
        }
        self.students = {"u1": "62040" + NAME, "u2": OTHER, "u3": "陳假想"}
        self.subs = [
            {"userId": "u1", "state": "TURNED_IN", "assignmentSubmission": {"attachments": [
                {"driveFile": {"id": "doc1"}}, {"driveFile": {"id": "up1"}}]}},
            {"userId": "u2", "state": "CREATED", "assignmentSubmission": {"attachments": [
                {"link": {"url": "https://www.canva.com/design/DAFake12345/view"}}]}},
            {"userId": "u3", "state": "CREATED", "assignmentSubmission": {}},
        ]
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _send(self, body, status=200):
                raw = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                u = urlparse(self.path)
                self._send(*fake.get(u.path, parse_qs(u.query), self.headers))

            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode("utf-8")
                self._send(*fake.post(urlparse(self.path).path, body))

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = "http://127.0.0.1:%d" % self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def post(self, path, body):
        if path == "/api/classroom/doc-texts":
            return {"ok": True, "submissions": [{"userId": "u1", "state": "TURNED_IN",
                                                 "docs": [{"id": "d", "text": "平台讀到的內容，" + NAME}]}]}, 200
        form = {k: v[0] for k, v in parse_qs(body).items()}
        self.posts.append((path, form))
        if path == "/token":
            self.access += 1
            return {"access_token": "fake-access-%d" % self.access, "refresh_token": REFRESH, "expires_in": 3600}, 200
        return {}, 200

    def get(self, path, query, headers):
        if path.startswith("/api/"):
            return self.platform(path)
        if not (headers.get("Authorization") or "").startswith("Bearer "):
            return {}, 401
        if path == "/about":
            return {"user": {"emailAddress": "teacher.fake@school.example"}}, 200
        if path == "/v1/courses":
            return {"courses": [{"id": "c1", "name": "六年20班", "section": "資訊"}]}, 200
        if path == "/v1/courses/c1/courseWork":
            return {"courseWork": [{"id": "w1", "title": "查證文件一", "updateTime": "2026-12-01T00:00:00Z"}]}, 200
        if path == "/v1/courses/c1/students":
            return {"students": [{"userId": k, "profile": {"name": {"fullName": v}}}
                                 for k, v in self.students.items()]}, 200
        if path == "/v1/courses/c1/courseWork/w1/studentSubmissions":
            return {"studentSubmissions": self.subs}, 200
        fid = path.split("/")[2] if path.startswith("/files/") else None
        info = self.files.get(fid)
        if not info:
            return {}, 404
        if path.endswith("/export"):
            if query.get("mimeType") == ["application/pdf"] and info["mimeType"].endswith(".document"):
                return (info["pdf"], 200) if "pdf" in info else ({}, 403)
            self.downloads.append(fid)
            return b"\xef\xbb\xbf" + info["text"].encode("utf-8"), 200
        if query.get("alt") == ["media"]:
            self.downloads.append(fid)
            return info["data"], 200
        return {"id": fid, "name": info["name"], "mimeType": info["mimeType"], "modifiedTime": self.modified}, 200

    def platform(self, path):
        if path == "/api/settings":
            return {"google_client_id": "x"}, 200
        if path == "/api/google/courses":
            return {"ok": True, "courses": [{"id": "c1", "name": "六年20班"}]}, 200
        if path == "/api/classroom/coursework":
            return {"ok": True, "courseWork": [{"id": "w1", "title": "查證文件一"}]}, 200
        if path == "/api/classroom/students":
            return {"ok": True, "students": [{"userId": k, "name": v} for k, v in self.students.items()]}, 200
        return {}, 404
