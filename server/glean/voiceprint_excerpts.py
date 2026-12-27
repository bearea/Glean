"""Authenticated, revision-bound transcript excerpts for explicit voice enrollment."""

import array
import asyncio
import json
import math
import time
import uuid
import wave
from typing import Literal

from fastapi import Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from glean.core.domain import Problem

from .speakers import projected_utterances, transcript


class ExcerptRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    utterance_id: str = Field(pattern=r"^utt_[a-f0-9]{32}$")
    version: int = Field(ge=1)
    assignment_revision: int = Field(ge=0)
    strategy: Literal["auto", "repeat"] = "auto"


def source_signature(row):
    return [
        transcript(row).get("version", row.get("version", 0)),
        row.get("assignment_revision", 0),
        row.get("audio_sha256"),
        row.get("audio_size"),
    ]


def validate_source(service, sample_id, uid):
    with service.store.connect() as db:
        entry = db.execute(
            "SELECT * FROM voiceprint_excerpt_sources WHERE sample_id=? AND owner_id=?",
            (sample_id, uid),
        ).fetchone()
    if not entry:
        return
    row = service.store.get(entry["recording_id"], uid)
    if (
        not row
        or row.get("deleted_at") is not None
        or source_signature(row) != json.loads(entry["signature"])
    ):
        raise Problem(
            "voiceprint_source_changed", "原文、说话人归属或原音已变化，请重新选择片段", 409
        )


def plan_excerpt(row, body):
    if not transcript(row).get("is_final") or not row.get("audio_size"):
        raise Problem("voiceprint_audio_not_ready", "请先完成转写并保存原音，再记住声纹", 409)
    if source_signature(row)[:2] != [body.version, body.assignment_revision]:
        raise Problem("voiceprint_source_changed", "原文或说话人归属已变化，请刷新后重新选择", 409)
    turns = projected_utterances(row)
    selected = next((u for u in turns if u["utterance_id"] == body.utterance_id), None)

    def bounds(u):
        a, b = u.get("start_ms"), u.get("end_ms")
        return (
            type(a) in {int, float}
            and type(b) in {int, float}
            and math.isfinite(a)
            and math.isfinite(b)
            and 0 <= a < b
            and b <= row.get("duration_ms", 0) + 100
        )

    if not selected or not selected["text"].strip() or not bounds(selected):
        raise Problem("voiceprint_invalid_segment", "此段没有可用的音频时间，请选择其他段落", 422)

    def overlap(u):
        return any(
            v is not u
            and bounds(v)
            and (u["speaker_id"] in {None, ""} or v["speaker_id"] != u["speaker_id"])
            and max(u["start_ms"], v["start_ms"]) < min(u["end_ms"], v["end_ms"])
            for v in turns
        )

    if overlap(selected):
        raise Problem(
            "voiceprint_overlapping_speakers", "此段存在重叠说话，请选择单人清晰发言", 422
        )
    a = selected["start_ms"] / 1000
    b = min(selected["end_ms"] / 1000, a + 30)
    ranges = [(a, b)]
    total = b - a
    if total < 0.5:
        raise Problem("voiceprint_segment_too_short", "片段过短，请选择至少半秒的完整发言", 422)
    if total < 5 and body.strategy == "auto" and selected["speaker_id"] not in {None, ""}:
        others = sorted(
            (
                u
                for u in turns
                if u is not selected
                and u["speaker_id"] == selected["speaker_id"]
                and u["text"].strip()
                and bounds(u)
            ),
            key=lambda u: (abs(u["start_ms"] - selected["start_ms"]), u["start_ms"]),
        )
        for u in others[:100]:
            if overlap(u):
                continue
            left, right = u["start_ms"] / 1000, u["end_ms"] / 1000
            if any(max(left, x) < min(right, y) for x, y in ranges):
                continue
            right = min(right, left + 30 - total)
            if right <= left:
                continue
            ranges.append((left, right))
            total += right - left
            if total >= 5:
                break
    return selected, ranges


