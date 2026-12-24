"""連線設定與本機 Google 授權（規格第 13 節）。

一般設定（資料夾、評分平台、金鑰檔「路徑」）在 config.json；Google 用戶端密鑰與權杖用 DPAPI 加密存 data\\連線.bin。
status() 給老師頁面用（含本機路徑，不要交給 Agent），不回傳任何密鑰或權杖。
"""
import base64
import hashlib
import json
import os
import secrets
import shutil
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path

from . import sources
from .common import (ROOT, AssessorError, data_root, is_locked, locked, read_json, try_lock, write_bytes,
                     write_json)
from .dpapi import crypt

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
ABOUT_URL = "https://www.googleapis.com/drive/v3/about?fields=user(emailAddress)"
REDIRECT_URI = "http://127.0.0.1:8795/oauth/callback"
SCOPES = tuple("https://www.googleapis.com/auth/" + s for s in (
    "classroom.courses.readonly", "classroom.coursework.students.readonly",
    "classroom.student-submissions.students.readonly", "classroom.rosters.readonly", "drive.readonly"))
STATE_MINUTES = 15


# ---------- 一般設定 ----------

def config_path() -> Path:
    return Path(os.environ.get("ASSESSOR_CONFIG") or ROOT / "config.json")


def config() -> dict:
    try:
        data = json.loads(config_path().read_text("utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _set_config(key: str, value):
    """只改一個鍵，其他設定原樣保留。"""
    path, data = config_path(), {}
    if path.is_file():
        try:
            data = json.loads(path.read_text("utf-8-sig"))
        except (OSError, ValueError):
            raise AssessorError("config.json 讀不懂，請先修好再改設定") from None
    if value:
        data[key] = value
    else:
        data.pop(key, None)
    write_json(path, data)


def inbox() -> Path:
    """收件匣資料夾；不存在就建立。"""
    path = Path(os.environ.get("ASSESSOR_INBOX") or config().get("inbox_dir") or ROOT / "收件匣")
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError:
        raise AssessorError("打不開指定資料夾，請到設定重新選一個") from None
    return path


def _folder(path) -> str:
    text = str(path or "").strip().strip('"')
    if not text:
        return ""
    if not Path(text).is_absolute():
        raise AssessorError("請貼上資料夾的完整位置（例如 D:\\作業）")
    return str(Path(text))


def set_folder(path) -> dict:
    """空字串＝改回預設的收件匣。"""
    value = _folder(path)
    if value:
        try:
            Path(value).mkdir(parents=True, exist_ok=True)
        except OSError:
            raise AssessorError("這個資料夾打不開也建不出來") from None
    _set_config("inbox_dir", value)
    return status()


def _platform_candidates() -> list[Path]:
    """沒指定評分平台資料夾時，只看這幾個固定位置（不掃硬碟）。環境變數只給測試換掉。"""
    given = os.environ.get("ASSESSOR_PLATFORM_CANDIDATES")
    if given is not None:
        return [Path(p) for p in given.split(os.pathsep) if p]
    return [ROOT / "評分平台", ROOT.parent / "評分平台", ROOT.parent.parent / "自動化教案生成工作流" / "評分平台"]


def platform_dir() -> Path | None:
    value = config().get("platform_dir")
    if value:
        return Path(value) if Path(value).is_dir() else None
    return next((p for p in _platform_candidates() if (p / "server.py").is_file()), None)


def set_platform_dir(path) -> dict:
    value = _folder(path)
    if value and not (Path(value) / "server.py").is_file():
        raise AssessorError("這裡不像評分平台的資料夾（找不到 server.py）")
    _set_config("platform_dir", value)
    return status()


def set_firebase_key(path) -> dict:
    value = str(path or "").strip().strip('"')
    if value:
        try:
            value = str(Path(value).resolve())  # 存完整位置，從哪裡啟動都找得到
            key = json.loads(Path(value).read_text("utf-8-sig"))
            if not key["client_email"] or not key["private_key"]:
                raise ValueError
        except Exception:  # noqa: BLE001  原始錯誤含路徑或金鑰內容
            raise AssessorError("這個檔案不是 Firebase 服務帳戶金鑰") from None
    _set_config("firebase_key_path", value)
    return status()


def firebase_ready() -> bool:
    try:
        sources._key()
    except AssessorError:
        return False
    return True


def platform_running() -> bool:
    try:
        code, data = sources._http("GET", sources.PLATFORM + "/api/settings", timeout=2)
    except OSError:
        return False
    return code == 200 and isinstance(data, dict)


# ---------- 加密存放 ----------

def _secret_path() -> Path:
    return data_root() / "連線.bin"


def _secrets() -> dict:
    path = _secret_path()
    if not path.is_file():
        return {}
    try:
        return json.loads(crypt(path.read_bytes(), "CryptUnprotectData").decode("utf-8"))
    except (OSError, ValueError):
        return {}


def _update(change):
    """change(dict) 就地修改後加密寫回。"""
    with locked(data_root() / ".connections.lock"):
        data = _secrets()
        change(data)
        write_bytes(_secret_path(), crypt(json.dumps(data).encode("utf-8"), "CryptProtectData"))


# ---------- Google 授權 ----------

def set_google_client(client_id, client_secret) -> dict:
    client_id, client_secret = str(client_id or "").strip(), str(client_secret or "").strip()
    if not client_id or not client_secret:
        raise AssessorError("用戶端 ID 與密鑰都要填")

    def change(d):
        if d.get("client_id") != client_id:
            d.pop("token", None)
            d.pop("account", None)
        d.update(client_id=client_id, client_secret=client_secret)

    _update(change)
    return status()


def google_auth_url() -> str:
    client_id = _secrets().get("client_id")
    if not client_id:
        raise AssessorError("還沒填 Google 用戶端 ID 與密鑰")
    state, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=")
    _update(lambda d: d.update(pending={"state": state, "verifier": verifier, "at": time.time()}))
    return AUTH_URL + "?" + urllib.parse.urlencode({
        "client_id": client_id, "redirect_uri": REDIRECT_URI, "response_type": "code", "scope": " ".join(SCOPES),
        "access_type": "offline", "prompt": "consent", "state": state,
        "code_challenge": challenge.decode("ascii"), "code_challenge_method": "S256"})


def _post(url, fields, timeout=60) -> tuple[int, dict]:
    try:
        code, data = sources._http("POST", url, {"Content-Type": "application/x-www-form-urlencoded"},
                                   urllib.parse.urlencode(fields).encode("ascii"), timeout)
    except OSError:
        raise AssessorError("連不上 Google，請檢查網路") from None
    return code, data if isinstance(data, dict) else {}


def google_callback(params: dict) -> dict:
    """params：回呼網址的查詢參數（值可為字串或 parse_qs 的清單）。成功回傳 status()，失敗丟 AssessorError。"""
    def get(key):
        v = (params or {}).get(key)
        return str((v[0] if v else "") if isinstance(v, list) else v or "")

    d = _secrets()
    pending = d.get("pending") or {}
    if not pending or not secrets.compare_digest(get("state").encode(), str(pending.get("state", "")).encode()) \
            or time.time() - pending.get("at", 0) > STATE_MINUTES * 60:
        raise AssessorError("這次授權已經失效，請回設定重新按「連接 Google」")
    _update(lambda x: x.pop("pending", None))
    if get("error") or not get("code"):
        raise AssessorError("你在 Google 那邊沒有按同意，所以沒有連接")
    code, data = _post(TOKEN_URL, {"grant_type": "authorization_code", "code": get("code"),
                                   "client_id": d["client_id"], "client_secret": d["client_secret"],
                                   "redirect_uri": REDIRECT_URI, "code_verifier": pending["verifier"]})
    if code != 200 or not data.get("access_token") or not data.get("refresh_token"):
        raise AssessorError("Google 沒有接受這次授權，請檢查用戶端 ID 與密鑰")
    token = {"access": data["access_token"], "refresh": data["refresh_token"],
             "expires": time.time() + int(data.get("expires_in") or 3600)}
    account = ""
    try:
        _, about = sources._http("GET", ABOUT_URL, {"Authorization": "Bearer " + token["access"]})
        account = str(about["user"]["emailAddress"])
    except (OSError, KeyError, TypeError):
        pass
    _update(lambda x: (x.pop("expired", None), x.update(token=token, account=account)))
    return status()


# ---------- 沿用評分平台的 Google 授權：需要時才讀它的 config.json，絕不寫、不複製、不撤銷 ----------

BORROWED_EXPIRED = "沿用的 Google 授權過期了，請到評分平台重新授權"
DRIVE_SCOPE = "https://www.googleapis.com/auth/drive.readonly"
_borrowed: dict = {}  # 只放記憶體：{"key", "access", "expires", "dead"}


def _platform_google() -> dict | None:
    directory = platform_dir()
    if not directory:
        return None
    try:
        cfg = json.loads((directory / "config.json").read_text("utf-8-sig"))
        token = cfg["google_token"]
        out = {"client_id": cfg["google_client_id"], "client_secret": cfg["google_client_secret"],
               "refresh": token["refresh_token"], "access": token.get("access_token"),
               "expires": float(token.get("expires_at") or 0), "scope": str(token.get("scope") or "")}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    if not all(out[k] and isinstance(out[k], str) for k in ("client_id", "client_secret", "refresh")):
        return None
    out["key"] = hashlib.sha256(out["refresh"].encode("utf-8")).hexdigest()  # 重新授權就會換
    return out


def google_borrowed() -> dict | None:
    """這裡沒有自己連過，而且評分平台有授權時，回傳那一份。"""
    return None if (_secrets().get("token") or {}).get("refresh") else _platform_google()


def google_drive_missing() -> bool:
    borrowed = google_borrowed()
    return bool(borrowed and borrowed["scope"] and DRIVE_SCOPE not in borrowed["scope"].split())


def _borrowed_token(borrowed: dict, timeout) -> str:
    if _borrowed.get("key") != borrowed["key"]:
        _borrowed.clear()
        _borrowed["key"] = borrowed["key"]
    if _borrowed.get("dead"):
        raise AssessorError(BORROWED_EXPIRED)
    for access, expires in ((_borrowed.get("access"), _borrowed.get("expires", 0)),
                            (borrowed["access"], borrowed["expires"])):
        if access and expires > time.time() + 90:
            return access
    code, data = _post(TOKEN_URL, {"grant_type": "refresh_token", "refresh_token": borrowed["refresh"],
                                   "client_id": borrowed["client_id"], "client_secret": borrowed["client_secret"]},
                       timeout)
    if code != 200 or not data.get("access_token"):
        if data.get("error") == "invalid_grant":
            _borrowed["dead"] = True
            raise AssessorError(BORROWED_EXPIRED)
        raise AssessorError("Google 暫時沒有回應，請稍後再試")
    _borrowed.update(access=data["access_token"], expires=time.time() + int(data.get("expires_in") or 3600))
    return _borrowed["access"]


def _borrowed_dead(borrowed) -> bool:
    return bool(borrowed and _borrowed.get("key") == borrowed["key"] and _borrowed.get("dead"))


def google_connected() -> bool:
    d = _secrets()
    if (d.get("token") or {}).get("refresh"):
        return not d.get("expired")
    borrowed = _platform_google()
    return bool(borrowed) and not _borrowed_dead(borrowed)


def access_token(timeout=60) -> str:
    """過期前自動更新。"""
    d = _secrets()
    token = d.get("token") or {}
    if not token.get("refresh"):
        if borrowed := _platform_google():
            return _borrowed_token(borrowed, timeout)
        raise AssessorError("還沒連接 Google。請到老師頁面的設定按「連接 Google」")
    if token.get("access") and token.get("expires", 0) > time.time() + 90:
        return token["access"]
    code, data = _post(TOKEN_URL, {"grant_type": "refresh_token", "refresh_token": token["refresh"],
                                   "client_id": d.get("client_id", ""), "client_secret": d.get("client_secret", "")}, timeout)
    if code != 200 or not data.get("access_token"):
        if data.get("error") == "invalid_grant":  # 過期或被撤銷；其他錯誤可能只是暫時的
            _update(lambda x: x.update(expired=True))
            raise AssessorError("Google 登入過期了，請到設定頁按「重新連接 Google」")
        raise AssessorError("Google 暫時沒有回應，請稍後再試")
    token.update(access=data["access_token"], expires=time.time() + int(data.get("expires_in") or 3600))
    _update(lambda x: x.update(token=token))
    return token["access"]


def google_disconnect() -> dict:
    d = _secrets()
    token = (d.get("token") or {}).get("refresh")
    # 和評分平台用同一個用戶端時，撤銷會連評分平台的授權一起失效，只清掉這裡的
    shared = (_platform_google() or {}).get("client_id") == d.get("client_id")
    if token and not shared:
        try:
            _post(REVOKE_URL, {"token": token})
        except AssessorError:
            pass  # 撤銷失敗仍清掉本機權杖

    def change(d):
        for key in ("token", "account", "pending", "expired"):
            d.pop(key, None)

    _update(change)
    return status()


def _mask_account(email: str) -> str:
    name, _, domain = str(email or "").partition("@")
    return "…%s@%s" % (name[-3:], domain) if domain else ""


# ---------- Canva（登入狀態留在專屬 Edge 設定檔；這裡只記「什麼時候接好、有沒有過期」） ----------

_canva_window = None  # 這個程序開的登入視窗


def canva_profile() -> Path:
    return data_root() / "canva_profile"


def canva_lock() -> Path:
    """誰在用那個設定檔。"""
    return data_root() / ".canva.lock"


def canva_login_lock() -> Path:
    return data_root() / ".canva_login.lock"


def canva_profile_busy() -> bool:
    """有 Edge 正在用這個設定檔（Chromium 開著時獨占 lockfile）。"""
    lock = canva_profile() / "lockfile"
    if not lock.exists():
        return False
    try:
        with open(lock, "ab"):
            return False
    except PermissionError:
        return True
    except OSError:
        return False


def canva_forget():
    (data_root() / "canva.json").unlink(missing_ok=True)


def _canva_record() -> dict:
    try:
        data = read_json(data_root() / "canva.json", {})
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def canva_state() -> str:
    """none 還沒接、connecting 登入視窗開著、ok 已接好、expired 登入過期。不開瀏覽器。"""
    if (_canva_window and _canva_window.poll() is None) or is_locked(canva_login_lock()):
        return "connecting"
    record = _canva_record()
    if record.get("expired_at"):
        return "expired"
    return "ok" if record.get("connected_at") else "none"


def canva_mark_connected():
    write_json(data_root() / "canva.json", {"connected_at": time.time()})


def canva_mark_expired():
    record = _canva_record()
    if record.get("connected_at"):
        write_json(data_root() / "canva.json", dict(record, expired_at=time.time()))


def canva_connect():
    """另開程序顯示登入視窗，馬上回來；做完狀態自己會變。"""
    global _canva_window
    if canva_state() == "connecting":
        return
    if is_locked(canva_lock()):
        raise AssessorError("正在下載作品，下載完再連接")
    canva_profile().mkdir(parents=True, exist_ok=True)
    _canva_window = subprocess.Popen(
        [sys.executable, "-X", "utf8", "-m", "assessor.canva"], cwd=str(ROOT),
        env=dict(os.environ, PYTHONPATH=str(ROOT), ASSESSOR_DATA=str(data_root().resolve())),
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def canva_disconnect():
    """只刪工具自己的 Edge 設定檔。"""
    if canva_state() == "connecting":
        raise AssessorError("登入視窗還開著，先把它關掉")
    with try_lock(canva_lock()) as free:
        if not free:
            raise AssessorError("正在下載作品，下載完再中斷")
        profile = canva_profile()
        if canva_profile_busy():
            raise AssessorError("Canva 的視窗還開著，先把它關掉")
        if profile.exists():
            if profile.is_symlink() or profile.is_junction() or profile.resolve().parent != data_root().resolve():
                raise AssessorError("Canva 的資料夾位置不對，沒有刪除任何東西")
            try:
                shutil.rmtree(profile)
            except OSError:
                raise AssessorError("刪不掉，請把工具開的 Edge 視窗全部關掉再試") from None
        canva_forget()


def status() -> dict:
    d = _secrets()
    token = d.get("token") or {}
    borrowed = google_borrowed()
    stale = token.get("expires", 0) <= time.time() if token.get("refresh") else \
        bool(borrowed) and borrowed["expires"] <= time.time()
    if stale and not d.get("expired"):
        try:
            access_token(timeout=5)  # 順便發現登入是不是過期了
        except AssessorError:
            pass
        d = _secrets()
    cfg, directory = config(), platform_dir()
    key = os.environ.get(sources.KEY_ENV) or cfg.get("firebase_key_path") or ""
    return {
        "folder": {"path": str(inbox()), "default": not (cfg.get("inbox_dir") or os.environ.get("ASSESSOR_INBOX"))},
        "google": {"client_set": bool(d.get("client_id")), "connected": google_connected(),
                   "expired": _borrowed_dead(borrowed) if borrowed else bool(d.get("expired")),
                   "borrowed": bool(borrowed), "no_drive": google_drive_missing(),
                   "account": _mask_account(d.get("account")), "redirect_uri": REDIRECT_URI},
        "platform": {"dir": str(directory) if directory else "", "running": platform_running(),
                     "missing": bool(cfg.get("platform_dir")) and not directory},
        "firebase": {"ready": firebase_ready(), "path": str(key), "missing": bool(key) and not Path(key).is_file()},
        "canva": {"state": canva_state()},
    }
