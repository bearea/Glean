import asyncio
import io
import socket
import time
import wave

import httpx
import pytest
from fastapi.testclient import TestClient

from glean.account_auth import AccountAuth, password_hash
from glean.core.config import Settings
from glean.file_asr import FileASR
from glean.link_import import Downloader, LinkError, clean_url, public_address
from glean.simple_asr import create_app
from glean.simple_asr_store import RecordingStore


def wav():
    b = io.BytesIO()
    with wave.open(b, "wb") as f:
        f.setparams((1, 2, 16000, 0, "NONE", ""))
        f.writeframes(bytes(3200))
    return b.getvalue()


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "ftp://example.com/a",
        "http://127.0.0.1/x",
        "http://169.254.169.254/",
        "https://user:secret@example.com/a",
        "https://example.com:8080/a",
        "http://localhost/a",
        "https://example.com/\\x",
    ],
)
def test_reject_bad_links(url):
    with pytest.raises(LinkError):
        clean_url(url)


@pytest.mark.asyncio
async def test_reject_mixed_public_private_dns(monkeypatch):
    async def resolve(*a, **kw):
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 443)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443)),
        ]

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", resolve)
    with pytest.raises(LinkError, match="不支持"):
        await public_address("example.com", 443)


@pytest.mark.asyncio
async def test_bili_resolves_audio_only_without_subtitles(monkeypatch):
    d = Downloader()
    seen = []

    async def json_api(url):
        seen.append(url)
        if "/pagelist?" in url:
            return [{"cid": 123, "part": "测试视频", "duration": 78}]
        return {
            "dash": {
                "audio": [
                    {"baseUrl": "https://cdn.example.com/audio.m4s", "bandwidth": 64000},
                    {"baseUrl": "https://cdn.example.com/high.m4s", "bandwidth": 192000},
                ]
            }
        }

    monkeypatch.setattr(d, "json", json_api)
    audio, title, mime, headers, canonical = await d.resolve(
        "https://www.bilibili.com/video/BV1EXAMPLE01/?spm=tracking"
    )
    assert title == "测试视频" and audio.endswith("/audio.m4s") and mime == "audio/mp4"
    assert len(seen) == 2 and all("subtitle" not in u for u in seen)
    assert "spm" not in canonical
    with pytest.raises(LinkError):
        await d.resolve("https://www.bilibili.com/video/BV1EXAMPLE01/?p=2")


@pytest.mark.asyncio
async def test_redirect_revalidated_and_connection_pinned(monkeypatch):
    seen = []

    async def address(host, port):
        seen.append(host)
        if host == "internal.example":
            raise LinkError("unsafe_link", "不支持")
        return "8.8.8.8"

    monkeypatch.setattr("glean.link_import.public_address", address)

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            pass

        def build_request(self, method, url, **kw):
            assert (
                url.host == "8.8.8.8"
                and kw["headers"]["Host"] == "public.example"
                and kw["extensions"]["sni_hostname"] == "public.example"
            )
            return httpx.Request(method, url)

        async def send(self, request, **kw):
            return httpx.Response(
                302, headers={"location": "http://internal.example/a"}, request=request
            )

    monkeypatch.setattr("glean.link_import.httpx.AsyncClient", lambda **kw: Client())
    with pytest.raises(LinkError):
        async with Downloader().response("https://public.example/audio"):
            pass
    assert seen == ["public.example", "internal.example"]


def test_link_reuses_file_upload_and_asr_with_idempotency_and_owner(tmp_path, monkeypatch):
    calls = []
    downloads = []

    def official(req):
        calls.append(req.url.path)
        return httpx.Response(
            200,
            headers={"X-Api-Status-Code": "20000000"},
            json={}
            if req.url.path.endswith("submit")
            else {"result": {"text": "测试链接转写", "utterances": []}},
        )

    class FakeFile(FileASR):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw, transport=httpx.MockTransport(official), poll_seconds=0.01)

    monkeypatch.setattr("glean.simple_asr.FileASR", FakeFile)

    async def download(self, url, path, progress):
        downloads.append(url)
        path.write_bytes(wav())
        progress(len(wav()), len(wav()))
        return "测试音频", "audio/wav", url

    monkeypatch.setattr(Downloader, "download", download)
    store = RecordingStore(tmp_path / "r.sqlite3")
    auth = AccountAuth(store)
    for user in ["alice", "bob"]:
        auth.bootstrap(user, password_hash("password"))
    app = create_app(
        Settings(
            public_origin="https://example.test",
            file_asr_provider="doubao",
            file_asr_key="fixture",
            doubao_asr_api_key="fixture",
        ),
        store,
        auth_manager=auth,
        secure_cookies=False,
    )
    with TestClient(app) as c:

        def login(name):
            return {
                "Authorization": "Bearer "
                + c.post(
                    "/api/auth/login",
                    json={"username": name, "password": "password", "client": "ios"},
                ).json()["access_token"]
            }

        a = login("alice")
        b = login("bob")
        body = {
            "url": "https://example.com/audio.wav",
            "client_import_id": "one",
            "title": "测试｜链接导入",
        }
        assert c.get("/api/asr/capabilities", headers=a).json()["link_import"]["enabled"]
        assert (
            c.post(
                "/api/asr/link-imports", json={**body, "url": "http://127.0.0.1/a"}, headers=a
            ).status_code
            == 422
        )
        value = c.post("/api/asr/link-imports", json=body, headers=a)
        assert value.status_code == 202, value.text
        jid = value.json()["id"]
        path = "/api/asr/link-imports/" + jid
        for _ in range(200):
            r = c.get(path, headers=a).json()
            if r["state"] in {"dispatched", "failed"}:
                break
            time.sleep(0.01)
        assert r["state"] == "dispatched", r
        rid = r["recording"]["recording_id"]
        assert r["recording"]["source_url"] == body["url"]
        assert c.get(path, headers=b).status_code == 404
        assert c.post("/api/asr/link-imports", json=body, headers=a).json()["id"] == jid
        assert (
            c.post(
                "/api/asr/link-imports",
                json={**body, "url": "https://example.com/other.wav"},
                headers=a,
            ).status_code
            == 409
        )
        for _ in range(200):
            record = c.get("/api/asr/recordings/" + rid, headers=a).json()
            if record["status"] == "completed":
                break
            time.sleep(0.01)
        assert record["latest_result"]["is_final"] and record["title"].startswith("测试")
        assert c.get("/api/asr/recordings/" + rid + "/audio", headers=a).content == wav()
        assert len(downloads) == 1 and len(calls) == 2
        assert (
            c.put(
                "/api/asr/recordings/" + rid + "/file",
                content=wav()[:-2],
                headers={**a, "Content-Type": "audio/wav"},
            ).status_code
            == 409
        )


