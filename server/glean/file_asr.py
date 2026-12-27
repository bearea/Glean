"""Official file ASR 2.0 submit/query; durable task ID and expiring source capability."""

import asyncio
import hashlib
import json
import math
import os
import secrets
import tempfile
import time
import uuid
from pathlib import Path

import httpx
from fastapi import Request
from fastapi.responses import FileResponse, JSONResponse

from glean.core.domain import Problem

from .audio_storage import MAX_AUDIO_UPLOAD, exceeds_audio_quota
from .hotwords import corpus
from .material import is_text

MAX_FILE = MAX_AUDIO_UPLOAD
TYPES = {
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/mpeg": "mp3",
    "audio/mp3": "mp3",
    "audio/ogg": "ogg",
    "audio/mp4": "m4a",
    "audio/x-m4a": "m4a",
}
ENDPOINT = "https://openspeech.bytedance.com/api/v3/auc/bigmodel/"
RESOURCE = "volc.seedasr.auc"


class FileASR:
    def __init__(self, store, settings, engine, normalize, *, transport=None, poll_seconds=5):
        self.store = store
        self.settings = settings
        self.engine = engine
        self.normalize = normalize
        self.transport = transport
        self.poll_seconds = poll_seconds
        self.tasks = {}
        self.root = store.path.parent / "audio"
        self.root.mkdir(mode=0o700, exist_ok=True)
        if not hasattr(store, "audio_locks"):
            store.audio_locks = {}
        with store.connect() as db:
            for name, definition in [
                ("audio_format", "TEXT NOT NULL DEFAULT 'wav'"),
                ("audio_content_type", "TEXT NOT NULL DEFAULT 'audio/wav'"),
            ]:
                if name not in {r[1] for r in db.execute("PRAGMA table_info(recordings)")}:
                    db.execute("ALTER TABLE recordings ADD COLUMN " + name + " " + definition)
            db.execute(
                "UPDATE recordings SET status=CASE WHEN audio_size>0 THEN 'file_uploaded' ELSE 'created' END WHERE status='file_uploading'"
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS recording_recoveries(recording_id TEXT PRIMARY KEY,owner_id TEXT NOT NULL,payload TEXT NOT NULL)"""
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS file_jobs(recording_id TEXT PRIMARY KEY,owner_id TEXT,state TEXT,request_id TEXT,token_hash TEXT,expires_at REAL,error TEXT,logid TEXT)"""
            )

    def ensure_voiceprint_snapshot_table(self):
        with self.store.connect() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS file_voiceprint_snapshots(recording_id TEXT PRIMARY KEY,snapshot TEXT NOT NULL)"
            )

    def voiceprint_snapshot(self, rid):
        self.ensure_voiceprint_snapshot_table()
        with self.store.connect() as db:
            row = db.execute(
                "SELECT snapshot FROM file_voiceprint_snapshots WHERE recording_id=?", (rid,)
            ).fetchone()
        return json.loads(row["snapshot"]) if row else []

    def status(self, rid, uid):
        with self.store.connect() as db:
            row = db.execute(
                "SELECT * FROM file_jobs WHERE recording_id=? AND owner_id=?", (rid, uid)
            ).fetchone()
        if not row:
            return None
        result = {
            "recording_id": rid,
            "status": row["state"],
            "error": json.loads(row["error"]) if row["error"] else None,
            "request_id": row["request_id"],
            "logid": row["logid"],
        }
        with self.store.connect() as db:
            recovery = db.execute(
                "SELECT payload FROM recording_recoveries WHERE recording_id=? AND owner_id=?",
                (rid, uid),
            ).fetchone()
        if recovery:
            p = json.loads(recovery["payload"])
            result["recovery"] = {
                key: p.get(key)
                for key in [
                    "realtime_final",
                    "streamed_audio_ms",
                    "captured_audio_ms",
                    "capture_complete",
                    "audio_sha256",
                ]
            }
            result["recovery"].update(
                file_job_status=row["state"],
                final_source="file" if row["state"] == "completed" else None,
            )
        return result

    def start(self, rid):
        if rid in self.tasks:
            return
        task = asyncio.create_task(self.run(rid))
        self.tasks[rid] = task
        task.add_done_callback(lambda t: self.tasks.pop(rid, None))

    async def recover(self):
        with self.store.connect() as db:
            rows = db.execute(
                "SELECT recording_id FROM file_jobs WHERE state IN ('queued','submitting','processing')"
            ).fetchall()
        for row in rows:
            self.start(row["recording_id"])

    async def close(self):
        tasks = list(self.tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def fail(self, rid, code, stage):
        with self.store.connect() as db:
            db.execute(
                "UPDATE file_jobs SET state='failed',error=?,token_hash=NULL WHERE recording_id=?",
                (json.dumps({"code": code, "stage": stage}), rid),
            )
            db.execute(
                "UPDATE recordings SET status='failed' WHERE id=? AND status='file_processing'",
                (rid,),
            )

    async def run(self, rid):
        if not self.settings.file_ready:
            self.fail(rid, "file_asr_not_configured", "config")
            return
        stage = "query"
        try:
            with self.store.connect() as db:
                job = dict(
                    db.execute("SELECT * FROM file_jobs WHERE recording_id=?", (rid,)).fetchone()
                )
            row = self.store.get(rid, job["owner_id"])
            if (row.get("latest_result") or {}).get("is_final") and row["latest_result"].get(
                "request_id"
            ) == job["request_id"]:
                with self.store.connect() as db:
                    db.execute(
                        "UPDATE file_jobs SET state='completed',token_hash=NULL,error=NULL WHERE recording_id=?",
                        (rid,),
                    )
                return
            if self.settings.file_asr_provider == "openai":
                from .transcription import transcribe

                await transcribe(self, row, job)
                return
            headers = {
                "X-Api-Key": self.settings.file_asr_key,
                "X-Api-Resource-Id": RESOURCE,
                "X-Api-Request-Id": job["request_id"],
                "X-Api-Sequence": "-1",
            }
            async with httpx.AsyncClient(
                timeout=30, follow_redirects=False, trust_env=False, transport=self.transport
            ) as client:
                if job["state"] == "queued":
                    stage = "submit"
                    token = secrets.token_urlsafe(32)
                    with self.store.connect() as db:
                        db.execute(
                            "UPDATE file_jobs SET state='submitting',token_hash=? WHERE recording_id=?",
                            (hashlib.sha256(token.encode()).hexdigest(), rid),
                        )
                    body = {
                        "audio": {
                            "url": self.settings.public_origin + "/api/asr/file-source/" + token,
                            "format": row["audio_format"],
                        },
                        "request": {
                            "model_name": "bigmodel",
                            "enable_itn": True,
                            "enable_punc": True,
                            "enable_ddc": False,
                            "show_utterances": True,
                            "enable_speaker_info": True,
                            "ssd_version": "300",
                        },
                    }
                    snapshot = self.voiceprint_snapshot(rid) if self.settings.voiceprint_key else []
                    if snapshot:
                        body["request"]["voiceprints"] = [
                            {"id": person["provider_id"]} for person in snapshot
                        ]
                    words = json.loads(row.get("hotwords", "[]"))
                    if words:
                        body["request"]["corpus"] = corpus(words)
                    try:
                        response = await client.post(
                            ENDPOINT + "submit", headers=headers, json=body
                        )
                        code = response.headers.get("X-Api-Status-Code", "")
                        if response.status_code != 200 or code != "20000000":
                            safe = code if code.isdigit() else str(response.status_code)
                            raise Problem(
                                "file_submit_" + safe, "文件识别提交未成功，原文件已保留", 502
                            )
                        try:
                            accepted = response.json() if response.content else {}
                        except ValueError:
                            accepted = {}
                        returned = accepted.get("task_id") if isinstance(accepted, dict) else None
                        if (
                            isinstance(returned, str)
                            and 1 <= len(returned) <= 128
                            and all(c.isalnum() or c in "-_" for c in returned)
                        ):
                            headers["X-Api-Request-Id"] = returned
                        with self.store.connect() as db:
                            db.execute(
                                "UPDATE file_jobs SET state='processing',request_id=?,logid=? WHERE recording_id=?",
                                (
                                    headers["X-Api-Request-Id"],
                                    response.headers.get("X-Tt-Logid"),
                                    rid,
                                ),
                            )
                    except httpx.TransportError:
                        # Ambiguous submission: only query the same durable ID; never resubmit.
                        pass
                stage = "query"
                while True:
                    if not self.store.get(rid, job["owner_id"]):
                        raise Problem("recording_deleted", "录音已删除", 404)
                    if time.time() > job["expires_at"]:
                        raise Problem("file_job_expired", "任务等待超过时限，原文件已保留", 504)
                    try:
                        response = await client.post(ENDPOINT + "query", headers=headers, json={})
                    except httpx.TransportError:
                        await asyncio.sleep(self.poll_seconds)
                        continue
                    code = response.headers.get("X-Api-Status-Code", "")
                    with self.store.connect() as db:
                        db.execute(
                            "UPDATE file_jobs SET logid=? WHERE recording_id=?",
                            (response.headers.get("X-Tt-Logid"), rid),
                        )
                    if response.status_code == 200 and code in {"20000001", "20000002"}:
                        with self.store.connect() as db:
                            db.execute(
                                "UPDATE file_jobs SET state='processing' WHERE recording_id=?",
                                (rid,),
                            )
                        await asyncio.sleep(self.poll_seconds)
                        continue
                    if response.status_code != 200 or code not in {"20000000", "20000003"}:
                        safe = code if code.isdigit() else str(response.status_code)
                        raise Problem("file_query_" + safe, "文件识别查询未成功，原文件已保留", 502)
                    payload = response.json()
                    raw = payload.get("result")
                    if code == "20000003":
                        raw = {"text": "", "utterances": []}
                    if not isinstance(raw, dict) or not isinstance(raw.get("text"), str):
                        raise ValueError("invalid_result")
                    stage = "save"
                    result = {
                        "type": "result",
                        **self.normalize(raw),
                        "raw_result": raw,
                        "final_source": "file",
                        "is_final": True,
                        "request_id": headers["X-Api-Request-Id"],
                        "logid": response.headers.get("X-Tt-Logid"),
                    }
                    with self.store.connect() as db:
                        db.execute(
                            "UPDATE recordings SET status='streaming' WHERE id=? AND owner_id=? AND status='file_processing'",
                            (rid, job["owner_id"]),
                        )
                    # Successful whole-file query is terminal; streaming-only
                    # per-turn definite flags may be absent from this API.
                    for utterance in result["utterances"]:
                        utterance["definite"] = True
                    # Match opaque provider names to stable owner-scoped identities. Keep raw_result untouched.
                    matches = {p["provider_name"]: p for p in self.voiceprint_snapshot(rid)}
                    aliases = {}
                    for utterance in result["utterances"]:
                        person = matches.get(utterance.get("speaker_id"))
                        if person:
                            utterance["speaker_id"] = "person:" + person["id"]
                            aliases[utterance["speaker_id"]] = person["display_name"]
                    if aliases:
                        with self.store.connect() as db:
                            existing = json.loads(
                                db.execute(
                                    "SELECT speaker_mapping FROM recordings WHERE id=?", (rid,)
                                ).fetchone()[0]
                            )
                            for identity, name in aliases.items():
                                existing.setdefault(identity, name)
                            db.execute(
                                "UPDATE recordings SET speaker_mapping=?,mapping_revision=mapping_revision+1 WHERE id=?",
                                (json.dumps(existing, ensure_ascii=False), rid),
                            )
                    result["voiceprint_matches"] = [
                        {
                            "person_id": p["id"],
                            "display_name": p["display_name"],
                            "version": p["version"],
                        }
                        for p in matches.values()
                        if "person:" + p["id"] in aliases
                    ]
                    saved = self.store.save(rid, result)
                    if not saved:
                        raise ValueError("result_save_failed")
                    with self.store.connect() as db:
                        db.execute(
                            "UPDATE recordings SET error=NULL WHERE id=? AND owner_id=?",
                            (rid, job["owner_id"]),
                        )
                    with self.store.connect() as db:
                        db.execute(
                            "UPDATE file_jobs SET state='completed',token_hash=NULL,error=NULL WHERE recording_id=?",
                            (rid,),
                        )
                    row = self.store.get(rid, job["owner_id"])
                    for kind in ["title", "summary"]:
                        self.engine.schedule(row, kind)
                    return
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            terminal = getattr(exc, "code", "file_transcription_failed")
            self.fail(rid, terminal, stage)


def install_file_asr(app, service, owner):
    store = service.store

    def error(code, status):
        return JSONResponse({"error": {"code": code}}, status)

    @app.put("/api/asr/recordings/{rid}/file")
    async def upload(rid: str, request: Request):
        uid = owner(request)
        row = store.get(rid, uid)
        if not row:
            return error("not_found", 404)
        if is_text(row):
            return error("audio_not_applicable", 409)
        mime = request.headers.get("content-type", "").split(";")[0]
        fmt = TYPES.get(mime)
        if not fmt:
            return error("unsupported_audio_format", 415)
        lock = store.audio_locks.setdefault(uid, asyncio.Lock())
        async with lock:
            row = store.get(rid, uid)
            if not row:
                return error("not_found", 404)
            if row["status"] not in {"created", "file_uploaded"}:
                return error("recording_not_uploadable", 409)
            prior_status = row["status"]
            with store.connect() as db:
                claimed = db.execute(
                    "UPDATE recordings SET status='file_uploading',source_type=CASE WHEN recorded_at IS NULL THEN 'audio_import' ELSE source_type END WHERE id=? AND owner_id=? AND status IN ('created','file_uploaded')",
                    (rid, uid),
                ).rowcount
            if not claimed:
                return error("recording_not_uploadable", 409)
            directory = service.root / uid
            directory.mkdir(mode=0o700, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".file-", dir=directory)
            size = 0
            sha = hashlib.sha256()
            try:
                with os.fdopen(fd, "wb") as file:
                    async for data in request.stream():
                        size += len(data)
                        if size > MAX_FILE:
                            return error("file_too_large", 413)
                        file.write(data)
                        sha.update(data)
                    file.flush()
                    os.fsync(file.fileno())
                if not size:
                    return error("empty_audio", 422)
                if row["audio_size"] and (
                    row["audio_sha256"] != sha.hexdigest() or row["audio_format"] != fmt
                ):
                    return error("original_audio_immutable", 409)
                try:
                    process = await asyncio.create_subprocess_exec(
                        "ffprobe",
                        "-v",
                        "error",
                        "-protocol_whitelist",
                        "file,crypto",
                        "-show_entries",
                        "format=duration,format_name:stream=codec_type",
                        "-of",
                        "json",
                        tmp,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.DEVNULL,
                    )
                    try:
                        out, _ = await asyncio.wait_for(process.communicate(), 30)
                    except BaseException:
                        process.kill()
                        await process.wait()
                        raise
                    info = json.loads(out)
                    duration = float(info["format"]["duration"])
                    if (
                        process.returncode
                        or not math.isfinite(duration)
                        or duration <= 0
                        or duration > 18000
                        or not any(s.get("codec_type") == "audio" for s in info["streams"])
                    ):
                        return error("invalid_audio_or_duration", 422)
                    detected = info["format"]["format_name"].split(",")
                    expected = {
                        "wav": ["wav"],
                        "mp3": ["mp3"],
                        "ogg": ["ogg"],
                        "m4a": ["mov", "mp4", "m4a"],
                    }[fmt]
                    if not set(detected) & set(expected):
                        return error("audio_format_mismatch", 422)
                except (KeyError, ValueError, FileNotFoundError, TimeoutError):
                    return error("audio_validation_failed", 422)
                with store.connect() as db:
                    db.execute("BEGIN IMMEDIATE")
                    if exceeds_audio_quota(
                        db, uid, rid, size, service.settings.audio_quota_exempt_owner_ids
                    ):
                        return error("audio_quota_exceeded", 413)
                    os.replace(tmp, directory / (rid + "." + fmt))
                    db.execute(
                        "UPDATE recordings SET audio_size=?,audio_sha256=?,duration_ms=?,audio_format=?,audio_content_type=?,status='file_uploaded' WHERE id=? AND owner_id=?",
                        (
                            size,
                            sha.hexdigest(),
                            duration * 1000,
                            fmt,
                            "audio/mpeg" if fmt == "mp3" else mime,
                            rid,
                            uid,
                        ),
                    )
                return {
                    "recording_id": rid,
                    "status": "uploaded",
                    "bytes": size,
                    "sha256": sha.hexdigest(),
                    "duration_ms": duration * 1000,
                    "audio_url": f"/api/asr/recordings/{rid}/audio",
                }
            finally:
                Path(tmp).unlink(missing_ok=True)
                with store.connect() as db:
                    db.execute(
                        "UPDATE recordings SET status=? WHERE id=? AND owner_id=? AND status='file_uploading'",
                        (prior_status, rid, uid),
                    )

    @app.get("/api/asr/recordings/{rid}/file-transcription")
    async def status(rid: str, request: Request):
        uid = owner(request)
        row = store.get(rid, uid)
        if not row:
            return error("not_found", 404)
        return service.status(rid, uid) or {
            "recording_id": rid,
            "status": "uploaded" if row["status"] == "file_uploaded" else "not_uploaded",
            "error": None,
        }

    @app.post("/api/asr/recordings/{rid}/file-transcription", status_code=202)
    async def submit(rid: str, request: Request):
        uid = owner(request)
        row = store.get(rid, uid)
        if not row:
            return error("not_found", 404)
        if not service.settings.file_ready:
            return error("file_asr_not_configured", 503)
        current = service.status(rid, uid)
        if service.settings.file_asr_provider == "openai" and row["audio_size"] > 25_000_000:
            return error("provider_file_too_large", 413)
        lock = store.audio_locks.get(uid)
        if lock and lock.locked():
            return error("recording_audio_busy", 409)
        if current and current["status"] in {"queued", "submitting", "processing", "completed"}:
            return JSONResponse(current, 202)
        if not row["audio_size"] or row["status"] not in {
            "file_uploaded",
            "failed",
            "disconnected",
        }:
            return error("file_required", 409)
        with store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            active = db.execute(
                "SELECT state FROM file_jobs WHERE recording_id=?", (rid,)
            ).fetchone()
            if active and active["state"] in {"queued", "submitting", "processing", "completed"}:
                return JSONResponse(service.status(rid, uid), 202)
            # Recheck owner, lifecycle and immutable original inside the same claim.
            fresh = db.execute(
                "SELECT * FROM recordings WHERE id=? AND owner_id=? AND deleted_at IS NULL",
                (rid, uid),
            ).fetchone()
            if not fresh:
                return error("not_found", 404)
            if not fresh["audio_size"] or fresh["status"] not in {
                "file_uploaded",
                "failed",
                "disconnected",
            }:
                return error("file_required", 409)
            if fresh["status"] in {"failed", "disconnected"}:
                metrics = (
                    db.execute(
                        "SELECT payload FROM asr_stream_diagnostics WHERE recording_id=? AND owner_id=?",
                        (rid, uid),
                    ).fetchone()
                    if db.execute(
                        "SELECT 1 FROM sqlite_master WHERE name='asr_stream_diagnostics'"
                    ).fetchone()
                    else None
                )
                diagnostic = json.loads(metrics["payload"]) if metrics else {}
                prior = json.loads(fresh["latest_result"]) if fresh["latest_result"] else None
                provenance = {
                    "realtime_status": fresh["status"],
                    "realtime_result": prior,
                    "realtime_error": json.loads(fresh["error"]) if fresh["error"] else None,
                    "realtime_final": bool(prior and prior.get("is_final")),
                    "streamed_audio_ms": diagnostic.get("counts", {}).get("sent_samples", 0) / 16
                    if metrics
                    else None,
                    "captured_audio_ms": fresh["duration_ms"],
                    "capture_complete": "unknown",
                    "audio_sha256": fresh["audio_sha256"],
                }
                db.execute(
                    "INSERT OR IGNORE INTO recording_recoveries VALUES (?,?,?)",
                    (rid, uid, json.dumps(provenance, ensure_ascii=False)),
                )
            if getattr(service, "voiceprints", None):
                snapshot = (
                    service.voiceprints.snapshot(db, uid)
                    if fresh["source_type"] == "audio_import"
                    and service.settings.file_asr_provider == "doubao"
                    else []
                )
                db.execute(
                    "INSERT OR REPLACE INTO file_voiceprint_snapshots(recording_id,snapshot) VALUES(?,?)",
                    (rid, json.dumps(snapshot, ensure_ascii=False)),
                )
            db.execute(
                "INSERT OR REPLACE INTO file_jobs VALUES (?,?,?,?,?,?,?,?)",
                (rid, uid, "queued", str(uuid.uuid4()), None, time.time() + 6 * 3600, None, None),
            )
            db.execute(
                "UPDATE recordings SET status='file_processing' WHERE id=? AND owner_id=?",
                (rid, uid),
            )
        service.start(rid)
        return JSONResponse(service.status(rid, uid), 202)

    @app.get("/api/asr/file-source/{token}")
    async def source(token: str):
        if len(token) != 43:
            return error("not_found", 404)
        with store.connect() as db:
            job = db.execute(
                "SELECT * FROM file_jobs WHERE token_hash=? AND expires_at>? AND state IN ('submitting','processing')",
                (hashlib.sha256(token.encode()).hexdigest(), time.time()),
            ).fetchone()
        if not job:
            return error("not_found", 404)
        row = store.get(job["recording_id"], job["owner_id"])
        if not row:
            return error("not_found", 404)
        return FileResponse(
            service.root / job["owner_id"] / (row["id"] + "." + row["audio_format"]),
            media_type=row["audio_content_type"],
            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
        )
