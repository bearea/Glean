"""Owner-isolated illustrated imports, immutable document versions and durable vision jobs."""

import asyncio
import hashlib
import io
import json
import logging
import time
import uuid
import zipfile
from pathlib import Path
from urllib.parse import quote

from fastapi import Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from . import import_dates
from .image_understanding import understand
from .rich_content import (
    MAX_IMAGE,
    MAX_IMAGES,
    MAX_IMPORT,
    Assets,
    parse_content,
    parse_file,
    public_fetch,
)
from .text_import import ImportFailure

logger = logging.getLogger("glean.rich")


def encode(v):
    return json.dumps(v, ensure_ascii=False, separators=(",", ":"))


def new_id():
    return uuid.uuid4().hex


def archive_client_id(client_id):
    return "api-illustrated:" + hashlib.sha256(client_id.encode()).hexdigest()


def image_evidence(snapshot):
    lines = []
    for n, image in enumerate(snapshot.get("images", []), 1):
        n = image.get("number", n)
        header = f"【图 {n}；图注={image.get('caption') or image.get('alt') or '未提供'}】"
        analysis = image.get("analysis")
        if image.get("state") == "ready" and analysis:
            lines.append(
                header
                + "\n【图片文字识别】\n"
                + analysis.get("ocr_text", "")
                + "\n【视觉解读，并非原文】\n"
                + analysis.get("description", "")
                + "\n【不确定项】\n"
                + "；".join(analysis.get("uncertainties", []))
            )
        else:
            lines.append(
                header
                + "\n原图"
                + ("已保存" if image.get("asset") else "未取得")
                + "，图片理解未完成。不能据此编造内容。"
            )
    return "\n\n".join(lines)


def generation_text(snapshot):
    import re

    body = snapshot["markdown"]
    by_id = {i["id"]: (n, i) for n, i in enumerate(snapshot.get("images", []), 1)}
    seen = set()

    def replace(match):
        value = by_id.get(match[1])
        if not value:
            return match[0]
        n, image = value
        seen.add(image["id"])
        return image_evidence({"images": [dict(image, number=n)]}).replace(
            "【图 1；", f"【图 {n}；", 1
        )

    body = re.sub(
        r'!\[(?:[^\]\\]|\\.)*\]\(glean-image:([0-9a-f]+)(?:\s+"(?:[^"\\]|\\.)*")?\)', replace, body
    )
    missing = [i for i in snapshot.get("images", []) if i["id"] not in seen]
    if missing:
        body += "\n\n" + image_evidence({"images": missing})
    coverage = snapshot.get("coverage", {})
    return (
        "【图文覆盖：已理解 "
        + str(coverage.get("ready", 0))
        + "/"
        + str(coverage.get("total", 0))
        + " 张图片；未完成的图片不能当作已读取】\n"
        + body
    )


def require_owner_source(db, owner, kind, sid):
    table = "recordings" if kind == "recording" else "imported_documents"
    if (
        kind not in {"recording", "document"}
        or not db.execute(
            "SELECT 1 FROM " + table + " WHERE owner_id=? AND id=? AND deleted_at IS NULL",
            (owner, sid),
        ).fetchone()
    ):
        raise ImportFailure("not_found", "文稿不可用", 404)


def rich_snapshot(db, owner, kind, sid, revision=None, analysis_ids=None):
    require_owner_source(db, owner, kind, sid)
    head = db.execute(
        "SELECT * FROM rich_documents WHERE owner_id=? AND source_kind=? AND source_id=?",
        (owner, kind, sid),
    ).fetchone()
    if not head:
        raise ImportFailure("not_found", "这份资料不是图文文稿", 404)
    revision = revision or head["current_revision"]
    row = db.execute(
        "SELECT * FROM rich_document_revisions WHERE owner_id=? AND source_kind=? AND source_id=? AND revision=?",
        (owner, kind, sid, revision),
    ).fetchone()
    if not row:
        raise ImportFailure("not_found", "文稿版本不可用", 404)
    document = json.loads(row["payload"])
    images = []
    for index, image in enumerate(document["images"], 1):
        item = dict(image, number=index)
        job = db.execute(
            "SELECT * FROM rich_image_jobs WHERE owner_id=? AND source_kind=? AND source_id=? AND revision=? AND occurrence_id=? ORDER BY attempt DESC,created_at DESC LIMIT 1",
            (owner, kind, sid, revision, image["id"]),
        ).fetchone()
        if analysis_ids and image["id"] in analysis_ids:
            job = db.execute(
                "SELECT * FROM rich_image_jobs WHERE id=? AND owner_id=? AND source_kind=? AND source_id=? AND revision=? AND occurrence_id=?",
                (analysis_ids[image["id"]], owner, kind, sid, revision, image["id"]),
            ).fetchone()
            if not job:
                raise ImportFailure("image_evidence_not_found", "图片依据版本不可用", 404)
        if job:
            item.update(
                state=job["state"],
                analysis=json.loads(job["result"]) if job["result"] else None,
                analysis_id=job["id"],
                error=job["error"],
            )
        images.append(item)
    ready = sum(i["state"] == "ready" for i in images)
    pending = sum(i["state"] in {"pending", "running"} for i in images)
    document.update(
        images=images,
        revision=revision,
        analysis_revision=head["analysis_revision"],
        source_kind=kind,
        source_id=sid,
        coverage={
            "total": len(images),
            "ready": ready,
            "pending": pending,
            "failed": len(images) - ready - pending,
            "complete": ready == len(images),
        },
        state="processing" if pending else "ready" if ready == len(images) else "partial",
    )
    return document


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ContentPreview(Input):
    client_preview_id: str = Field(min_length=1, max_length=128)
    text: str = Field(default="", max_length=1024 * 1024)
    html: str | None = Field(default=None, max_length=2 * 1024 * 1024)
    url: str | None = Field(default=None, max_length=4096)


