"""Owner-isolated text import, immutable originals and recoverable report dispatch."""

import hashlib
import json
import time
import uuid
from pathlib import Path
from urllib.parse import quote

from fastapi import Request
from fastapi.responses import JSONResponse, Response
from pydantic import ConfigDict, Field, model_validator

from . import import_dates
from .text_partition import MAX_SOURCE_BYTES

MAX_FILE = 5 * 1024 * 1024
MAX_TEXT = MAX_SOURCE_BYTES - 16384
TTL = 24 * 3600


class ImportFailure(Exception):
    def __init__(self, code, message, status=422):
        self.code, self.message, self.status = code, message, status


def digest(value):
    return hashlib.sha256(value).hexdigest()


def validate_text(text):
    if not isinstance(text, str) or not text.strip():
        raise ImportFailure("empty_text", "请填写或导入非空文本")
    if "\0" in text:
        raise ImportFailure("invalid_text", "文件含有非文本内容，请选择 UTF-8 文本文件")
    if len(text.encode()) > MAX_TEXT:
        raise ImportFailure("text_too_large", "正文超过处理上限，请拆分后导入", 413)
    return text


class ImportBody(import_dates.ImportDate):
    model_config = ConfigDict(extra="forbid")
    client_import_id: str = Field(min_length=1, max_length=128)
    title: str = Field(default="", max_length=256)
    folder_id: str | None = Field(default=None, max_length=128)
    text: str | None = Field(default=None, max_length=MAX_TEXT)
    preview_id: str | None = Field(default=None, max_length=128)

    @model_validator(mode="after")
    def source(self):
        if (self.text is None) == (self.preview_id is None):
            raise ValueError("one_text_source_required")
        return self


