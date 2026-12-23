"""用本機 Office 轉檔（子程序執行，有逾時）。沒有 Office 時試 LibreOffice。

老師可能正開著簡報或文件：
- Word 用 DispatchEx 開自己的執行個體，用完關掉自己那個。
- PowerPoint 只有一個執行個體：本來就開著時只關我們開的那份簡報，不關程式、設定用完改回原值。
檔案一律唯讀、不顯示視窗、停用巨集。
"""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SLIDE_WIDTH = 1280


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


def run(action: str, source: Path, outdir: Path, timeout: float = 120.0) -> bool:
    """action: slides（出 p001.jpg…，非 pptx 另出 copy.pptx）｜word（出 pages.pdf，.doc 另出 copy.docx）。成功回傳 True。"""
    if not enabled():
        return False
    image = "POWERPNT.EXE" if action == "slides" else "WINWORD.EXE"
    job = json.dumps({"action": action, "source": str(source), "out": str(outdir)}).encode("utf-8")
    before = None
    try:
        before = _processes(image)
        p = subprocess.run([sys.executable, "-B", "-m", "assessor.adapters._office"], input=job,
                           cwd=str(ROOT), capture_output=True, timeout=timeout)
        return p.returncode == 0
    except subprocess.TimeoutExpired:
        for pid in _processes(image) - (before or set()):  # 只停掉這次卡住時新開出來的
            subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True)
        return False
    except Exception:  # noqa: BLE001  沒裝 pywin32 等
        return False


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

def _slides(source: str, out: Path):
    import pythoncom
    import win32com.client

    try:
        win32com.client.GetActiveObject("PowerPoint.Application")
        was_running = True
    except pythoncom.com_error:
        was_running = False
    app = win32com.client.Dispatch("PowerPoint.Application")
    old_security, old_alerts = app.AutomationSecurity, app.DisplayAlerts
    was_running = was_running or app.Presentations.Count > 0
    deck = None
    try:
        app.AutomationSecurity = 3   # 停用巨集
        app.DisplayAlerts = 1        # ppAlertsNone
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
        app.AutomationSecurity, app.DisplayAlerts = old_security, old_alerts
        if not was_running and app.Presentations.Count == 0:
            app.Quit()


def _word(source: str, out: Path):
    import win32com.client

    app = win32com.client.DispatchEx("Word.Application")
    doc = None
    try:
        app.Visible = False
        app.DisplayAlerts = 0
        app.AutomationSecurity = 3
        # 帶一個假密碼：有密碼的檔案直接失敗，不跳出輸入框
        doc = app.Documents.Open(source, ConfirmConversions=False, ReadOnly=True, AddToRecentFiles=False,
                                 PasswordDocument="-", Visible=False)
        doc.ExportAsFixedFormat(str(out / "pages.pdf"), 17)
        if source.lower().endswith(".doc"):
            doc.SaveAs2(str(out / "copy.docx"), 16)
    finally:
        if doc is not None:
            doc.Close(False)
        app.Quit(False)


if __name__ == "__main__":
    import pythoncom

    pythoncom.CoInitialize()
    task = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    try:
        (_slides if task["action"] == "slides" else _word)(task["source"], Path(task["out"]))
    except Exception:  # noqa: BLE001  錯誤內容含路徑
        sys.exit(1)