async def generate_excerpt(service, uid, rid, body):
    async with service.lock(uid):
        row = service.store.get(rid, uid)
        if not row:
            raise Problem("recording_not_found", "录音不存在", 404)
        selected, ranges = plan_excerpt(row, body)
        source = (
            service.store.path.parent / "audio" / uid / (rid + "." + row.get("audio_format", "wav"))
        )
        if not source.is_file():
            raise Problem("voiceprint_audio_not_ready", "原音尚未保存，请稍后重试", 409)
        service.cleanup()
        with service.store.connect() as db:
            if (
                db.execute(
                    "SELECT COUNT(*) FROM voiceprint_samples WHERE owner_id=?", (uid,)
                ).fetchone()[0]
                >= 5
            ):
                raise Problem("voiceprint_sample_limit", "请先关闭其他声纹预览，稍后重试", 429)
        pcm = []
        # Decode only bounded excerpts, never the full recording into memory.
        for a, b in ranges:
            process = await asyncio.create_subprocess_exec(
                "ffmpeg",
                "-v",
                "error",
                "-nostdin",
                "-ss",
                str(a),
                "-i",
                str(source),
                "-t",
                str(b - a),
                "-vn",
                "-ar",
                "16000",
                "-ac",
                "1",
                "-f",
                "s16le",
                "pipe:1",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            try:
                output, _ = await asyncio.wait_for(process.communicate(), 30)
            except BaseException:
                if process.returncode is None:
                    process.kill()
                    await process.wait()
                raise
            if process.returncode or len(output) < int((b - a) * 32000) - 640:
                raise Problem("voiceprint_excerpt_failed", "音频片段不完整，请更换片段", 422)
            pcm.append(output[: int((b - a) * 16000) * 2])
        original = pcm[0]
        data = b"".join(pcm)
        real_seconds = len(data) / 32000
        repeats = 0
        while len(data) < 160000:
            data += original
            repeats += 1
        data = data[:960000]
        samples = array.array("h", data)
        if not samples or math.sqrt(sum(float(x) * x for x in samples) / len(samples)) < 40:
            raise Problem("voiceprint_silent", "此段声音过轻或几乎没有人声，请更换片段", 422)
        current = service.store.get(rid, uid)
        if not current or source_signature(current) != source_signature(row):
            raise Problem("voiceprint_source_changed", "录音资料已变化，请重新选择", 409)
        identity = uuid.uuid4().hex
        target = service.root / (identity + ".wav")
        duration = len(data) / 32000
        try:
            with target.open("xb") as raw:
                target.chmod(0o600)
                with wave.open(raw, "wb") as w:
                    w.setnchannels(1)
                    w.setsampwidth(2)
                    w.setframerate(16000)
                    w.writeframes(data)
            meta = {
                "sample_id": identity,
                "duration": duration,
                "original_duration": len(original) / 32000,
                "real_duration": real_seconds,
                "supplemented_count": len(ranges) - 1,
                "repeat_count": repeats,
                "strategy": body.strategy,
                "display_name": selected["display_name"],
                "text": selected["text"],
                "audio_url": "/api/asr/voiceprint-samples/" + identity + "/audio",
            }
            with service.store.connect() as db:
                db.execute(
                    "INSERT INTO voiceprint_samples(id,owner_id,expires_at,duration) VALUES(?,?,?,?)",
                    (identity, uid, time.time() + 1800, duration),
                )
                db.execute(
                    "INSERT INTO voiceprint_excerpt_sources VALUES(?,?,?,?,?)",
                    (
                        identity,
                        uid,
                        rid,
                        json.dumps(source_signature(row)),
                        json.dumps(
                            {
                                k: meta[k]
                                for k in (
                                    "duration",
                                    "original_duration",
                                    "real_duration",
                                    "supplemented_count",
                                    "repeat_count",
                                    "strategy",
                                )
                            }
                        ),
                    ),
                )
            return meta
        except BaseException:
            target.unlink(missing_ok=True)
            raise


def install_excerpts(app, service, owner):
    with service.store.connect() as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS voiceprint_excerpt_sources(sample_id TEXT PRIMARY KEY,owner_id TEXT NOT NULL,recording_id TEXT NOT NULL,signature TEXT NOT NULL,metadata TEXT NOT NULL)"
        )

    def error(exc):
        return JSONResponse({"error": {"code": exc.code, "message": exc.message}}, exc.status)

    @app.post("/api/asr/recordings/{rid}/voiceprint-samples", status_code=201)
    async def prepare(rid: str, body: ExcerptRequest, request: Request):
        try:
            result = await generate_excerpt(service, owner(request), rid, body)
            if await request.is_disconnected():
                service.revoke(result["sample_id"])
            return result
        except Problem as exc:
            return error(exc)
        except (OSError, TimeoutError):
            return error(Problem("voiceprint_excerpt_failed", "片段处理失败，请稍后重试", 503))

    @app.get("/api/asr/voiceprint-samples/{sample_id}/audio")
    async def preview(sample_id: str, request: Request):
        uid = owner(request)
        with service.store.connect() as db:
            found = db.execute(
                "SELECT 1 FROM voiceprint_samples WHERE id=? AND owner_id=? AND consumed=0 AND expires_at>?",
                (sample_id, uid, time.time()),
            ).fetchone()
        if not found or not (service.root / (sample_id + ".wav")).is_file():
            return error(Problem("voiceprint_sample_expired", "片段已过期，请重新选择", 404))
        return FileResponse(
            service.root / (sample_id + ".wav"),
            media_type="audio/wav",
            headers={"Cache-Control": "no-store"},
        )

    @app.delete("/api/asr/voiceprint-samples/{sample_id}", status_code=204)
    async def discard(sample_id: str, request: Request):
        uid = owner(request)
        async with service.lock(uid):
            with service.store.connect() as db:
                found = db.execute(
                    "SELECT consumed FROM voiceprint_samples WHERE id=? AND owner_id=?",
                    (sample_id, uid),
                ).fetchone()
            if found and not found["consumed"]:
                service.revoke(sample_id)
