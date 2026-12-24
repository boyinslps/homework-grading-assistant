"""測試專用：關掉「用某個測試設定檔開的」Edge 視窗。只認命令列裡的測試資料夾路徑，不碰別的 Edge。"""
import ctypes
import subprocess
from ctypes import wintypes


def pids(profile) -> set[int]:
    query = ("Get-CimInstance Win32_Process -Filter \"Name='msedge.exe'\" | Where-Object { $_.CommandLine -and "
             "$_.CommandLine.Contains('%s') } | ForEach-Object ProcessId" % str(profile).replace("'", "''"))
    out = subprocess.run(["powershell", "-NoProfile", "-Command", query], capture_output=True, text=True).stdout
    return {int(x) for x in out.split()}


def close(profile):
    """像老師按右上角的叉一樣，請視窗關閉。"""
    mine, user = pids(profile), ctypes.windll.user32
    proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def each(window, _):
        owner = wintypes.DWORD()
        user.GetWindowThreadProcessId(window, ctypes.byref(owner))
        if owner.value in mine and user.IsWindowVisible(window):
            user.PostMessageW(window, 0x10, 0, 0)  # WM_CLOSE
        return True

    if mine:
        user.EnumWindows(proto(each), 0)


def kill(profile):
    for pid in pids(profile):
        subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True)
