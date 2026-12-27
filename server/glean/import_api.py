"""Account-scoped import API sharing the H5 ingestion and generation services."""

import asyncio
import hashlib
import json
import time
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.openapi.utils import get_openapi
from fastapi.security import HTTPBearer
from pydantic import BaseModel, ConfigDict, Field, field_validator

from . import import_dates
from .file_asr import MAX_FILE as AUDIO_FILE_LIMIT
from .rich_content import MAX_IMAGE, MAX_IMAGES, MAX_IMPORT
from .rich_imports import archive_client_id, read_bounded
from .text_import import MAX_FILE as TEXT_FILE_LIMIT
from .text_import import MAX_TEXT, ImportFailure

PREFIX = "/api/import/v1"


class AudioImport(import_dates.ImportDate):
    model_config = ConfigDict(extra="forbid")
    client_import_id: str = Field(min_length=1, max_length=128)
    filename: str = Field(min_length=1, max_length=256)
    title: str = Field(default="", max_length=256)
    folder_id: str | None = Field(default=None, min_length=1, max_length=128)


class IllustratedUpload(AudioImport):
    @field_validator("filename")
    @classmethod
    def validate_filename(cls, value):
        if any(ord(char) < 32 for char in value) or "/" in value or "\\" in value:
            raise ValueError("invalid_filename")
        return value


class DateCorrection(import_dates.ImportDate):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    import_date: str
    expected_created_at: float = Field(ge=0)


class TextCorrection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: str = Field(min_length=1, max_length=128)
    expected_text_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    text: str = Field(min_length=1, max_length=MAX_TEXT)
    regenerate: bool = False
    title: str | None = Field(default=None, min_length=1, max_length=256)

    @field_validator("title")
    @classmethod
    def valid_title(cls, value):
        if value is not None:
            if not value.strip() or any(ord(c) < 32 for c in value):
                raise ValueError("invalid_title")
            return value.strip()
        return value


