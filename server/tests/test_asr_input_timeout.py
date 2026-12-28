"""Offline lifecycle tests; shortened leases, no paid ASR or LLM calls."""

import asyncio
import threading
import time
import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from test_simple_asr import create_app, new, settings

from glean.simple_asr_store import RecordingStore


def setup(tmp_path, idle=0.25, final=0.25, stall_feed=False, final_on_end=False):
    runs = []

    class Session:
        def __init__(self):
            self.closed = threading.Event()
            self.events = asyncio.Queue()

        async def send_audio(self, *args):
            if stall_feed:
                await asyncio.Event().wait()
            await self.events.put(
                {
                    "type": "snapshot",
                    "raw_result": {"text": "已有暂稿", "utterances": []},
                    "request_id": "offline",
                    "logid": None,
                }
            )

        async def end(self, *args):
            if final_on_end:
                await self.events.put(
                    {
                        "type": "final",
                        "raw_result": {"text": "真实协议 final 测试", "utterances": []},
                        "request_id": "offline",
                        "logid": None,
                    }
                )

        async def messages(self):
            while True:
                try:
                    yield await asyncio.wait_for(self.events.get(), 0.03)
                except asyncio.TimeoutError:
                    yield {"type": "waiting", "stage": "send"}

    @asynccontextmanager
    async def factory(*args):
        run = Session()
        runs.append(run)
        try:
            yield run
        finally:
            run.closed.set()

    store = RecordingStore(tmp_path / "r.sqlite3")
    # Keep the accelerated lease independent of the production 200ms save cadence.
    app = create_app(
        settings(),
        store,
        session_factory=factory,
        audio_idle_timeout=idle,
        final_wait_timeout=final,
        snapshot_interval=0.02,
    )
    return app, store, runs


def until(ws, kind):
    while True:
        event = ws.receive_json()
        if event["type"] == kind:
            return event


def closed(ws):
    with pytest.raises(WebSocketDisconnect):
        while True:
            ws.receive_json()


def test_idle_without_first_audio_closes_despite_continuous_server_output(tmp_path):
    app, store, runs = setup(tmp_path)
    with TestClient(app) as client:
        item = new(client)
        with client.websocket_connect(item["stream_url"]) as ws:
            assert ws.receive_json()["type"] == "open"
            assert until(ws, "waiting")["stage"] == "send"
            assert until(ws, "error")["code"] == "asr_audio_idle_timeout"
            closed(ws)
        assert runs[0].closed.wait(1)
        row = store.get(item["recording_id"])
        assert row["status"] == "failed" and not row.get("latest_result")


def test_silent_pcm_renews_lease_then_pause_expires_and_resume_uses_new_provider(
    tmp_path, monkeypatch
):
    # Advance the relay's clock with audio, so a slow SQLite write or a descheduled
    # test client cannot simulate a pause. The event loop keeps its real clock.
    now = time.monotonic()
    monkeypatch.setattr(
        "glean.simple_asr.time", SimpleNamespace(time=time.time, monotonic=lambda: now)
    )
    app, store, runs = setup(tmp_path, idle=0.35)
    with TestClient(app) as client:
        item = new(client)
        rid = item["recording_id"]
        with client.websocket_connect(item["stream_url"]) as ws:
            assert ws.receive_json()["type"] == "open"
            for _ in range(9):
                ws.send_bytes(bytes(4800))
                assert until(ws, "result")["is_final"] is False
                now += 0.08
                time.sleep(0.08)
                assert not runs[0].closed.is_set()
            now += 0.35
            assert until(ws, "error")["code"] == "asr_audio_idle_timeout"
            closed(ws)
        assert runs[0].closed.wait(1)
        row = store.get(rid)
        assert row["latest_result"]["text"] == "已有暂稿" and not row["latest_result"]["is_final"]
        sid = str(uuid.uuid4())
        with client.websocket_connect(
            item["stream_url"] + f"?resume=1&segment_id={sid}&offset_ms=1350"
        ) as ws:
            assert ws.receive_json()["type"] == "open"
            assert ws.receive_json()["type"] == "ready"
            assert len(runs) == 2 and runs[0].closed.is_set()
            ws.send_bytes(bytes(4800))
            assert not until(ws, "result")["is_final"]
            ws.send_json({"type": "cancel"})
            assert until(ws, "cancelled")
        assert runs[1].closed.wait(1)


