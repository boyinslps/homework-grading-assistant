"""設定與 Google 授權：假的本機 Google。"""
import json
import subprocess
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
