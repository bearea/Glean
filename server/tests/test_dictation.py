import asyncio
import threading
from contextlib import asynccontextmanager

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from glean.account_auth import AccountAuth, password_hash
from glean.core.config import Settings
from glean.simple_asr import create_app
from glean.simple_asr_store import RecordingStore


def setup(tmp_path):
    store = RecordingStore(tmp_path / "r.sqlite3")
    auth = AccountAuth(store)
    auth.bootstrap("alice", password_hash("pass"))
    auth.bootstrap("bob", password_hash("pass"))
    sessions = []
    closed = []

    class Session:
        def __init__(self):
            self.audio = []
            self.ended = asyncio.Event()
            self.end_args = None

        async def send_audio(self, seq, start, pcm):
            self.audio.append((seq, start, pcm))

        async def end(self, *args):
            self.end_args = args
            self.ended.set()

        async def messages(self):
            yield {
                "type": "snapshot",
                "text": "暂稿",
                "raw_result": {"text": "暂稿"},
                "request_id": "test",
                "logid": None,
            }
            await self.ended.wait()
            yield {
                "type": "final",
                "text": "完整尾音。",
                "raw_result": {"text": "完整尾音。"},
                "request_id": "test",
                "logid": None,
            }

    @asynccontextmanager
    async def factory(*args):
        session = Session()
        session.speaker_info = args[0].doubao_asr_speaker_info
        sessions.append(session)
        try:
            yield session
        finally:
            closed.append(session)

    app = create_app(
        Settings(mode="test", asr_provider="doubao_cloud", doubao_asr_api_key="offline"),
        store,
        auth_manager=auth,
        session_factory=factory,
        secure_cookies=False,
    )
    return store, app, sessions, closed


def login(c, name="alice"):
    return {
        "Authorization": "Bearer "
        + c.post(
            "/api/auth/login", json={"username": name, "password": "pass", "client": "ios"}
        ).json()["access_token"]
    }


def test_dictation_full_snapshot_tail_no_record_or_model(tmp_path):
    store, app, sessions, closed = setup(tmp_path)
    with TestClient(app) as c:
        h = login(c)
        with c.websocket_connect(
            "/api/asr/dictation/stream?context_id=draft-a",
            headers=h,
            subprotocols=["glean-dictation-v1"],
        ) as ws:
            opened = ws.receive_json()
            assert opened["type"] == "open" and opened["context_id"] == "draft-a"
            assert ws.accepted_subprotocol == "glean-dictation-v1"
            assert ws.receive_json()["text"] == "暂稿"
            ws.send_bytes(bytes(4800))
            ws.send_bytes(bytes(34))
            ws.send_json({"type": "finish"})
            result = ws.receive_json()
            assert (
                result["is_final"]
                and result["text"] == "完整尾音。"
                and result["session_id"] == opened["session_id"]
            )
        assert (
            len(sessions) == len(closed) == 1
            and sessions[0].end_args == (2, 2417)
            and not sessions[0].speaker_info
        )
        assert (
            result["native_final"]
            and result["version"] == 2
            and result["timing"]["finish_to_final_ms"] >= 0
        )
        assert [(seq, start, len(pcm)) for seq, start, pcm in sessions[0].audio] == [
            (1, 0, 4800),
            (2, 2400, 34),
        ]
        with store.connect() as db:
            for table in ["recordings", "meeting_outputs", "chat_messages", "folder_jobs"]:
                assert db.execute("SELECT count(*) FROM " + table).fetchone()[0] == 0


def test_dictation_auth_origin_missing_context_and_cancel_cleanup(tmp_path):
    store, app, sessions, closed = setup(tmp_path)
    with TestClient(app) as c:
        assert c.get("/api/asr/dictation-config").status_code == 401
        for headers, path, code in [({}, "?context_id=x", 4401)]:
            with pytest.raises(WebSocketDisconnect) as e:
                with c.websocket_connect("/api/asr/dictation/stream" + path, headers=headers):
                    pass
            assert e.value.code == code
        h = login(c)
        config = c.get("/api/asr/dictation-config", headers=h).json()
        assert (
            config["enabled"]
            and config["max_duration_seconds"] == 60
            and config["subprotocol"] == "glean-dictation-v1"
            and "key" not in str(config)
        )
        for headers, path, code in [
            ({**h, "Origin": "https://foreign.invalid"}, "?context_id=x", 4403),
            (h, "", 4422),
        ]:
            with pytest.raises(WebSocketDisconnect) as e:
                with c.websocket_connect("/api/asr/dictation/stream" + path, headers=headers):
                    pass
            assert e.value.code == code
        assert not sessions
        for action in ["cancel", "disconnect", "invalid", "logout"]:
            h = login(c)
            with c.websocket_connect(
                "/api/asr/dictation/stream?context_id=" + action, headers=h
            ) as ws:
                assert ws.receive_json()["type"] == "open"
                ws.receive_json()
                if action == "cancel":
                    ws.send_json({"type": "cancel"})
                    assert ws.receive_json()["type"] == "cancelled"
                if action == "invalid":
                    ws.send_bytes(b"x")
                    assert ws.receive_json()["code"] == "invalid_audio"
                if action == "logout":
                    c.post("/api/auth/logout", headers=h)
                    assert ws.receive_json()["code"] == "session_expired"
            assert len(closed) == len(sessions)


