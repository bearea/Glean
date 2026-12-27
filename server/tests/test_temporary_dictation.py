import asyncio
import io
import json
import struct
import threading
import wave

import httpx
import pytest
from fastapi.testclient import TestClient

from glean.account_auth import AccountAuth, password_hash
from glean.core.config import Settings
from glean.simple_asr import create_app
from glean.simple_asr_store import RecordingStore


def setup(tmp_path):
    store = RecordingStore(tmp_path / "r.sqlite3")
    auth = AccountAuth(store)
    for name in ["alice", "bob"]:
        auth.bootstrap(name, password_hash("pass"))
    app = create_app(
        Settings(
            public_origin="https://example.test",
            mode="test",
            file_asr_key="file-fixture",
            file_asr_provider="doubao",
        ),
        store,
        auth_manager=auth,
        secure_cookies=False,
    )
    return store, app, app.state.temporary_dictation


def login(c, user="alice"):
    return {
        "Authorization": "Bearer "
        + c.post(
            "/api/auth/login", json={"username": user, "password": "pass", "client": "ios"}
        ).json()["access_token"]
    }


def audio(frames=3200):
    value = io.BytesIO()
    with wave.open(value, "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", ""))
        wav.writeframes((struct.pack("<hh", 1024, -1024) * ((frames + 1) // 2))[: frames * 2])
    return value.getvalue()


def success():
    return httpx.Response(
        200,
        headers={"X-Api-Status-Code": "20000000"},
        json={"result": {"text": "会议明天九点开始。"}},
    )


def test_temporary_transcribe_auth_validation_ram_only_and_idempotency(tmp_path):
    store, app, service = setup(tmp_path)
    calls = []
    tokens = []
    raw = audio()

    async def provider(request):
        calls.append(request)
        if request.url.path.endswith("submit"):
            payload = json.loads(request.content)
            token = payload["audio"]["url"].rsplit("/", 1)[1]
            tokens.append(token)
            assert (
                service.source(token) == raw
                and request.headers["X-Api-Resource-Id"] == "volc.seedasr.auc"
            )
            return httpx.Response(200, headers={"X-Api-Status-Code": "20000000"})
        return success()

    service.transport = httpx.MockTransport(provider)
    with TestClient(app) as c:
        url = "/api/asr/dictation/transcriptions/request-one"
        assert c.post(url, content=raw, headers={"Content-Type": "audio/wav"}).status_code == 401
        a = login(c)
        b = login(c, "bob")
        h = {**a, "Content-Type": "audio/wav"}
        assert c.post(url, content=b"x", headers=h).status_code == 422
        assert c.post(url, content=bytes(2_000_001), headers=h).status_code == 413
        assert c.post(url, content=audio(60 * 16000 + 1), headers=h).status_code == 422
        assert not calls
        first = c.post(url, content=raw, headers=h)
        assert (
            first.status_code == 200
            and first.json()["text"] == "会议明天九点开始。"
            and first.json()["cached"] is False
            and first.json()["diagnostics"]["pcm_peak"] == 1024
        )
        assert not service.sources and all("audio" not in e for e in service.entries.values())
        assert c.get("/api/asr/dictation-source/" + tokens[0]).status_code == 404
        retry = c.post(url, content=raw, headers=h)
        assert retry.json()["cached"] and len(calls) == 2
        assert c.post(url, content=audio(3201), headers=h).status_code == 409
        assert c.delete(url, headers=b).status_code == 404
        assert (
            c.post(url, content=raw, headers={**b, "Content-Type": "audio/wav"}).status_code == 200
            and len(calls) == 4
        )
        with store.connect() as db:
            for table in [
                "recordings",
                "file_jobs",
                "meeting_outputs",
                "chat_messages",
                "folder_jobs",
            ]:
                assert db.execute("SELECT count(*) FROM " + table).fetchone()[0] == 0
        assert not list((tmp_path / "audio").rglob("*.wav"))


def test_temporary_cancel_source_revoke_busy_and_owner(tmp_path):
    store, app, service = setup(tmp_path)
    entered = threading.Event()
    released = threading.Event()
    seen = []
    result = []

    async def provider(request):
        if request.url.path.endswith("submit"):
            seen.append(json.loads(request.content)["audio"]["url"])
            return httpx.Response(200, headers={"X-Api-Status-Code": "20000000"})
        entered.set()
        while not released.is_set():
            await asyncio.sleep(0.01)
        return success()

    service.transport = httpx.MockTransport(provider)
    with TestClient(app) as c:
        a = login(c)
        b = login(c, "bob")
        h = {**a, "Content-Type": "audio/wav"}
        url = "/api/asr/dictation/transcriptions/cancel-me"
        thread = threading.Thread(
            target=lambda: result.append(c.post(url, content=audio(), headers=h))
        )
        thread.start()
        try:
            assert entered.wait(2)
            path = "/api/asr/dictation-source/" + seen[0].rsplit("/", 1)[1]
            assert c.get(path).content == audio()
            assert c.delete(url, headers=b).status_code == 404
            assert c.post(url, content=audio(), headers=h).status_code == 409
            assert (
                c.post(
                    "/api/asr/dictation/transcriptions/other", content=audio(), headers=h
                ).json()["error"]["code"]
                == "microphone_in_use"
            )
            assert c.delete(url, headers=a).status_code == 204
        finally:
            released.set()
            thread.join(3)
        assert (
            not thread.is_alive()
            and result[0].status_code == 409
            and c.get(path).status_code == 404
            and not service.sources
        )
        assert c.post(url, content=audio(), headers=h).status_code == 409
        assert (
            c.post("/api/asr/dictation/transcriptions/new", content=audio(), headers=h).status_code
            == 200
        )


def test_temporary_failure_revokes_audio_and_query_only_retry(tmp_path):
    store, app, service = setup(tmp_path)
    calls = []
    mode = {"fail": True}

    async def provider(request):
        calls.append(request.url.path)
        if request.url.path.endswith("submit"):
            return httpx.Response(200, headers={"X-Api-Status-Code": "20000000"})
        if mode["fail"]:
            return httpx.Response(500, json={"private": "must-not-leak"})
        return success()

    service.transport = httpx.MockTransport(provider)
    with TestClient(app) as c:
        h = {**login(c), "Content-Type": "audio/wav"}
        url = "/api/asr/dictation/transcriptions/retry"
        failed = c.post(url, content=audio(), headers=h)
        assert failed.status_code == 502 and "private" not in failed.text and not service.sources
        assert all("audio" not in e for e in service.entries.values())
        mode["fail"] = False
        assert c.post(url, content=audio(), headers=h).status_code == 200
        assert (
            sum(p.endswith("submit") for p in calls) == 1
            and sum(p.endswith("query") for p in calls) == 2
        )


def test_temporary_logout_stops_query_and_revokes_source(tmp_path):
    store, app, service = setup(tmp_path)
    entered = threading.Event()
    result = []

    async def provider(request):
        if request.url.path.endswith("submit"):
            return httpx.Response(200, headers={"X-Api-Status-Code": "20000000"})
        entered.set()
        await asyncio.Event().wait()

    service.transport = httpx.MockTransport(provider)
    with TestClient(app) as c:
        a = login(c)
        thread = threading.Thread(
            target=lambda: result.append(
                c.post(
                    "/api/asr/dictation/transcriptions/logout",
                    content=audio(),
                    headers={**a, "Content-Type": "audio/wav"},
                )
            )
        )
        thread.start()
        assert entered.wait(2)
        c.post("/api/auth/logout", headers=a)
        thread.join(3)
        assert (
            not thread.is_alive()
            and result[0].status_code == 401
            and not service.sources
            and not service.active_audio
        )
        assert all("audio" not in e for e in service.entries.values())


def test_temporary_uncertain_submit_only_queries_same_provider_id(tmp_path):
    store, app, service = setup(tmp_path)
    ids = []

    async def provider(request):
        ids.append((request.url.path, request.headers["X-Api-Request-Id"]))
        if request.url.path.endswith("submit"):
            raise httpx.ReadTimeout("private network detail")
        return success()

    service.transport = httpx.MockTransport(provider)
    with TestClient(app) as c:
        response = c.post(
            "/api/asr/dictation/transcriptions/uncertain",
            content=audio(),
            headers={**login(c), "Content-Type": "audio/wav"},
        )
        assert (
            response.status_code == 200
            and len(ids) == 2
            and ids[0][1] == ids[1][1]
            and not service.sources
        )


@pytest.mark.asyncio
async def test_temporary_request_cancellation_releases_provider_and_audio(tmp_path):
    store, app, service = setup(tmp_path)
    entered = asyncio.Event()
    closed = asyncio.Event()

    async def provider(request):
        if request.url.path.endswith("submit"):
            return httpx.Response(200, headers={"X-Api-Status-Code": "20000000"})
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            closed.set()

    service.transport = httpx.MockTransport(provider)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://testserver"
    ) as c:
        result = await c.post(
            "/api/auth/login", json={"username": "alice", "password": "pass", "client": "ios"}
        )
        h = {
            "Authorization": "Bearer " + result.json()["access_token"],
            "Content-Type": "audio/wav",
        }
        task = asyncio.create_task(
            c.post("/api/asr/dictation/transcriptions/disconnect", content=audio(), headers=h)
        )
        await asyncio.wait_for(entered.wait(), 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert (
            closed.is_set()
            and not service.sources
            and not service.active_audio
            and all("audio" not in e for e in service.entries.values())
        )


def test_zero_pcm_rejected_before_provider_with_exact_diagnostics(tmp_path):
    import hashlib

    store, app, service = setup(tmp_path)
    calls = []

    async def provider(request):
        calls.append(request)
        raise AssertionError("zero PCM must not be billed")

    service.transport = httpx.MockTransport(provider)
    value = io.BytesIO()
    pcm = bytes(103680 * 2)
    with wave.open(value, "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", ""))
        wav.writeframes(pcm)
    raw = value.getvalue()
    with TestClient(app) as c:
        response = c.post(
            "/api/asr/dictation/transcriptions/zero",
            content=raw,
            headers={**login(c), "Content-Type": "audio/wav"},
        )
        assert response.status_code == 422
        error = response.json()["error"]
        assert error["code"] == "empty_audio_signal"
        d = error["diagnostics"]
        assert (
            d["pcm_peak"] == d["pcm_rms"] == 0
            and d["duration_ms"] == 6480
            and d["wav_bytes"] == 207404
            and d["pcm_sha256"] == hashlib.sha256(pcm).hexdigest()
            and d["wav_sha256"] == hashlib.sha256(raw).hexdigest()
        )
        assert not calls and not service.sources and not service.entries