class Confirm(import_dates.ImportDate):
    model_config = ConfigDict(extra="forbid")
    preview_id: str = Field(min_length=1, max_length=128)
    client_import_id: str = Field(min_length=1, max_length=128)
    title: str = Field(default="", max_length=256)
    folder_id: str | None = Field(default=None, max_length=128)


class Edit(Input):
    expected_revision: int = Field(ge=1)
    client_request_id: str = Field(min_length=1, max_length=128)
    markdown: str = Field(min_length=1, max_length=1024 * 1024)


class Revision(Input):
    expected_revision: int = Field(ge=1)


class Correction(Revision):
    ocr_text: str = Field(default="", max_length=40000)
    description: str = Field(default="", max_length=12000)
    uncertainties: list[str] = Field(default_factory=list, max_length=100)


class RichImports:
    def __init__(self, store, engine, settings, metadata=None):
        self.store, self.engine, self.settings, self.metadata = store, engine, settings, metadata
        self.assets = Assets(store)
        self.task = None
        self.active = set()
        self.analyze = understand
        self.next_cleanup = 0
        self.originals = store.path.parent / "document-originals"
        self.originals.mkdir(mode=0o700, exist_ok=True)
        with store.connect() as db:
            db.executescript("""
        CREATE TABLE IF NOT EXISTS rich_import_previews(id TEXT PRIMARY KEY,owner_id TEXT NOT NULL,client_id TEXT NOT NULL,request_hash TEXT NOT NULL,payload TEXT NOT NULL,filename TEXT NOT NULL,original_path TEXT NOT NULL,original_sha256 TEXT NOT NULL,created_at REAL NOT NULL,UNIQUE(owner_id,client_id));
        CREATE TABLE IF NOT EXISTS rich_documents(owner_id TEXT NOT NULL,source_kind TEXT NOT NULL,source_id TEXT NOT NULL,current_revision INTEGER NOT NULL,analysis_revision INTEGER NOT NULL DEFAULT 0,auto_generate INTEGER NOT NULL DEFAULT 1,PRIMARY KEY(owner_id,source_kind,source_id));
        CREATE TABLE IF NOT EXISTS rich_document_revisions(owner_id TEXT NOT NULL,source_kind TEXT NOT NULL,source_id TEXT NOT NULL,revision INTEGER NOT NULL,payload TEXT NOT NULL,created_at REAL NOT NULL,PRIMARY KEY(owner_id,source_kind,source_id,revision));
        CREATE TABLE IF NOT EXISTS rich_import_receipts(owner_id TEXT NOT NULL,client_id TEXT NOT NULL,request_hash TEXT NOT NULL,source_id TEXT NOT NULL,PRIMARY KEY(owner_id,client_id));
        CREATE TABLE IF NOT EXISTS rich_edit_receipts(owner_id TEXT NOT NULL,source_id TEXT NOT NULL,client_id TEXT NOT NULL,request_hash TEXT NOT NULL,revision INTEGER NOT NULL,PRIMARY KEY(owner_id,source_id,client_id));
        CREATE TABLE IF NOT EXISTS rich_image_jobs(id TEXT PRIMARY KEY,owner_id TEXT NOT NULL,source_kind TEXT NOT NULL,source_id TEXT NOT NULL,revision INTEGER NOT NULL,occurrence_id TEXT NOT NULL,asset_id TEXT NOT NULL,state TEXT NOT NULL,result TEXT,error TEXT,lease_until REAL,attempt INTEGER NOT NULL DEFAULT 1,created_at REAL NOT NULL,finished_at REAL);
        CREATE INDEX IF NOT EXISTS rich_jobs_pending ON rich_image_jobs(state,lease_until);
        CREATE INDEX IF NOT EXISTS rich_jobs_document ON rich_image_jobs(owner_id,source_kind,source_id,revision,occurrence_id,attempt);
        """)

    def original(self, owner, raw):
        sha = hashlib.sha256(raw).hexdigest()
        directory = self.originals / owner
        directory.mkdir(mode=0o700, exist_ok=True)
        path = directory / sha
        if not path.exists():
            import os
            import tempfile

            fd, tmp = tempfile.mkstemp(prefix=".source-", dir=directory)
            try:
                with os.fdopen(fd, "wb") as file:
                    file.write(raw)
                    file.flush()
                    os.fsync(file.fileno())
                os.replace(tmp, path)
            finally:
                Path(tmp).unlink(missing_ok=True)
        return str(path), sha

    def preview(self, owner, client_id, raw, filename, *, content=None, bundled_only=False):
        filename = Path(filename.replace("\\", "/")).name
        if not filename or len(filename) > 256:
            raise ImportFailure("invalid_filename", "文件名无效")
        request_hash = hashlib.sha256(raw).hexdigest()
        with self.store.connect() as db:
            prior = db.execute(
                "SELECT * FROM rich_import_previews WHERE owner_id=? AND client_id=?",
                (owner, client_id),
            ).fetchone()
        if prior:
            if prior["request_hash"] != request_hash or prior["filename"] != filename:
                raise ImportFailure("import_conflict", "预览请求已变化，请重新选择", 409)
            if prior["created_at"] < time.time() - 86400:
                raise ImportFailure("preview_expired", "预览已过期，请重新选择", 410)
            return self.preview_data(dict(prior))
        source_url = None
        if content:
            if content.url:
                source_raw, _, source_url = public_fetch(content.url, MAX_IMPORT)
                try:
                    text = source_raw.decode("utf-8-sig")
                except UnicodeDecodeError:
                    raise ImportFailure(
                        "invalid_text_encoding", "文章页面不是 UTF-8，请改用文件导入"
                    ) from None
                # Main article/body content only; navigation/scripts are excluded by the tree parser.
                import re

                article = re.search(
                    r"<(?:article|main)\b[^>]*>([\s\S]*?)</(?:article|main)>", text, re.I
                )
                if article:
                    text = article[1]
                document = parse_content(
                    text,
                    lambda src: self.assets.resolve(owner, src, base_url=source_url),
                    html=True,
                )
                raw = source_raw
                filename = "article.html"
            else:
                raw = (content.html if content.html is not None else content.text).encode()
                document = parse_content(
                    content.html if content.html is not None else content.text,
                    lambda src: self.assets.resolve(owner, src),
                    html=content.html is not None,
                )
        else:
            document = parse_file(raw, filename, self.assets, owner, bundled_only=bundled_only)
        if bundled_only and (
            not document["images"] or any(not image.get("asset") for image in document["images"])
        ):
            raise ImportFailure("incomplete_images", "图文 ZIP 必须包含正文引用的所有原图")
        if (
            sum(
                image.get("asset", {}).get("size", 0)
                for image in document["images"]
                if image.get("asset")
            )
            > MAX_IMPORT
        ):
            raise ImportFailure("images_too_large", "单篇图片总量超过 100MB", 413)
        original_path, sha = self.original(owner, raw)
        pid = new_id()
        document.update(original_filename=filename, original_sha256=sha, source_url=source_url)
        with self.store.connect() as db:
            db.execute(
                "INSERT INTO rich_import_previews VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    pid,
                    owner,
                    client_id,
                    request_hash,
                    encode(document),
                    filename,
                    original_path,
                    sha,
                    time.time(),
                ),
            )
            row = db.execute("SELECT * FROM rich_import_previews WHERE id=?", (pid,)).fetchone()
        return self.preview_data(dict(row))

    def preview_data(self, row):
        return {
            "preview_id": row["id"],
            "document": json.loads(row["payload"]),
            "filename": row["filename"],
            "expires_at": row["created_at"] + 86400,
        }

    def owner_source(self, db, owner, kind, sid):
        return require_owner_source(db, owner, kind, sid)

    def snapshot(self, db, owner, kind, sid, revision=None, analysis_ids=None):
        return rich_snapshot(db, owner, kind, sid, revision, analysis_ids)

    def schedule_jobs(self, db, owner, kind, sid, revision, document, previous=None):
        for image in document["images"]:
            if not image.get("asset"):
                continue
            previous_image = next(
                (
                    x
                    for x in (previous or {}).get("images", [])
                    if x["id"] == image["id"]
                    and x.get("asset", {}).get("sha256") == image["asset"]["sha256"]
                    and x.get("caption") == image.get("caption")
                    and x.get("alt") == image.get("alt")
                ),
                None,
            )
            # Context is part of the input. Reuse only when the full surrounding document is identical.
            reusable = (
                previous_image
                and previous_image.get("state") == "ready"
                and previous.get("markdown") == document["markdown"]
            )
            db.execute(
                "INSERT INTO rich_image_jobs(id,owner_id,source_kind,source_id,revision,occurrence_id,asset_id,state,result,created_at,finished_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    new_id(),
                    owner,
                    kind,
                    sid,
                    revision,
                    image["id"],
                    image["asset"]["id"],
                    "ready" if reusable else "pending",
                    encode(previous_image["analysis"]) if reusable else None,
                    time.time(),
                    time.time() if reusable else None,
                ),
            )

    def attach_document(self, db, owner, sid, revision, document, previous=None):
        db.execute(
            "INSERT INTO rich_documents(owner_id,source_kind,source_id,current_revision) VALUES (?,'document',?,?) ON CONFLICT(owner_id,source_kind,source_id) DO UPDATE SET current_revision=excluded.current_revision,analysis_revision=rich_documents.analysis_revision+1,auto_generate=1",
            (owner, sid, revision),
        )
        db.execute(
            "INSERT INTO rich_document_revisions VALUES (?,'document',?,?,?,?)",
            (owner, sid, revision, encode(document), time.time()),
        )
        self.schedule_jobs(db, owner, "document", sid, revision, document, previous)

    def persist_snapshot(self, db, owner, kind, sid):
        snapshot = self.snapshot(db, owner, kind, sid)
        if kind == "recording":
            record = dict(
                db.execute(
                    "SELECT * FROM recordings WHERE owner_id=? AND id=?", (owner, sid)
                ).fetchone()
            )
            old = json.loads(record["latest_result"])
            version = record["version"] + 1
            result = dict(old, text=snapshot["markdown"], rich_document=snapshot, version=version)
            db.execute(
                "UPDATE recordings SET latest_result=?,version=?,edited_text=NULL WHERE id=? AND owner_id=?",
                (encode(result), version, sid, owner),
            )
            db.execute("INSERT INTO result_versions VALUES (?,?,?)", (sid, version, encode(result)))
        return snapshot

    def import_receipt(self, db, owner, client_id, request_hash=None):
        receipt = db.execute(
            "SELECT * FROM rich_import_receipts WHERE owner_id=? AND client_id=?",
            (owner, client_id),
        ).fetchone()
        if not receipt:
            return None
        if request_hash is not None and receipt["request_hash"] != request_hash:
            raise ImportFailure("import_conflict", "同一导入请求内容发生变化", 409)
        sid = receipt["source_id"]
        self.owner_source(db, owner, "recording", sid)
        return sid

    def import_archive(self, owner, upload, raw):
        if Path(upload.filename).suffix.lower() != ".zip":
            raise ImportFailure(
                "unsupported_document_type", "图文 API 接收 Markdown 或 HTML 与原图打包的 ZIP", 415
            )
        payload = upload.model_dump()
        request_hash = hashlib.sha256(
            encode({"archive": hashlib.sha256(raw).hexdigest(), "metadata": payload}).encode()
        ).hexdigest()
        client_id = archive_client_id(upload.client_import_id)
        with self.store.connect() as db:
            sid = self.import_receipt(db, owner, client_id, request_hash)
        if sid:
            return sid
        preview = self.preview(owner, new_id(), raw, upload.filename, bundled_only=True)
        payload.pop("filename")
        payload["client_import_id"] = client_id
        return self.confirm(
            owner, Confirm(preview_id=preview["preview_id"], **payload), request_hash=request_hash
        )

    def confirm(self, owner, body, *, request_hash=None):
        if request_hash is None:
            payload = body.model_dump(exclude={"import_date"})
            if body.import_date is not None:
                payload["import_date"] = body.import_date
            request_hash = hashlib.sha256(encode(payload).encode()).hexdigest()
        now = time.time()
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            sid = self.import_receipt(db, owner, body.client_import_id, request_hash)
            if sid:
                return sid
            preview = db.execute(
                "SELECT * FROM rich_import_previews WHERE owner_id=? AND id=?",
                (owner, body.preview_id),
            ).fetchone()
            if not preview:
                raise ImportFailure("preview_not_found", "导入预览不存在", 404)
            if preview["created_at"] < now - 86400:
                raise ImportFailure("preview_expired", "导入预览已过期", 410)
            if (
                body.folder_id
                and not db.execute(
                    "SELECT 1 FROM folders WHERE owner_id=? AND id=? AND deleted_at IS NULL",
                    (owner, body.folder_id),
                ).fetchone()
            ):
                raise ImportFailure("folder_not_found", "文件夹不可用", 404)
            document = json.loads(preview["payload"])
            sid = new_id()
            title = (
                body.title.strip()
                or Path(preview["filename"]).stem[:256]
                or ("Illustrated document" if self.settings.output_language == "en" else "图文文稿")
            )
            if not title or any(ord(x) < 32 for x in title):
                raise ImportFailure("invalid_title", "标题无效")
            source = {
                "type": "result",
                "recording_id": sid,
                "version": 1,
                "text": document["markdown"],
                "utterances": [],
                "is_final": True,
                "input_kind": "text",
                "input_state": "ready",
            }
            db.execute(
                "INSERT INTO recordings(id,client_id,title,owner_id,created_at,meeting_timezone,status,version,latest_result,source_type,original_filename,title_user_set,folder_id,folder_source,folder_revision) VALUES (?,?,?,?,?,?,'completed',1,?,'document_import',?,?,?,?,?)",
                (
                    sid,
                    "rich-import:" + sid,
                    title,
                    owner,
                    import_dates.created_at(body.import_date, now, self.store.zone),
                    self.store.zone.key,
                    encode(source),
                    preview["filename"],
                    int(bool(body.title.strip())),
                    body.folder_id,
                    "manual" if body.folder_id else "none",
                    int(bool(body.folder_id)),
                ),
            )
            db.execute("INSERT INTO result_versions VALUES (?,?,?)", (sid, 1, encode(source)))
            db.execute(
                "INSERT INTO rich_documents(owner_id,source_kind,source_id,current_revision) VALUES (?,'recording',?,1)",
                (owner, sid),
            )
            db.execute(
                "INSERT INTO rich_document_revisions VALUES (?,'recording',?,1,?,?)",
                (owner, sid, encode(document), now),
            )
            self.schedule_jobs(db, owner, "recording", sid, 1, document)
            self.persist_snapshot(db, owner, "recording", sid)
            db.execute(
                "INSERT INTO rich_import_receipts VALUES (?,?,?,?)",
                (owner, body.client_import_id, request_hash, sid),
            )
            import_dates.remember(db, owner, sid, now, body.import_date)
        return sid

    def edit(self, owner, sid, body):
        sha = hashlib.sha256(encode(body.model_dump()).encode()).hexdigest()
        with self.store.connect() as db:
            previous = self.snapshot(db, owner, "recording", sid)
            receipt = db.execute(
                "SELECT * FROM rich_edit_receipts WHERE owner_id=? AND source_id=? AND client_id=?",
                (owner, sid, body.client_request_id),
            ).fetchone()
            if receipt:
                if receipt["request_hash"] != sha:
                    raise ImportFailure("edit_conflict", "编辑请求内容已变化", 409)
                return self.snapshot(db, owner, "recording", sid, receipt["revision"])
        if previous["revision"] != body.expected_revision:
            raise ImportFailure("revision_conflict", "文稿已变化，请刷新后再编辑", 409)
        existing = {i["id"]: i for i in previous["images"]}
        document = parse_content(
            body.markdown, lambda src: self.assets.resolve(owner, src), existing=existing
        )
        document.update(
            {k: previous.get(k) for k in ["original_filename", "original_sha256", "source_url"]}
        )
        revision = previous["revision"] + 1
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self.owner_source(db, owner, "recording", sid)
            current = db.execute(
                "SELECT current_revision FROM rich_documents WHERE owner_id=? AND source_kind='recording' AND source_id=?",
                (owner, sid),
            ).fetchone()[0]
            if current != body.expected_revision:
                raise ImportFailure("revision_conflict", "文稿已变化，请刷新后再编辑", 409)
            db.execute(
                "INSERT INTO rich_document_revisions VALUES (?,'recording',?,?,?,?)",
                (owner, sid, revision, encode(document), time.time()),
            )
            db.execute(
                "UPDATE rich_documents SET current_revision=?,analysis_revision=analysis_revision+1,auto_generate=0 WHERE owner_id=? AND source_kind='recording' AND source_id=?",
                (revision, owner, sid),
            )
            self.schedule_jobs(db, owner, "recording", sid, revision, document, previous)
            snapshot = self.persist_snapshot(db, owner, "recording", sid)
            db.execute(
                "INSERT INTO rich_edit_receipts VALUES (?,?,?,?,?)",
                (owner, sid, body.client_request_id, sha, revision),
            )
        return snapshot

    def retry(self, owner, sid, body, occurrence=None):
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            snapshot = self.snapshot(db, owner, "recording", sid)
            if snapshot["revision"] != body.expected_revision:
                raise ImportFailure("revision_conflict", "文稿已变化", 409)
            for image in snapshot["images"]:
                if occurrence and image["id"] != occurrence:
                    continue
                if not image.get("asset") or image["state"] in {"pending", "running", "ready"}:
                    continue
                attempt = db.execute(
                    "SELECT COALESCE(MAX(attempt),0)+1 FROM rich_image_jobs WHERE owner_id=? AND source_id=? AND revision=? AND occurrence_id=?",
                    (owner, sid, snapshot["revision"], image["id"]),
                ).fetchone()[0]
                db.execute(
                    "INSERT INTO rich_image_jobs(id,owner_id,source_kind,source_id,revision,occurrence_id,asset_id,state,attempt,created_at) VALUES (?,?,'recording',?,?,?,?,'pending',?,?)",
                    (
                        new_id(),
                        owner,
                        sid,
                        snapshot["revision"],
                        image["id"],
                        image["asset"]["id"],
                        attempt,
                        time.time(),
                    ),
                )
            db.execute(
                "UPDATE rich_documents SET analysis_revision=analysis_revision+1,auto_generate=1 WHERE owner_id=? AND source_kind='recording' AND source_id=?",
                (owner, sid),
            )
            return self.persist_snapshot(db, owner, "recording", sid)

    def correct(self, owner, sid, occurrence, body):
        if any(len(x) > 2000 for x in body.uncertainties):
            raise ImportFailure("invalid_correction", "待核对内容过长")
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            snapshot = self.snapshot(db, owner, "recording", sid)
            if snapshot["revision"] != body.expected_revision:
                raise ImportFailure("revision_conflict", "文稿已变化，请刷新后修订", 409)
            image = next((i for i in snapshot["images"] if i["id"] == occurrence), None)
            if not image or not image.get("asset"):
                raise ImportFailure("image_not_found", "原图不可用", 404)
            attempt = db.execute(
                "SELECT COALESCE(MAX(attempt),0)+1 FROM rich_image_jobs WHERE owner_id=? AND source_id=? AND revision=? AND occurrence_id=?",
                (owner, sid, snapshot["revision"], occurrence),
            ).fetchone()[0]
            analysis = {
                "ocr_text": body.ocr_text,
                "description": body.description,
                "uncertainties": body.uncertainties,
                "origin": "user_correction",
                "previous_analysis_id": image.get("analysis_id"),
            }
            db.execute(
                "INSERT INTO rich_image_jobs(id,owner_id,source_kind,source_id,revision,occurrence_id,asset_id,state,result,attempt,created_at,finished_at) VALUES (?,?,'recording',?,?,?,?,'ready',?,?,?,?)",
                (
                    new_id(),
                    owner,
                    sid,
                    snapshot["revision"],
                    occurrence,
                    image["asset"]["id"],
                    encode(analysis),
                    attempt,
                    time.time(),
                    time.time(),
                ),
            )
            db.execute(
                "UPDATE rich_documents SET analysis_revision=analysis_revision+1,auto_generate=0 WHERE owner_id=? AND source_kind='recording' AND source_id=?",
                (owner, sid),
            )
            return self.persist_snapshot(db, owner, "recording", sid)

    async def start(self):
        if self.settings.rich_documents_enabled:
            self.task = asyncio.create_task(self.maintain())

    async def close(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
        for task in self.active:
            task.cancel()
        await asyncio.gather(*self.active, return_exceptions=True)

    def claim(self):
        now = time.time()
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "UPDATE rich_image_jobs SET state='pending',lease_until=NULL WHERE state='running' AND lease_until<?",
                (now,),
            )
            row = db.execute(
                "SELECT j.* FROM rich_image_jobs j JOIN rich_documents d ON d.owner_id=j.owner_id AND d.source_kind=j.source_kind AND d.source_id=j.source_id AND d.current_revision=j.revision LEFT JOIN recordings r ON j.source_kind='recording' AND r.owner_id=j.owner_id AND r.id=j.source_id AND r.deleted_at IS NULL LEFT JOIN imported_documents t ON j.source_kind='document' AND t.owner_id=j.owner_id AND t.id=j.source_id AND t.deleted_at IS NULL WHERE (r.id IS NOT NULL OR t.id IS NOT NULL) AND j.state='pending' ORDER BY j.created_at LIMIT 1"
            ).fetchone()
            if not row:
                return None
            db.execute(
                "UPDATE rich_image_jobs SET state='running',lease_until=? WHERE id=?",
                (now + 300, row["id"]),
            )
            return dict(row)

    async def run_job(self, job):
        token = job["id"]
        owner = job["owner_id"]
        sid = job["source_id"]
        try:
            with self.store.connect() as db:
                snapshot = self.snapshot(db, owner, job["source_kind"], sid, job["revision"])
            image = next(i for i in snapshot["images"] if i["id"] == job["occurrence_id"])
            _, path = self.assets.get(owner, job["asset_id"])
            position = snapshot["markdown"].find("glean-image:" + image["id"])
            context = {
                "figure_number": image["number"],
                "caption": image.get("caption") or image.get("alt"),
                "adjacent_paragraphs": snapshot["markdown"][
                    max(0, position - 1400) : position + 1400
                ],
            }
            async with asyncio.timeout(240):
                result = await self.analyze(self.settings, path, context)
            state, error = "ready", None
        except asyncio.CancelledError:
            with self.store.connect() as db:
                db.execute(
                    "UPDATE rich_image_jobs SET state='pending',lease_until=NULL WHERE id=? AND state='running'",
                    (token,),
                )
            raise
        except Exception as exc:
            result = None
            state = "failed"
            error = getattr(exc, "code", None) or (
                "vision_timeout" if isinstance(exc, TimeoutError) else "vision_failed"
            )
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT state,lease_until FROM rich_image_jobs WHERE id=?", (token,)
            ).fetchone()
            if not row or row["state"] != "running" or row["lease_until"] < time.time():
                return
            db.execute(
                "UPDATE rich_image_jobs SET state=?,result=?,error=?,finished_at=?,lease_until=NULL WHERE id=?",
                (state, encode(result) if result else None, error, time.time(), token),
            )
            current = db.execute(
                "SELECT current_revision FROM rich_documents WHERE owner_id=? AND source_kind=? AND source_id=?",
                (owner, job["source_kind"], sid),
            ).fetchone()
            if current and current[0] == job["revision"]:
                db.execute(
                    "UPDATE rich_documents SET analysis_revision=analysis_revision+1 WHERE owner_id=? AND source_kind=? AND source_id=?",
                    (owner, job["source_kind"], sid),
                )
                if job["source_kind"] == "document" and hasattr(self, "echo"):
                    self.echo.sources.sync_one(db, owner, "document", sid)
                    db.execute(
                        "INSERT INTO echo_outbox(owner_id,source_kind,source_id,event_kind,event_key,created_at) VALUES (?,'document',?,'changed',?,?)",
                        (owner, sid, "document-image:" + token, time.time()),
                    )
                try:
                    self.persist_snapshot(db, owner, job["source_kind"], sid)
                except ImportFailure:
                    pass

    def schedule_reports(self):
        with self.store.connect() as db:
            heads = db.execute(
                "SELECT d.* FROM rich_documents d LEFT JOIN recordings r ON d.source_kind='recording' AND r.owner_id=d.owner_id AND r.id=d.source_id AND r.deleted_at IS NULL LEFT JOIN imported_documents t ON d.source_kind='document' AND t.owner_id=d.owner_id AND t.id=d.source_id AND t.deleted_at IS NULL WHERE d.auto_generate=1 AND (r.id IS NOT NULL OR t.id IS NOT NULL)"
            ).fetchall()
        for head in heads:
            try:
                with self.store.connect() as db:
                    snapshot = self.snapshot(
                        db, head["owner_id"], head["source_kind"], head["source_id"]
                    )
                if snapshot["coverage"]["pending"]:
                    continue
                if head["source_kind"] == "recording":
                    record = self.store.get(head["source_id"], head["owner_id"])
                    self.engine.schedule_many(record, ["title", "summary"], force=True)
                    from .generation_state import source_revision

                    expected = source_revision(record)
                    with self.store.connect() as db:
                        outputs = db.execute(
                            "SELECT captured_source FROM meeting_outputs WHERE recording_id=? AND owner_id=? AND kind IN ('title','summary')",
                            (head["source_id"], head["owner_id"]),
                        ).fetchall()
                    if len(outputs) != 2 or any(
                        json.loads(output["captured_source"] or "{}") != expected
                        for output in outputs
                    ):
                        continue
                with self.store.connect() as db:
                    db.execute(
                        "UPDATE rich_documents SET auto_generate=0 WHERE owner_id=? AND source_kind=? AND source_id=? AND current_revision=? AND analysis_revision=?",
                        (
                            head["owner_id"],
                            head["source_kind"],
                            head["source_id"],
                            head["current_revision"],
                            head["analysis_revision"],
                        ),
                    )
            except Exception:
                logger.warning("rich_generation_dispatch_pending")

    def cleanup_previews(self):
        """Expire abandoned previews; immutable saved originals and historical images stay intact."""
        cutoff = time.time() - 86400
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM rich_import_previews WHERE created_at<?", (cutoff,))
            assets = db.execute(
                "SELECT * FROM document_image_assets WHERE created_at<?", (cutoff,)
            ).fetchall()
            for asset in assets:
                linked = db.execute(
                    "SELECT 1 FROM rich_document_revisions WHERE owner_id=? AND payload LIKE ? UNION ALL SELECT 1 FROM rich_import_previews WHERE owner_id=? AND payload LIKE ? LIMIT 1",
                    (
                        asset["owner_id"],
                        "%" + asset["id"] + "%",
                        asset["owner_id"],
                        "%" + asset["id"] + "%",
                    ),
                ).fetchone()
                if linked:
                    continue
                path = self.assets.root / asset["owner_id"] / asset["sha256"]
                path.unlink(missing_ok=True)
                Path(str(path) + ".preview.webp").unlink(missing_ok=True)
                db.execute("DELETE FROM document_image_assets WHERE id=?", (asset["id"],))
            for directory in self.originals.iterdir():
                if not directory.is_dir():
                    continue
                for path in directory.iterdir():
                    if not path.is_file() or len(path.name) != 64 or path.stat().st_mtime >= cutoff:
                        continue
                    linked = db.execute(
                        "SELECT 1 FROM rich_import_previews WHERE owner_id=? AND original_sha256=? UNION ALL SELECT 1 FROM rich_document_revisions WHERE owner_id=? AND json_extract(payload,'$.original_sha256')=? LIMIT 1",
                        (directory.name, path.name, directory.name, path.name),
                    ).fetchone()
                    if not linked:
                        path.unlink(missing_ok=True)

    def image_job_done(self, task):
        self.active.discard(task)
        if not task.cancelled() and (error := task.exception()) is not None:
            logger.error("rich_image_job_interrupted", exc_info=error)

    async def maintain(self):
        while True:
            try:
                while len(self.active) < 2:
                    job = await asyncio.to_thread(self.claim)
                    if job is None:
                        break
                    task = asyncio.create_task(self.run_job(job))
                    self.active.add(task)
                    task.add_done_callback(self.image_job_done)
                self.schedule_reports()
            except Exception:
                logger.exception("rich_queue_poll_failed")
                await asyncio.sleep(1)

            if time.monotonic() >= self.next_cleanup:
                try:
                    await asyncio.to_thread(self.cleanup_previews)
                except Exception:
                    logger.exception("rich_preview_cleanup_failed")
                    # Retry cleanup in a minute while continuing to consume jobs.
                    self.next_cleanup = time.monotonic() + 60
                else:
                    self.next_cleanup = time.monotonic() + 3600
            await asyncio.sleep(0.5)

    def readable_asset(self, owner, asset_id):
        row, path = self.assets.get(owner, asset_id)
        with self.store.connect() as db:
            # Private uploads may be previewed for a day; once attached, deletion must revoke immediately.
            refs = db.execute(
                "SELECT r.source_kind,r.source_id,r.payload FROM rich_document_revisions r WHERE r.owner_id=? AND r.payload LIKE ?",
                (owner, "%" + asset_id + "%"),
            ).fetchall()
            if refs:
                for ref in refs:
                    try:
                        self.owner_source(db, owner, ref["source_kind"], ref["source_id"])
                        return row, path
                    except ImportFailure:
                        continue
                raise ImportFailure("image_not_found", "图片来源已删除", 404)
            if row["created_at"] < time.time() - 86400:
                raise ImportFailure("image_not_found", "未保存的图片已过期", 404)
        return row, path

    def export(self, owner, sid, revision=None):
        with self.store.connect() as db:
            snapshot = self.snapshot(db, owner, "recording", sid, revision)
        output = io.BytesIO()
        body = snapshot["markdown"]
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
            for image in snapshot["images"]:
                if not image.get("asset"):
                    continue
                row, path = self.assets.get(owner, image["asset"]["id"])
                suffix = {
                    "image/png": ".png",
                    "image/jpeg": ".jpg",
                    "image/webp": ".webp",
                    "image/gif": ".gif",
                }[row["mime"]]
                name = "images/" + image["id"] + suffix
                archive.write(path, name)
                body = body.replace("glean-image:" + image["id"], name)
            archive.writestr("document.md", body)
            archive.writestr(
                "manifest.json",
                encode(
                    {
                        "revision": snapshot["revision"],
                        "images": [
                            {
                                "id": i["id"],
                                "sha256": i["asset"]["sha256"] if i.get("asset") else None,
                            }
                            for i in snapshot["images"]
                        ],
                    }
                ),
            )
        return output.getvalue()


