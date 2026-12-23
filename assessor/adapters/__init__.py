"""作品轉接器（規格第 18 節）：不同作品只差在「怎麼變成看得懂的內容」。

在這個資料夾放一個模組、裡面定義 ADAPTER = Adapter(...)，就會自動登記；壞掉的只影響自己（見 broken()）。
轉接器只負責 read(paths, ctx) -> Content：不碰名單、不寫作品包、不認識學生。
段落與圖片編號、遮姓名、OCR、縮圖、張數上限、寫 package.json 都在共用的 _build.py。
檔名以 _ 開頭的模組和 check.py 不會被當成轉接器。
"""
import importlib
import os
import pkgutil
import re
import shutil
import time
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path

VIEWS = ("text", "pages", "video", "gallery")
# 共用程式一定會算的數據，任何種類的規準都能用
COMMON_METRICS = {"segments": "文字段數", "chars": "字數", "images": "圖片數", "page_count": "頁數", "duration": "影片秒數"}


_FILE_NAMES = {".docx": "Word 檔", ".doc": "Word 檔", ".pptx": "簡報檔", ".ppt": "簡報檔", ".odp": "簡報檔",
               ".pdf": "PDF", ".jpg": "圖片檔", ".jpeg": "圖片檔", ".png": "圖片檔", ".mp4": "影片檔", ".mov": "影片檔",
               ".txt": "文字檔", ".md": "文字檔"}


def broken_file(ext: str, password: bool = False) -> str:
    """打不開的檔案給老師看的一句話（不含檔名）。"""
    name = _FILE_NAMES.get(str(ext).lower(), "%s 檔" % ext)
    if name == "PDF":
        name = "PDF "
    return "%s有密碼，請學生拿掉密碼再交" % name if password else "%s壞掉了，請學生重交" % name


def locked_office_file(path) -> bool:
    """加了密碼的 docx／pptx 外層是舊式複合文件，不是 zip。"""
    with open(path, "rb") as f:
        return f.read(4) == b"\xd0\xcf\x11\xe0"


@dataclass
class Section:
    at: str = ""          # 這段是什麼（角色名、欄位名…），顯示用，可重複；段落編號 s01 由共用程式給
    text: str = ""
    page: int | None = None
    # 選填，給頁面畫成積木樣式：[{"indent": 0, "group": "events", "text": "當綠旗被點擊"}]，和 text 逐行對應。
    # group：events motion looks sound control sensing operators variables custom other；不是積木的行填 ""。
    rows: list | None = None
    inactive: bool = False    # 這段沒接上事件、不會執行


@dataclass
class Image:
    path: object = None   # Path（建議放在 ctx.tmp）或 bytes；任何 Pillow 打得開的格式
    label: str = ""
    page: int | None = None
    time: float | None = None
    lines: list | None = None   # 整頁畫面上原本有哪些字：[{"text", "quad": 四個角（佔寬高比例）或 None}]，塗姓名後交叉檢查用


@dataclass
class Content:
    sections: list = field(default_factory=list)
    images: list = field(default_factory=list)
    metrics: dict = field(default_factory=dict)    # 值：int、float、bool、str 或 None
    problems: list = field(default_factory=list)   # 看得懂的中文；不可含檔名、路徑
    video: Path | None = None                      # 只有影片用：清掉中繼資料的 mp4，要放在 ctx.tmp
    transcript: list | None = None


@dataclass(frozen=True)
class LinkRule:
    host: str             # 例如 "canva.com"（子網域也算）
    pattern: str          # 比對網址路徑的正規式，第 1 組是作品 ID
    platform: str = ""    # 空字串就用 host
    formats: tuple = ()   # 交給 Agent 取檔時：建議格式在前，其後是替代格式


@dataclass(frozen=True)
class Adapter:
    id: str               # 作品包與規準的 kind
    name: str             # 老師看的名稱
    extensions: tuple = ()
    links: tuple = ()
    metrics: dict = field(default_factory=dict)    # {數據鍵: 中文說明}
    view: str = "gallery"
    guide: str = ""
    read: object = None   # read(paths: list[Path], ctx: Context) -> Content
    fetch: object = None  # fetch(url: str, ctx: Context) -> list[Path]；None＝由 Agent 或老師提供檔案
    hosts: tuple = ()     # fetch 用 ctx.download 可以連的主機（完全相符）