def test_dictation_excludes_other_mic_both_directions_and_owner_independent(tmp_path):
    store, app, sessions, closed = setup(tmp_path)
    with TestClient(app) as c:
        h = login(c)
        b = login(c, "bob")
        rid = c.post(
            "/api/asr/recordings", json={"client_recording_id": "meeting"}, headers=h
        ).json()["recording_id"]
        url = "/api/asr/recordings/" + rid + "/stream"
        with c.websocket_connect("/api/asr/dictation/stream?context_id=one", headers=h) as one:
            one.receive_json()
            one.receive_json()
            for path in ["/api/asr/dictation/stream?context_id=two", url]:
                with c.websocket_connect(path, headers=h) as blocked:
                    assert blocked.receive_json()["code"] == "microphone_in_use"
            assert store.get(rid)["status"] == "created"
            with c.websocket_connect(
                "/api/asr/dictation/stream?context_id=bob", headers=b
            ) as other:
                assert other.receive_json()["type"] == "open"
                other.receive_json()
                other.send_json({"type": "cancel"})
                other.receive_json()
            one.send_json({"type": "cancel"})
            one.receive_json()
        with c.websocket_connect(url, headers=h) as meeting:
            meeting.receive_json()
            meeting.receive_json()
            with c.websocket_connect(
                "/api/asr/dictation/stream?context_id=three", headers=h
            ) as blocked:
                assert blocked.receive_json()["code"] == "microphone_in_use"
            meeting.send_json({"type": "cancel"})
            meeting.receive_json()
        assert len(sessions) == len(closed) == 3


def test_dictation_backpressure_and_provider_error_cleanup(tmp_path):
    store = RecordingStore(tmp_path / "r.sqlite3")
    auth = AccountAuth(store)
    auth.bootstrap("alice", password_hash("pass"))
    closed = threading.Event()
    entered = threading.Event()
    mode = {"fail": False}

    class Slow:
        async def send_audio(self, *args):
            entered.set()
            await asyncio.Event().wait()

        async def messages(self):
            if mode["fail"]:
                raise RuntimeError("secret-provider-private-detail")
            await asyncio.Event().wait()
            yield

    @asynccontextmanager
    async def factory(*args):
        try:
            yield Slow()
        finally:
            closed.set()

    app = create_app(
        Settings(mode="test", asr_provider="doubao_cloud"),
        store,
        auth_manager=auth,
        session_factory=factory,
        secure_cookies=False,
    )
    with TestClient(app) as c:
        h = login(c)
        with c.websocket_connect("/api/asr/dictation/stream?context_id=slow", headers=h) as ws:
            ws.receive_json()
            ws.send_bytes(bytes(4800))
            assert entered.wait(1)
            for _ in range(9):
                ws.send_bytes(bytes(4800))
            # Slow upstream must not turn a tiny eight-packet guard into failure.
            ws.send_json({"type": "cancel"})
            assert ws.receive_json()["type"] == "cancelled"
        assert closed.wait(1)
        closed.clear()
        mode["fail"] = True
        with c.websocket_connect("/api/asr/dictation/stream?context_id=error", headers=h) as ws:
            assert ws.receive_json()["type"] == "open"
            error = ws.receive_json()
            assert error["type"] == "error" and "secret-provider" not in str(error)
        assert closed.wait(1)