class TextImports:
    def __init__(self, store, engine, settings):
        self.store, self.engine, self.settings = store, engine, settings
        import_dates.install(store)
        with store.connect() as db:
            db.executescript("""CREATE TABLE IF NOT EXISTS text_import_previews(id TEXT PRIMARY KEY,owner_id TEXT NOT NULL,client_id TEXT NOT NULL,filename TEXT NOT NULL,content_type TEXT NOT NULL,original BLOB NOT NULL,text_body TEXT NOT NULL,sha256 TEXT NOT NULL,expires_at REAL NOT NULL,UNIQUE(owner_id,client_id));
            CREATE TABLE IF NOT EXISTS text_imports(owner_id TEXT NOT NULL,client_import_id TEXT NOT NULL,recording_id TEXT NOT NULL,request_hash TEXT NOT NULL,pending INTEGER NOT NULL DEFAULT 1,PRIMARY KEY(owner_id,client_import_id));
            CREATE TABLE IF NOT EXISTS text_source_files(recording_id TEXT PRIMARY KEY,owner_id TEXT NOT NULL,filename TEXT NOT NULL,content_type TEXT NOT NULL,original BLOB NOT NULL,sha256 TEXT NOT NULL,preview_id TEXT UNIQUE);""")

    def preview(self, owner, filename, client_id, raw):
        filename = filename.replace("\\", "/").rsplit("/", 1)[-1]
        if not filename or len(filename) > 256 or any(ord(c) < 32 for c in filename):
            raise ImportFailure("invalid_filename", "文件名称无效")
        suffix = Path(filename).suffix.lower()
        if suffix not in {".txt", ".md", ".markdown"}:
            raise ImportFailure("unsupported_document_type", "暂支持 TXT 和 Markdown 文件", 415)
        if len(raw) > MAX_FILE:
            raise ImportFailure("file_too_large", "请选择 5MB 以内的文本文件", 413)
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise ImportFailure("invalid_text_encoding", "请将文件保存为 UTF-8 编码后重新导入")
        validate_text(text)
        sha = digest(raw)
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            prior = db.execute(
                "SELECT * FROM text_import_previews WHERE owner_id=? AND client_id=?",
                (owner, client_id),
            ).fetchone()
            if prior:
                if prior["sha256"] != sha or prior["filename"] != filename:
                    raise ImportFailure(
                        "import_conflict", "同一上传请求的文件发生变化，请重新选择文件", 409
                    )
                row = dict(prior)
                if row["expires_at"] < time.time():
                    raise ImportFailure("preview_expired", "预览已过期，请重新选择文件", 410)
            else:
                row = {
                    "id": uuid.uuid4().hex,
                    "owner_id": owner,
                    "client_id": client_id,
                    "filename": filename,
                    "content_type": "text/plain" if suffix == ".txt" else "text/markdown",
                    "original": raw,
                    "text_body": text,
                    "sha256": sha,
                    "expires_at": time.time() + TTL,
                }
                db.execute(
                    "INSERT INTO text_import_previews VALUES (:id,:owner_id,:client_id,:filename,:content_type,:original,:text_body,:sha256,:expires_at)",
                    row,
                )
        return {
            "preview_id": row["id"],
            "filename": row["filename"],
            "text": row["text_body"],
            "text_length": len(row["text_body"]),
            "original_sha256": row["sha256"],
            "text_sha256": digest(row["text_body"].encode()),
            "expires_at": row["expires_at"],
        }

    def submit(self, owner, body):
        request = body.model_dump()
        request["title"] = body.title.strip()
        # Keep the original hash contract for clients and persisted requests without a date.
        if body.import_date is None:
            request.pop("import_date")
        sha = digest(json.dumps(request, sort_keys=True, ensure_ascii=False).encode())
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            prior = db.execute(
                "SELECT * FROM text_imports WHERE owner_id=? AND client_import_id=?",
                (owner, body.client_import_id),
            ).fetchone()
            if prior:
                if prior["request_hash"] != sha:
                    raise ImportFailure(
                        "import_conflict", "同一导入请求的内容发生变化，请新建导入", 409
                    )
                row = db.execute(
                    "SELECT id FROM recordings WHERE id=? AND owner_id=? AND deleted_at IS NULL",
                    (prior["recording_id"], owner),
                ).fetchone()
                if not row:
                    raise ImportFailure("recording_deleted", "这份资料已删除，请先恢复", 410)
                return row["id"]
            preview = None
            if body.preview_id:
                preview = db.execute(
                    "SELECT * FROM text_import_previews WHERE id=? AND owner_id=?",
                    (body.preview_id, owner),
                ).fetchone()
                if not preview:
                    raise ImportFailure("preview_not_found", "文件预览不可用，请重新选择", 404)
                if preview["expires_at"] < time.time():
                    raise ImportFailure("preview_expired", "文件预览已过期，请重新选择", 410)
                if db.execute(
                    "SELECT 1 FROM text_source_files WHERE preview_id=?", (body.preview_id,)
                ).fetchone():
                    raise ImportFailure(
                        "preview_already_imported", "该预览已经导入，请打开已有资料", 409
                    )
            text = validate_text(preview["text_body"] if preview else body.text)
            if (
                body.folder_id is not None
                and not db.execute(
                    "SELECT 1 FROM folders WHERE deleted_at IS NULL AND id=? AND owner_id=?",
                    (body.folder_id, owner),
                ).fetchone()
            ):
                raise ImportFailure("folder_not_found", "所选文件夹已不可用", 404)
            rid = uuid.uuid4().hex
            source = "document_import" if preview else "text_paste"
            now = time.time()
            snapshot = {
                "type": "result",
                "recording_id": rid,
                "version": 1,
                "text": text,
                "utterances": [],
                "is_final": True,
                "input_kind": "text",
                "input_state": "ready",
            }
            encoded = json.dumps(snapshot, ensure_ascii=False, separators=(",", ":"))
            title = request["title"] or (
                Path(preview["filename"]).stem[:256]
                if preview
                else (
                    "Untitled document" if self.settings.output_language == "en" else "未命名文本稿"
                )
            )
            db.execute(
                "INSERT INTO recordings(id,client_id,title,owner_id,created_at,meeting_timezone,status,version,latest_result,source_type,original_filename,title_user_set,folder_id,folder_source,folder_revision) VALUES (?,?,?,?,?,?,'completed',1,?,?,?,?,?,?,?)",
                (
                    rid,
                    "text-import:" + rid,
                    title,
                    owner,
                    import_dates.created_at(body.import_date, now, self.store.zone),
                    self.store.zone.key,
                    encoded,
                    source,
                    preview["filename"] if preview else None,
                    int(bool(request["title"])),
                    body.folder_id,
                    "manual" if body.folder_id else "none",
                    1 if body.folder_id else 0,
                ),
            )
            import_dates.remember(db, owner, rid, now, body.import_date)
            row = dict(db.execute("SELECT * FROM recordings WHERE id=?", (rid,)).fetchone())
            from .speakers import generation_source

            if len(generation_source(row, compact=True).encode()) > MAX_SOURCE_BYTES:
                raise ImportFailure("text_too_large", "正文与背景超出处理预算，请拆分后导入", 413)
            db.execute("INSERT INTO result_versions VALUES (?,?,?)", (rid, 1, encoded))
            db.execute(
                "INSERT INTO text_imports VALUES (?,?,?,?,1)",
                (owner, body.client_import_id, rid, sha),
            )
            if preview:
                db.execute(
                    "INSERT INTO text_source_files VALUES (?,?,?,?,?,?,?)",
                    (
                        rid,
                        owner,
                        preview["filename"],
                        preview["content_type"],
                        preview["original"],
                        preview["sha256"],
                        preview["id"],
                    ),
                )
        return rid

    def dispatch(self, owner, rid):
        row = self.store.get(rid, owner)
        if not row:
            return
        with self.store.connect() as db:
            pending = db.execute(
                "SELECT pending FROM text_imports WHERE owner_id=? AND recording_id=?", (owner, rid)
            ).fetchone()
            if not pending or not pending["pending"]:
                return
            existing = {
                r[0]
                for r in db.execute(
                    "SELECT kind FROM meeting_outputs WHERE recording_id=? AND owner_id=?",
                    (rid, owner),
                )
            }
        missing = [kind for kind in ["title", "summary"] if kind not in existing]
        if missing:
            self.engine.schedule_many(row, missing)
        with self.store.connect() as db:
            db.execute(
                "UPDATE text_imports SET pending=0 WHERE owner_id=? AND recording_id=?",
                (owner, rid),
            )

    def recover(self):
        if hasattr(self, "updates"):
            self.updates.recover()
        with self.store.connect() as db:
            rows = db.execute(
                "SELECT owner_id,recording_id FROM text_imports WHERE pending=1"
            ).fetchall()
        for row in rows:
            try:
                self.dispatch(row["owner_id"], row["recording_id"])
            except Exception:
                import logging

                logging.getLogger("glean.import").warning("text_import_recovery_pending")


