"""安全下載（規格第 7 節）。網址不寫進任何檔案、日誌或錯誤訊息。"""
import http.client
import ipaddress
import socket
import ssl
import tempfile
import time
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from . import ingest, store
from .common import AssessorError, work_dir

# 允許下載的主機（完全相符，不含子網域）。要加主機改這裡。
ALLOWED_HOSTS = frozenset({"export-download.canva.com"})
MAX_BYTES = 500 * 1024 * 1024
MAX_REDIRECTS = 3
MAX_SECONDS = 900


def check_url(url: str) -> tuple[str, str]:
    """回傳 (主機, 路徑含查詢)。"""
    try:
        u = urlsplit(url)
        port = u.port
    except (ValueError, TypeError, AttributeError):
        raise AssessorError("下載網址格式不對") from None
    if u.scheme != "https":
        raise AssessorError("只收 https 下載網址")
    if u.username is not None or u.password is not None or port not in (None, 443):
        raise AssessorError("下載網址不可帶帳號或其他連接埠")
    host = u.hostname or ""
    if host not in ALLOWED_HOSTS:
        raise AssessorError("下載主機不在允許清單")
    path = (u.path or "/") + ("?" + u.query if u.query else "")
    if any(ord(c) <= 32 or ord(c) > 126 for c in path):
        raise AssessorError("下載網址格式不對")
    return host, path


def resolve(host: str) -> list[str]:
    return [i[4][0] for i in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)]


def public_ip(host: str, resolver=None) -> str:
    try:
        addrs = (resolver or resolve)(host)
        ips = [ipaddress.ip_address(a.split("%")[0]) for a in addrs]
    except (OSError, ValueError):
        raise AssessorError("下載主機解析失敗") from None
    if not ips or any(not ip.is_global or ip.is_multicast or ip.is_reserved for ip in ips):
        raise AssessorError("下載主機指向內部網路，拒絕連線")
    return str(ips[0])


class _Pinned(http.client.HTTPSConnection):
    """連到已檢查過的位址，憑證仍比對主機名（避免解析後被換位址）。"""

    def __init__(self, host, ip):
        self._ip, self._ctx = ip, ssl.create_default_context()
        super().__init__(host, 443, timeout=60, context=self._ctx)

    def connect(self):
        sock = socket.create_connection((self._ip, 443), self.timeout)
        self.sock = self._ctx.wrap_socket(sock, server_hostname=self.host)


def open_https(host: str, ip: str, path: str):
    """回傳 http.client 回應（有 status、getheader、read）。"""
    conn = _Pinned(host, ip)
    conn.request("GET", path, headers={"User-Agent": "work-assessor", "Accept-Encoding": "identity"})
    return conn.getresponse()


def download(url: str, dest: Path, resolver=None, opener=None) -> int:
    opener = opener or open_https
    deadline = time.monotonic() + MAX_SECONDS
    try:
        for _ in range(MAX_REDIRECTS + 1):
            host, path = check_url(url)
            resp = opener(host, public_ip(host, resolver), path)
            if resp.status in (301, 302, 303, 307, 308):
                url = urljoin(url, resp.getheader("Location") or "")
                continue
            if resp.status != 200:
                raise AssessorError("下載失敗（HTTP %d），網址可能過期" % resp.status)
            length = resp.getheader("Content-Length")
            if length and length.isdigit() and int(length) > MAX_BYTES:
                raise AssessorError("檔案超過大小上限")
            size = 0
            with open(dest, "wb") as f:
                while chunk := resp.read(1 << 20):
                    size += len(chunk)
                    if size > MAX_BYTES or time.monotonic() > deadline:
                        raise AssessorError("檔案超過大小或時間上限")
                    f.write(chunk)
            if length and length.isdigit() and size != int(length):
                raise AssessorError("下載不完整")
            if not ingest.is_mp4(dest):
                raise AssessorError("下載到的不是 MP4 影片")
            return size
        raise AssessorError("轉址太多次")
    except (OSError, http.client.HTTPException):
        dest.unlink(missing_ok=True)
        raise AssessorError("下載連線失敗") from None
    except AssessorError:
        dest.unlink(missing_ok=True)
        raise


def fetch_submit(batch: str, code: str, url: str) -> dict:
    d = work_dir(batch, code)
    pkg = store.load_package(batch, code)
    if pkg["kind"] != "video" or pkg["status"] not in ("pending", "unreadable") or pkg.get("frames_state") == "waiting":
        raise AssessorError("這件作品目前不需要抓檔")
    with tempfile.TemporaryDirectory(dir=d) as tmp:
        dest = Path(tmp) / "download.mp4"
        download(url, dest)
        return ingest.ingest_video(batch, code, dest)
