"""Bounded owner-isolated original WAV storage."""

import asyncio
import hashlib
import os
import re
import tempfile
import wave
from pathlib import Path

from fastapi import Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from .material import is_text

MAX_AUDIO_UPLOAD = 512 * 1024 * 1024
OWNER_QUOTA = 1024 * 1024 * 1024


def exceeds_audio_quota(db, uid, rid, size, exempt_owner_ids):
    if uid in exempt_owner_ids:
        return False
    used = db.execute(
        "SELECT COALESCE(SUM(audio_size),0) FROM recordings WHERE owner_id=? AND id<>?", (uid, rid)
    ).fetchone()[0]
    return used + size > OWNER_QUOTA


def install_audio(app, store, owner, exempt_owner_ids):
    root = store.path.parent / "audio"
    root.mkdir(mode=0o700, exist_ok=True)
    if not hasattr(store, "audio_locks"):
        store.audio_locks = {}
    with store.connect() as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS stream_audio_receipts(recording_id TEXT PRIMARY KEY,owner_id TEXT NOT NULL,payload TEXT NOT NULL)"
        )
    locks = store.audio_locks

    def error(code, status):
        return JSONResponse({"error": {"code": code}}, status)

    @app.put("/api/asr/recordings/{rid}/audio")
    async def upload(rid: str, request: Request):
        uid = owner(request)
        if not store.get(rid, uid):
            return error("not_found", 404)
        if request.headers.get("content-type", "").split(";")[0] != "audio/wav":
            return error("wav_required", 415)
        content_length = request.headers.get("content-length", "")
        declared_size = (
            int(content_length)
            if content_length.isdecimal() and len(content_length) <= 20
            else None
        )
        if declared_size is not None and declared_size > MAX_AUDIO_UPLOAD:
            return error("audio_too_large", 413)
        # Serialize quota and replacement per owner, including concurrent recordings.
        lock = locks.setdefault(uid, asyncio.Lock())
        async with lock:
            row = store.get(rid, uid)
            if not row:
                return error("not_found", 404)
            if is_text(row):
                return error("audio_not_applicable", 409)
            if (row.get("latest_result") or {}).get("final_source") == "captions":
                return error("file_audio_immutable", 409)
            if (
                row["status"] in {"file_uploading", "file_uploaded", "file_processing"}
                or row.get("audio_format", "wav") != "wav"
            ):
                return error("file_audio_immutable", 409)
            with store.connect() as db:
                if db.execute(
                    "SELECT 1 FROM file_jobs WHERE recording_id=? AND owner_id=?", (rid, uid)
                ).fetchone():
                    return error("file_audio_immutable", 409)
                if declared_size is not None and exceeds_audio_quota(
                    db, uid, rid, declared_size, exempt_owner_ids
                ):
                    return error("audio_quota_exceeded", 413)
            directory = root / uid
            directory.mkdir(mode=0o700, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".upload-", dir=directory)
            size = 0
            digest = hashlib.sha256()
            try:
                with os.fdopen(fd, "wb") as file:
                    async for data in request.stream():
                        size += len(data)
                        if size > MAX_AUDIO_UPLOAD:
                            return error("audio_too_large", 413)
                        file.write(data)
                        digest.update(data)
                    file.flush()
                    os.fsync(file.fileno())
                try:
                    with wave.open(tmp, "rb") as wav:
                        if (
                            wav.getnchannels(),
                            wav.getsampwidth(),
                            wav.getframerate(),
                            wav.getcomptype(),
                        ) != (1, 2, 16000, "NONE"):
                            return error("invalid_wav", 422)
                        frames = wav.getnframes()
                        remaining = frames * 2
                        if not remaining:
                            return error("empty_audio", 422)
                        while remaining:
                            chunk = wav.readframes(min(32768, (remaining + 1) // 2))
                            if not chunk:
                                return error("truncated_wav", 422)
                            remaining -= len(chunk)
                        duration = frames / 16
                except (wave.Error, EOFError, OSError):
                    return error("invalid_wav", 422)
                with store.connect() as db:
                    db.execute("BEGIN IMMEDIATE")
                    if exceeds_audio_quota(db, uid, rid, size, exempt_owner_ids):
                        return error("audio_quota_exceeded", 413)
                    os.replace(tmp, directory / (rid + ".wav"))
                    db.execute(
                        "DELETE FROM stream_audio_receipts WHERE recording_id=? AND owner_id=?",
                        (rid, uid),
                    )
                    db.execute(
                        """UPDATE recordings SET audio_size=?,audio_sha256=?,duration_ms=?,
                        status=CASE WHEN status='capture_only' THEN 'file_uploaded' ELSE status END
                        WHERE id=? AND owner_id=?""",
                        (size, digest.hexdigest(), duration, rid, uid),
                    )
                return {
                    "recording_id": rid,
                    "audio_url": f"/api/asr/recordings/{rid}/audio",
                    "bytes": size,
                    "sha256": digest.hexdigest(),
                    "content_type": "audio/wav",
                }
            finally:
                Path(tmp).unlink(missing_ok=True)

    @app.get("/api/asr/recordings/{rid}/audio")
    async def download(rid: str, request: Request):
        uid = owner(request)
        # Range/media requests need only audio metadata, never the megabyte transcript.
        with store.connect() as db:
            found = db.execute(
                "SELECT audio_size,audio_sha256,audio_format,audio_content_type FROM recordings WHERE id=? AND owner_id=? AND deleted_at IS NULL",
                (rid, uid),
            ).fetchone()
        row = dict(found) if found else None
        if not row or not row["audio_size"]:
            return error("not_found", 404)
        path = root / uid / (rid + "." + row.get("audio_format", "wav"))
        try:
            file = path.open("rb")
        except FileNotFoundError:
            return error("not_found", 404)
        size = os.fstat(file.fileno()).st_size
        start = 0
        end = size - 1
        status = 200
        headers = {
            "Accept-Ranges": "bytes",
            "Cache-Control": "private, no-cache",
            "Content-Disposition": 'inline; filename="recording.'
            + row.get("audio_format", "wav")
            + '"',
        }
        etag = '"' + row["audio_sha256"] + '"' if row.get("audio_sha256") else None
        if etag:
            headers["ETag"] = etag
            if any(
                value.strip().removeprefix("W/") in {etag, "*"}
                for value in request.headers.get("if-none-match", "").split(",")
            ):
                file.close()
                return Response(status_code=304, headers=headers)
        value = request.headers.get("range")
        if request.headers.get("if-range") and request.headers["if-range"] != etag:
            value = None
        if value:
            match = re.fullmatch(r"bytes=(\d*)-(\d*)", value)
            if not match or not any(match.groups()):
                file.close()
                return JSONResponse(
                    {"error": {"code": "invalid_range"}},
                    416,
                    headers={"Content-Range": f"bytes */{size}"},
                )
            left, right = match.groups()
            if left:
                start = int(left)
                end = min(int(right), end) if right else end
            elif int(right) > 0:
                start = max(0, size - int(right))
            else:
                start = size
            if start >= size or end < start:
                file.close()
                return JSONResponse(
                    {"error": {"code": "invalid_range"}},
                    416,
                    headers={"Content-Range": f"bytes */{size}"},
                )
            status = 206
            headers["Content-Range"] = f"bytes {start}-{end}/{size}"
        headers["Content-Length"] = str(end - start + 1)

        def chunks():
            try:
                file.seek(start)
                remaining = end - start + 1
                while remaining:
                    data = file.read(min(65536, remaining))
                    if not data:
                        break
                    remaining -= len(data)
                    yield data
            finally:
                file.close()

        return StreamingResponse(
            chunks(),
            status_code=status,
            media_type=row.get("audio_content_type", "audio/wav"),
            headers=headers,
        )
