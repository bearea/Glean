"""Ephemeral authenticated Chat dictation; never creates stored recordings or LLM jobs."""

import asyncio
import json
import time
import uuid
from dataclasses import replace

import anyio
from fastapi import WebSocket, WebSocketDisconnect

from glean.core.domain import Problem

from .audio_spool import AudioSpool

CONTRACT = "glean-dictation-v1"


def install_dictation(
    app, settings, *, session_factory, authorized, same_origin, send, active_audio, hotwords
):
    @app.get("/api/asr/dictation-config")
    async def config():
        return {
            "enabled": bool(app.state.runtime.doubao_asr_api_key),
            "mode": "stream_hidden_until_send",
            "final_timeout_seconds": 30,
            "http_fallback_explicit_only": True,
            "transcribe_url": "/api/asr/dictation/transcriptions/{client_request_id}",
            "max_audio_bytes": 2_000_000,
            "content_type": "audio/wav",
            "max_duration_seconds": 60,
            "idle_timeout_seconds": 30,
            "stream_url": "/api/asr/dictation/stream",
            "subprotocol": CONTRACT,
            "format": "pcm_s16le",
            "sample_rate": 16000,
            "channels": 1,
            "packet_ms": 150,
            "packet_bytes": 4800,
            "max_packet_bytes": 6400,
        }

    @app.websocket("/api/asr/dictation/stream")
    async def stream(ws: WebSocket):
        settings = app.state.runtime
        if settings.asr_provider == "disabled":
            await ws.close(4403)
            return
        if not same_origin(ws):
            await ws.close(4403)
            return
        account = await asyncio.to_thread(authorized, ws)
        if not account:
            await ws.close(4401)
            return
        context = ws.query_params.get("context_id", "")
        if not context or len(context) > 128:
            await ws.close(4422)
            return
        uid = account["user"]["id"]
        sid = uuid.uuid4().hex
        offered = [p.strip() for p in ws.headers.get("sec-websocket-protocol", "").split(",")]
        await ws.accept(subprotocol=CONTRACT if CONTRACT in offered else None)

        def event(kind, **values):
            return {"type": kind, "context_id": context, "session_id": sid, **values}

        if uid in active_audio:
            await send(
                ws, event("error", code="microphone_in_use", message="已有实时录音或听写，请先停止")
            )
            await ws.close(4409)
            return
        active_audio.add(uid)
        tasks = []
        completed = False
        started = time.monotonic()
        timings = {}

        def mark(name):
            timings[name] = round((time.monotonic() - started) * 1000, 3)

        queue = AudioSpool()

        async def read():
            finished = False
            samples = 0
            while True:
                msg = await ws.receive()
                if msg["type"] == "websocket.disconnect":
                    raise WebSocketDisconnect()
                if msg.get("bytes") is not None:
                    pcm = msg["bytes"]
                    if finished:
                        raise Problem("audio_after_finish", "finish后不接受音频", 422)
                    if not pcm or len(pcm) % 2 or len(pcm) > 6400:
                        raise Problem(
                            "invalid_audio", "需要16k单声道PCM16LE，单包最多6400字节", 422
                        )
                    if "first_audio_received_ms" not in timings:
                        mark("first_audio_received_ms")
                    samples += len(pcm) // 2
                    if samples > 60 * 16000:
                        raise Problem("dictation_timeout", "单次听写最多60秒音频", 422)
                    await queue.put(pcm)
                else:
                    try:
                        command = json.loads(msg.get("text", ""))
                    except ValueError:
                        raise Problem("invalid_control", "控制消息必须是JSON对象", 422)
                    if not isinstance(command, dict):
                        raise Problem("invalid_control", "控制消息必须是JSON对象", 422)
                    if command.get("type") == "cancel":
                        return
                    if command.get("type") != "finish":
                        raise Problem("invalid_control", "仅支持finish或cancel", 422)
                    if not finished:
                        finished = True
                        mark("finish_received_ms")
                        await queue.put(None)

        async def relay():
            async with session_factory(
                replace(settings, doubao_asr_speaker_info=False),
                {"audio_session_id": sid, "hotwords": await asyncio.to_thread(hotwords, uid)},
            ) as upstream:
                mark("upstream_ready_ms")
                await send(
                    ws,
                    event(
                        "open",
                        max_duration_seconds=60,
                        final_timeout_seconds=30,
                        timing=dict(timings),
                        format="pcm_s16le",
                        sample_rate=16000,
                        channels=1,
                        packet_ms=150,
                    ),
                )

                async def feed():
                    sequence = samples = 0
                    while True:
                        pcm = await queue.get()
                        if pcm is None:
                            mark("finish_sent_ms")
                            await upstream.end(sequence, samples)
                            return
                        sequence += 1
                        await upstream.send_audio(sequence, samples, pcm)
                        samples += len(pcm) // 2
                        if "first_audio_sent_ms" not in timings:
                            mark("first_audio_sent_ms")

                pending_output = None
                output_ready = asyncio.Event()
                final_delivered = asyncio.Event()

                def offer_output(payload):
                    nonlocal pending_output
                    pending_output = payload
                    output_ready.set()

                async def deliver():
                    nonlocal pending_output, completed
                    while True:
                        await output_ready.wait()
                        payload = pending_output
                        pending_output = None
                        output_ready.clear()
                        await ws.send_json(payload)
                        if payload.get("is_final"):
                            completed = True
                            final_delivered.set()
                            return

                async def results():
                    version = 0
                    async for msg in upstream.messages():
                        if msg["type"] == "waiting":
                            offer_output(
                                event(
                                    "waiting",
                                    stage=msg["stage"],
                                    message="识别仍在等待，可继续等待或取消",
                                )
                            )
                            continue
                        final = msg["type"] == "final"
                        if msg["text"].strip() and "first_nonempty_result_ms" not in timings:
                            mark("first_nonempty_result_ms")
                        if final:
                            if "finish_sent_ms" not in timings:
                                raise Problem(
                                    "asr_early_final", "识别在末包前结束，请重新录制", 503
                                )
                            if not msg["text"].strip():
                                raise Problem(
                                    "empty_transcript", "未识别到有效文字，请重新录制", 422
                                )
                            mark("native_final_ms")
                            timings["finish_to_final_ms"] = round(
                                timings["native_final_ms"] - timings["finish_sent_ms"], 3
                            )
                        if len(msg["text"]) > 10000:
                            raise Problem(
                                "dictation_text_too_long", "口述文字过长，请缩短后重试", 422
                            )
                        version += 1
                        offer_output(
                            event(
                                "result",
                                version=version,
                                text=msg["text"],
                                is_final=final,
                                native_final=final,
                                timing=dict(timings),
                                provider_request_id=msg.get("request_id"),
                                provider_logid=msg.get("logid"),
                            )
                        )
                        if final:
                            await final_delivered.wait()
                            return
                    if not completed:
                        raise Problem(
                            "asr_incomplete", "识别未完整结束，请保留原文字草稿后重新录制", 503
                        )

                children = [
                    asyncio.create_task(feed()),
                    asyncio.create_task(results()),
                    asyncio.create_task(deliver()),
                ]
                try:
                    done, pending = await asyncio.wait(
                        children, return_when=asyncio.FIRST_EXCEPTION
                    )
                    for task in done:
                        task.result()
                    if pending:
                        await asyncio.gather(*pending)
                finally:
                    for task in children:
                        task.cancel()
                    await asyncio.gather(*children, return_exceptions=True)

        async def watch():
            while True:
                await asyncio.sleep(1)
                try:
                    account_now = await asyncio.to_thread(authorized, ws)
                except Exception:
                    continue  # Storage unavailability is not proven revocation.
                if not account_now:
                    raise Problem("session_expired", "登录已失效，请重新登录", 401)

        try:
            reader = asyncio.create_task(read())
            worker = asyncio.create_task(relay())
            watcher = asyncio.create_task(watch())
            tasks = [reader, worker, watcher]
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            if watcher in done:
                watcher.result()
            if reader in done:
                reader.result()
                await send(ws, event("cancelled"))
            elif worker in done:
                worker.result()
        except WebSocketDisconnect:
            pass
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            try:
                await send(
                    ws,
                    event(
                        "error",
                        code=getattr(exc, "code", "dictation_unavailable"),
                        message=getattr(exc, "message", "听写连接中断，请保留原文字草稿后重新录制"),
                    ),
                )
            except Exception:
                pass
        finally:
            with anyio.CancelScope(shield=True):
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
                queue.close()
                active_audio.discard(uid)
                try:
                    await asyncio.wait_for(ws.close(1000 if completed else 1001), 5)
                except Exception:
                    pass
