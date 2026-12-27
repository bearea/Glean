"""Volcengine SAUC v3 official binary WebSocket protocol; no private gateway SDK."""

import asyncio
import gzip
import hashlib
import json
import struct
import uuid
import zlib
from contextlib import asynccontextmanager

from .domain import Problem

URL = "wss://openspeech.bytedance.com/api/v3/sauc/bigmodel_async"
RESOURCE = "volc.seedasr.sauc.duration"
MAX_PAYLOAD = 32 * 1024 * 1024  # Local memory budget, not a vendor duration limit.


def received_close_details(exc):
    # Received peer close only; a local close request is not peer acknowledgement.
    code = getattr(getattr(exc, "rcvd", None), "code", None)
    return {"upstream_received_close_code": code if type(code) is int else None}


def packet(kind, payload, *, sequence=None, last=False, json_payload=False):
    flags = (3 if last else 1) if sequence is not None else (2 if last else 0)
    data = gzip.compress(
        json.dumps(payload, ensure_ascii=False).encode() if json_payload else payload, mtime=0
    )
    return (
        bytes([0x11, (kind << 4) | flags, 0x11 if json_payload else 0x01, 0])
        + (struct.pack(">i", -sequence if last else sequence) if sequence is not None else b"")
        + struct.pack(">I", len(data))
        + data
    )


def parse_packet(data, *, max_payload=MAX_PAYLOAD):
    def resource(size):
        raise Problem(
            "ASR_LOCAL_RESOURCE_LIMIT",
            "识别结果超过本地响应内存预算，请保留原音和暂稿",
            503,
            {
                "local_stage": "receive",
                "max_response_bytes": max_payload,
                "received_payload_bytes": size,
            },
        )

    def invalid():
        raise Problem("ASR_CLOUD_PROTOCOL", "豆包云返回无效二进制协议", 502)

    if not isinstance(data, bytes) or len(data) < 8 or data[0] >> 4 != 1:
        invalid()
    header = (data[0] & 15) * 4
    kind = data[1] >> 4
    flags = data[1] & 15
    serialization = data[2] >> 4
    compression = data[2] & 15
    if (
        header < 4
        or header > len(data)
        or kind not in {9, 15}
        or flags not in {0, 1, 2, 3}
        or compression not in {0, 1}
    ):
        invalid()
    pos = header
    sequence = None
    code = None
    if kind == 15:
        if len(data) < pos + 4:
            invalid()
        code = struct.unpack_from(">I", data, pos)[0]
        pos += 4
    elif flags & 1:
        if len(data) < pos + 4:
            invalid()
        sequence = struct.unpack_from(">i", data, pos)[0]
        pos += 4
    if len(data) < pos + 4:
        invalid()
    size = struct.unpack_from(">I", data, pos)[0]
    pos += 4
    if len(data) - pos != size:
        invalid()
    if size > max_payload:
        resource(size)
    raw = data[pos:]
    if compression:
        try:
            inflater = zlib.decompressobj(16 + zlib.MAX_WBITS)
            raw = inflater.decompress(raw, max_payload + 1)
            if len(raw) > max_payload:
                resource(len(raw))
            if not inflater.eof or inflater.unused_data:
                invalid()
        except zlib.error:
            invalid()
    if kind == 15:
        return {"error_code": code, "error_sha256": hashlib.sha256(raw).hexdigest(), "last": True}
    if serialization != 1:
        invalid()
    try:
        body = json.loads(raw)
    except (ValueError, UnicodeError):
        invalid()
    if not isinstance(body, dict):
        invalid()
    return {"body": body, "sequence": sequence, "last": bool(flags & 2), "_body_json": raw}


def request_config(settings, hotwords=None):
    request = {
        "model_name": "bigmodel",
        "result_type": "full",
        "enable_itn": True,
        "enable_punc": True,
        "enable_ddc": False,
        "show_utterances": True,
        "enable_nonstream": True,
    }
    if hotwords:
        request["corpus"] = {
            "context": json.dumps(
                {"hotwords": [{"word": w} for w in hotwords]},
                ensure_ascii=False,
                separators=(",", ":"),
            )
        }
    if settings.doubao_asr_speaker_info:
        request.update(enable_speaker_info=True, ssd_version="200")
    return {
        "user": {"uid": "glean"},
        "audio": {"format": "pcm", "codec": "raw", "rate": 16000, "bits": 16, "channel": 1},
        "request": request,
    }


