import asyncio
import json
import threading
import time
from contextlib import asynccontextmanager

import pytest
from fake_asr import FakeOfficial
from fastapi.testclient import TestClient
from websockets.asyncio.server import serve

from glean.account_auth import AccountAuth, password_hash
from glean.core.config import Settings
from glean.core.domain import Problem
from glean.simple_asr import create_app as production_app
from glean.simple_asr import normalized
from glean.simple_asr_store import RecordingStore


def create_app(settings, store, **kwargs):
    auth = AccountAuth(store)
    auth.bootstrap("fixture", password_hash("fixture-password"))
    return production_app(settings, store, auth_manager=auth, secure_cookies=False, **kwargs)


def login(client):
    assert (
        client.post(
            "/api/auth/login", json={"username": "fixture", "password": "fixture-password"}
        ).status_code
        == 200
    )


def settings():
    return Settings(mode="test", asr_provider="doubao_cloud", doubao_asr_api_key="offline-only")


def new(client, name="fixture"):
    login(client)
    r = client.post("/api/asr/recordings", json={"client_recording_id": name})
    assert r.status_code == 201
    return r.json()


@pytest.mark.asyncio
@pytest.mark.parametrize("result_view", [None, "normalized_v1", "live_v2"])
async def test_fake_official_to_simple_websocket_and_store(tmp_path, result_view):
    fake = FakeOfficial(tmp_path)
    async with serve(fake.handler, "127.0.0.1", 0) as upstream:
        from dataclasses import replace

        s = replace(
            settings(), doubao_asr_url=f"ws://127.0.0.1:{upstream.sockets[0].getsockname()[1]}"
        )
        store = RecordingStore(tmp_path / "recordings.sqlite3")
        app = create_app(s, store)

        def client_flow():
            with TestClient(app) as client:
                login(client)
                caps = client.get("/api/asr/capabilities").json()
                assert (
                    caps["packet_ms"],
                    caps["packet_samples"],
                    caps["packet_bytes"],
                    caps["max_packet_bytes"],
                ) == (150, 2400, 4800, 6400)
                item = new(client)
                messages = []
                stream_url = item["stream_url"] + (
                    "?result_view=" + result_view if result_view else ""
                )
                with client.websocket_connect(stream_url) as ws:
                    opened = ws.receive_json()
                    assert opened["type"] == "open"
                    assert opened.get("result_view") == result_view
                    # Input can arrive before official initialization has replied.
                    for _ in range(4):
                        ws.send_bytes(bytes(4800))
                    ws.send_bytes(bytes(34))
                    ws.send_json({"type": "finish"})
                    while True:
                        event = ws.receive_json()
                        messages.append(event)
                        if event["type"] == "result" and event["is_final"]:
                            break
                    from starlette.websockets import WebSocketDisconnect

                    with pytest.raises(WebSocketDisconnect) as closed:
                        ws.receive_json()
                    assert closed.value.code == 1000
                result = client.get(item["result_url"]).json()
                assert result["status"] == "completed"
                full = result["latest_result"]
                assert (
                    full
                    if result_view is None
                    else {k: v for k, v in full.items() if k != "raw_result"}
                ) == messages[-1]
                assert ("raw_result" in messages[-1]) == (result_view is None)
                assert [x["version"] for x in messages] == list(range(1, len(messages) + 1))
                assert messages[-1]["text"] == "离线测试一。离线测试二。"
                assert [u["speaker_id"] for u in messages[-1]["utterances"]] == ["1", "2"]
                assert full["raw_result"]["utterances"][1]["additions"]["speaker"] == "2"
                diagnostics = client.get(
                    f"/api/asr/recordings/{item['recording_id']}/diagnostics"
                ).json()["diagnostics"]
                assert diagnostics["outcome"] == "completed"
                assert diagnostics["counts"]["sent_bytes"] == 19234
                assert diagnostics["counts"]["sent_samples"] == 9617
                assert (
                    diagnostics["times_ms"]["native_final_saved_ms"]
                    <= diagnostics["times_ms"]["client_final_send_completed_ms"]
                )
                assert any(
                    event["event"] == "server_requested_close_ms" and event["close_code"] == 1000
                    for event in diagnostics["recent_events"]
                )
                with client.websocket_connect(item["stream_url"]) as ws:
                    assert ws.receive_json()["code"] == "stream_not_available"
                return item

        await asyncio.to_thread(client_flow)
    assert len(fake.runs) == 1 and fake.runs[0]["bytes"] == 19234 and fake.runs[0]["finished"]
    with store.connect() as db:
        assert db.execute("SELECT count(*) FROM result_versions").fetchone()[0] >= 1
    assert store.path.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize(
    "query",
    ["result_view=unknown", "result_view=", "result_view=normalized_v1&result_view=normalized_v1"],
)
def test_invalid_result_view_preserves_created_record_and_resource_slot(tmp_path, query):
    from starlette.websockets import WebSocketDisconnect

    calls = []

    class Store(RecordingStore):
        def begin(self, *args):
            calls.append("begin")
            return super().begin(*args)

    @asynccontextmanager
    async def factory(*args):
        calls.append("provider")
        raise Problem(
            "ASR_CLOUD_ERROR",
            "safe mapped error",
            503,
            {
                "local_stage": "receive",
                "status_code": 45000081,
                "cloud_request_id": "fixture-request",
                "cloud_logid": "fixture-log",
            },
        )
        yield

    store = Store(tmp_path / "r.sqlite3")
    with TestClient(create_app(settings(), store, session_factory=factory)) as client:
        item = new(client)
        assert client.get("/api/asr/capabilities").json()["stream_result_views"] == [
            "normalized_v1",
            "live_v2",
        ]
        with client.websocket_connect(item["stream_url"] + "?" + query) as ws:
            assert ws.receive_json() == {
                "type": "error",
                "code": "invalid_result_view",
                "stage": "open",
                "message": "不支持的结果投影",
            }
            with pytest.raises(WebSocketDisconnect) as closed:
                ws.receive_json()
            assert closed.value.code == 4400
        assert not calls and store.get(item["recording_id"])["status"] == "created"
        # The rejected socket has not occupied the microphone slot or begun ASR.
        with client.websocket_connect(item["stream_url"] + "?result_view=normalized_v1") as ws:
            assert ws.receive_json()["type"] == "open"
            error = ws.receive_json()
            assert error["code"] == "ASR_CLOUD_ERROR" and error["stage"] == "receive"
            assert error["details"]["cloud_logid"] == "fixture-log"
            assert error["details"]["status_code"] == 45000081
        assert calls == ["begin", "provider"]
        foreign = store.create("foreign", "", owner_id="different-owner")
        with pytest.raises(WebSocketDisconnect) as denied:
            with client.websocket_connect(f"/api/asr/recordings/{foreign['id']}/stream?{query}"):
                pass
        assert denied.value.code == 4404
        assert calls == ["begin", "provider"]


