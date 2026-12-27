import asyncio
import copy
import time
import uuid
from contextlib import asynccontextmanager

from fastapi.testclient import TestClient
from test_simple_asr import create_app, new, settings

from glean.simple_asr_store import RecordingStore


def test_resume_replaces_only_current_segment_and_closes_previous(tmp_path, monkeypatch):
    runs = []
    scheduled = []
    from glean.meeting_intelligence import Intelligence

    monkeypatch.setattr(
        Intelligence,
        "schedule",
        lambda self, row, kind: scheduled.append((kind, copy.deepcopy(row))),
    )

    class Session:
        def __init__(self, index):
            self.index = index
            self.events = asyncio.Queue()
            self.closed = False

        async def send_audio(self, seq, start, pcm):
            text = f"段{self.index}草稿"
            await self.events.put(
                {
                    "type": "snapshot",
                    "raw_result": {
                        "text": text,
                        "utterances": [
                            {
                                "text": text,
                                "start_time": 0,
                                "end_time": 150,
                                "additions": {"speaker": "1"},
                                "words": [{"text": text, "start_time": 0, "end_time": 100}],
                            }
                        ],
                    },
                    "request_id": str(self.index),
                    "logid": None,
                }
            )

        async def end(self, *args):
            text = f"段{self.index}定稿"
            await self.events.put(
                {
                    "type": "final",
                    "raw_result": {
                        "text": text,
                        "utterances": [
                            {
                                "text": text,
                                "start_time": 0,
                                "end_time": 150,
                                "additions": {"speaker": "1"},
                                "words": [{"text": text, "start_time": 0, "end_time": 100}],
                            }
                        ],
                    },
                    "request_id": str(self.index),
                    "logid": None,
                }
            )

        async def messages(self):
            while True:
                yield await self.events.get()

    @asynccontextmanager
    async def factory(_settings, metadata):
        if runs:
            assert runs[-1].closed
        session = Session(len(runs) + 1)
        session.metadata = metadata
        runs.append(session)
        try:
            yield session
        finally:
            session.closed = True

    store = RecordingStore(tmp_path / "r.db")
    app = create_app(settings(), store, session_factory=factory)
    with TestClient(app) as client:
        item = new(client)
        rid = item["recording_id"]
        url = item["stream_url"] + "?result_view=normalized_v1"
        with client.websocket_connect(url) as first:
            assert first.receive_json()["type"] == "open"
            first.send_bytes(bytes(4800))
            assert first.receive_json()["text"] == "段1草稿"
            segments = []
            for n in [2, 3]:
                sid = str(uuid.uuid4())
                segments.append(sid)
                with client.websocket_connect(
                    url + f"&resume=1&segment_id={sid}&offset_ms={(n - 1) * 150}"
                ) as current:
                    opened = current.receive_json()
                    assert opened["type"] == "open" and opened["segment_id"] == sid
                    assert current.receive_json()["type"] == "ready"
                    assert runs[-1].metadata["audio_session_id"] == sid
                    current.send_bytes(bytes(4800))
                    result = current.receive_json()
                    assert result["text"] == "\n".join(f"段{x}草稿" for x in range(1, n + 1))
                    assert result["utterances"][-1]["start_ms"] == (n - 1) * 150
                    assert result["utterances"][-1]["words"][0]["start_ms"] == (n - 1) * 150
                    assert all(u["speaker_id"] == "1" for u in result["utterances"])
                    assert not result["is_final"]
                    # A reused segment identity never causes another paid session.
                    with client.websocket_connect(
                        url + f"&resume=1&segment_id={sid}&offset_ms=0"
                    ) as duplicate:
                        assert duplicate.receive_json()["code"] == "segment_already_claimed"
                    assert len(runs) == n
                    if n == 3:
                        current.send_json({"type": "finish"})
                        final = current.receive_json()
                        assert final["is_final"] and final["final_source"] == "segmented_stream"
                        assert final["text"] == "段1草稿\n段2草稿\n段3定稿"
                        assert all(
                            p["sealed"] and not p["provider_final"]
                            for p in final["previous_segments"]
                        )
                        deadline = time.monotonic() + 1
                        while not scheduled and time.monotonic() < deadline:
                            time.sleep(0.005)
            assert len(runs) == 3
        row = store.get(rid)
        assert row["status"] == "completed" and row["version"] == 4
        summary = [r for kind, r in scheduled if kind == "summary"]
        assert len(summary) == 1
        assert summary[0]["latest_result"]["text"] == "段1草稿\n段2草稿\n段3定稿"
        with client.websocket_connect(
            url + f"&resume=1&segment_id={uuid.uuid4()}&offset_ms=450"
        ) as ended:
            assert ended.receive_json()["code"] == "stream_not_available"
        assert len(runs) == 3