async def read_bounded(request, limit):
    raw = bytearray()
    async for block in request.stream():
        if len(raw) + len(block) > limit:
            raise ImportFailure("file_too_large", "文件超过大小限制", 413)
        raw.extend(block)
    return bytes(raw)


def install_rich_imports(app, service, owner, metadata):
    app.state.rich_imports = service

    @app.post("/api/asr/image-assets")
    async def upload(request: Request, filename: str = "image"):
        if not service.settings.rich_documents_enabled:
            raise ImportFailure("rich_disabled", "图文导入暂未开放", 503)
        uid = owner(request)
        raw = await read_bounded(request, MAX_IMAGE)
        return await asyncio.to_thread(service.assets.put, uid, raw, filename)

    @app.get("/api/asr/image-assets/{asset_id}")
    async def image(asset_id: str, request: Request, preview: bool = False):
        row, path = await asyncio.to_thread(service.readable_asset, owner(request), asset_id)
        if preview:
            path = await asyncio.to_thread(service.assets.preview, path)
        return FileResponse(
            path,
            media_type="image/webp" if preview else row["mime"],
            headers={
                "Cache-Control": "private, no-store",
                "X-Content-Type-Options": "nosniff",
                "ETag": '"' + row["sha256"] + '"',
            },
        )

    @app.post("/api/asr/rich-imports/preview")
    async def preview(request: Request, filename: str, client_preview_id: str):
        if not service.settings.rich_documents_enabled:
            raise ImportFailure("rich_disabled", "图文导入暂未开放", 503)
        if not 1 <= len(client_preview_id) <= 128:
            raise ImportFailure("invalid_import_id", "预览请求无效")
        raw = await read_bounded(request, MAX_IMPORT)
        return await asyncio.to_thread(
            service.preview, owner(request), client_preview_id, raw, filename
        )

    @app.post("/api/asr/rich-imports/preview-content")
    async def preview_content(body: ContentPreview, request: Request):
        if not service.settings.rich_documents_enabled:
            raise ImportFailure("rich_disabled", "图文导入暂未开放", 503)
        raw = encode(body.model_dump(exclude={"client_preview_id"})).encode()
        return await asyncio.to_thread(
            service.preview,
            owner(request),
            body.client_preview_id,
            raw,
            "pasted.html" if body.html else "article.html" if body.url else "pasted.md",
            content=body,
        )

    @app.post("/api/asr/rich-imports", status_code=202)
    async def confirm(body: Confirm, request: Request):
        if not service.settings.rich_documents_enabled:
            raise ImportFailure("rich_disabled", "图文导入暂未开放", 503)
        uid = owner(request)
        rid = await asyncio.to_thread(service.confirm, uid, body)
        return metadata(service.store.get(rid, uid), include_result=True)

    @app.get("/api/asr/recordings/{sid}/document")
    async def document(sid: str, request: Request, revision: int | None = None):
        def read():
            with service.store.connect() as db:
                return service.snapshot(db, owner(request), "recording", sid, revision)

        return await asyncio.to_thread(read)

    @app.post("/api/asr/recordings/{sid}/document/snapshot")
    async def frozen_document(sid: str, body: dict, request: Request):
        revision = body.get("revision")
        ids = body.get("analysis_ids")
        if (
            type(revision) is not int
            or revision < 1
            or not isinstance(ids, dict)
            or len(ids) > MAX_IMAGES
            or any(
                not isinstance(k, str) or not isinstance(v, str) or len(k) > 128 or len(v) > 128
                for k, v in ids.items()
            )
        ):
            raise ImportFailure("invalid_snapshot", "图片引用版本无效")

        def read():
            with service.store.connect() as db:
                return service.snapshot(db, owner(request), "recording", sid, revision, ids)

        return await asyncio.to_thread(read)

    @app.patch("/api/asr/recordings/{sid}/images/{occurrence}/correction")
    async def correct(sid: str, occurrence: str, body: Correction, request: Request):
        return await asyncio.to_thread(service.correct, owner(request), sid, occurrence, body)

    @app.patch("/api/asr/recordings/{sid}/document")
    async def edit(sid: str, body: Edit, request: Request):
        return await asyncio.to_thread(service.edit, owner(request), sid, body)

    @app.post("/api/asr/recordings/{sid}/images/retry")
    async def retry(sid: str, body: Revision, request: Request):
        return await asyncio.to_thread(service.retry, owner(request), sid, body)

    @app.get("/api/asr/recordings/{sid}/document/export")
    async def export(sid: str, request: Request, revision: int | None = None):
        raw = await asyncio.to_thread(service.export, owner(request), sid, revision)
        return Response(
            raw,
            media_type="application/zip",
            headers={
                "Content-Disposition": "attachment; filename*=UTF-8''" + quote("图文文稿.zip"),
                "Cache-Control": "private, no-store",
            },
        )
