"""用本機 Office 轉檔（常駐子程序，整批共用一個 Office，每件有逾時）。沒有 Office 時試 LibreOffice。

老師可能正開著簡報或文件：
- Word 用 DispatchEx 開自己的執行個體，整批做完關掉自己那個。
- PowerPoint 只有一個執行個體：本來就開著時只關我們開的那份簡報，不關程式、設定用完改回原值。
檔案一律唯讀、不顯示視窗、停用巨集。
"""
import atexit
import ctypes
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from ..common import data_root

ROOT = Path(__file__).resolve().parents[2]
SLIDE_WIDTH = 1280
IMAGES = {"slides": "POWERPNT.EXE", "word": "WINWORD.EXE"}


def enabled() -> bool:
    return os.environ.get("ASSESSOR_NO_OFFICE") != "1"


def _processes(image: str) -> set:
    """由自動化啟動的行程（命令列帶 -Embedding／/automation）的 PID。老師自己開的不在內。"""
    import win32com.client
    found = set()
    for p in win32com.client.GetObject("winmgmts:").ExecQuery(
            "SELECT ProcessId, CommandLine FROM Win32_Process WHERE Name='%s'" % image):
        line = str(p.CommandLine or "").lower()
        if "embedding" in line or "/automation" in line:
            found.add(int(p.ProcessId))
    return found


# ---------- 我們開的 Office：記下來，沒關到的下次清掉 ----------
# Office 由系統服務啟動、不在我們的程序樹內，整棵程序被強制停止時會留下。
# 子程序開 Office 時記一個小檔（data/office_run/），正常關掉就刪；
# 之後只在「記錄的主人已經不在、PID 與啟動時間相符、是自動化開的、沒有可見視窗」時才關，其他一律不碰。

def _records() -> Path:
    return data_root() / "office_run"


def _created(pid: int) -> int | None:
    """行程的啟動時間（FILETIME）；行程不在回傳 None。"""
    kernel = ctypes.WinDLL("kernel32")
    kernel.OpenProcess.restype = ctypes.c_void_p
    handle = kernel.OpenProcess(0x1000, False, int(pid))
    if not handle:
        return None
    try:
        code = ctypes.c_ulong()
        times = [ctypes.c_ulonglong() for _ in range(4)]
        h = ctypes.c_void_p(handle)
        if not kernel.GetExitCodeProcess(h, ctypes.byref(code)) or code.value != 259:
            return None
        if not kernel.GetProcessTimes(h, *[ctypes.byref(t) for t in times]):
            return None
        return times[0].value
    finally:
        kernel.CloseHandle(ctypes.c_void_p(handle))


def _now() -> int:
    return int((time.time() + 11644473600) * 10_000_000)


def _has_window(pid: int) -> bool:
    import win32gui
    import win32process

    seen = []

    def look(hwnd, _):
        if win32gui.IsWindowVisible(hwnd) and win32process.GetWindowThreadProcessId(hwnd)[1] == pid:
            seen.append(hwnd)
        return True

    win32gui.EnumWindows(look, None)
    return bool(seen)


def _record(image: str, **what):
    """記帳只影響之後的清理，寫不成也不可以讓轉檔失敗。"""
    try:
        _write_record(image, **what)
    except Exception as e:  # noqa: BLE001
        log_error("record", e)


def _write_record(image: str, **what):
    folder = _records()
    folder.mkdir(parents=True, exist_ok=True)
    owner = [os.getpid(), _created(os.getpid())]
    (folder / ("%d-%s.json" % (os.getpid(), image))).write_text(
        json.dumps(dict(what, owner=owner, image=image)), "ascii")


def _forget(image: str):
    (_records() / ("%d-%s.json" % (os.getpid(), image))).unlink(missing_ok=True)


