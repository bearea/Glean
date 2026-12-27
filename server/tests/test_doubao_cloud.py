import asyncio
import gzip
import json
import struct
from dataclasses import replace

import pytest
from websockets.asyncio.server import serve

from glean.core.config import Settings
from glean.core.domain import Problem
from glean.core.doubao_cloud import (
    CloudSession,
    cloud_session,
    parse_packet,
    request_config,
)

KEY = "offline-fixture-key"


def response(body, seq=1, *, last=False, compress=True):
    data = json.dumps(body, ensure_ascii=False).encode()
    data = gzip.compress(data) if compress else data
    return (
        bytes([0x11, 0x93 if last else 0x91, 0x11 if compress else 0x10, 0])
        + struct.pack(">iI", -seq if last else seq, len(data))
        + data
    )


def decode_request(data):
    assert data[0] == 0x11
    kind = data[1] >> 4
    flags = data[1] & 15
    pos = 4
    seq = None
    if flags & 1:
        seq = struct.unpack_from(">i", data, pos)[0]
        pos += 4
    size = struct.unpack_from(">I", data, pos)[0]
    pos += 4
    assert size == len(data) - pos
    return kind, flags, seq, gzip.decompress(data[pos:])


def config(url):
    return replace(
        Settings(mode="test"),
        asr_provider="doubao_cloud",
        doubao_asr_api_key=KEY,
        doubao_asr_url=url,
    )


@pytest.mark.parametrize("provider", ["doubao", "websocket"])
def test_retired_self_hosted_providers_cannot_be_enabled(provider):
    with pytest.raises(ValueError, match="Unsupported provider"):
        replace(Settings(mode="test"), asr_provider=provider).validate()


@pytest.mark.parametrize("compress", [True, False])
def test_official_signed_sequence_gzip_and_last_marker(compress):
    got = parse_packet(response({"result": {"text": "fixture"}}, 9, last=True, compress=compress))
    assert got["sequence"] == -9 and got["last"] and got["body"]["result"]["text"] == "fixture"
    for data in [b"", b"\x11\x91\x11\0", response({})[:-1], b"\x11\x91\x21\0" + response({})[4:]]:
        with pytest.raises(Problem, match="ASR_CLOUD_PROTOCOL"):
            parse_packet(data)


def test_error_code_is_retained_without_upstream_message():
    raw = b"private vendor text"
    frame = b"\x11\xf0\x00\x00" + struct.pack(">II", 45000001, len(raw)) + raw
    got = parse_packet(frame)
    assert got["error_code"] == 45000001 and "private" not in json.dumps(got)
    with pytest.raises(Problem) as invalid:
        CloudSession(None, "request", "log", None).failure(
            {"body": {"code": "private-token"}}, "initialize"
        )
    assert "private-token" not in json.dumps(invalid.value.details)


def test_bounded_gzip_inflation():
    data = gzip.compress(b"a" * (1024 * 1024 + 1))
    raw = b"\x11\x91\x11\0" + struct.pack(">iI", 1, len(data)) + data
    with pytest.raises(Problem, match="ASR_LOCAL_RESOURCE_LIMIT"):
        parse_packet(raw, max_payload=1024 * 1024)


def test_configuration_key_is_dedicated_and_request_is_faithful(monkeypatch):
    monkeypatch.delenv("GLEAN_LIVE_KEY", raising=False)
    s = config("ws://127.0.0.1:1")
    s.validate()
    monkeypatch.setenv("GLEAN_ASR_KEY", "legacy-fixture-not-a-key")
    with pytest.raises(ValueError, match="GLEAN_LIVE_KEY"):
        replace(s, doubao_asr_api_key=None, llm_key="llm").validate()
    assert KEY not in repr(s)
    request = request_config(s)["request"]
    assert request["enable_nonstream"] and request["show_utterances"] and not request["enable_ddc"]
    assert request["enable_punc"] and request["enable_itn"] and request["result_type"] == "full"
    assert (
        request_config(replace(s, doubao_asr_speaker_info=True))["request"]["ssd_version"] == "200"
    )


