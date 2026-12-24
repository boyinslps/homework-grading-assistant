"""設定與 Google 授權：假的本機 Google。"""
import json
import subprocess
import time
from urllib.parse import parse_qs, urlparse

import pytest

from assessor import connections, sources
from assessor.common import ROOT, AssessorError

from google_fake import REFRESH, SECRET, Fake


@pytest.fixture
def fake(tmp_path, monkeypatch):
    f = Fake()
    monkeypatch.setenv("ASSESSOR_CONFIG", str(tmp_path / "config.json"))
    monkeypatch.setenv("ASSESSOR_INBOX", str(tmp_path / "收件匣"))
    monkeypatch.delenv(sources.KEY_ENV, raising=False)
    monkeypatch.setattr(connections, "TOKEN_URL", f.url + "/token")
    monkeypatch.setattr(connections, "REVOKE_URL", f.url + "/revoke")
    monkeypatch.setattr(connections, "ABOUT_URL", f.url + "/about")
    monkeypatch.setattr(sources, "PLATFORM", "http://127.0.0.1:9")
    yield f
    f.close()


def authorize():
    query = parse_qs(urlparse(connections.google_auth_url()).query)
    return query, connections.google_callback({"state": query["state"], "code": ["假授權碼"]})


def test_oauth_loopback_with_state_and_pkce(fake, tmp_path):
    with pytest.raises(AssessorError):
        connections.google_auth_url()
    connections.set_google_client("fake-client", SECRET)
    query, status = authorize()
    assert query["redirect_uri"] == ["http://127.0.0.1:8795/oauth/callback"]
    assert query["code_challenge_method"] == ["S256"] and query["access_type"] == ["offline"]
    assert all("readonly" in s for s in query["scope"][0].split())
    assert fake.posts[0][1]["code_verifier"] and status["google"]["connected"]
    text = json.dumps(status, ensure_ascii=False)
    assert SECRET not in text and REFRESH not in text and "fake-access" not in text and "teacher.fake" not in text
    assert status["google"]["account"] == "…ake@school.example"
    raw = (tmp_path / "data" / "連線.bin").read_bytes()
    assert SECRET.encode() not in raw and REFRESH.encode() not in raw


def test_wrong_state_is_refused(fake):
    connections.set_google_client("fake-client", SECRET)
    connections.google_auth_url()
    with pytest.raises(AssessorError):
        connections.google_callback({"state": "別人的", "code": "x"})
    assert not connections.google_connected() and not fake.posts


def test_token_refresh_and_disconnect(fake):
    connections.set_google_client("fake-client", SECRET)
    authorize()
    first = connections.access_token()
    assert connections.access_token() == first
    connections._update(lambda d: d["token"].update(expires=0))
    assert connections.access_token() != first
    assert fake.posts[-1][1]["grant_type"] == "refresh_token"
    assert not connections.google_disconnect()["google"]["connected"]
    assert fake.posts[-1][0] == "/revoke"
    with pytest.raises(AssessorError):
        connections.access_token()


def test_settings_keep_existing_keys(fake, tmp_path):
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"firebase_key_path": "X:/k.json", "其他": 1}), "utf-8")
    connections.set_folder(str(tmp_path / "別的資料夾"))
    saved = json.loads(config.read_text("utf-8"))
    assert saved["firebase_key_path"] == "X:/k.json" and saved["其他"] == 1 and saved["inbox_dir"]
    platform = tmp_path / "平台"
    platform.mkdir()
    with pytest.raises(AssessorError):
        connections.set_platform_dir(str(platform))
    (platform / "server.py").write_text("", "utf-8")
    assert connections.set_platform_dir(str(platform))["platform"]["dir"] == str(platform)
    bad = tmp_path / "bad.json"
    bad.write_text("{}", "utf-8")
    with pytest.raises(AssessorError):
        connections.set_firebase_key(str(bad))
    with pytest.raises(AssessorError):
        connections.set_folder("相對路徑")


def test_google_expired_login_is_not_reported_as_never_connected(fake, monkeypatch):
    connections.set_google_client("fake-client", SECRET)
    authorize()
    connections._update(lambda d: d["token"].update(expires=0))
    monkeypatch.setattr(fake, "post", lambda path, body: ({"error": "invalid_grant"}, 400))
    google = connections.status()["google"]
    assert google["expired"] and not google["connected"] and google["client_set"]
    with pytest.raises(AssessorError, match="重新連接"):
        connections.access_token()
    monkeypatch.undo()


def test_temporary_google_error_is_not_expiry(fake, monkeypatch):
    connections.set_google_client("fake-client", SECRET)
    authorize()
    connections._update(lambda d: d["token"].update(expires=0))
    monkeypatch.setattr(fake, "post", lambda path, body: ({}, 503))
    google = connections.status()["google"]
    assert google["connected"] and not google["expired"]


def test_settings_survive_folder_change_and_say_when_files_moved(fake, tmp_path, monkeypatch):
    key = tmp_path / "key.json"
    key.write_text(json.dumps({"client_email": "a@b.c", "private_key": "虛構"}), "utf-8")
    platform = tmp_path / "平台"
    platform.mkdir()
    (platform / "server.py").write_text("", "utf-8")
    monkeypatch.chdir(tmp_path)
    connections.set_firebase_key("key.json")          # 存成完整位置
    connections.set_platform_dir(str(platform))
    connections.set_folder(str(tmp_path / "新的工作資料夾"))
    monkeypatch.chdir(tmp_path.parent)
    status = connections.status()
    assert status["firebase"] == {"ready": True, "path": str(key), "missing": False}
    assert status["platform"]["dir"] == str(platform) and not status["platform"]["missing"]
    key.rename(tmp_path / "搬走.json")
    (platform / "server.py").unlink()
    platform.rmdir()
    status = connections.status()
    assert status["firebase"]["missing"] and status["platform"]["missing"]


