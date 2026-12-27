"""姓名遮蔽（文字）與影格 OCR 塗抹介面。只接收呼叫者給的名單，本身不讀對照表。"""
import atexit
import hashlib
import json
import os
import re
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .common import ROOT

NAME_MARK = "〔姓名〕"
COMPOUND = ("歐陽", "司馬", "上官", "諸葛", "司徒", "皇甫", "張簡", "范姜", "端木", "公孫", "夏侯", "令狐")
_GAP = r"[\s　​·•‧・]*"
_NUM = r"[0-9０-９一二三四五六七八九十]{1,3}"
_PATTERNS = [
    (re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+"), "〔信箱〕"),
    (re.compile(r"(https?://)?(docs|drive|sites)\.google\.com/\S+|(https?://)?(www\.)?canva\.(com|link)/\S+", re.I), "〔雲端連結〕"),
    (re.compile(rf"[一二三四五六1-6１-６]\s*年\s*{_NUM}\s*班(\s*{_NUM}\s*號)?"), "〔班級〕"),
    (re.compile(rf"{_NUM}\s*班\s*{_NUM}\s*號"), "〔班級〕"),
    (re.compile(rf"座號\s*[:：]?\s*{_NUM}(\s*號)?"), "〔座號〕"),
    (re.compile(r"(?<=姓名[:：])[ \t　]*[㐀-鿿]{2,4}"), "〔姓名〕"),
]


# 班級座號旁邊、單獨成行的名字：學生打錯字或名單沒有的名字，比對不到也要遮
_HAN_NAME = r"[㐀-鿿]{2,4}"
_NEAR_SEAT = [
    (re.compile(rf"((?:^|[\r\n])[ \t　]*〔(?:班級|座號)〕[ \t　]*[0-9０-９]{{0,2}}[ \t　]*)(?!同學){_HAN_NAME}(?=[ \t　]*(?:$|[\r\n]))"), rf"\1{NAME_MARK}"),
    (re.compile(rf"(^|[\r\n])([ \t　]*){_HAN_NAME}(?=[ \t　]*〔(?:班級|座號)〕[ \t　]*[0-9０-９]{{0,2}}[ \t　]*(?:$|[\r\n]))"),
     rf"\1\2{NAME_MARK}"),
]


def name_tokens(names) -> list[str]:
    """全名加上去姓的名（兩個字以上才換）；長的排前面。"""
    out = set()
    for raw in names:
        name = re.sub(r"\s+", " ", str(raw or "")).strip()
        if len(name) < 2:
            continue
        out.add(name)
        if re.fullmatch(r"[㐀-鿿豈-﫿\U00020000-\U0003ffff]+", name):
            given = name[2:] if len(name) >= 4 and name.startswith(COMPOUND) else name[1:]
            if len(given) >= 2:
                out.add(given)
        elif " " in name:
            out.update(p for p in name.split(" ") if len(p) >= 2)
    return sorted(out, key=len, reverse=True)


def mask(text: str, names, extra=()) -> str:
    """extra：其他要遮的字串（例如班級-座號）。重複套用結果相同。"""
    if not text:
        return text
    text = str(text)
    for pat, mark in _PATTERNS:
        text = pat.sub(mark, text)
    for token in sorted({e for e in extra if e and len(e) >= 3}, key=len, reverse=True):
        text = re.sub(re.escape(token), "〔班級〕", text)
    for token in name_tokens(names):
        chars = [re.escape(c) for c in token if not c.isspace()]
        pat = _GAP.join(chars)
        if token.isascii():
            pat = rf"(?<![A-Za-z]){pat}(?![A-Za-z])"
        text = re.sub(pat, NAME_MARK, text, flags=re.I)
    for pat, mark in _NEAR_SEAT:
        text = pat.sub(mark, text)
    return text


def ocr_python() -> Path:
    """OCR 環境的 python：先看環境變數，再看 安裝OCR.bat 建的 ocr-runtime，最後沿用評分平台的。"""
    given = os.environ.get("ASSESSOR_OCR_PYTHON")
    if given:
        return Path(given)
    own = ROOT / "ocr-runtime" / "Scripts" / "python.exe"
    if own.is_file():
        return own
    from . import connections   # 用到才載入，避免互相 import
    platform = connections.platform_dir()
    return platform / "ocr-runtime" / "python.exe" if platform else own


def ocr_available() -> bool:
    py = ocr_python()
    home = py.parent.parent if py.parent.name.lower() == "scripts" else py.parent
    models = home / "Lib" / "site-packages" / "rapidocr" / "models"
    # 模型不齊時 RapidOCR 會下載到那個資料夾；我們只唯讀使用，所以直接當作不可用。
    return py.is_file() and any(models.glob("*det*.onnx")) and any(models.glob("*rec*.onnx"))


# ---------- OCR 常駐子程序 ----------

class _Worker:
    """一個載好模型的 OCR 子程序；名單經 stdin 傳入，不出現在命令列，錯誤輸出一律丟掉。"""

    def __init__(self, python: str, threads: int):
        worker = Path(__file__).with_name("ocr_worker.py")
        self.python = python
        self.proc = subprocess.Popen([python, "-B", str(worker), str(threads)], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    def request(self, job: dict, timeout: float) -> dict | None:
        timer = threading.Timer(timeout, self.proc.kill)
        timer.start()
        try:
            self.proc.stdin.write((json.dumps(job) + "\n").encode("ascii"))
            self.proc.stdin.flush()
            return json.loads(self.proc.stdout.readline().decode("utf-8"))
        except (OSError, ValueError):
            return None
        finally:
            timer.cancel()

    def close(self):
        try:
            self.proc.stdin.close()
            self.proc.wait(10)
        except (OSError, subprocess.SubprocessError):
            self.proc.kill()


def _worker_count() -> int:
    return int(os.environ.get("ASSESSOR_OCR_WORKERS") or max(1, min(3, (os.cpu_count() or 2) // 2)))


_slots = threading.Semaphore(_worker_count())
_idle: list = []
_idle_lock = threading.Lock()
_done: dict = {}   # (原圖指紋, 名單) → 塗好的內容；一模一樣的頁面不重複辨識
last_boxes: dict = {}   # 輸出圖路徑 → 這張圖上塗掉的姓名框 [x0, y0, x1, y1]（佔寬高的比例）


def shutdown():
    """結束 OCR 子程序。"""
    with _idle_lock:
        workers, _idle[:] = list(_idle), []
        _done.clear()
    for w in workers:
        w.close()


atexit.register(shutdown)


def _one_image(src, dst, tokens, timeout) -> int | None:
    data = Path(src).read_bytes()
    key = (hashlib.sha256(data).digest(), tuple(tokens))
    if key in _done:
        out, hits, boxes = _done[key]
        Path(dst).write_bytes(out)
        last_boxes[str(dst)] = boxes
        return hits
    python = str(ocr_python())
    with _slots:
        with _idle_lock:
            worker = next((w for w in _idle if w.python == python and w.proc.poll() is None), None)
            if worker:
                _idle.remove(worker)
        try:
            worker = worker or _Worker(python, max(1, (os.cpu_count() or 2) // _worker_count()))
        except OSError:
            return None
        res = worker.request({"names": tokens, "images": [[str(src), str(dst)]]}, timeout)
        if not res or not res.get("ok") or not Path(dst).is_file():
            worker.proc.kill()
            return None
        with _idle_lock:
            _idle.append(worker)
    hits = int(res.get("hits", 0))
    boxes = last_boxes[str(dst)] = (res.get("boxes") or [[]])[0]
    if len(_done) < 200:
        _done[key] = (Path(dst).read_bytes(), hits, boxes)
    return hits


def redact_images(pairs, names, timeout: int = 600):
    """pairs=[(原圖, 輸出圖)]。成功回傳塗掉的區塊數；OCR 不可用或任一張失敗回傳 None。可由多個執行緒同時呼叫。"""
    tokens = name_tokens(names)
    if not tokens or not ocr_available():
        return None
    try:
        with ThreadPoolExecutor(_worker_count()) as pool:
            results = list(pool.map(lambda p: _one_image(p[0], p[1], tokens, timeout), pairs))
    except (OSError, RuntimeError):
        return None
    return None if None in results else sum(results)