@pytest.mark.asyncio
async def test_fake_official_server_continuous_over_60s_exact_tail_and_sentence_not_end():
    seen = []
    headers = []
    partial_seen = asyncio.Event()
    client_done = asyncio.Event()
    opens = 0

    async def handler(ws):
        nonlocal opens
        opens += 1
        headers.append(dict(ws.request.headers))
        kind, flags, seq, data = decode_request(await ws.recv())
        assert kind == 1 and seq == 1
        request = json.loads(data)
        assert request["audio"]["rate"] == 16000
        await ws.send(response({}))
        samples = 0
        async for data in ws:
            kind, flags, seq, pcm = decode_request(data)
            assert kind == 2
            seen.append((flags, seq, len(pcm)))
            samples += len(pcm) // 2
            if samples == 480000:
                await ws.send(
                    response(
                        {
                            "result": {
                                "text": "确定句。",
                                "utterances": [
                                    {
                                        "text": "确定句。",
                                        "definite": True,
                                        "start_time": 0,
                                        "end_time": 29000,
                                        "words": [
                                            {"text": "确定句", "start_time": 0, "end_time": 28000}
                                        ],
                                    }
                                ],
                            }
                        },
                        2,
                    )
                )
                await partial_seen.wait()
                assert not client_done.is_set()
            if flags & 2:
                assert seq < 0 and samples == 988817
                await ws.send(
                    response(
                        {
                            "result": {
                                "text": "确定句。尾句。",
                                "utterances": [
                                    {
                                        "text": "尾句。",
                                        "definite": True,
                                        "start_time": 60000,
                                        "end_time": 62000,
                                        "speaker_id": "1",
                                        "words": [
                                            {"text": "尾句", "start_time": 60000, "end_time": 62000}
                                        ],
                                    }
                                ],
                            }
                        },
                        3,
                        last=True,
                    )
                )
                return

    async def upgrade(connection, request, response_):
        response_.headers["X-Tt-Logid"] = "FIXTURELOG123"
        return response_

    async with serve(handler, "127.0.0.1", 0, process_response=upgrade) as server:
        url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}/api/v3/sauc/bigmodel_async"
        async with cloud_session(config(url)) as session:
            # Offline packets are sent rapidly; no real-time wall-clock claim.
            messages = []

            async def consume():
                async for msg in session.messages():
                    messages.append(msg)
                    if msg["type"] == "snapshot":
                        partial_seen.set()
                client_done.set()

            receiver = asyncio.create_task(consume())
            for i in range(412):
                await session.send_audio(i + 1, i * 2400, bytes(4800))
            await session.send_audio(413, 988800, bytes(34))
            await session.end(413, 988817)
            await receiver
    assert opens == 1 and len(seen) == 414 and client_done.is_set()
    assert headers[0]["x-api-key"] == KEY and "authorization" not in headers[0]
    assert headers[0]["x-api-resource-id"] == "volc.seedasr.sauc.duration"
    assert messages[0]["type"] == "snapshot" and messages[-1]["type"] == "final"
    final = messages[-1]
    assert session.samples == 988817 and final["type"] == "final"
    assert final["logid"] == "FIXTURELOG123"
    assert final["raw_result"]["utterances"][0]["speaker_id"] == "1"


@pytest.mark.asyncio
async def test_missing_key_never_connects():
    with pytest.raises(Problem, match="ASR_CLOUD_KEY_REQUIRED"):
        async with cloud_session(replace(config("ws://127.0.0.1:1"), doubao_asr_api_key=None)):
            pass


@pytest.mark.asyncio
async def test_early_final_is_not_business_completion():
    class WS:
        async def recv(self):
            return response({"result": {"text": "premature"}}, last=True)

    s = CloudSession(WS(), "fixture-request", "fixture-log", None)
    with pytest.raises(Problem, match="ASR_CLOUD_EARLY_FINAL"):
        async for _ in s.messages():
            pass


@pytest.mark.asyncio
async def test_fake_upstream_error_code_and_handshake_logid_are_safe():
    async def reject(connection, request):
        r = connection.respond(401, "private invalid key details")
        r.headers["X-Tt-Logid"] = "DENIEDLOG123"
        return r

    async with serve(lambda ws: None, "127.0.0.1", 0, process_request=reject) as server:
        with pytest.raises(Problem) as denied:
            async with cloud_session(
                config(f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}")
            ):
                pass
        assert (
            denied.value.details["http_status"] == 401
            and denied.value.details["cloud_logid"] == "DENIEDLOG123"
        )
        assert KEY not in json.dumps(denied.value.details) and "private" not in json.dumps(
            denied.value.details
        )

    async def handler(ws):
        await ws.recv()
        raw = b"private vendor body"
        await ws.send(b"\x11\xf0\x00\x00" + struct.pack(">II", 55000031, len(raw)) + raw)

    async with serve(handler, "127.0.0.1", 0) as server:
        with pytest.raises(Problem, match="ASR_CLOUD_ERROR") as failed:
            async with cloud_session(
                config(f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}")
            ):
                pass
        assert failed.value.details["status_code"] == 55000031 and "private" not in json.dumps(
            failed.value.details
        )