class CloudSession:
    synthetic = False

    def __init__(self, ws, request_id, logid, initial, *, max_payload=MAX_PAYLOAD):
        self.max_payload = max_payload
        self.ws = ws
        self.request_id = request_id
        self.logid = logid
        self.initial = initial
        self.samples = 0
        self.audio_sequence = 0
        self.wire_sequence = 1
        self.finished = False
        self.finish_requested = False
        self.revision = 0
        self.result = {}
        self.completed = False
        self.wait_warning_seconds = 30
        self.send_started = None

    def details(self, stage, **extra):
        return {
            "provider": "doubao_cloud",
            "cloud_request_id": self.request_id,
            "cloud_logid": self.logid,
            "local_stage": stage,
            "sent_samples": self.samples,
            **extra,
        }

    def failure(self, frame, stage):
        body = frame.get("body", {})
        code = frame.get("error_code", body.get("code"))
        if code is not None and type(code) is not int:
            raise Problem("ASR_CLOUD_PROTOCOL", "豆包云状态码格式无效", 502, self.details(stage))
        if code is not None and code not in {0, 20000000}:
            descriptions = {
                45000001: "请求参数无效",
                45000002: "空音频",
                45000081: "等待音频包超时",
                45000151: "音频格式不正确",
                55000031: "服务繁忙",
            }
            raise Problem(
                "ASR_CLOUD_ERROR",
                "豆包云识别失败：" + descriptions.get(code, "上游返回错误码"),
                503,
                self.details(stage, status_code=code, error_sha256=frame.get("error_sha256")),
            )

    async def send_audio(self, sequence, start_sample, pcm):
        if (
            self.finished
            or sequence != self.audio_sequence + 1
            or start_sample != self.samples
            or not pcm
            or len(pcm) % 2
            or len(pcm) > 6400
        ):
            raise Problem(
                "ASR_INPUT_ORDER",
                "云ASR需要连续16k单声道PCM，单包最多6400字节，推荐150ms/4800字节",
                422,
            )
        # Client owns the 150ms cadence. Relay each aligned packet immediately.
        self.wire_sequence += 1
        try:
            self.send_started = asyncio.get_running_loop().time()
            await self.ws.send(packet(2, pcm, sequence=self.wire_sequence))
            self.send_started = None
        except Exception as exc:
            raise Problem(
                "ASR_CLOUD_SEND",
                "豆包云音频发送失败",
                503,
                self.details(
                    "send", exception_type=type(exc).__name__, **received_close_details(exc)
                ),
            ) from exc
        self.samples += len(pcm) // 2
        self.audio_sequence = sequence

    async def end(self, last_seq, total_samples):
        if self.finished or last_seq != self.audio_sequence or total_samples != self.samples:
            raise Problem("ASR_END_MISMATCH", "云ASR末包范围无效", 422)
        self.wire_sequence += 1
        self.finish_requested = True
        try:
            self.send_started = asyncio.get_running_loop().time()
            await self.ws.send(packet(2, b"", sequence=self.wire_sequence, last=True))
            self.send_started = None
        except Exception as exc:
            raise Problem(
                "ASR_CLOUD_SEND",
                "豆包云末包发送失败",
                503,
                self.details(
                    "finish", exception_type=type(exc).__name__, **received_close_details(exc)
                ),
            ) from exc
        self.finished = True

    async def messages(self):
        first = self.initial
        last_result = None
        while True:
            try:
                if first is not None:
                    frame = first
                    first = None
                else:
                    receive = asyncio.create_task(self.ws.recv())
                    try:
                        while not receive.done():
                            done, _ = await asyncio.wait(
                                {receive}, timeout=self.wait_warning_seconds
                            )
                            if not done and (
                                self.finish_requested or self.send_started is not None
                            ):
                                yield {
                                    "type": "waiting",
                                    "stage": "final" if self.finish_requested else "send",
                                    "request_id": self.request_id,
                                    "logid": self.logid,
                                }
                        frame = await asyncio.to_thread(
                            parse_packet, receive.result(), max_payload=self.max_payload
                        )
                    finally:
                        if not receive.done():
                            receive.cancel()
                        await asyncio.gather(receive, return_exceptions=True)
                self.failure(frame, "receive")
                body = frame.get("body", {})
            except Problem as exc:
                exc.details = {**self.details("receive"), **(exc.details or {})}
                raise
            except Exception as exc:
                if getattr(getattr(exc, "sent", None), "code", None) == 1009:
                    raise Problem(
                        "ASR_LOCAL_RESOURCE_LIMIT",
                        "识别结果超过本地响应内存预算，请保留原音和暂稿",
                        503,
                        self.details("receive", max_response_bytes=self.max_payload),
                    ) from exc
                raise Problem(
                    "ASR_CLOUD_RECEIVE",
                    "豆包云识别连接未完整结束",
                    503,
                    self.details(
                        "receive", exception_type=type(exc).__name__, **received_close_details(exc)
                    ),
                ) from exc
            result = body.get("result")
            final = frame["last"]
            if result is not None:
                if not isinstance(result, dict) or not isinstance(result.get("text", ""), str):
                    raise Problem(
                        "ASR_CLOUD_PROTOCOL", "豆包云结果格式无效", 502, self.details("receive")
                    )
                if "text" not in result:
                    if final:
                        raise Problem(
                            "ASR_CLOUD_INCOMPLETE",
                            "豆包云末包缺少最终全文，暂稿保留",
                            503,
                            self.details("receive"),
                        )
                    continue  # Nonfinal metadata is not an empty full transcript.
                self.result = result
            text = self.result.get("text", "")
            final = frame["last"]
            if final and (not isinstance(result, dict) or not isinstance(result.get("text"), str)):
                raise Problem(
                    "ASR_CLOUD_INCOMPLETE",
                    "豆包云末包缺少最终全文，暂稿保留",
                    503,
                    self.details("receive"),
                )
            if final and not self.finish_requested:
                raise Problem(
                    "ASR_CLOUD_EARLY_FINAL",
                    "豆包云在业务末包前结束，原音保留",
                    503,
                    self.details("receive"),
                )
            if result is None and not final:
                continue
            # Immutable parsed snapshots can be compared without encoding all history.
            if self.result == last_result and not final:
                continue
            last_result = self.result
            self.revision += 1
            yield {
                "type": "final" if final else "snapshot",
                "text": text,
                "raw_result": self.result,
                "request_id": self.request_id,
                "logid": self.logid,
                "result_signature": str(self.revision),
            }
            if final:
                self.completed = True
                return

    async def cancel(self):
        try:
            await asyncio.wait_for(self.ws.close(code=1000), 5)
        except Exception:
            # Cleanup failure must not replace an upstream error or invent final.
            pass


