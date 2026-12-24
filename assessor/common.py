"""共用：路徑設定、例外、代號格式、原子寫入、檔案鎖。"""
import json
import msvcrt
import os
import re
import shutil
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BATCH_RE = re.compile(r"B-[A-Z0-9]{6}")
CODE_RE = re.compile(r"W-[A-Z0-9]{6}")
FRAME_RE = re.compile(r"f\d{2}")


class AssessorError(Exception):
    """訊息可以原樣給 Agent 看：不可放姓名、座號、班級、檔名、路徑、網址或使用者輸入。"""


def find_ffmpeg() -> str | None:
    """環境變數 → PATH → 使用者資料夾的 tools\\ffmpeg；都沒有回傳 None。"""
    home = Path.home() / "tools" / "ffmpeg" / "bin" / "ffmpeg.exe"
    for p in (os.environ.get("ASSESSOR_FFMPEG"), shutil.which("ffmpeg"), str(home)):
        if p and Path(p).is_file():
            return p
    return None


def data_root() -> Path:
    return Path(os.environ.get("ASSESSOR_DATA") or ROOT / "data")


def rubrics_dir() -> Path:
    return Path(os.environ.get("ASSESSOR_RUBRICS") or ROOT / "rubrics")


def batch_dir(batch: str) -> Path:
    if not isinstance(batch, str) or not BATCH_RE.fullmatch(batch):
        raise AssessorError("批次代號格式不對")
    d = data_root() / batch
    if not (d / "batch.json").is_file():
        raise AssessorError("找不到這個批次")
    return d


def work_dir(batch: str, code: str, must_exist: bool = True) -> Path:
    b = batch_dir(batch)
    if not isinstance(code, str) or not CODE_RE.fullmatch(code):
        raise AssessorError("作品代號格式不對")
    d = b / "works" / code
    if must_exist and not (d / "package.json").is_file():
        raise AssessorError("找不到這件作品")
    return d


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def _replace(src, dst):
    for i in range(50):
        try:
            os.replace(src, dst)
            return
        except PermissionError:  # Windows：有人正在讀目標檔
            if i == 49:
                raise
            time.sleep(0.05)


def write_bytes(path: Path, data: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        _replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def write_json(path: Path, obj):
    write_bytes(path, json.dumps(obj, ensure_ascii=False, indent=1).encode("utf-8"))


def read_json(path: Path, default=None):
    for i in range(50):
        try:
            return json.loads(path.read_text("utf-8"))
        except FileNotFoundError:
            return default
        except PermissionError:
            if i == 49:
                raise
            time.sleep(0.05)


@contextmanager
def try_lock(path: Path, wait: float = 0.0):
    """拿得到鎖給 True，別的程序拿著給 False（最多等 wait 秒）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a+b") as f:
        end, got = time.monotonic() + wait, False
        while not got:
            f.seek(0)
            try:
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                got = True
            except OSError:
                if time.monotonic() >= end:
                    break
                time.sleep(0.05)
        try:
            yield got
        finally:
            if got:
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


def is_locked(path: Path) -> bool:
    with try_lock(path) as got:
        return not got


@contextmanager
def locked(path: Path, timeout: float = 120.0):
    """跨程序鎖（程序死掉時 Windows 會自動釋放）。同一執行緒不可重複取同一把鎖。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a+b") as f:
        end = time.monotonic() + timeout
        while True:
            f.seek(0)
            try:
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError:
                if time.monotonic() > end:
                    raise AssessorError("資料忙碌中，請稍後再試")
                time.sleep(0.05)
        try:
            yield
        finally:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