def test_segment_store_token_guards_late_old_save_and_stop(tmp_path):
    store = RecordingStore(tmp_path / "r.db")
    rid = store.create("r", "", owner_id="owner")["id"]
    store.begin(rid, "owner")
    first = store.claim_segment(rid, "owner", "first", 0)
    assert first is not None
    partial = {"type": "result", "text": "原文", "utterances": [], "is_final": False}
    store.save(rid, partial, "first")
    store.stop(rid, "disconnected", segment_id="first")
    assert store.claim_segment(rid, "other", "second", 150, True) is None
    claimed = store.claim_segment(rid, "owner", "second", 150, True)
    assert claimed["base"]["text"] == "原文"
    assert store.save(rid, {**partial, "text": "迟到旧文"}, "first") is None
    store.stop(rid, "failed", segment_id="first")
    assert store.get(rid)["status"] == "streaming"
    assert store.get(rid)["latest_result"]["text"] == "原文"


def test_resume_security_and_resource_exclusion(tmp_path):
    import pytest
    from starlette.websockets import WebSocketDisconnect

    calls = []

    class Session:
        async def messages(self):
            await asyncio.Event().wait()
            yield

    @asynccontextmanager
    async def factory(*args):
        calls.append(args)
        yield Session()

    store = RecordingStore(tmp_path / "r.db")
    with TestClient(create_app(settings(), store, session_factory=factory)) as client:
        item = new(client)
        item["recording_id"]
        url = item["stream_url"]
        with client.websocket_connect(url) as ws:
            assert ws.receive_json()["type"] == "open"
            for suffix in [
                "resume=1&segment_id=bad&offset_ms=0",
                f"resume=1&segment_id={uuid.uuid4()}&offset_ms=NaN",
                f"resume=1&segment_id={uuid.uuid4()}&offset_ms=-1",
            ]:
                with client.websocket_connect(url + "?" + suffix) as bad:
                    assert bad.receive_json()["code"] == "invalid_segment"
            other = client.post("/api/asr/recordings", json={"client_recording_id": "other"}).json()
            with client.websocket_connect(
                other["stream_url"] + f"?resume=1&segment_id={uuid.uuid4()}&offset_ms=0"
            ) as busy:
                assert busy.receive_json()["code"] == "microphone_in_use"
            foreign = store.create("foreign", "", owner_id="foreign")["id"]
            with pytest.raises(WebSocketDisconnect) as denied:
                with client.websocket_connect(
                    f"/api/asr/recordings/{foreign}/stream?resume=1&segment_id={uuid.uuid4()}&offset_ms=0"
                ):
                    pass
            assert denied.value.code == 4404
            with client.websocket_connect("/api/asr/dictation/stream?context_id=fixture") as busy:
                assert busy.receive_json()["code"] == "microphone_in_use"
        assert len(calls) == 1


def test_initial_provider_final_without_user_finish_is_resumable_draft(tmp_path):
    calls = []

    class Session:
        async def messages(self):
            yield {
                "type": "final",
                "raw_result": {"text": "提前返回的实际文字", "utterances": []},
                "request_id": "first",
                "logid": None,
            }

    @asynccontextmanager
    async def factory(*args):
        calls.append(args)
        yield Session()

    store = RecordingStore(tmp_path / "r.db")
    with TestClient(create_app(settings(), store, session_factory=factory)) as client:
        item = new(client)
        with client.websocket_connect(item["stream_url"]) as ws:
            assert ws.receive_json()["type"] == "open"
            while ws.receive_json()["type"] != "error":
                pass
        row = store.get(item["recording_id"])
        assert row["status"] == "failed"
        assert (
            row["latest_result"]["text"] == "提前返回的实际文字"
            and not row["latest_result"]["is_final"]
        )
        with client.websocket_connect(
            item["stream_url"] + f"?resume=1&segment_id={uuid.uuid4()}&offset_ms=150"
        ) as resumed:
            assert resumed.receive_json()["type"] == "open"
            assert resumed.receive_json()["type"] == "ready"
            while resumed.receive_json()["type"] != "error":
                pass
        assert len(calls) == 2