def install_text_imports(app, service, owner, metadata):
    app.state.text_imports = service

    @app.exception_handler(ImportFailure)
    async def failure(request, exc):
        return JSONResponse({"error": {"code": exc.code, "message": exc.message}}, exc.status)

    @app.post("/api/asr/text-imports/preview")
    async def preview(request: Request, filename: str, client_preview_id: str):
        uid = owner(request)
        if not 1 <= len(client_preview_id) <= 128:
            raise ImportFailure("invalid_import_id", "上传请求无效")
        raw = bytearray()
        async for block in request.stream():
            if len(raw) + len(block) > MAX_FILE:
                raise ImportFailure("file_too_large", "请选择 5MB 以内的文本文件", 413)
            raw.extend(block)
        import asyncio

        return await asyncio.to_thread(
            service.preview, uid, filename, client_preview_id, bytes(raw)
        )

    @app.post("/api/asr/text-imports", status_code=202)
    async def submit(body: ImportBody, request: Request):
        import asyncio
        import logging

        uid = owner(request)
        rid = await asyncio.to_thread(service.submit, uid, body)
        try:
            service.dispatch(uid, rid)
        except Exception:
            logging.getLogger("glean.import").warning("text_import_dispatch_pending")
        return metadata(service.store.get(rid, uid), include_result=True)

    @app.get("/api/asr/text-imports/status/{client_import_id}")
    async def status(client_import_id: str, request: Request):
        uid = owner(request)
        with service.store.connect() as db:
            row = db.execute(
                "SELECT recording_id FROM text_imports WHERE owner_id=? AND client_import_id=?",
                (uid, client_import_id),
            ).fetchone()
        record = service.store.get(row["recording_id"], uid) if row else None
        if not record:
            raise ImportFailure("not_found", "导入结果尚未找到", 404)
        return metadata(record, include_result=True)

    @app.get("/api/asr/recordings/{rid}/source-file")
    async def original(rid: str, request: Request):
        uid = owner(request)
        if not service.store.get(rid, uid):
            raise ImportFailure("not_found", "资料不可用", 404)
        with service.store.connect() as db:
            row = db.execute(
                "SELECT * FROM text_source_files WHERE recording_id=? AND owner_id=?", (rid, uid)
            ).fetchone()
        if not row:
            rich = getattr(app.state, "rich_imports", None)
            if rich:
                with service.store.connect() as db:
                    revision = db.execute(
                        "SELECT payload FROM rich_document_revisions WHERE owner_id=? AND source_kind='recording' AND source_id=? AND revision=1",
                        (uid, rid),
                    ).fetchone()
                if revision:
                    source = json.loads(revision["payload"])
                    sha = source.get("original_sha256", "")
                    if len(sha) == 64 and all(c in "0123456789abcdef" for c in sha):
                        path = rich.originals / uid / sha
                        if path.is_file():
                            from fastapi.responses import FileResponse

                            return FileResponse(
                                path,
                                media_type="application/octet-stream",
                                filename=source.get("original_filename") or "document",
                                headers={
                                    "Cache-Control": "private, no-store",
                                    "X-Content-Type-Options": "nosniff",
                                },
                            )
            raise ImportFailure("not_found", "这份资料没有原文件", 404)
        return Response(
            bytes(row["original"]),
            media_type="application/octet-stream",
            headers={
                "Content-Disposition": "attachment; filename*=UTF-8''" + quote(row["filename"]),
                "X-Content-Type-Options": "nosniff",
            },
        )