def test_update_cannot_touch_settings_or_data():
    """config.json 與 data 不在版本控制裡，git merge 不會動到。"""
    def git(*args):
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8").stdout

    assert not git("ls-files", "config.json", "data").strip()
    assert git("check-ignore", "config.json", "data/canva.json").split() == ["config.json", "data/canva.json"]


# ---------- 沿用評分平台的授權 ----------

PLATFORM_SECRET, PLATFORM_REFRESH = "假平台密鑰-SECRET2", "假平台更新權杖-REFRESH2"
SCOPE = "https://www.googleapis.com/auth/classroom.coursework.students "


def platform(tmp_path, monkeypatch, refresh=PLATFORM_REFRESH, scope=SCOPE + connections.DRIVE_SCOPE,
             client="platform-client", expires=0):
    folder = tmp_path / "評分平台"
    folder.mkdir(exist_ok=True)
    (folder / "server.py").write_text("", "utf-8")
    (folder / "config.json").write_text(json.dumps({
        "google_client_id": client, "google_client_secret": PLATFORM_SECRET,
        "google_token": {"access_token": "platform-access", "refresh_token": refresh, "expires_at": expires,
                         "scope": scope}}, ensure_ascii=False), "utf-8")
    monkeypatch.setenv("ASSESSOR_PLATFORM_CANDIDATES", str(folder))
    monkeypatch.setattr(connections, "_borrowed", {})
    return folder / "config.json"


def snapshot(path):
    return path.read_bytes(), path.stat().st_mtime_ns


def test_borrow_reads_only_and_keeps_token_in_memory(fake, tmp_path, monkeypatch, capfd):
    source = platform(tmp_path, monkeypatch)
    before = snapshot(source)
    status = connections.status()
    assert status["google"]["connected"] and status["google"]["borrowed"] and not status["google"]["client_set"]
    assert not status["google"]["no_drive"] and status["platform"]["dir"] == str(source.parent)
    token = connections.access_token()
    assert token.startswith("fake-access") and connections.access_token() == token and len(fake.posts) == 1
    assert fake.posts[0][1]["refresh_token"] == PLATFORM_REFRESH
    connections.google_disconnect()                      # 沿用的沒有可中斷的，也不撤銷
    assert [p for p, _ in fake.posts] == ["/token"] and snapshot(source) == before
    stored = tmp_path / "data" / "連線.bin"
    assert not stored.exists() or token.encode() not in connections.crypt(stored.read_bytes(), "CryptUnprotectData")
    text = json.dumps(status, ensure_ascii=False) + "".join(capfd.readouterr())
    for secret in (PLATFORM_SECRET, PLATFORM_REFRESH, "platform-access", token):
        assert secret not in text


def test_valid_platform_access_token_is_used_as_is(fake, tmp_path, monkeypatch):
    platform(tmp_path, monkeypatch, expires=time.time() + 3000)
    assert connections.access_token() == "platform-access" and not fake.posts


def test_own_connection_wins_and_same_client_is_not_revoked(fake, tmp_path, monkeypatch):
    source = platform(tmp_path, monkeypatch, client="fake-client")
    before = snapshot(source)
    connections.set_google_client("fake-client", SECRET)
    authorize()
    assert not connections.status()["google"]["borrowed"]
    connections.google_disconnect()
    assert "/revoke" not in [p for p, _ in fake.posts] and snapshot(source) == before
    assert connections.status()["google"]["borrowed"]    # 中斷自己的之後回到沿用


def test_borrowed_expiry_points_to_the_platform_and_recovers(fake, tmp_path, monkeypatch):
    source = platform(tmp_path, monkeypatch)
    before = snapshot(source)
    monkeypatch.setattr(fake, "post", lambda path, body: ({"error": "invalid_grant"}, 400))
    google = connections.status()["google"]
    assert google["borrowed"] and google["expired"] and not google["connected"]
    with pytest.raises(AssessorError, match="評分平台") as e:
        connections.access_token()
    assert PLATFORM_REFRESH not in str(e.value) and PLATFORM_SECRET not in str(e.value)
    assert snapshot(source) == before
    monkeypatch.undo()
    fake_url = fake.url
    monkeypatch.setattr(connections, "TOKEN_URL", fake_url + "/token")
    monkeypatch.setenv("ASSESSOR_CONFIG", str(tmp_path / "config.json"))
    platform(tmp_path, monkeypatch, refresh="老師在評分平台重新授權後的新權杖")
    assert connections.google_connected() and connections.access_token().startswith("fake-access")


def test_missing_drive_scope_and_missing_fields(fake, tmp_path, monkeypatch):
    platform(tmp_path, monkeypatch, scope=SCOPE)
    google = connections.status()["google"]
    assert google["connected"] and google["no_drive"]
    source = platform(tmp_path, monkeypatch, refresh="")
    assert not connections.google_connected() and not connections.status()["google"]["borrowed"]
    source.write_text("壞掉", "utf-8")
    assert not connections.google_connected()