def test_handoff_keeps_dictation_slot_until_old_upstream_closes(tmp_path):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    closing = threading.Event()
    release = threading.Event()
    calls = []

    class Session:
        async def messages(self):
            await asyncio.Event().wait()
            yield

    @asynccontextmanager
    async def factory(*args):
        index = len(calls)
        calls.append(index)
        try:
            yield Session()
        finally:
            if index == 0:
                closing.set()
                await asyncio.to_thread(release.wait)

    store = RecordingStore(tmp_path / "r.db")
    with (
        TestClient(create_app(settings(), store, session_factory=factory)) as client,
        ThreadPoolExecutor() as executor,
    ):
        item = new(client)
        with client.websocket_connect(item["stream_url"]) as initial:
            assert initial.receive_json()["type"] == "open"

            def resume():
                with client.websocket_connect(
                    item["stream_url"] + f"?resume=1&segment_id={uuid.uuid4()}&offset_ms=150"
                ) as ws:
                    assert ws.receive_json()["type"] == "open"
                    assert ws.receive_json()["type"] == "ready"
                    ws.send_json({"type": "cancel"})
                    assert ws.receive_json()["type"] == "cancelled"

            future = executor.submit(resume)
            try:
                assert closing.wait(2)
                with client.websocket_connect(
                    "/api/asr/dictation/stream?context_id=fixture"
                ) as busy:
                    assert busy.receive_json()["code"] == "microphone_in_use"
                assert len(calls) == 1
            finally:
                release.set()
            future.result(3)
        assert len(calls) == 2


def test_unconfirmed_remote_close_allows_explicit_resume_after_local_tasks_stop(tmp_path):
    from concurrent.futures import CancelledError
    from contextlib import suppress

    calls = []
    packets = []

    class Session:
        def __init__(self, index):
            self.index = index

        async def messages(self):
            await asyncio.Event().wait()
            yield

        async def send_audio(self, sequence, start, pcm):
            packets.append((self.index, bytes(pcm)))

    @asynccontextmanager
    async def factory(*args):
        index = len(calls)
        calls.append(args)
        try:
            yield Session(index)
        finally:
            if index == 0:
                raise RuntimeError("synthetic provider close failed")

    store = RecordingStore(tmp_path / "r.db")
    with TestClient(create_app(settings(), store, session_factory=factory)) as client:
        item = new(client)
        with suppress(CancelledError), client.websocket_connect(item["stream_url"]) as initial:
            assert initial.receive_json()["type"] == "open"
            initial.send_bytes(bytes(4800))
            deadline = time.monotonic() + 1
            while not packets and time.monotonic() < deadline:
                time.sleep(0.005)
            assert packets == [(0, bytes(4800))]
            with client.websocket_connect(
                item["stream_url"] + f"?resume=1&segment_id={uuid.uuid4()}&offset_ms=150"
            ) as resumed:
                assert resumed.receive_json()["type"] == "open"
                assert resumed.receive_json()["type"] == "ready"
                resumed.send_bytes(bytes([1]) * 4800)
                deadline = time.monotonic() + 1
                while len(packets) < 2 and time.monotonic() < deadline:
                    time.sleep(0.005)
                assert packets == [(0, bytes(4800)), (1, bytes([1]) * 4800)]
                resumed.send_json({"type": "cancel"})
                assert resumed.receive_json()["type"] == "cancelled"
            assert len(calls) == 2
        # The account slot is released, so another user-initiated recording works.
        next_item = client.post("/api/asr/recordings", json={"client_recording_id": "next"}).json()
        with client.websocket_connect(next_item["stream_url"]) as next_ws:
            assert next_ws.receive_json()["type"] == "open"
            next_ws.send_json({"type": "cancel"})
            assert next_ws.receive_json()["type"] == "cancelled"