def test_null_times_speaker_and_full_snapshot_replacement(tmp_path):
    u = normalized({"text": "x", "utterances": [{"text": "x", "words": [{"text": "x"}]}]})[
        "utterances"
    ][0]
    assert u["speaker_id"] is None and u["start_ms"] is None and u["words"][0]["end_ms"] is None
    store = RecordingStore(tmp_path / "r.sqlite3")
    rid = store.create("one", "")["id"]
    assert store.begin(rid)
    one = store.save(
        rid,
        {"type": "result", "text": "旧草稿", "utterances": [], "raw_result": {}, "is_final": False},
    )
    two = store.save(
        rid,
        {
            "type": "result",
            "text": "修订全文",
            "utterances": [],
            "raw_result": {},
            "is_final": False,
        },
    )
    assert (
        two["version"] == one["version"] + 1
        and store.get(rid)["latest_result"]["text"] == "修订全文"
    )
    store.stop(rid, "disconnected")
    assert store.save(rid, {**two, "text": "迟到覆盖"}) is None
    assert store.get(rid)["latest_result"]["text"] == "修订全文"


def test_auth_identity_and_foreign_origin(tmp_path):
    with TestClient(create_app(settings(), RecordingStore(tmp_path / "r.sqlite3"))) as c:
        assert c.get("/api/auth/me").status_code == 401
        assert (
            c.get("/api/auth/me", headers={"Authorization": "Bearer device-fixture"}).status_code
            == 401
        )
        login(c)
        assert c.get("/api/auth/me").json()["user"]["username"] == "fixture"
        assert c.get("/api/asr/identity").status_code == 410
        assert (
            c.post(
                "/api/asr/recordings",
                json={"client_recording_id": "x"},
                headers={"Origin": "https://evil.invalid"},
            ).status_code
            == 403
        )
        r = new(c)
        with c.websocket_connect(r["stream_url"]) as ws:
            assert ws.receive_json()["type"] == "open"
            ws.send_json({"type": "cancel"})
            assert ws.receive_json()["type"] == "cancelled"