class Context:
    """給 read 與 fetch 用：tmp 暫存資料夾、timeout 秒數、ffmpeg 位置（沒有是 None）。"""

    def __init__(self, tmp: Path, timeout: float = 600.0, hosts: tuple = ()):
        self.tmp, self.timeout, self.hosts = Path(tmp), timeout, tuple(hosts)
        self._end = time.monotonic() + timeout
        path = os.environ.get("ASSESSOR_FFMPEG") or r"C:\Users\Roki\tools\ffmpeg\bin\ffmpeg.exe"
        self.ffmpeg = path if Path(path).is_file() else shutil.which("ffmpeg")

    def remaining(self) -> float:
        return max(1.0, self._end - time.monotonic())

    def download(self, url: str, dest: Path) -> int:
        """安全下載（https、主機要在這個轉接器宣告的 hosts、不連內網、有大小上限）。失敗丟 AssessorError。"""
        from .. import fetch
        return fetch.download(url, Path(dest), hosts=self.hosts, check=False)


# ---------- 登記 ----------

_registry: dict | None = None
_broken: list = []


def reload():
    """重新掃描這個資料夾。"""
    global _registry
    found, broken_list = {}, []
    for info in sorted(pkgutil.iter_modules(__path__), key=lambda i: i.name):
        if info.name.startswith("_") or info.name == "check":
            continue
        try:
            module = importlib.import_module("%s.%s" % (__name__, info.name))
            adapter = getattr(module, "ADAPTER", None)
            if adapter is None:
                continue
            _validate(adapter, found)
            found[adapter.id] = adapter
        except Exception as e:  # noqa: BLE001  壞掉的轉接器只影響自己
            broken_list.append({"module": info.name, "error": "%s: %s" % (type(e).__name__, str(e)[:200])})
    _registry, _broken[:] = found, broken_list


def _validate(a: Adapter, found: dict):
    if not isinstance(a, Adapter):
        raise ValueError("ADAPTER 要是 Adapter")
    if not re.fullmatch(r"[a-z][a-z0-9_]{1,30}", a.id) or a.id in found or a.id == "any":
        raise ValueError("id 要是沒用過的小寫英數字")
    if a.view not in VIEWS or not callable(a.read):
        raise ValueError("view 或 read 不對")
    if any(not e.startswith(".") or e != e.lower() for e in a.extensions):
        raise ValueError("extensions 要寫成小寫的 .xxx")
    taken = {e for other in found.values() for e in other.extensions}
    if taken & set(a.extensions):
        raise ValueError("副檔名已被別的轉接器登記")


def registry() -> dict:
    """{id: Adapter}"""
    if _registry is None:
        reload()
    return _registry


available = registry


def broken() -> list[dict]:
    registry()
    return list(_broken)


def get(adapter_id: str) -> Adapter | None:
    return registry().get(adapter_id)


def extensions() -> tuple:
    return tuple(e for a in registry().values() for e in a.extensions)


def for_path(path) -> Adapter | None:
    ext = Path(path).suffix.lower()
    return next((a for a in registry().values() if ext in a.extensions), None)


def declared_metrics(kind: str | None = None) -> dict:
    """規準 auto 項目可用的數據。kind 是轉接器 id；None 或 any 回傳全部。"""
    out = dict(COMMON_METRICS)
    for a in registry().values():
        if kind in (None, "any", a.id):
            out.update(a.metrics)
    return out


def match_link(url: str, prefer: str | None = None):
    """回傳 (Adapter, LinkRule, 作品 ID) 或 None。多個轉接器認得同一網址時，優先 prefer，其次 pages。"""
    try:
        parts = urllib.parse.urlsplit(str(url or "").strip())
        host = (parts.hostname or "").lower()
    except ValueError:
        return None
    hits = []
    for a in registry().values():
        for rule in a.links:
            if host == rule.host or host.endswith("." + rule.host):
                m = re.search(rule.pattern, parts.path)
                if m:
                    hits.append((a, rule, m.group(1)))
    if not hits:
        return None
    return next((h for h in hits if h[0].id == prefer), next((h for h in hits if h[0].id == "pages"), hits[0]))


def suggested_formats(kind: str | None = None) -> list[str]:
    """連結作品請 Agent 匯出的格式：建議的在前。抓不出種類先試 PDF，影片作業先試 MP4。"""
    return ["mp4", "pdf"] if kind == "video" else ["pdf", "mp4", "pptx", "png"]