def install_import_api(app, texts, files, owner, metadata, hotwords):
    store = texts.store
    rich = app.state.rich_imports
    from .text_updates import TextUpdates

    texts.updates = TextUpdates(texts)
    with store.connect() as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS audio_import_requests(owner_id TEXT NOT NULL,client_import_id TEXT NOT NULL,recording_id TEXT NOT NULL,request_hash TEXT NOT NULL,PRIMARY KEY(owner_id,client_import_id))"
        )
    endpoints = {r.path: r.endpoint for r in app.routes if hasattr(r, "endpoint")}
    router = APIRouter(
        prefix=PREFIX,
        tags=["Glean imports v1"],
        dependencies=[
            Depends(
                HTTPBearer(
                    auto_error=False, description="API Key with explicit imports:write permission"
                )
            )
        ],
    )

    def record(uid, rid):
        row = store.get(rid, uid)
        with store.connect() as db:
            imported = db.execute(
                """SELECT 1 FROM audio_import_requests WHERE owner_id=? AND recording_id=?
                UNION ALL SELECT 1 FROM text_imports WHERE owner_id=? AND recording_id=?
                UNION ALL SELECT 1 FROM rich_import_receipts WHERE owner_id=? AND source_id=? AND client_id LIKE 'api-illustrated:%'""",
                (uid, rid, uid, rid, uid, rid),
            ).fetchone()
        if not row or not imported:
            raise HTTPException(404, "import_not_found")
        return row

    @router.get("/capabilities")
    def capabilities(request: Request):
        return {
            "api_version": "1",
            "grant_required": "imports:write",
            "permissions": request.state.account.get("permissions", []),
            "import_date": {
                "format": "YYYY-MM-DD",
                "timezone": store.zone.key,
                "time": "23:00",
                "optional": True,
                "correction_url": PREFIX + "/recordings/{rid}/date",
            },
            "text": {
                "formats": ["txt", "md", "markdown"],
                "encoding": "utf-8",
                "max_file_bytes": TEXT_FILE_LIMIT,
                "max_text_bytes": MAX_TEXT,
            },
            "illustrated": {
                "enabled": rich.settings.rich_documents_enabled,
                "formats": ["zip"],
                "max_file_bytes": MAX_IMPORT,
                "max_image_bytes": MAX_IMAGE,
                "max_images": MAX_IMAGES,
                "bundled_images_required": True,
            },
            "audio": {
                "formats": ["wav", "mp3", "ogg", "m4a"],
                "max_file_bytes": AUDIO_FILE_LIMIT,
                "max_duration_seconds": 18000,
            },
            "idempotency": "client_import_id scoped to owner and import kind; changed payload returns 409",
            "text_update": {
                "url": PREFIX + "/recordings/{rid}/text",
                "method": "PATCH",
                "compare_and_swap": "expected_text_sha256",
                "idempotency": "request_id scoped to owner and recording",
                "optional_title": True,
                "title_max_length": 256,
                "title_only_generation": False,
                "preserves": [
                    "recording_id",
                    "client_import_id",
                    "created_at",
                    "import_received_at",
                    "folder_id",
                    "original_file",
                ],
            },
            "generation": "automatic title and minutes; poll recording status; accepted is not completed",
        }

    @router.get("/folders")
    def folders(request: Request):
        with store.connect() as db:
            return {
                "items": [
                    dict(r)
                    for r in db.execute(
                        "SELECT id,name,kind FROM folders WHERE owner_id=? AND deleted_at IS NULL ORDER BY name,id",
                        (owner(request),),
                    )
                ]
            }

    # Same handlers, limits, immutable originals and recoverable dispatch as H5.
    router.add_api_route(
        "/documents/preview",
        endpoints["/api/asr/text-imports/preview"],
        methods=["POST"],
        openapi_extra={
            "requestBody": {
                "required": True,
                "content": {
                    "application/octet-stream": {"schema": {"type": "string", "format": "binary"}}
                },
            }
        },
    )
    router.add_api_route(
        "/text", endpoints["/api/asr/text-imports"], methods=["POST"], status_code=202
    )
    router.add_api_route(
        "/text/status/{client_import_id}",
        endpoints["/api/asr/text-imports/status/{client_import_id}"],
        methods=["GET"],
    )

    @router.post(
        "/illustrated-documents",
        status_code=202,
        openapi_extra={
            "requestBody": {
                "required": True,
                "content": {"application/zip": {"schema": {"type": "string", "format": "binary"}}},
            }
        },
    )
    async def illustrated_document(upload: Annotated[IllustratedUpload, Query()], request: Request):
        if not rich.settings.rich_documents_enabled:
            raise ImportFailure("rich_disabled", "图文导入暂未开放", 503)
        uid = owner(request)
        raw = await read_bounded(request, MAX_IMPORT)
        rid = await asyncio.to_thread(rich.import_archive, uid, upload, raw)
        return {"recording_id": rid, "status_url": PREFIX + "/recordings/" + rid}

    @router.get("/illustrated-documents/status/{client_import_id}")
    def illustrated_status(client_import_id: str, request: Request):
        with store.connect() as db:
            rid = rich.import_receipt(db, owner(request), archive_client_id(client_import_id))
        if not rid:
            raise HTTPException(404, "import_not_found")
        return status(rid, request)

    @router.post("/audio", status_code=201)
    async def audio(body: AudioImport, request: Request):
        uid = owner(request)
        words = hotwords(uid)
        payload = body.model_dump()
        if body.import_date is None:
            payload.pop("import_date")
        sha = hashlib.sha256(
            json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest()
        if any(ord(c) < 32 for c in body.filename) or "/" in body.filename or "\\" in body.filename:
            raise HTTPException(422, "invalid_filename")

        def create():
            with store.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                prior = db.execute(
                    "SELECT * FROM audio_import_requests WHERE owner_id=? AND client_import_id=?",
                    (uid, body.client_import_id),
                ).fetchone()
                if prior:
                    if prior["request_hash"] != sha:
                        raise HTTPException(409, "import_conflict")
                    row = db.execute(
                        "SELECT id,deleted_at FROM recordings WHERE id=? AND owner_id=?",
                        (prior["recording_id"], uid),
                    ).fetchone()
                    if not row or row["deleted_at"] is not None:
                        raise HTTPException(410, "recording_deleted")
                    return prior["recording_id"]
                if (
                    body.folder_id is not None
                    and not db.execute(
                        "SELECT 1 FROM folders WHERE id=? AND owner_id=? AND deleted_at IS NULL",
                        (body.folder_id, uid),
                    ).fetchone()
                ):
                    raise HTTPException(404, "folder_not_found")
                rid = uuid.uuid4().hex
                now = time.time()
                db.execute(
                    "INSERT INTO recordings(id,client_id,title,owner_id,created_at,meeting_timezone,status,source_type,original_filename,title_user_set,folder_id,folder_source,folder_revision) VALUES (?,?,?,?,?,?,'created','audio_import',?,?,?,?,?)",
                    (
                        rid,
                        "api-audio:" + rid,
                        body.title.strip() or body.filename,
                        uid,
                        import_dates.created_at(body.import_date, now, store.zone),
                        store.zone.key,
                        body.filename,
                        int(bool(body.title.strip())),
                        body.folder_id,
                        "manual" if body.folder_id else "none",
                        1 if body.folder_id else 0,
                    ),
                )
                import_dates.remember(db, uid, rid, now, body.import_date)
                db.execute(
                    "UPDATE recordings SET hotwords=? WHERE id=? AND owner_id=?",
                    (json.dumps(words, ensure_ascii=False), rid, uid),
                )
                db.execute(
                    "INSERT INTO audio_import_requests VALUES (?,?,?,?)",
                    (uid, body.client_import_id, rid, sha),
                )
                return rid

        rid = await asyncio.to_thread(create)
        return {
            "recording_id": rid,
            "upload_url": PREFIX + "/audio/" + rid + "/file",
            "submit_url": PREFIX + "/audio/" + rid + "/transcription",
            "status_url": PREFIX + "/recordings/" + rid,
        }

    @router.put(
        "/audio/{rid}/file",
        openapi_extra={
            "requestBody": {
                "required": True,
                "content": {
                    mime: {"schema": {"type": "string", "format": "binary"}}
                    for mime in ["audio/wav", "audio/mpeg", "audio/ogg", "audio/mp4"]
                },
            }
        },
    )
    async def upload(rid: str, request: Request):
        record(owner(request), rid)
        return await endpoints["/api/asr/recordings/{rid}/file"](rid, request)

    @router.post("/audio/{rid}/transcription", status_code=202)
    async def transcribe(rid: str, request: Request):
        uid = owner(request)
        record(uid, rid)
        current = files.status(rid, uid)
        # A repeated request may resume polling, but never silently pays for a retry.
        if current and current["status"] == "failed":
            raise HTTPException(409, "failed_import_requires_new_request")
        return await endpoints["/api/asr/recordings/{rid}/file-transcription"](rid, request)

    @router.get("/recordings/{rid}")
    def status(rid: str, request: Request):
        uid = owner(request)
        row = record(uid, rid)
        illustrated = (row.get("latest_result") or {}).get("rich_document")
        value = metadata(row, include_result=not illustrated)
        value["file_transcription"] = files.status(rid, uid)
        value["audio_sha256"] = row.get("audio_sha256")
        value["status_url"] = PREFIX + "/recordings/" + rid
        if not illustrated:
            value["view_url"] = "/recordings/" + rid
        with store.connect() as db:
            value.update(import_dates.fields(db, uid, rid))
            pending = db.execute(
                "SELECT pending FROM text_imports WHERE owner_id=? AND recording_id=?", (uid, rid)
            ).fetchone()
            source = db.execute(
                "SELECT filename,sha256,preview_id FROM text_source_files WHERE owner_id=? AND recording_id=?",
                (uid, rid),
            ).fetchone()
        if illustrated:
            value["import_source"] = {
                "filename": illustrated["original_filename"],
                "sha256": illustrated["original_sha256"],
            }
        else:
            value["import_source"] = dict(source) if source else None
        value["generation_dispatch_pending"] = bool(pending and pending["pending"])
        effective = (
            row.get("edited_text")
            if row.get("edited_text") is not None
            else (row.get("latest_result") or {}).get("text", "")
        )
        value["effective_text_sha256"] = hashlib.sha256(effective.encode()).hexdigest()
        value["text_update_pending"] = texts.updates.pending(uid, rid)
        value["import_complete"] = (
            row["status"] == "completed"
            and value["summary_status"] == "ready"
            and not value.get("summary_quality_issue")
            and not value["text_update_pending"]
            and value.get("ai_update", {}).get("state") == "current"
        )
        if illustrated:
            value["import_complete"] = (
                value["import_complete"] and value["image_coverage"]["complete"]
            )
        return value

    @router.patch("/recordings/{rid}/text", status_code=202)
    async def correct_text(rid: str, body: TextCorrection, request: Request):
        uid = owner(request)
        record(uid, rid)
        update = await asyncio.to_thread(texts.updates.submit, uid, rid, body)
        texts.updates.dispatch(uid, rid)
        return {**status(rid, request), "text_update": update}

    @router.patch("/recordings/{rid}/date")
    def correct_date(rid: str, body: DateCorrection, request: Request):
        uid = owner(request)
        record(uid, rid)
        target = import_dates.created_at(body.import_date, None, store.zone)
        with store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT * FROM recordings WHERE id=? AND owner_id=? AND deleted_at IS NULL",
                (rid, uid),
            ).fetchone()
            if not row:
                raise HTTPException(404, "import_not_found")
            if row["created_at"] != target:
                if row["created_at"] != body.expected_created_at:
                    raise HTTPException(409, "import_date_conflict")
                if row["status"] not in {"completed", "failed", "cancelled"}:
                    raise HTTPException(409, "import_still_processing")
                if db.execute(
                    "SELECT 1 FROM meeting_outputs WHERE recording_id=? AND owner_id=? AND state IN ('queued','generating')",
                    (rid, uid),
                ).fetchone():
                    raise HTTPException(409, "import_still_processing")
                db.execute(
                    "UPDATE recordings SET created_at=? WHERE id=? AND owner_id=?",
                    (target, rid, uid),
                )
                # No transcript/context revision changes and no generation dispatch.
                if hasattr(app.state, "echo"):
                    app.state.echo.sources.sync_one(db, uid, "recording", rid)
            import_dates.remember(db, uid, rid, row["created_at"], body.import_date)
        return status(rid, request)

    app.router.routes.extend(router.routes)

    @app.get(PREFIX + "/openapi.json", include_in_schema=False)
    def schema():
        return get_openapi(
            title="Glean Import API",
            version="1.0.0",
            routes=[
                r
                for r in app.routes
                if getattr(r, "path", "").startswith(PREFIX)
                and getattr(r, "include_in_schema", False)
            ],
            description="Account-isolated audio, UTF-8 document and pasted text import. Requires imports:write. Imports automatically invoke the existing transcription/title/minutes pipeline; poll until import_complete, failed or an explicit timeout. Read-only keys are never upgraded.",
        )