def test_cancel_or_disconnect_after_finish_closes_upstream(tmp_path):
    for explicit in [True, False]:
        closed = threading.Event()
        ended = threading.Event()

        class Session:
            async def send_audio(self, *args):
                pass

            async def end(self, *args):
                ended.set()

            async def messages(self):
                yield {
                    "type": "snapshot",
                    "raw_result": {"text": "saved partial", "utterances": []},
                    "request_id": "fixture",
                    "logid": None,
                }
                await asyncio.Event().wait()

        @asynccontextmanager
        async def factory(*args):
            try:
                yield Session()
            finally:
                closed.set()

        store = RecordingStore(tmp_path / str(explicit) / "r.sqlite3")
        with TestClient(create_app(settings(), store, session_factory=factory)) as c:
            item = new(c)
            with c.websocket_connect(item["stream_url"]) as ws:
                assert ws.receive_json()["type"] == "open"
                assert ws.receive_json()["type"] == "result"
                ws.send_bytes(bytes(4800))
                ws.send_json({"type": "finish"})
                assert ended.wait(1)
                if explicit:
                    ws.send_json({"type": "cancel"})
                    assert ws.receive_json()["type"] == "cancelled"
            assert closed.wait(1)
            saved = c.get(item["result_url"]).json()
            assert saved["status"] == ("cancelled" if explicit else "disconnected")
            assert (
                saved["latest_result"]["text"] == "saved partial"
                and saved["latest_result"]["is_final"] is False
            )


def test_save_failure_warns_but_keeps_owned_provider_until_user_cancel(tmp_path):
    class BrokenStore(RecordingStore):
        def save(self, *args):
            raise OSError("private disk path must not leak")

        def stop(self, *args):
            raise OSError("second private disk failure")

    closed = threading.Event()

    class Session:
        async def send_audio(self, *args):
            pass

        async def end(self, *args):
            pass

        async def messages(self):
            yield {
                "type": "snapshot",
                "raw_result": {"text": "fixture", "utterances": []},
                "request_id": "fixture",
                "logid": None,
            }

    @asynccontextmanager
    async def factory(*args):
        try:
            yield Session()
        finally:
            closed.set()

    with TestClient(
        create_app(settings(), BrokenStore(tmp_path / "r.sqlite3"), session_factory=factory)
    ) as c:
        item = new(c)
        with c.websocket_connect(item["stream_url"]) as ws:
            assert ws.receive_json()["type"] == "open"
            warning = ws.receive_json()
            assert warning["type"] == "warning" and warning["code"] == "result_save_pending"
            assert "private disk" not in json.dumps(warning)
            assert not closed.is_set()
            ws.send_bytes(bytes(4800))
            ws.send_json({"type": "cancel"})
            assert ws.receive_json()["type"] == "cancelled"
        assert closed.wait(1)


def test_slow_client_send_keeps_provider_until_explicit_cancel(tmp_path, monkeypatch):
    from starlette.websockets import WebSocket

    original = WebSocket.send_text
    closed = threading.Event()

    async def blocked(self, value):
        if json.loads(value).get("type") == "result":
            await asyncio.Event().wait()
        return await original(self, value)

    monkeypatch.setattr(WebSocket, "send_text", blocked)

    class Session:
        async def send_audio(self, *args):
            pass

        async def end(self, *args):
            pass

        async def messages(self):
            yield {
                "type": "snapshot",
                "raw_result": {"text": "persist before slow send", "utterances": []},
                "request_id": "fixture",
                "logid": None,
            }
            await asyncio.Event().wait()

    @asynccontextmanager
    async def factory(*args):
        try:
            yield Session()
        finally:
            closed.set()

    store = RecordingStore(tmp_path / "r.sqlite3")
    with TestClient(create_app(settings(), store, session_factory=factory, send_timeout=0.02)) as c:
        item = new(c)
        with c.websocket_connect(item["stream_url"]) as ws:
            assert ws.receive_json()["type"] == "open"
            # Persisted result delivery may be slow without ending ASR.
            import time

            deadline = time.monotonic() + 1
            while (
                not store.get(item["recording_id"])["latest_result"] and time.monotonic() < deadline
            ):
                time.sleep(0.005)
            assert not closed.is_set()
            ws.send_json({"type": "cancel"})
            assert ws.receive_json()["type"] == "cancelled"
        assert closed.wait(1)
        row = c.get(item["result_url"]).json()
        assert row["latest_result"]["text"] == "persist before slow send"


def test_actual_official_speaker_id_in_additions_is_preserved():
    result = normalized(
        {
            "text": "fixture",
            "utterances": [{"text": "fixture", "additions": {"speaker_id": "0"}, "words": []}],
        }
    )
    assert result["utterances"][0]["speaker_id"] == "0"


