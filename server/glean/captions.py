"""Attach supplied subtitles to a new audio import without using an ASR service."""

import hashlib
import json
import re

from fastapi import HTTPException, Request

MAX_BYTES = 1_048_576
MAX_CUES = 10_000
CLOCK = re.compile(r"(?:(\d{1,2}):)?([0-5]\d):([0-5]\d)[.,](\d{3})")


def timestamp(clock):
    m = CLOCK.fullmatch(clock)
    if not m:
        raise ValueError("invalid_timestamp")
    h, minutes, seconds, ms = (int(part or 0) for part in m.groups())
    return ((h * 60 + minutes) * 60 + seconds) * 1000 + ms


def parse_captions(data: bytes, duration_ms: float):
    """Parse plain WebVTT and SubRip cues. Keep text inert and never invent timestamps."""
    if len(data) > MAX_BYTES:
        raise ValueError("captions_too_large")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("invalid_caption_encoding") from exc
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    cues = []
    for n, block in enumerate(re.split(r"\n[ \t]*\n+", text)):
        lines = block.splitlines()
        if not lines:
            continue
        if n == 0 and lines[0].split(maxsplit=1)[:1] == ["WEBVTT"]:
            if any("-->" in line for line in lines):
                raise ValueError("invalid_webvtt_header")
            continue
        if lines[0].split(maxsplit=1)[:1] in (["NOTE"], ["STYLE"], ["REGION"]):
            continue
        if "-->" not in lines[0]:
            lines.pop(0)  # Optional cue identifier.
        if len(lines) < 2 or lines[0].count("-->") != 1:
            raise ValueError("invalid_caption_block")
        start, _, end = lines[0].partition("-->")
        start = timestamp(start.strip())
        end = timestamp(end.strip().partition(" ")[0])
        content = "\n".join(lines[1:]).strip()
        if (
            not content
            or "\x00" in content
            or len(content) > 10_000
            or "-->" in content
            or start >= end
            or start >= duration_ms
            or end > duration_ms + 250
            or (cues and start < cues[-1]["start_ms"])
        ):
            raise ValueError("invalid_caption_range_or_text")
        if len(cues) >= MAX_CUES:
            raise ValueError("too_many_captions")
        cues.append(
            {
                "id": str(len(cues) + 1),
                "text": content,
                "start_ms": start,
                "end_ms": min(end, int(duration_ms)),
                "definite": True,
                "speaker_id": None,
                "words": [],
            }
        )
    if not cues:
        raise ValueError("empty_captions")
    return cues


def install_captions(app, store, engine, owner, metadata):
    @app.put("/api/asr/recordings/{rid}/captions")
    async def attach(rid: str, request: Request):
        uid = owner(request)
        row = store.get(rid, uid)
        if not row:
            raise HTTPException(404, "not_found")
        if (
            row["source_type"] not in {"audio_import", "live_recording"}
            or not row["audio_size"]
            or not row["duration_ms"]
        ):
            raise HTTPException(409, "audio_file_required")
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > MAX_BYTES:
                raise HTTPException(413, "captions_too_large")
            data.extend(chunk)
        digest = hashlib.sha256(data).hexdigest()
        if (
            row["status"] == "completed"
            and (row["latest_result"] or {}).get("captions_sha256") == digest
        ):
            return metadata(row)
        try:
            cues = parse_captions(data, row["duration_ms"])
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        result = {
            "type": "result",
            "recording_id": rid,
            "version": 1,
            "is_final": True,
            "final_source": "captions",
            "captions_sha256": digest,
            "text": "\n".join(c["text"] for c in cues),
            "utterances": cues,
        }
        body = json.dumps(result, ensure_ascii=False, separators=(",", ":"))
        stable = hashlib.sha256(
            json.dumps(cues, sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest()
        with store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            changed = db.execute(
                """UPDATE recordings SET status='completed',version=1,latest_result=?,
                stable_hash=?,error=NULL WHERE id=? AND owner_id=? AND deleted_at IS NULL
                AND status='file_uploaded' AND version=0 AND audio_sha256=?""",
                (body, stable, rid, uid, row["audio_sha256"]),
            ).rowcount
            if not changed:
                raise HTTPException(409, "captions_require_new_file")
            db.execute("INSERT INTO result_versions VALUES (?,?,?)", (rid, 1, body))
        saved = store.get(rid, uid)
        engine.schedule_many(saved, ["title", "summary"])
        return metadata(saved)