@pytest.mark.asyncio
async def test_cloud_cancel_closes_official_socket_without_native_abort():
    messages = []
    closed = asyncio.Event()

    async def handler(ws):
        messages.append(await ws.recv())
        await ws.send(response({}))
        async for value in ws:
            messages.append(value)
        closed.set()

    async with serve(handler, "127.0.0.1", 0) as server:
        async with cloud_session(config(f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}")):
            pass
        await asyncio.wait_for(closed.wait(), 1)
    assert len(messages) == 1


@pytest.mark.asyncio
async def test_immediate_final_before_finish_send_returns_is_not_early_final():
    queue = asyncio.Queue()
    received = asyncio.Event()

    class WS:
        async def send(self, value):
            await queue.put(response({"result": {"text": "tail"}}, last=True))
            await received.wait()  # force receiver before send returns

        async def recv(self):
            return await queue.get()

    s = CloudSession(WS(), "request", "log", None)

    async def read():
        async for item in s.messages():
            assert item["type"] == "final"
            received.set()

    task = asyncio.create_task(read())
    await s.end(0, 0)
    await task
    assert s.completed


@pytest.mark.asyncio
async def test_slow_final_warns_without_cancel_or_fake_final():
    released = asyncio.Event()
    calls = 0

    class WS:
        async def send(self, value):
            pass

        async def recv(self):
            nonlocal calls
            calls += 1
            await released.wait()
            return response({"result": {"text": "late final"}}, last=True)

    s = CloudSession(WS(), "request", "log", None)
    s.wait_warning_seconds = 0.01
    await s.end(0, 0)
    messages = s.messages()
    assert (await anext(messages))["type"] == "waiting"
    assert (await anext(messages))["type"] == "waiting"
    assert calls == 1 and not s.completed
    released.set()
    assert (await anext(messages))["type"] == "final"
    with pytest.raises(StopAsyncIteration):
        await anext(messages)
    assert s.completed


@pytest.mark.asyncio
async def test_waiting_receive_cancellation_reaps_owned_task():
    reaped = asyncio.Event()

    class WS:
        async def send(self, value):
            pass

        async def recv(self):
            try:
                await asyncio.Event().wait()
            finally:
                reaped.set()

    s = CloudSession(WS(), "request", "log", None)
    s.wait_warning_seconds = 0.01
    await s.end(0, 0)
    messages = s.messages()
    assert (await anext(messages))["type"] == "waiting"
    await messages.aclose()
    assert reaped.is_set()


def test_dedicated_key_env_file_is_literal_and_process_override_wins(tmp_path, monkeypatch):
    from glean.core.environment import load_project_env

    p = tmp_path / "cloud.env"
    p.write_text("GLEAN_LIVE_KEY=fixture-file-key\nGLEAN_LIVE_SPEAKER_INFO=1\n")
    p.chmod(0o600)
    monkeypatch.setenv("GLEAN_LIVE_KEY", "fixture-process-key")
    monkeypatch.delenv("GLEAN_LIVE_SPEAKER_INFO", raising=False)
    load_project_env(p)
    import os

    assert (
        os.environ["GLEAN_LIVE_KEY"] == "fixture-process-key"
        and os.environ["GLEAN_LIVE_SPEAKER_INFO"] == "1"
    )
    monkeypatch.delenv("GLEAN_LIVE_SPEAKER_INFO")


@pytest.mark.asyncio
async def test_last_marker_without_final_text_does_not_promote_previous_partial():
    class WS:
        async def recv(self):
            return response({}, last=True)

    s = CloudSession(WS(), "request", "log", None)
    s.finished = True
    s.finish_requested = True
    s.result = {"text": "old partial"}
    with pytest.raises(Problem, match="ASR_CLOUD_INCOMPLETE"):
        async for _ in s.messages():
            pass


@pytest.mark.asyncio
async def test_150ms_packets_are_forwarded_without_second_pacing_and_tail_exact(monkeypatch):
    frames = []

    class WS:
        async def send(self, data):
            frames.append(decode_request(data))

    async def no_sleep(*args, **kwargs):
        raise AssertionError("provider cannot add cadence sleeps")

    monkeypatch.setattr("glean.core.doubao_cloud.asyncio.sleep", no_sleep)
    s = CloudSession(WS(), "request", "log", None)
    await s.send_audio(1, 0, bytes(4800))
    await s.send_audio(2, 2400, bytes(4800))
    await s.send_audio(3, 4800, bytes(34))
    await s.end(3, 4817)
    assert [len(frame[3]) for frame in frames] == [4800, 4800, 34, 0]
    assert frames[-1][1] & 2 and frames[-1][2] < 0 and s.samples == 4817


@pytest.mark.parametrize("compress", [True, False])
def test_large_healthy_full_snapshot_over_old_one_mib_is_supported(compress):
    text = "这是长会话的完整全文。" * 80000
    frame = response({"result": {"text": text, "utterances": []}}, compress=compress)
    assert len(json.dumps({"result": {"text": text}}, ensure_ascii=False).encode()) > 1024 * 1024
    parsed = parse_packet(frame)
    assert parsed["body"]["result"]["text"] == text
    with pytest.raises(Problem) as error:
        parse_packet(frame, max_payload=1024 * 1024)
    assert (
        error.value.code == "ASR_LOCAL_RESOURCE_LIMIT"
        and error.value.details["local_stage"] == "receive"
    )


def test_response_budget_is_explicit_configurable_and_bounded(monkeypatch):
    assert Settings().doubao_asr_response_max_bytes == 32 * 1024 * 1024
    monkeypatch.setenv("GLEAN_LIVE_RESPONSE_MAX_BYTES", str(2 * 1024 * 1024))
    assert Settings.from_env().doubao_asr_response_max_bytes == 2 * 1024 * 1024
    with pytest.raises(ValueError, match="RESPONSE_MAX_BYTES"):
        replace(config("ws://127.0.0.1:1"), doubao_asr_response_max_bytes=0).validate()


@pytest.mark.asyncio
@pytest.mark.parametrize("pong_delay", [None, 0.05])
async def test_late_or_missing_pong_does_not_close_healthy_audio_stream(monkeypatch, pong_delay):
    import websockets.asyncio.client as client_module
    from websockets.asyncio.client import connect as RealConnect
    from websockets.asyncio.server import ServerConnection
    from websockets.frames import OP_PING

    seen = []
    pings = []
    options = []

    class FastPingConnect(RealConnect):
        def __init__(self, *args, **kwargs):
            options.append(dict(kwargs))
            kwargs["ping_interval"] = 0.01
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(client_module, "connect", FastPingConnect)

    class DelayedPong(ServerConnection):
        def __init__(self, protocol, server, **kwargs):
            receive = protocol.recv_frame

            def recv_frame(frame):
                if frame.opcode is OP_PING:
                    pings.append(frame.data)
                    if pong_delay is not None:
                        asyncio.get_running_loop().call_later(
                            pong_delay, lambda: asyncio.create_task(self.pong(frame.data))
                        )
                    return
                receive(frame)

            protocol.recv_frame = recv_frame
            super().__init__(protocol, server, **kwargs)

    async def handler(ws):
        await ws.recv()
        await ws.send(response({}))
        async for value in ws:
            kind, flags, seq, pcm = decode_request(value)
            seen.append((seq, len(pcm)))
            if flags & 2:
                await ws.send(
                    response(
                        {"result": {"text": "one same live session", "utterances": []}}, last=True
                    )
                )
                return

    async with serve(
        handler, "127.0.0.1", 0, create_connection=DelayedPong, ping_interval=None
    ) as server:
        async with cloud_session(
            config(f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}")
        ) as session:

            async def receive():
                return [item async for item in session.messages()]

            receiving = asyncio.create_task(receive())
            for i in range(12):
                await session.send_audio(i + 1, i * 2400, bytes(4800))
                await asyncio.sleep(0.01)
            assert not receiving.done() and not session.completed
            assert (
                len(getattr(session.ws, "pending_pings", getattr(session.ws, "pong_waiters", {})))
                <= 1
            )
            await session.end(12, 28800)
            messages = await receiving
    assert len(options) == 1 and options[0]["ping_timeout"] is None and options[0]["max_queue"] == 1
    assert options[0]["max_size"] == 32 * 1024 * 1024 + 64
    assert (
        len(pings) >= (1 if pong_delay is None else 2)
        and len(seen) == 13
        and messages[-1]["type"] == "final"
    )


@pytest.mark.asyncio
async def test_true_peer_close_remains_failure_with_keepalive_timeout_disabled():
    async def handler(ws):
        await ws.recv()
        await ws.send(response({}))
        await ws.close(1001)

    async with serve(handler, "127.0.0.1", 0) as server:
        with pytest.raises(Problem) as error:
            async with cloud_session(
                config(f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}")
            ) as session:
                async for _ in session.messages():
                    pass
        assert error.value.code == "ASR_CLOUD_RECEIVE"
        assert error.value.details["upstream_received_close_code"] == 1001 and not session.completed