def test_transient_db_save_lock_does_not_close_healthy_upstream_and_final_recovers(tmp_path):
    class LockedStore(RecordingStore):
        attempts = 0

        def save(self, *args):
            self.attempts += 1
            if self.attempts <= 2:
                raise OSError("synthetic db lock")
            return super().save(*args)

    closed = threading.Event()
    received = []

    class Session:
        def __init__(self):
            self.ended = asyncio.Event()

        async def send_audio(self, seq, start, pcm):
            received.append((seq, start, len(pcm)))

        async def end(self, *args):
            self.ended.set()

        async def messages(self):
            yield {
                "type": "snapshot",
                "raw_result": {"text": "still live", "utterances": []},
                "request_id": "one",
                "logid": None,
            }
            await self.ended.wait()
            yield {
                "type": "final",
                "raw_result": {"text": "real final", "utterances": []},
                "request_id": "one",
                "logid": None,
            }

    @asynccontextmanager
    async def factory(*args):
        try:
            yield Session()
        finally:
            closed.set()

    store = LockedStore(tmp_path / "r.sqlite3")
    with TestClient(create_app(settings(), store, session_factory=factory)) as c:
        item = new(c)
        with c.websocket_connect(item["stream_url"]) as ws:
            assert ws.receive_json()["type"] == "open"
            assert ws.receive_json()["type"] == "warning"
            assert not closed.is_set()
            for _ in range(20):
                ws.send_bytes(bytes(4800))
            ws.send_json({"type": "finish"})
            while True:
                message = ws.receive_json()
                if message["type"] == "result" and message["is_final"]:
                    break
            assert message["text"] == "real final"
        assert closed.wait(1)
        assert len(received) == 20 and [r[0] for r in received] == list(range(1, 21))
        assert c.get(item["result_url"]).json()["status"] == "completed"


def test_auth_and_owned_row_db_exceptions_are_not_proven_revocation(tmp_path):
    class Store(RecordingStore):
        fail_next_get = False

        def get(self, *args):
            if self.fail_next_get:
                self.fail_next_get = False
                raise OSError("synthetic metadata read lock")
            return super().get(*args)

    store = Store(tmp_path / "r.sqlite3")
    auth = AccountAuth(store)
    auth.bootstrap("fixture", password_hash("fixture-password"))
    original_resolve = auth.resolve
    fail_auth = {"next": False, "count": 0}

    def resolve(token):
        if fail_auth["next"]:
            fail_auth["next"] = False
            fail_auth["count"] += 1
            raise OSError("synthetic auth db lock")
        return original_resolve(token)

    auth.resolve = resolve
    closed = threading.Event()
    received = []

    class Session:
        def __init__(self):
            self.ended = asyncio.Event()

        async def send_audio(self, *args):
            received.append(args)

        async def end(self, *args):
            self.ended.set()

        async def messages(self):
            yield {
                "type": "snapshot",
                "raw_result": {"text": "live", "utterances": []},
                "request_id": "same",
                "logid": None,
            }
            await self.ended.wait()
            yield {
                "type": "final",
                "raw_result": {"text": "final", "utterances": []},
                "request_id": "same",
                "logid": None,
            }

    @asynccontextmanager
    async def factory(*args):
        try:
            yield Session()
        finally:
            closed.set()

    app = production_app(
        settings(), store, session_factory=factory, auth_manager=auth, secure_cookies=False
    )
    with TestClient(app) as c:
        item = new(c)
        with c.websocket_connect(item["stream_url"]) as ws:
            assert ws.receive_json()["type"] == "open"
            assert ws.receive_json()["type"] == "result"
            fail_auth["next"] = True
            store.fail_next_get = True
            for _ in range(23):
                ws.send_bytes(bytes(4800))
                time.sleep(0.1)
            assert not closed.is_set() and fail_auth["count"] == 1
            ws.send_json({"type": "finish"})
            while True:
                message = ws.receive_json()
                if message["type"] == "result" and message["is_final"]:
                    break
        assert closed.wait(1) and len(received) == 23


def test_upstream_error_preserves_last_complete_partial_before_owned_cleanup(tmp_path):
    closed = threading.Event()

    class Session:
        async def send_audio(self, *args):
            pass

        async def messages(self):
            yield {
                "type": "snapshot",
                "raw_result": {"text": "last partial before real vendor error", "utterances": []},
                "request_id": "fixture",
                "logid": None,
            }
            raise Problem(
                "ASR_CLOUD_ERROR",
                "fixture upstream error",
                503,
                {"status_code": 45000081, "local_stage": "receive"},
            )

    @asynccontextmanager
    async def factory(*args):
        try:
            yield Session()
        finally:
            closed.set()

    store = RecordingStore(tmp_path / "r.sqlite3")
    with TestClient(create_app(settings(), store, session_factory=factory)) as c:
        item = new(c)
        with c.websocket_connect(item["stream_url"]) as ws:
            assert ws.receive_json()["type"] == "open"
            while ws.receive_json()["type"] != "error":
                pass
        assert closed.wait(1)
        row = c.get(item["result_url"]).json()
        assert (
            row["status"] == "failed"
            and row["latest_result"]["text"] == "last partial before real vendor error"
        )
        assert row["latest_result"]["is_final"] is False
