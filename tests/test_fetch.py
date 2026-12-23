import io

import pytest

from assessor import api, fetch, ingest, store
from assessor.common import AssessorError

from conftest import CLASS, NAME, SEAT, make_video

GOOD = "https://export-download.canva.com/x/y.mp4?sig=SECRET"
PUBLIC = lambda host: ["8.8.8.8"]


class Resp:
    def __init__(self, status=200, body=b"", headers=None):
        self.status, self._b, self._h = status, io.BytesIO(body), headers or {}

    def getheader(self, name, default=None):
        return self._h.get(name, default)

    def read(self, n=-1):
        return self._b.read(n)


MP4 = b"\0\0\0\x18ftypisom" + b"\0" * 100


@pytest.mark.parametrize("url", [
    "http://export-download.canva.com/a", "https://canva.com/a", "https://www.canva.com/a",
    "https://x.export-download.canva.com/a", "https://export-download.canva.com.evil.com/a",
    "https://user@export-download.canva.com/a", "https://export-download.canva.com:8443/a",
    "file:///c:/a", "https://127.0.0.1/a",
])
def test_url_rules(url, tmp_path):
    with pytest.raises(AssessorError):
        fetch.download(url, tmp_path / "v", resolver=PUBLIC, opener=lambda *a: pytest.fail("不該連線"))


@pytest.mark.parametrize("ip", ["127.0.0.1", "10.0.0.5", "192.168.1.1", "169.254.169.254", "::1", "0.0.0.0",
                                "fc00::1", "::ffff:127.0.0.1", "100.64.0.1"])
def test_internal_addresses_blocked(ip, tmp_path):
    with pytest.raises(AssessorError):
        fetch.download(GOOD, tmp_path / "v", resolver=lambda h: ["8.8.8.8", ip],
                       opener=lambda *a: pytest.fail("不該連線"))


def test_redirect_is_rechecked(tmp_path):
    seen = []

    def opener(host, ip, path):
        seen.append(host)
        return Resp(302, headers={"Location": "https://127.0.0.1/steal"})

    with pytest.raises(AssessorError):
        fetch.download(GOOD, tmp_path / "v", resolver=PUBLIC, opener=opener)
    assert seen == ["export-download.canva.com"]
    answers = iter([["8.8.8.8"], ["127.0.0.1"]])
    with pytest.raises(AssessorError):  # 同主機轉址，第二次解析到內網
        fetch.download(GOOD, tmp_path / "v", resolver=lambda h: next(answers),
                       opener=lambda *a: Resp(302, headers={"Location": "/again"}))


def test_size_and_magic(tmp_path, monkeypatch):
    dest = tmp_path / "v"
    for resp in (Resp(body=b"<html>no"), Resp(403), Resp(body=MP4, headers={"Content-Length": "9999999999"})):
        with pytest.raises(AssessorError) as e:
            fetch.download(GOOD, dest, resolver=PUBLIC, opener=lambda *a: resp)
        assert "SECRET" not in str(e.value) and not dest.exists()
    monkeypatch.setattr(fetch, "MAX_BYTES", 50)
    with pytest.raises(AssessorError):
        fetch.download(GOOD, dest, resolver=PUBLIC, opener=lambda *a: Resp(body=MP4))
    monkeypatch.setattr(fetch, "MAX_BYTES", 1000)
    assert fetch.download(GOOD, dest, resolver=PUBLIC, opener=lambda *a: Resp(body=MP4)) == len(MP4)


def test_fetch_submit_then_local_processing(tmp_path, monkeypatch, env):
    video = make_video(tmp_path / "a.mp4", ["第一句", "第二句", "第三句"]).read_bytes()
    monkeypatch.setattr(fetch, "resolve", PUBLIC)
    monkeypatch.setattr(fetch, "open_https", lambda *a: Resp(body=video))
    b = api.create_batch("甲", "t-video")
    code = api.add_work_link(b, CLASS, SEAT, "https://www.canva.com/design/DAFakeId123/xyz/view", NAME)
    assert store.load_package(b, code)["source"] == {"platform": "canva", "design_id": "DAFakeId123"}
    pkg = fetch.fetch_submit(b, code, GOOD)
    assert pkg["status"] == "pending" and pkg["frames_state"] == "waiting"
    assert store.gradable(pkg) and not (store.work_dir(b, code) / "frames").exists()
    assert api.process_pending(b) == [code]
    assert store.load_package(b, code)["status"] == "needs_review"  # 沒有 OCR → 擋住
    for f in store.work_dir(b, code).rglob("*.json"):
        assert "SECRET" not in f.read_text("utf-8")
