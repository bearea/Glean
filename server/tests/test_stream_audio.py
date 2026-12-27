"""Synthetic upstream with real WebSocket/storage; no cloud credentials."""

import asyncio
import hashlib
import io
import struct
import wave
from dataclasses import replace

import pytest
from fake_asr import FakeOfficial
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from test_simple_asr import create_app, new, settings
from websockets.asyncio.server import serve

from glean.simple_asr_store import RecordingStore
from glean.stream_audio import PROTOCOL, StreamAudio, audio_status


def packet(seq, start, pcm):
    return b"SPCM" + struct.pack(">II", seq, start) + pcm


def wav(pcm):
    raw = io.BytesIO()
    with wave.open(raw, "wb") as out:
        out.setparams((1, 2, 16000, 0, "NONE", ""))
        out.writeframes(pcm)
    return raw.getvalue()


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", [None, "sequence", "samples", "disk", "size"])
async def test_archive_does_not_change_recognition(tmp_path, monkeypatch, fault):
    fake = FakeOfficial(tmp_path)
    if fault == "disk":
        monkeypatch.setattr(
            StreamAudio, "commit", lambda *args: (_ for _ in ()).throw(OSError("fixture fault"))
        )
    if fault == "size":
        monkeypatch.setattr("glean.stream_audio.MAX_STREAM_AUDIO", 50)
    async with serve(fake.handler, "127.0.0.1", 0) as upstream:
        store = RecordingStore(tmp_path / "r.sqlite3")
        app = create_app(
            replace(
                settings(), doubao_asr_url=f"ws://127.0.0.1:{upstream.sockets[0].getsockname()[1]}"
            ),
            store,
        )

        def run():
            with TestClient(app) as client:
                item = new(client)
                rid = item["recording_id"]
                pcm = b"\x11\x00" * 2400
                tail = b"\x22\x00" * 17
                events = []
                assert (
                    PROTOCOL in client.get("/api/asr/capabilities").json()["stream_audio_protocols"]
                )
                with client.websocket_connect(
                    item["stream_url"] + "?audio_protocol=" + PROTOCOL
                ) as ws:
                    assert ws.receive_json()["audio_protocol"] == PROTOCOL
                    ws.send_bytes(packet(1, 0, pcm))
                    ws.send_bytes(packet(3 if fault == "sequence" else 2, 2400, tail))
                    ws.send_json(
                        {
                            "type": "finish",
                            "packets": 2,
                            "samples": 2418 if fault == "samples" else 2417,
                        }
                    )
                    while True:
                        try:
                            events.append(ws.receive_json())
                        except WebSocketDisconnect as exc:
                            assert exc.code == 1000
                            break
                assert any(e["type"] == "result" and e["is_final"] for e in events)
                status = client.get(f"/api/asr/recordings/{rid}/audio-status").json()
                if fault:
                    assert not status["stored"]
                    assert any(e["type"] == "audio_pending" for e in events)
                    assert (
                        client.put(
                            f"/api/asr/recordings/{rid}/audio",
                            content=wav(pcm + tail),
                            headers={"Content-Type": "audio/wav"},
                        ).status_code
                        == 200
                    )
                else:
                    saved = next(e for e in events if e["type"] == "audio_saved")
                    assert (saved["packets"], saved["samples"]) == (2, 2417)
                    assert status["stored"] and status["manifest"]["samples"] == 2417
                    raw = client.get(f"/api/asr/recordings/{rid}/audio").content
                    assert hashlib.sha256(raw).hexdigest() == saved["sha256"] and raw == wav(
                        pcm + tail
                    )
                assert not list((tmp_path / "audio").rglob(".stream-*"))

        await asyncio.to_thread(run)
    assert len(fake.runs) == 1 and fake.runs[0]["bytes"] == 4834
    assert (
        fake.runs[0]["sha256"] == hashlib.sha256(b"\x11\x00" * 2400 + b"\x22\x00" * 17).hexdigest()
    )