def log_error(action: str, error, *private):
    """轉檔失敗的原因記在 data/office_errors.log。路徑與檔名（可能含姓名）一律拿掉。"""
    text = error if isinstance(error, str) else "%s: %s" % (type(error).__name__, error)
    for item in private:
        if item:
            path = Path(str(item))
            for part in (str(path), path.name, path.stem):
                text = text.replace(part, "〈檔案〉")
    text = re.sub(r"""(?:(?<![A-Za-z])[A-Za-z]:[\\/]|\\\\)[^'"\r\n,)]*""", "〈路徑〉", " ".join(text.split()))
    try:
        log = data_root() / "office_errors.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        lines = log.read_text("utf-8").splitlines()[-200:] if log.is_file() else []
        lines.append("%s %s %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), action, text[:300]))
        log.write_text("\n".join(lines) + "\n", "utf-8")
    except OSError:
        pass


def _window_pid(app) -> int | None:
    """PowerPoint 視窗代碼對應的 PID。晚期繫結時 HWND 是方法、早期繫結時是數字；取不到回傳 None。"""
    try:
        import win32process

        hwnd = app.HWND
        if callable(hwnd):
            hwnd = hwnd()
        return win32process.GetWindowThreadProcessId(int(hwnd))[1] or None
    except Exception as e:  # noqa: BLE001
        log_error("pid", e)
        return None


def _automation(image: str) -> set:
    """記帳用：查不到就當沒有，不影響轉檔。"""
    try:
        return _processes(image)
    except Exception as e:  # noqa: BLE001
        log_error("processes", e)
        return set()


def _close_orphan(record: dict) -> None:
    image = record.get("image")
    if image == "deck":
        _close_left_deck(record.get("path", ""))
        return
    if image not in IMAGES.values():
        return
    running = _processes(image)   # 只含命令列帶自動化旗標的
    if record.get("pid"):
        found = [record["pid"]] if record["pid"] in running and _created(record["pid"]) == record.get("created") else []
    else:   # 還沒記到 PID 就被停掉：只認開啟當下 30 秒內新冒出來的那一個
        since = record.get("since", 0)
        found = [p for p in running - set(record.get("before", []))
                 if since - 10_000_000 <= (_created(p) or 0) <= since + 300_000_000]
    if len(found) == 1 and not _has_window(found[0]):
        subprocess.run(["taskkill", "/PID", str(found[0]), "/F"], capture_output=True)


def _close_left_deck(source: str):
    """轉檔中途被停掉時，老師的 PowerPoint 裡可能還開著我們那一份（沒有視窗）。只關路徑完全相同又沒有視窗的。"""
    import pythoncom
    import win32com.client

    try:
        app = win32com.client.GetActiveObject("PowerPoint.Application")
    except pythoncom.com_error:
        return
    for i in range(app.Presentations.Count, 0, -1):
        deck = app.Presentations(i)
        if str(deck.FullName).lower() == source.lower() and deck.Windows.Count == 0:
            deck.Close()


def cleanup(own: bool = False):
    """關掉上次沒關到的 Office。own=True：連自己記的也關（子程序的主人消失時用）。"""
    try:
        for path in list(_records().glob("*.json")):
            try:
                record = json.loads(path.read_text("ascii"))
                pid, created = record["owner"]
                if _created(pid) == created and not (own and pid == os.getpid()):
                    continue   # 主人還在用
                _close_orphan(record)
                path.unlink(missing_ok=True)
            except Exception:  # noqa: BLE001  壞掉的記錄不影響轉檔
                continue
    except OSError:
        pass


_session = None
_lock = threading.Lock()
stats = {"slides": [0, 0], "word": [0, 0]}   # [轉了幾次, 成功幾次]


class _Session:
    """常駐子程序：Office 開一次，整批共用。"""

    def __init__(self):
        self.proc = subprocess.Popen([sys.executable, "-B", "-m", "assessor.adapters._office", str(os.getpid())],
                                     cwd=str(ROOT), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL)

    def request(self, job: dict, timeout: float) -> bool:
        stuck = threading.Event()

        def kill():
            stuck.set()
            self.kill()

        timer = threading.Timer(timeout, kill)
        timer.start()
        try:
            self.proc.stdin.write((json.dumps(job) + "\n").encode("ascii"))
            self.proc.stdin.flush()
            reply = self.proc.stdout.readline().strip()
        except OSError:
            reply = b""
        finally:
            timer.cancel()
        if stuck.is_set():
            log_error(job["action"], "超過時間沒轉完")
        elif not reply:
            log_error(job["action"], "轉檔子程序沒有回應就結束了")
        if not reply and not stuck.is_set():
            self.kill()
        return reply == b"ok"

    def kill(self):
        self.proc.kill()
        try:
            self.proc.wait(5)
            time.sleep(1)   # 虛擬環境的啟動器結束後，真正的子程序晚一點才消失
            cleanup()
        except Exception:  # noqa: BLE001
            pass

    def close(self):
        try:
            self.proc.stdin.close()      # 子程序收到結束後關掉自己開的 Office
            self.proc.wait(30)
        except (OSError, subprocess.SubprocessError):
            self.kill()


def close():
    """結束這次開的 Office。"""
    global _session
    with _lock:
        session, _session = _session, None
    if session:
        session.close()


atexit.register(close)


def run(action: str, source: Path, outdir: Path, timeout: float = 120.0) -> bool:
    """action: slides（出 p001.jpg…，非 pptx 另出 copy.pptx）｜word（出 pages.pdf，.doc 另出 copy.docx）。成功回傳 True。"""
    global _session
    if not enabled():
        return False
    with _lock:
        try:
            if _session is None or _session.proc.poll() is not None:
                _session = _Session()
            ok = _session.request({"action": action, "source": str(source), "out": str(outdir)}, timeout)
        except Exception as e:  # noqa: BLE001  沒裝 pywin32 等
            log_error(action, e, source, outdir)
            ok = False
        stats[action][0] += 1
        stats[action][1] += ok
        return ok


def soffice() -> str | None:
    for path in (r"C:\Program Files\LibreOffice\program\soffice.exe",
                 r"C:\Program Files (x86)\LibreOffice\program\soffice.exe"):
        if Path(path).is_file():
            return path
    return shutil.which("soffice")


def libre_pdf(source: Path, outdir: Path, timeout: float = 180.0) -> Path | None:
    exe = soffice()
    if not exe or not enabled():
        return None
    try:
        subprocess.run([exe, "--headless", "--convert-to", "pdf", "--outdir", str(outdir), str(source)],
                       capture_output=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    pdf = outdir / (source.stem + ".pdf")
    return pdf if pdf.is_file() else None


# ---------- 子程序 ----------

class _PowerPoint:
    """PowerPoint 只有一個執行個體：老師本來就開著時不關程式；每件做完把設定改回原值。"""

    def __init__(self):
        import pythoncom
        import win32com.client

        try:
            win32com.client.GetActiveObject("PowerPoint.Application")
            was_running = True
        except pythoncom.com_error:
            was_running = False
        before = _automation("POWERPNT.EXE")
        if not was_running:
            _record("POWERPNT.EXE", since=_now(), before=list(before))
        self.app = win32com.client.Dispatch("PowerPoint.Application")
        self.ours = not was_running and self.app.Presentations.Count == 0
        self.pid = None
        if self.ours:
            self.pid = _window_pid(self.app)
            if not self.pid:   # 沒有視窗代碼時，改用「只多出一個自動化行程」來認
                new = _automation("POWERPNT.EXE") - before
                self.pid = new.pop() if len(new) == 1 else None
            if self.pid:   # 取不到就保留上面那筆 since／before 記錄
                _record("POWERPNT.EXE", pid=self.pid, created=_created(self.pid))
        else:
            _forget("POWERPNT.EXE")

    def convert(self, source: str, out: Path):
        app = self.app
        old_security, old_alerts = app.AutomationSecurity, app.DisplayAlerts
        deck = None
        try:
            app.AutomationSecurity = 3   # 停用巨集
            app.DisplayAlerts = 1        # ppAlertsNone
            _record("deck", path=source)
            deck = app.Presentations.Open(source, True, False, False)  # 唯讀、不另存新名、不開視窗
            width, height = deck.PageSetup.SlideWidth, deck.PageSetup.SlideHeight
            tall = max(1, round(SLIDE_WIDTH * height / width))
            for i in range(1, min(deck.Slides.Count, 99) + 1):
                deck.Slides(i).Export(str(out / ("p%03d.jpg" % i)), "JPG", SLIDE_WIDTH, tall)
            if not source.lower().endswith(".pptx"):
                deck.SaveCopyAs(str(out / "copy.pptx"), 24)
        finally:
            if deck is not None:
                deck.Close()
            _forget("deck")
            app.AutomationSecurity, app.DisplayAlerts = old_security, old_alerts

    def quit(self):
        if self.ours and self.app.Presentations.Count == 0:
            self.app.Quit()
            self.app = None
            _settle("POWERPNT.EXE", self.pid)
        else:
            _forget("POWERPNT.EXE")   # 老師也在用：不再算我們的


class _Word:
    """DispatchEx 開自己的執行個體，整批共用。"""

    def __init__(self):
        import win32com.client

        before = _automation("WINWORD.EXE")
        _record("WINWORD.EXE", since=_now(), before=list(before))
        self.app = win32com.client.DispatchEx("Word.Application")
        new = _automation("WINWORD.EXE") - before
        self.pid = new.pop() if len(new) == 1 else None
        if self.pid:   # 認不出來就保留 since／before 記錄
            _record("WINWORD.EXE", pid=self.pid, created=_created(self.pid))
        self.app.Visible = False
        self.app.DisplayAlerts = 0
        self.app.AutomationSecurity = 3

    def convert(self, source: str, out: Path):
        doc = None
        try:
            # 帶一個假密碼：有密碼的檔案直接失敗，不跳出輸入框
            doc = self.app.Documents.Open(source, ConfirmConversions=False, ReadOnly=True, AddToRecentFiles=False,
                                          PasswordDocument="-", Visible=False)
            doc.ExportAsFixedFormat(str(out / "pages.pdf"), 17)
            if source.lower().endswith(".doc"):
                doc.SaveAs2(str(out / "copy.docx"), 16)
        finally:
            if doc is not None:
                doc.Close(False)

    def quit(self):
        if self.app.Documents.Count == 0:   # 期間老師的文件若開進這個執行個體，就留著
            self.app.Quit(False)
            self.app = None
            _settle("WINWORD.EXE", self.pid)
        else:
            self.app.Visible = True
            _forget("WINWORD.EXE")


def _settle(image: str, pid):
    """Quit 之後等它真的結束才刪記錄；沒結束就留著，下次清。"""
    import gc

    gc.collect()
    for _ in range(50):
        if not pid or _created(pid) is None:
            _forget(image)
            return
        time.sleep(0.1)


def _watch_parent(parent: int, grace: float = 60.0):
    """呼叫端被強制停止後，正常情況會讀到結束而收尾；轉檔卡住時，過了寬限時間就自己關掉並結束。"""
    import pythoncom

    kernel = ctypes.WinDLL("kernel32")
    kernel.OpenProcess.restype = ctypes.c_void_p
    handle = kernel.OpenProcess(0x00100000, False, parent)
    if not handle:
        return
    kernel.WaitForSingleObject(ctypes.c_void_p(handle), 0xFFFFFFFF)
    time.sleep(grace)
    pythoncom.CoInitialize()
    cleanup(own=True)
    os._exit(1)


def _serve():
    import pythoncom

    pythoncom.CoInitialize()
    cleanup()
    if len(sys.argv) > 1:
        threading.Thread(target=_watch_parent, args=(int(sys.argv[1]),), daemon=True).start()
    apps, kinds = {}, {"slides": _PowerPoint, "word": _Word}
    try:
        for line in sys.stdin.buffer:
            try:
                task = json.loads(line.decode("utf-8"))
                action = task["action"]
                for attempt in (1, 2):
                    try:
                        if action not in apps:
                            apps[action] = kinds[action]()
                        apps[action].convert(task["source"], Path(task["out"]))
                        break
                    except Exception as e:  # noqa: BLE001
                        log_error("%s#%d" % (action, attempt), e, task.get("source"), task.get("out"))
                        failed = apps.pop(action, None)   # 程式可能被關掉了：重開再試一次
                        if failed:
                            try:
                                failed.quit()
                            except Exception:  # noqa: BLE001
                                pass
                        if attempt == 2:
                            raise
                print("ok", flush=True)
            except Exception:  # noqa: BLE001  原因已寫進紀錄檔
                print("fail", flush=True)
    finally:
        for app in apps.values():
            try:
                app.quit()
            except Exception:  # noqa: BLE001
                pass


if __name__ == "__main__":
    _serve()
