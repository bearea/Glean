"""Direct multipart file transcription. No public file URL and no automatic resubmission."""

import json
import math

import httpx

from .core.domain import Problem

MAX_RESPONSE_BYTES = 16 * 1024 * 1024


def parse_transcript(payload, duration_ms):
    if (
        not isinstance(payload, dict)
        or not isinstance(payload.get("text"), str)
        or not payload["text"].strip()
    ):
        raise ValueError("missing_text")
    turns = []
    segments = payload.get("segments")
    for segment in segments if isinstance(segments, list) else []:
        if not isinstance(segment, dict):
            continue
        start, end = segment.get("start"), segment.get("end")
        text = segment.get("text")
        if not isinstance(text, str) or not text.strip():
            continue
        if not all(type(t) is int or (type(t) is float and math.isfinite(t)) for t in (start, end)):
            continue
        if not 0 <= start < end or end * 1000 > duration_ms + 1000:
            continue
        begin_ms = round(start * 1000)
        finish_ms = min(round(end * 1000), duration_ms)
        if not 0 <= begin_ms < finish_ms:
            continue
        turns.append(
            {
                "text": text.strip(),
                "start_time": begin_ms,
                "end_time": finish_ms,
                "definite": True,
            }
        )
    text = payload["text"].strip()
    # A text-only response has no reliable seek point.
    if not turns:
        turns = [{"text": text, "definite": True}]
    return {"text": text, "utterances": turns}


async def transcribe(service, row, job):
    rid, uid = row["id"], row["owner_id"]
    config = service.settings
    with service.store.connect() as db:
        claimed = db.execute(
            """UPDATE file_jobs SET state='submitting'
            WHERE recording_id=? AND owner_id=? AND request_id=? AND state='queued'""",
            (rid, uid, job["request_id"]),
        ).rowcount
    if not claimed:
        raise Problem(
            "transcription_interrupted", "Check the provider before submitting again.", 409
        )
    if row["audio_size"] > 25_000_000:
        raise Problem(
            "provider_file_too_large", "File exceeds the direct transcription limit.", 413
        )
    fmt = row["audio_format"]
    path = service.root / uid / (rid + "." + fmt)
    form = {
        "model": config.file_asr_model,
        "response_format": "verbose_json" if config.file_asr_model == "whisper-1" else "json",
    }
    headers = {"Authorization": "Bearer " + config.file_asr_key}
    async with httpx.AsyncClient(
        timeout=300, follow_redirects=False, trust_env=False, transport=service.transport
    ) as client:
        with path.open("rb") as audio:
            files = {"file": ("recording." + fmt, audio, row["audio_content_type"])}
            async with client.stream(
                "POST",
                config.file_asr_url.rstrip("/") + "/audio/transcriptions",
                headers=headers,
                data=form,
                files=files,
            ) as response:
                if not response.is_success:
                    raise Problem(
                        "transcription_rejected", "Transcription service rejected the file.", 502
                    )
                data = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(data) + len(chunk) > MAX_RESPONSE_BYTES:
                        raise ValueError("transcript_too_large")
                    data.extend(chunk)
    raw = parse_transcript(json.loads(data), row["duration_ms"])
    result = {
        "type": "result",
        **service.normalize(raw),
        "final_source": "file",
        "is_final": True,
        "request_id": job["request_id"],
    }
    with service.store.connect() as db:
        claimed = db.execute(
            """UPDATE recordings SET status='streaming' WHERE id=? AND owner_id=?
            AND status='file_processing' AND deleted_at IS NULL""",
            (rid, uid),
        ).rowcount
    if not claimed or not service.store.save(rid, result):
        raise ValueError("recording_changed")
    with service.store.connect() as db:
        db.execute("UPDATE recordings SET error=NULL WHERE id=? AND owner_id=?", (rid, uid))
        db.execute(
            "UPDATE file_jobs SET state='completed',token_hash=NULL,error=NULL WHERE recording_id=?",
            (rid,),
        )
    service.engine.schedule_many(service.store.get(rid, uid), ["title", "summary"])