@pytest.mark.parametrize("mode", ["early", "empty"])
def test_dictation_native_final_requires_finish_and_nonempty_text(tmp_path, mode):
    store = RecordingStore(tmp_path / "r.sqlite3")
    auth = AccountAuth(store)
    auth.bootstrap("alice", password_hash("pass"))
    closed = threading.Event()

    class Session:
        def __init__(self):
            self.end_seen = asyncio.Event()

        async def send_audio(self, *args):
            pass

        async def end(self, *args):
            self.end_seen.set()

        async def messages(self):
            if mode == "empty":
                await self.end_seen.wait()
            yield {"type": "final", "text": "过早结果" if mode == "early" else ""}

    @asynccontextmanager
    async def factory(*args):
        try:
            yield Session()
        finally:
            closed.set()

    app = create_app(
        Settings(mode="test", doubao_asr_api_key="offline"),
        store,
        auth_manager=auth,
        session_factory=factory,
        secure_cookies=False,
    )
    with TestClient(app) as c:
        h = login(c)
        with c.websocket_connect(
            "/api/asr/dictation/stream?context_id=final-test", headers=h
        ) as ws:
            assert ws.receive_json()["type"] == "open"
            if mode == "empty":
                ws.send_bytes(bytes(34))
                ws.send_json({"type": "finish"})
            error = ws.receive_json()
            assert error["type"] == "error" and error["code"] == (
                "asr_early_final" if mode == "early" else "empty_transcript"
            )
        assert closed.wait(1)


def test_dictation_cancel_after_finish_does_not_fake_final(tmp_path):
    store = RecordingStore(tmp_path / "r.sqlite3")
    auth = AccountAuth(store)
    auth.bootstrap("alice", password_hash("pass"))
    ended = threading.Event()
    closed = threading.Event()

    class Session:
        async def send_audio(self, *args):
            pass

        async def end(self, *args):
            ended.set()

        async def messages(self):
            yield {"type": "snapshot", "text": "仅内存暂稿"}
            await asyncio.Event().wait()

    @asynccontextmanager
    async def factory(*args):
        try:
            yield Session()
        finally:
            closed.set()

    app = create_app(
        Settings(mode="test", doubao_asr_api_key="offline"),
        store,
        auth_manager=auth,
        session_factory=factory,
        secure_cookies=False,
    )
    with TestClient(app) as c:
        h = login(c)
        with c.websocket_connect(
            "/api/asr/dictation/stream?context_id=tail-cancel", headers=h
        ) as ws:
            ws.receive_json()
            assert not ws.receive_json()["native_final"]
            ws.send_bytes(bytes(34))
            ws.send_json({"type": "finish"})
            assert ended.wait(1)
            ws.send_json({"type": "cancel"})
            assert ws.receive_json()["type"] == "cancelled"
        assert closed.wait(1)


def test_dictation_slow_browser_delivery_keeps_audio_feed_and_native_final(tmp_path, monkeypatch):
    from starlette.websockets import WebSocket

    original = WebSocket.send_json
    release = threading.Event()
    entered = threading.Event()

    async def blocked(self, value, mode="text"):
        if value.get("type") == "result" and not release.is_set():
            entered.set()
            await asyncio.to_thread(release.wait)
        return await original(self, value, mode)

    monkeypatch.setattr(WebSocket, "send_json", blocked)
    store, app, sessions, closed = setup(tmp_path)
    with TestClient(app) as c:
        with c.websocket_connect(
            "/api/asr/dictation/stream?context_id=slow-result", headers=login(c)
        ) as ws:
            assert ws.receive_json()["type"] == "open"
            assert entered.wait(1)
            for _ in range(20):
                ws.send_bytes(bytes(4800))
            import time

            until = time.monotonic() + 1
            while len(sessions[0].audio) < 20 and time.monotonic() < until:
                time.sleep(0.005)
            assert len(sessions[0].audio) == 20 and not closed
            release.set()
            ws.send_json({"type": "finish"})
            while True:
                value = ws.receive_json()
                if value.get("native_final"):
                    break
            assert value["text"] == "完整尾音。"
        assert len(sessions) == len(closed) == 1


@pytest.mark.parametrize("recording", [False, True])
def test_socket_rechecks_current_session_instead_of_initial_expiry(
    tmp_path, monkeypatch, recording
):
    import time

    resolve = AccountAuth.resolve

    def old_snapshot(self, token):
        account = resolve(self, token)
        if account:
            account["expires_at"] = time.time() + 0.1
        return account

    monkeypatch.setattr(AccountAuth, "resolve", old_snapshot)
    store, app, sessions, closed = setup(tmp_path)
    with TestClient(app) as c:
        h = login(c)
        if recording:
            rid = c.post(
                "/api/asr/recordings", json={"client_recording_id": "expiry-boundary"}, headers=h
            ).json()["recording_id"]
            path = "/api/asr/recordings/" + rid + "/stream"
        else:
            path = "/api/asr/dictation/stream?context_id=expiry-boundary"
        with c.websocket_connect(path, headers=h) as ws:
            ws.receive_json()
            ws.receive_json()
            time.sleep(1.2)
            ws.send_json({"type": "cancel"})
            assert ws.receive_json()["type"] == "cancelled"
