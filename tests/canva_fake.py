"""假的 Canva：登入頁、檢視頁、下載面板。只跑在本機隨機埠。"""
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

MP4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64
PDF = b"%PDF-1.4\n%fake\n"

LOGIN = """<title>登入</title><button>登入</button><button>註冊</button>
<script>setTimeout(() => { %s }, 800)</script>"""
HOME = """<title>首頁</title><a href="#">首頁</a><button>建立設計</button>"""
OUT = """<title>Canva</title><button>登入</button><button>註冊</button><button>建立設計</button>"""
VIEW = """<title>%(title)s</title>
<button role="menuitem" onclick="d.hidden=false">檔案</button>
<div id="d" hidden><button role="menuitem" onclick="p.hidden=false">下載</button></div>
<div id="p" hidden>%(panel)s</div>"""
GO = """<button onclick="location.href='/file/%s'">下載</button>"""
PICKER = """<button id="t" aria-haspopup="listbox" onclick="o.hidden=false">PNG</button>
<div id="o" role="listbox" hidden>%s</div>
<button onclick="location.href='/file/'+(t.textContent.startsWith('PNG')?'png':t.dataset.f)">下載</button>"""


def option(label, ext):
    return ("<div role='option' onclick=\"t.textContent='%s';t.dataset.f='%s';o.hidden=true\">%s</div>"
            % (label, ext, label))


PANELS = {
    "mp4": GO % "mp4",
    "pdf": GO % "pdf",
    "format": PICKER % (option("JPG", "png") + option("MP4 影片", "mp4") + option("PDF 標準", "pdf")),
    "nomp4": PICKER % option("JPG", "png"),
    "wrong": GO % "png",
    "login": "<p>登入或註冊</p>",
}


class Fake:
    def __init__(self):
        self.seen = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                url = urlsplit(self.path)
                path = url.path
                fake.seen.append(path)
                headers, body = {"Content-Type": "text/html; charset=utf-8"}, ""
                if path == "/login":
                    body = LOGIN % {"ok": "location.href='/'", "close": "window.close()",
                                    "out": "location.href='/out'"}.get(url.query, "")
                elif path == "/":
                    body = HOME
                elif path == "/out":
                    body = OUT
                elif path.startswith("/file/"):
                    ext = path.rsplit("/", 1)[1]
                    body = {"mp4": MP4, "pdf": PDF}.get(ext, b"\x89PNG\r\n\x1a\n")
                    headers = {"Content-Type": "application/octet-stream",
                               "Content-Disposition": "attachment; filename=x." + ext}
                elif path.startswith("/design/"):
                    case = path.split("/")[2]
                    if case == "redirect":
                        self.send_response(302)
                        self.send_header("Location", "/login")
                        self.end_headers()
                        return
                    body = VIEW % {"title": "請稍候" if case == "blocked" else "作品",
                                   "panel": PANELS.get(case, PANELS["mp4"])}
                    if case == "broken":
                        body = "<title>壞掉</title>"
                raw = body if isinstance(body, bytes) else ("<!doctype html><meta charset=utf-8>" + body).encode()
                self.send_response(200)
                for key, value in headers.items():
                    self.send_header(key, value)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = "http://127.0.0.1:%d" % self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
