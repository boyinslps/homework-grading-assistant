"""安全下載（規格第 7 節）。網址不寫進任何檔案、日誌或錯誤訊息。"""
import http.client
import ipaddress
import re
import socket
import ssl
import tempfile
import time
import zipfile
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from . import adapters, ingest, store
from .adapters import _build
from .common import AssessorError, work_dir

# 允許下載的主機（完全相符，不含子網域）。要加主機改這裡。
ALLOWED_HOSTS = frozenset({"export-download.canva.com"})
MAX_BYTES = 500 * 1024 * 1024
MAX_REDIRECTS = 3
MAX_SECONDS = 900
MAX_UNZIPPED = 500 * 1024 * 1024
WRONG_FILE = "下載到的不是支援的檔案（要 MP4、PDF、PPTX、PNG、JPG 或多頁 PNG 的 zip）"


def sniff(path: Path) -> str | None:
    """看檔頭判斷格式，回傳副檔名；認不得回 None。不信任網址上的副檔名。"""
    with open(path, "rb") as f:
        head = f.read(12)
    if head[4:8] == b"ftyp":
        return ".mp4"
    if head.startswith(b"%PDF"):
        return ".pdf"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if head.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if head.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(path) as z:
                names = [n for n in z.namelist() if not n.endswith("/")]
        except (OSError, zipfile.BadZipFile):
            return None
        if "ppt/presentation.xml" in names:
            return ".pptx"
        if names and all(n.lower().endswith((".png", ".jpg", ".jpeg")) for n in names):
            return ".zip"
    return None


def _unzip_pages(path: Path, outdir: Path) -> list[Path]:
    """多頁 PNG 的 zip：依檔名裡的數字排序，改成固定檔名（不用 zip 裡的路徑）。"""
    outdir.mkdir()
    out, total = [], 0
    with zipfile.ZipFile(path) as z:
        items = sorted((i for i in z.infolist() if not i.is_dir()),
                       key=lambda i: [int(x) for x in re.findall(r"\d+", i.filename)])
        for n, info in enumerate(items[:_build.MAX_IMAGES + 1], 1):
            total += info.file_size
            if total > MAX_UNZIPPED:
                raise AssessorError("檔案超過大小上限")
            dest = outdir / ("p%03d%s" % (n, Path(info.filename).suffix.lower()))
            dest.write_bytes(z.read(info))
            out.append(dest)
    return out


SHORT_HOST = "canva.link"


def expand_short(url: str, resolver=None, opener=None) -> str | None:
    """canva.link 短網址換成 www.canva.com/design/… 的正式網址；其他網址原樣回傳；打不開回 None。
    只連 canva.link、只讀 Location、不跟著跳。"""
    url = str(url or "").strip()
    try:
        if urlsplit(url).hostname != SHORT_HOST:
            return url
        host, path = check_url(url, (SHORT_HOST,))
        resp = (opener or open_https)(host, public_ip(host, resolver), path)
        if resp.status not in (301, 302, 303, 307, 308):
            return None
        target = resp.getheader("Location") or ""
        to = urlsplit(target)
    except (AssessorError, OSError, ValueError, http.client.HTTPException):
        return None
    ok = to.scheme == "https" and to.netloc == "www.canva.com" and to.path.startswith("/design/")
    return target if ok else None


def check_url(url: str, hosts=None) -> tuple[str, str]:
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
    if host not in (ALLOWED_HOSTS if hosts is None else hosts):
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


def download(url: str, dest: Path, resolver=None, opener=None, hosts=None, check=True) -> int:
    """hosts：轉接器自己宣告的主機（預設只准 ALLOWED_HOSTS）；check：下載完要是認得的作品格式。"""
    opener = opener or open_https
    deadline = time.monotonic() + MAX_SECONDS
    try:
        for _ in range(MAX_REDIRECTS + 1):
            host, path = check_url(url, hosts)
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
            if check and not sniff(dest):
                raise AssessorError(WRONG_FILE)
            return size
        raise AssessorError("轉址太多次")
    except (OSError, http.client.HTTPException):
        dest.unlink(missing_ok=True)
        raise AssessorError("下載連線失敗") from None
    except AssessorError:
        dest.unlink(missing_ok=True)
        raise


def waiting_link(pkg: dict) -> bool:
    """這件作品是不是還在等人把連結的檔案取回來。"""
    source = pkg.get("source") or {}
    return bool(source.get("design_id") or pkg.get("kind") == "video") \
        and pkg.get("status") in ("pending", "unreadable") and pkg.get("frames_state") != "waiting"


def list_pending(batch: str) -> list[dict]:
    """[{code, platform, design_id, formats}]：formats 建議的在前。不含任何個資。"""
    kind = store.get_batch(batch).get("kind")
    out = []
    for code in store.codes(batch):
        pkg = store.load_package(batch, code)
        source = pkg.get("source") or {}
        if source.get("design_id") and waiting_link(pkg):
            out.append({"code": code, "platform": source.get("platform"), "design_id": source["design_id"],
                        "formats": adapters.suggested_formats(kind)})
    return out


def fetch_submit(batch: str, code: str, url: str) -> dict:
    d = work_dir(batch, code)
    if not waiting_link(store.load_package(batch, code)):
        raise AssessorError("這件作品目前不需要抓檔")
    with tempfile.TemporaryDirectory(dir=d) as tmp:
        tmp = Path(tmp)
        raw = tmp / "download.bin"
        download(url, raw)
        ext = sniff(raw)
        dest = tmp / ("download" + ext)
        raw.rename(dest)
        if ext == ".mp4":
            return ingest.ingest_video(batch, code, dest)
        files = _unzip_pages(dest, tmp / "pages") if ext == ".zip" else [dest]
        # 抓檔角色拿不到名單：先擋住，等本機遮完姓名才放行
        return _build.build(batch, code, files)
