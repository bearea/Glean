"""Send-time short WAV recognition. Audio and request cache exist only in RAM."""

import array
import asyncio
import hashlib
import io
import math
import re
import secrets
import sys
import time
import uuid
import wave

import anyio
import httpx
from fastapi import Request
from fastapi.responses import JSONResponse, Response

from glean.core.domain import Problem

URL = "https://openspeech.bytedance.com/api/v3/auc/bigmodel/"
RESOURCE = "volc.seedasr.auc"
MAX_BYTES = 2_000_000


class TemporaryDictation:
    def __init__(self, settings, authorized, active_audio, transport=None, poll_seconds=1):
        self.settings = settings
        self.authorized = authorized
        self.active_audio = active_audio
        self.transport = transport
        self.poll_seconds = poll_seconds
        self.entries = {}
        self.sources = {}
        self.reaper = None

    def start(self):
        async def reap():
            while True:
                await asyncio.sleep(5)
                self.prune()

        self.reaper = asyncio.create_task(reap())

    def release_audio(self, entry):
        entry.pop("audio", None)
        token = entry.pop("token_hash", None)
        if token:
            self.sources.pop(token, None)

    def prune(self):
        for key, entry in list(self.entries.items()):
            if entry["expires"] < time.monotonic() and not entry.get("task"):
                self.release_audio(entry)
                self.entries.pop(key, None)

    async def close(self):
        tasks = [e["task"] for e in self.entries.values() if e.get("task")]
        if self.reaper:
            tasks.append(self.reaper)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.entries.clear()
        self.sources.clear()

    def source(self, token):
        entry = self.sources.get(hashlib.sha256(token.encode()).hexdigest())
        if not entry or entry["expires"] < time.monotonic() or "audio" not in entry:
            return None
        return entry["audio"]

    async def recognize(self, entry):
        entry["diagnostics"]["provider_request_id"] = entry["provider_id"]

        def diagnostic(response):
            code = response.headers.get("X-Api-Status-Code", "")
            logid = response.headers.get("X-Tt-Logid", "")
            entry["diagnostics"]["provider_status_code"] = (
                code if code.isdigit() else str(response.status_code)
            )
            if logid and len(logid) <= 128 and logid.isalnum():
                entry["diagnostics"]["provider_logid"] = logid

        headers = {
            "X-Api-Key": self.settings.file_asr_key,
            "X-Api-Resource-Id": RESOURCE,
            "X-Api-Request-Id": entry["provider_id"],
            "X-Api-Sequence": "-1",
        }
        async with httpx.AsyncClient(
            timeout=20, follow_redirects=False, trust_env=False, transport=self.transport
        ) as client:
            if not entry.get("submitted"):
                token = secrets.token_urlsafe(32)
                entry["token_hash"] = hashlib.sha256(token.encode()).hexdigest()
                self.sources[entry["token_hash"]] = entry
                body = {
                    "audio": {
                        "url": self.settings.public_origin + "/api/asr/dictation-source/" + token,
                        "format": "wav",
                    },
                    "request": {
                        "model_name": "bigmodel",
                        "enable_itn": True,
                        "enable_punc": True,
                        "enable_speaker_info": False,
                        "show_utterances": False,
                    },
                }
                entry["submitted"] = True  # An uncertain submit must only query the same ID.
                try:
                    response = await client.post(URL + "submit", headers=headers, json=body)
                    diagnostic(response)
                    if (
                        response.status_code != 200
                        or response.headers.get("X-Api-Status-Code") != "20000000"
                    ):
                        entry["submitted"] = False
                        raise Problem(
                            "dictation_submit_failed", "语音识别提交失败，请重试或取消", 502
                        )
                    payload = response.json() if response.content else {}
                    returned = payload.get("task_id") if isinstance(payload, dict) else None
                    if isinstance(returned, str) and re.fullmatch(
                        r"[A-Za-z0-9_-]{1,128}", returned
                    ):
                        entry["provider_id"] = returned
                        headers["X-Api-Request-Id"] = returned
                        entry["diagnostics"]["provider_request_id"] = returned
                except httpx.TransportError:
                    pass
            while True:
                try:
                    response = await client.post(URL + "query", headers=headers, json={})
                except httpx.TransportError:
                    await asyncio.sleep(self.poll_seconds)
                    continue
                diagnostic(response)
                code = response.headers.get("X-Api-Status-Code")
                if response.status_code == 200 and code in {"20000001", "20000002"}:
                    await asyncio.sleep(self.poll_seconds)
                    continue
                if response.status_code == 200 and code == "20000003":
                    raise Problem("empty_transcript", "未识别到有效文字，请重试或取消", 422)
                if response.status_code != 200 or code != "20000000":
                    raise Problem("dictation_recognition_failed", "语音识别失败，请重试或取消", 502)
                payload = response.json()
                result = payload.get("result") or {}
                text = result.get("text")
                if not isinstance(text, str) or not text.strip():
                    raise Problem("empty_transcript", "未识别到有效文字，请重试或取消", 422)
                if len(text) > 10000:
                    raise Problem("dictation_text_too_long", "识别文字过长，请缩短口述", 422)
                return text.strip()

    async def wait(self, request, entry):
        task = entry["task"]
        deadline = time.monotonic() + 120
        while not task.done():
            await asyncio.wait({task}, timeout=0.5)
            if await request.is_disconnected():
                raise Problem("dictation_cancelled", "语音识别已取消", 499)
            if not await asyncio.to_thread(self.authorized, request):
                raise Problem("session_expired", "登录已失效", 401)
            if time.monotonic() > deadline:
                raise Problem("dictation_timeout", "语音识别等待超时，请重试或取消", 504)
        if task.cancelled():
            raise Problem("dictation_cancelled", "语音识别已取消", 409)
        return task.result()