@asynccontextmanager
async def cloud_session(settings, task=None):
    if not settings.doubao_asr_api_key:
        raise Problem("ASR_CLOUD_KEY_REQUIRED", "请先在模型与服务中配置实时语音密钥", 503)
    from websockets.asyncio.client import ClientConnection, connect
    from websockets.exceptions import ConnectionClosed

    request_id = str(uuid.uuid4())
    headers = {
        "X-Api-Key": settings.doubao_asr_api_key,
        "X-Api-Resource-Id": settings.doubao_asr_resource_id,
        "X-Api-Request-Id": request_id,
        "X-Api-Connect-Id": request_id,
        "X-Api-Sequence": "-1",
    }

    class BoundedKeepalive(ClientConnection):
        async def keepalive(self):
            # A delayed/missing Pong isn't an ASR failure. Keep at most one
            # outstanding Ping instead of accumulating waiters indefinitely.
            try:
                while True:
                    await asyncio.sleep(self.ping_interval)
                    pong = await self.ping()
                    await pong
            except ConnectionClosed:
                return
            except Exception:
                self.logger.warning("ASR keepalive unavailable; audio IO remains authoritative")

    class DirectConnect(connect):
        def process_redirect(self, exc):
            return exc

    stage = "handshake"
    logid = None
    try:
        async with DirectConnect(
            settings.doubao_asr_url,
            additional_headers=headers,
            open_timeout=10,
            max_size=settings.doubao_asr_response_max_bytes + 64,
            max_queue=1,
            ping_timeout=None,
            create_connection=BoundedKeepalive,
            proxy=None,
        ) as ws:
            value = ws.response.headers.get("X-Tt-Logid")
            logid = value if value and len(value) <= 128 and value.isalnum() else None
            stage = "initialize"
            await asyncio.wait_for(
                ws.send(
                    packet(
                        1,
                        request_config(settings, (task or {}).get("hotwords")),
                        sequence=1,
                        json_payload=True,
                    )
                ),
                10,
            )
            initial = parse_packet(
                await asyncio.wait_for(ws.recv(), 20),
                max_payload=settings.doubao_asr_response_max_bytes,
            )
            session = CloudSession(
                ws, request_id, logid, initial, max_payload=settings.doubao_asr_response_max_bytes
            )
            session.failure(initial, "initialize")
            try:
                yield session
            finally:
                await session.cancel()
    except Problem:
        raise
    except Exception as exc:
        if getattr(getattr(exc, "sent", None), "code", None) == 1009:
            raise Problem(
                "ASR_LOCAL_RESOURCE_LIMIT",
                "识别结果超过本地响应内存预算，请保留原音和暂稿",
                503,
                {
                    "provider": "doubao_cloud",
                    "cloud_request_id": request_id,
                    "cloud_logid": logid,
                    "local_stage": stage,
                    "max_response_bytes": settings.doubao_asr_response_max_bytes,
                },
            ) from exc
        response = getattr(exc, "response", None)
        value = getattr(response, "headers", {}).get("X-Tt-Logid")
        if value and len(value) <= 128 and value.isalnum():
            logid = value
        raise Problem(
            "ASR_CLOUD_UNAVAILABLE",
            "豆包云连接失败，请核对API Key、资源开通与网络",
            503,
            {
                "provider": "doubao_cloud",
                "cloud_request_id": request_id,
                "cloud_logid": logid,
                "local_stage": stage,
                "http_status": getattr(response, "status_code", None),
                "exception_type": type(exc).__name__,
            },
        ) from exc