def test_late_final_cannot_overtake_a_pending_timeout_write(tmp_path, monkeypatch):
    app, store, runs = setup(tmp_path, idle=3, final=0.15)
    writing_failure = threading.Event()
    stop = store.stop

    def delayed_stop(rid, status, error=None, segment_id=None):
        if error and error["code"] == "asr_final_timeout":
            writing_failure.set()
            # Keep SQLite open to writes until the relay has stopped accepting results.
            runs[0].closed.wait(3)
        return stop(rid, status, error, segment_id)

    monkeypatch.setattr(store, "stop", delayed_stop)
    with TestClient(app) as client:
        item = new(client)
        with client.websocket_connect(item["stream_url"]) as ws:
            assert ws.receive_json()["type"] == "open"
            ws.send_bytes(bytes(4800))
            assert not until(ws, "result")["is_final"]
            ws.send_json({"type": "finish"})
            assert writing_failure.wait(3)
            client.portal.call(
                runs[0].events.put,
                {
                    "type": "final",
                    "raw_result": {"text": "迟到的结果", "utterances": []},
                    "request_id": "offline",
                    "logid": None,
                },
            )
            while (event := ws.receive_json())["type"] == "waiting":
                pass
            assert event["type"] == "error" and event["code"] == "asr_final_timeout"
            closed(ws)
        row = store.get(item["recording_id"])
        assert row["status"] == "failed"
        assert not row["latest_result"]["is_final"]


def test_finish_has_independent_deadline_repeated_finish_cannot_extend_it(tmp_path):
    app, store, runs = setup(tmp_path, idle=0.18, final=0.4)
    with TestClient(app) as client:
        item = new(client)
        with client.websocket_connect(item["stream_url"]) as ws:
            assert ws.receive_json()["type"] == "open"
            ws.send_bytes(bytes(4800))
            until(ws, "result")
            started = time.monotonic()
            ws.send_json({"type": "finish"})
            time.sleep(0.25)
            assert not runs[0].closed.is_set()
            ws.send_json({"type": "finish"})
            assert until(ws, "error")["code"] == "asr_final_timeout"
            closed(ws)
            assert time.monotonic() - started < 0.6
        assert runs[0].closed.wait(1)
        assert store.get(item["recording_id"])["latest_result"]["is_final"] is False


def test_timeout_cancels_blocked_upstream_audio_send(tmp_path):
    app, store, runs = setup(tmp_path, stall_feed=True)
    with TestClient(app) as client:
        item = new(client)
        with client.websocket_connect(item["stream_url"]) as ws:
            assert ws.receive_json()["type"] == "open"
            ws.send_bytes(bytes(4800))
            assert until(ws, "error")["code"] == "asr_audio_idle_timeout"
            closed(ws)
        assert runs[0].closed.wait(1)


def test_final_before_deadline_completes_without_timeout(tmp_path, monkeypatch):
    from glean.meeting_intelligence import Intelligence

    monkeypatch.setattr(Intelligence, "schedule", lambda *args: None)
    app, store, runs = setup(tmp_path, final_on_end=True)
    with TestClient(app) as client:
        item = new(client)
        with client.websocket_connect(item["stream_url"]) as ws:
            assert ws.receive_json()["type"] == "open"
            ws.send_bytes(bytes(4800))
            until(ws, "result")
            ws.send_json({"type": "finish"})
            assert until(ws, "result")["is_final"]
            closed(ws)
        assert runs[0].closed.wait(1)
        assert store.get(item["recording_id"])["status"] == "completed"


@pytest.mark.parametrize("changing", [True, False])
def test_finish_uses_changed_results_not_total_elapsed_or_heartbeats(
    tmp_path, monkeypatch, changing
):
    from glean.meeting_intelligence import Intelligence

    monkeypatch.setattr(Intelligence, "schedule", lambda *args: None)

    class Session:
        def __init__(self):
            self.ended = asyncio.Event()

        async def send_audio(self, *args):
            pass

        async def end(self, *args):
            self.ended.set()

        async def messages(self):
            await self.ended.wait()
            for i in range(9):
                await asyncio.sleep(0.06)
                yield {
                    "type": "snapshot",
                    "raw_result": {"text": str(i) if changing else "重复结果", "utterances": []},
                    "request_id": "offline",
                    "logid": None,
                }
            yield {
                "type": "final",
                "raw_result": {"text": "真实 final", "utterances": []},
                "request_id": "offline",
                "logid": None,
            }

    @asynccontextmanager
    async def factory(*args):
        yield Session()

    store = RecordingStore(tmp_path / "progress.sqlite3")
    with TestClient(
        create_app(
            settings(),
            store,
            session_factory=factory,
            audio_idle_timeout=0.2,
            final_wait_timeout=0.2,
        )
    ) as client:
        item = new(client)
        with client.websocket_connect(item["stream_url"]) as ws:
            assert ws.receive_json()["type"] == "open"
            ws.send_bytes(bytes(4800))
            ws.send_json({"type": "finish"})
            while True:
                event = ws.receive_json()
                if event["type"] == "error" or event.get("is_final"):
                    break
            if changing:
                assert (
                    event["is_final"] and store.get(item["recording_id"])["status"] == "completed"
                )
            else:
                assert event["code"] == "asr_final_timeout"
                assert not store.get(item["recording_id"])["latest_result"]["is_final"]