def install_temporary_dictation(app, settings, owner, authorized, active_audio):
    service = TemporaryDictation(settings, authorized, active_audio)
    app.state.temporary_dictation = service

    def error(code, status, message=None, diagnostics=None):
        return JSONResponse(
            {
                "error": {
                    "code": code,
                    **({"message": message} if message else {}),
                    **({"diagnostics": diagnostics} if diagnostics else {}),
                }
            },
            status,
        )

    @app.get("/api/asr/dictation-source/{token}")
    async def source(token: str):
        audio = service.source(token)
        return (
            Response(
                audio,
                media_type="audio/wav",
                headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
            )
            if audio is not None
            else error("not_found", 404)
        )

    @app.delete("/api/asr/dictation/transcriptions/{client_request_id}", status_code=204)
    async def cancel(client_request_id: str, request: Request):
        entry = service.entries.get((owner(request), client_request_id))
        if not entry:
            return error("not_found", 404)
        entry["state"] = "cancelled"
        entry.pop("text", None)
        service.release_audio(entry)
        task = entry.get("task")
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        return Response(status_code=204)

    @app.post("/api/asr/dictation/transcriptions/{client_request_id}")
    async def transcribe(client_request_id: str, request: Request):
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", client_request_id):
            return error("invalid_request_id", 422)
        if request.headers.get("content-type", "").split(";")[0] != "audio/wav":
            return error("wav_required", 415)
        if not service.settings.file_ready or service.settings.file_asr_provider != "doubao":
            return error("dictation_not_configured", 503)
        uid = owner(request)
        key = (uid, client_request_id)
        service.prune()
        previous = service.entries.get(key)
        if previous and previous.get("task"):
            return error("dictation_in_progress", 409)
        if uid in active_audio:
            return error("microphone_in_use", 409)
        active_audio.add(uid)
        entry = None
        task = None
        buffer = bytearray()
        diagnostics = {}
        try:
            async with asyncio.timeout(30):
                async for part in request.stream():
                    buffer.extend(part)
                    if len(buffer) > MAX_BYTES:
                        raise Problem("audio_too_large", "临时语音最多2MB", 413)
            digest = hashlib.sha256(buffer).hexdigest()
            if previous:
                if previous["sha256"] != digest:
                    raise Problem("dictation_request_conflict", "同一请求ID不能用于不同语音", 409)
                if previous["state"] == "cancelled":
                    raise Problem("dictation_cancelled", "此语音请求已取消", 409)
                if previous["state"] == "completed":
                    return {
                        "client_request_id": client_request_id,
                        "text": previous["text"],
                        "cached": True,
                        "diagnostics": previous["diagnostics"],
                    }
            try:
                with wave.open(io.BytesIO(buffer), "rb") as wav:
                    if (
                        wav.getnchannels(),
                        wav.getsampwidth(),
                        wav.getframerate(),
                        wav.getcomptype(),
                    ) != (1, 2, 16000, "NONE"):
                        raise ValueError()
                    frames = wav.getnframes()
                    if not 0 < frames <= 60 * 16000:
                        raise ValueError()
                    pcm = wav.readframes(frames)
                    if len(pcm) != frames * 2:
                        raise ValueError()
            except (ValueError, wave.Error, EOFError):
                raise Problem("invalid_wav", "需要不超过60秒的16k单声道PCM16LE WAV", 422)
            samples = array.array("h")
            samples.frombytes(pcm)
            if sys.byteorder != "little":
                samples.byteswap()
            peak = max(abs(x) for x in samples)
            rms = math.sqrt(sum(x * x for x in samples) / len(samples)) / 32768
            diagnostics = {
                "wav_sha256": digest,
                "pcm_sha256": hashlib.sha256(pcm).hexdigest(),
                "wav_bytes": len(buffer),
                "samples": frames,
                "duration_ms": frames / 16,
                "sample_rate": 16000,
                "channels": 1,
                "bits": 16,
                "pcm_peak": peak,
                "pcm_rms": rms,
                "rms_dbfs": 20 * math.log10(rms) if rms else None,
            }
            del pcm, samples
            if peak == 0:
                raise Problem("empty_audio_signal", "录音采集到全静音，请检查麦克风或输入设备", 422)
            entry = previous or {
                "sha256": digest,
                "provider_id": str(uuid.uuid4()),
                "submitted": False,
            }
            entry.update(
                diagnostics=diagnostics,
                audio=bytes(buffer),
                state="processing",
                expires=time.monotonic() + 300,
            )
            buffer.clear()
            service.entries[key] = entry
            task = asyncio.create_task(service.recognize(entry))
            entry["task"] = task
            text = await service.wait(request, entry)
            if entry["state"] == "cancelled":
                raise Problem("dictation_cancelled", "此语音请求已取消", 409)
            entry.update(state="completed", text=text)
            return {
                "client_request_id": client_request_id,
                "text": text,
                "cached": False,
                "diagnostics": entry["diagnostics"],
            }
        except asyncio.CancelledError:
            if entry:
                entry["state"] = "cancelled"
            raise
        except Exception as exc:
            if entry and entry["state"] != "cancelled":
                entry["state"] = "failed"
            return error(
                getattr(exc, "code", "dictation_unavailable"),
                getattr(exc, "status", 503),
                getattr(exc, "message", "识别未完成，请重试或取消"),
                entry["diagnostics"] if entry else diagnostics,
            )
        finally:
            with anyio.CancelScope(shield=True):
                if task and not task.done():
                    task.cancel()
                if task:
                    await asyncio.gather(task, return_exceptions=True)
                if entry:
                    service.release_audio(entry)
                    entry.pop("task", None)
                buffer.clear()
                active_audio.discard(uid)

    return service