def test_download_failure_no_record_no_asr_and_explicit_retry(tmp_path, monkeypatch):
    count = 0

    async def fail(*a, **kw):
        nonlocal count
        count += 1
        raise LinkError("link_download_failed", "下载失败")

    monkeypatch.setattr(Downloader, "download", fail)
    store = RecordingStore(tmp_path / "r.sqlite3")
    auth = AccountAuth(store)
    auth.bootstrap("alice", password_hash("password"))
    app = create_app(
        Settings(
            public_origin="https://example.test",
            file_asr_provider="doubao",
            file_asr_key="fixture",
        ),
        store,
        auth_manager=auth,
        secure_cookies=False,
    )
    with TestClient(app) as c:
        c.post("/api/auth/login", json={"username": "alice", "password": "password"})
        body = {"url": "https://example.com/a.mp3", "client_import_id": "failed"}
        jid = c.post("/api/asr/link-imports", json=body).json()["id"]
        for _ in range(100):
            r = c.get("/api/asr/link-imports/" + jid).json()
            if r["state"] == "failed":
                break
            time.sleep(0.01)
        assert r["state"] == "failed" and r["recording"] is None and count == 1
        time.sleep(0.03)
        assert count == 1
        c.post("/api/asr/link-imports", json=body)
        for _ in range(100):
            if count == 2:
                break
            time.sleep(0.01)
        assert count == 2
        with store.connect() as db:
            assert db.execute("SELECT COUNT(*) FROM recordings").fetchone()[0] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["oversize", "empty", "html", "stream_overflow"])
async def test_download_rejects_unsafe_payload_before_asr(tmp_path, monkeypatch, kind):
    from contextlib import asynccontextmanager

    import glean.link_import as module

    d = Downloader()
    monkeypatch.setattr(module, "MAX_FILE", 8)

    class Response:
        headers = {
            "content-type": "audio/mpeg",
            "content-length": "99" if kind == "oversize" else "0",
        }

        async def aiter_bytes(self, **kw):
            if kind == "empty":
                return
            yield b"123456789" if kind == "stream_overflow" else b"html"

    if kind == "html":
        Response.headers = {"content-type": "text/html"}

    @asynccontextmanager
    async def response(*a, **kw):
        yield Response(), "https://example.com/content"

    monkeypatch.setattr(d, "response", response)
    with pytest.raises(LinkError):
        await d.download("https://example.com/content", tmp_path / "a.part", lambda *a: None)


@pytest.mark.asyncio
async def test_restart_does_not_redownload_or_resubmit(tmp_path):
    from glean.link_import import LinkImports

    class Files:
        def status(self, rid, uid):
            return {"status": "processing"} if rid == "submitted" else None

    store = RecordingStore(tmp_path / "r.sqlite3")

    class App:
        routes = []

        class state:
            pass

    service = LinkImports(App(), store, Files(), None, None, None)
    for i, rid in [("one", None), ("two", "submitted")]:
        with store.connect() as db:
            db.execute(
                "INSERT INTO link_imports(id,owner_id,client_id,url,payload,state,recording_id,created_at) VALUES(?,?,?,?,?,'submitting',?,?)",
                (i, "owner", i, "https://example.com/a", "{}", rid, time.time()),
            )
    (service.root / "one.part").write_bytes(b"incomplete")
    await service.recover()
    assert service.row("one", "owner")["state"] == "failed"
    assert service.row("two", "owner")["state"] == "dispatched"
    assert not list(service.root.glob("*.part")) and not service.tasks