@pytest.mark.parametrize(
    "change,renews",
    [
        ("metadata", False),
        ("id", False),
        ("signature", False),
        ("repeat", False),
        ("text", True),
        ("turn_text", True),
        ("clear", True),
        ("remove", True),
        ("speaker", True),
        ("nested_speaker", True),
        ("start", True),
        ("end", True),
        ("definite", True),
        ("word_text", True),
        ("word_time", True),
    ],
)
def test_finishing_renews_only_for_recognition_changes(tmp_path, monkeypatch, change, renews):
    from glean.meeting_intelligence import Intelligence

    monkeypatch.setattr(Intelligence, "schedule", lambda *args: None)

    class Session:
        def __init__(self):
            self.ended = asyncio.Event()
            self.closed = threading.Event()

        async def send_audio(self, *args):
            pass

        async def end(self, *args):
            self.ended.set()

        async def messages(self):
            await self.ended.wait()
            for i in range(9):
                await asyncio.sleep(0.06)
                raw = {
                    "text": "当前正文",
                    "utterances": [
                        {
                            "id": "original",
                            "text": "当前正文",
                            "speaker_id": "0",
                            "start_time": 0,
                            "end_time": 100,
                            "definite": False,
                            "words": [{"text": "正文", "start_time": 0, "end_time": 100}],
                        }
                    ],
                    "additions": {"diagnostic_tick": i if change == "metadata" else 0},
                }
                row = raw["utterances"][0]
                odd = bool(i % 2)
                if change == "id":
                    row["id"] = str(i)
                elif change == "text":
                    raw["text"] += str(i)
                elif change == "turn_text":
                    row["text"] += str(i)
                elif change == "clear":
                    raw["text"] = "" if odd else "当前正文"
                    row["text"] = raw["text"]
                elif change == "remove":
                    raw["utterances"] = [] if odd else raw["utterances"]
                elif change == "speaker":
                    row["speaker_id"] = str(i % 2)
                elif change == "nested_speaker":
                    row.pop("speaker_id")
                    row["additions"] = {"speaker_id": str(i % 2), "diagnostic_tick": i}
                elif change == "start":
                    row["start_time"] = i
                elif change == "end":
                    row["end_time"] += i
                elif change == "definite":
                    row["definite"] = odd
                elif change == "word_text":
                    row["words"][0]["text"] += str(i)
                elif change == "word_time":
                    row["words"][0]["start_time"] = i
                signature = str(i) if change != "repeat" else "same"
                yield {
                    "type": "snapshot",
                    "raw_result": raw,
                    "result_signature": signature,
                    "request_id": "offline",
                    "logid": None,
                }
            yield {
                "type": "final",
                "raw_result": {"text": "真实final", "utterances": []},
                "result_signature": "final",
                "request_id": "offline",
                "logid": None,
            }

    runs = []

    @asynccontextmanager
    async def factory(*args):
        run = Session()
        runs.append(run)
        try:
            yield run
        finally:
            run.closed.set()

    store = RecordingStore(tmp_path / "semantic.sqlite3")
    with TestClient(
        create_app(
            settings(),
            store,
            session_factory=factory,
            audio_idle_timeout=0.2,
            final_wait_timeout=0.2,
        )
    ) as client:
        item = new(client)
        with client.websocket_connect(item["stream_url"]) as ws:
            ws.receive_json()
            ws.send_bytes(bytes(4800))
            ws.send_json({"type": "finish"})
            while True:
                event = ws.receive_json()
                if event.get("is_final") or event["type"] == "error":
                    break
            saved = store.get(item["recording_id"])
            if renews:
                assert event.get("is_final") and saved["status"] == "completed"
            else:
                assert (
                    event["code"] == "asr_final_timeout" and not saved["latest_result"]["is_final"]
                )
                assert "diagnostic_tick" in saved["latest_result"]["raw_result"]["additions"]
        assert runs[0].closed.wait(1)


def test_progress_ignores_ids_without_mutating_or_dropping_provider_evidence():
    import copy

    from glean.simple_asr import normalized_progress

    raw = {
        "text": "正文",
        "utterances": [
            {
                "id": "old",
                "text": "正文",
                "start_time": 0,
                "end_time": 100,
                "additions": '{"speaker_id": "0", "diagnostic": 1}',
                "words": [{"text": "正文", "start_time": 0, "end_time": 100}],
            }
        ],
    }
    before = copy.deepcopy(raw)
    normalized, previous, changed = normalized_progress(raw, None)
    assert changed and raw == before and normalized["utterances"][0]["id"] == "old"
    raw["utterances"][0]["id"] = "new"
    raw["utterances"][0]["additions"] = '{"speaker_id": "0", "diagnostic": 2}'
    current, progress, changed = normalized_progress(raw, previous)
    assert not changed and current["utterances"][0]["id"] == "new"
    assert previous == progress and previous["utterances"][0]["speaker_id"] == "0"