@pytest.mark.asyncio
async def test_disconnect_never_publishes_partial_original(tmp_path):
    fake = FakeOfficial(tmp_path)
    async with serve(fake.handler, "127.0.0.1", 0) as upstream:
        store = RecordingStore(tmp_path / "r.sqlite3")
        app = create_app(
            replace(
                settings(), doubao_asr_url=f"ws://127.0.0.1:{upstream.sockets[0].getsockname()[1]}"
            ),
            store,
        )

        def run():
            with TestClient(app) as client:
                item = new(client)
                with client.websocket_connect(
                    item["stream_url"] + "?audio_protocol=" + PROTOCOL
                ) as ws:
                    ws.receive_json()
                    ws.send_bytes(packet(1, 0, bytes(4800)))
                    while ws.receive_json()["type"] != "result":
                        pass
                assert not client.get(
                    f"/api/asr/recordings/{item['recording_id']}/audio-status"
                ).json()["stored"]
                assert not list((tmp_path / "audio").rglob(".stream-*"))

        await asyncio.to_thread(run)


@pytest.mark.asyncio
async def test_manifest_exactness_and_owner_isolation(tmp_path):
    store = RecordingStore(tmp_path / "r.sqlite3")
    app = create_app(settings(), store)
    with TestClient(app) as client:
        item = new(client)
        rid = item["recording_id"]
        owner = store.get(rid)["owner_id"]
        writer = StreamAudio(store, owner, rid)
        await asyncio.to_thread(writer.append, 1, 0, bytes(4800))
        with pytest.raises(ValueError, match="manifest"):
            await writer.finish(True, 2400)
        with pytest.raises(ValueError, match="manifest"):
            await writer.finish(1, 2401)
        receipt = await writer.finish(1, 2400)
        writer.close()
        assert audio_status(store, "other", rid) is None
        path = tmp_path / "audio" / owner / (rid + ".wav")
        with path.open("r+b") as audio:
            audio.seek(44)
            audio.write(b"\x01\x00")
        assert not audio_status(store, owner, rid)["stored"]
        assert (
            client.put(
                f"/api/asr/recordings/{rid}/audio",
                content=wav(b"\x33\x00" * 2400),
                headers={"Content-Type": "audio/wav"},
            ).status_code
            == 200
        )
        status = audio_status(store, owner, rid)
        assert status["manifest"] is None and status["sha256"] != receipt["sha256"]


@pytest.mark.asyncio
async def test_slow_original_disk_does_not_block_final_text(tmp_path, monkeypatch):
    import threading

    entered = threading.Event()
    release = threading.Event()
    original = StreamAudio.append

    def slow(self, *args):
        entered.set()
        assert release.wait(10)
        return original(self, *args)

    monkeypatch.setattr(StreamAudio, "append", slow)
    fake = FakeOfficial(tmp_path)
    async with serve(fake.handler, "127.0.0.1", 0) as upstream:
        store = RecordingStore(tmp_path / "r.sqlite3")
        app = create_app(
            replace(
                settings(), doubao_asr_url=f"ws://127.0.0.1:{upstream.sockets[0].getsockname()[1]}"
            ),
            store,
        )

        def run():
            with TestClient(app) as client:
                item = new(client)
                with client.websocket_connect(
                    item["stream_url"] + "?audio_protocol=" + PROTOCOL
                ) as ws:
                    ws.receive_json()
                    ws.send_bytes(packet(1, 0, bytes(4800)))
                    ws.send_json({"type": "finish", "packets": 1, "samples": 2400})
                    try:
                        while True:
                            event = ws.receive_json()
                            if event["type"] == "result" and event["is_final"]:
                                break
                        assert entered.is_set() and not release.is_set()
                    finally:
                        release.set()
                    while ws.receive_json()["type"] != "audio_saved":
                        pass

        await asyncio.to_thread(run)


@pytest.mark.asyncio
async def test_archive_backlog_is_bounded(tmp_path):
    store = RecordingStore(tmp_path / "r.sqlite3")
    create_app(settings(), store)
    row = store.create("test", "test", "owner")
    archive = StreamAudio(store, "owner", row["id"])
    for index in range(140):
        archive.enqueue(index + 1, index * 2400, bytes(4800))
    assert archive.queue.qsize() <= 128 and archive.failed == "audio_archive_backlog"
    with pytest.raises(ValueError, match="backlog"):
        await archive.finish(140, 140 * 2400)
    await archive.shutdown()
    assert not audio_status(store, "owner", row["id"])["stored"]
