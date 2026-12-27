"""Persistent text documents, separate from recordings and audio."""

import hashlib
import time
import uuid

from .echo.contracts import fail


class DocumentService:
    def __init__(self, echo):
        self.echo = echo
        self.store = echo.store

    def validate(self, body, creating=False):
        if creating or "title" in body:
            if not isinstance(body.get("title"), str) or not 1 <= len(body["title"].strip()) <= 200:
                fail("invalid_document_title", 422)
        if creating or "content" in body:
            if (
                not isinstance(body.get("content"), str)
                or not body["content"].strip()
                or len(body["content"].encode()) > 1048576
            ):
                fail("invalid_document_content", 422)
        if body.get("content_type", "text/plain") not in {"text/plain", "text/markdown"}:
            fail("unsupported_document_type", 422)
        if body.get("event_at") is not None and (
            isinstance(body["event_at"], bool)
            or not isinstance(body["event_at"], (int, float))
            or not 0 <= body["event_at"] < 4102444800
        ):
            fail("invalid_event_at", 422)

    def get(self, owner, sid, revision=None):
        with self.store.connect() as db:
            d = db.execute(
                "SELECT * FROM imported_documents WHERE owner_id=? AND id=? AND deleted_at IS NULL",
                (owner, sid),
            ).fetchone()
            if not d:
                fail("document_not_found", 404)
            r = db.execute(
                "SELECT * FROM imported_document_revisions WHERE owner_id=? AND document_id=? AND revision=?",
                (owner, sid, revision or d["current_revision"]),
            ).fetchone()
            if not r:
                fail("document_not_found", 404)
            result = (
                dict(d)
                | dict(r)
                | {
                    "id": sid,
                    "available": True,
                    "revision": r["revision"],
                    "source_kind": "document",
                }
            )
            if (
                db.execute("SELECT 1 FROM sqlite_master WHERE name='rich_documents'").fetchone()
                and db.execute(
                    "SELECT 1 FROM rich_documents WHERE owner_id=? AND source_kind='document' AND source_id=?",
                    (owner, sid),
                ).fetchone()
            ):
                from .rich_imports import rich_snapshot

                result["rich_document"] = rich_snapshot(db, owner, "document", sid, r["revision"])
            return result

    def write(self, owner, body, sid=None):
        self.validate(body, sid is None)
        now = time.time()
        rich = getattr(self.echo, "rich_imports", None)
        prepared = None
        previous = None
        if sid is not None:
            current = self.get(owner, sid)
            previous = current.get("rich_document")
        if rich:
            import re

            raw = body.get("content", previous["markdown"] if previous else "")
            if previous or re.search(r"!\[|<img\b", raw):
                from .rich_content import parse_content

                existing = {i["id"]: i for i in (previous or {}).get("images", [])}
                prepared = parse_content(
                    raw, lambda src: rich.assets.resolve(owner, src), existing=existing
                )

        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")

            def operation():
                nonlocal sid
                if sid is None:
                    sid = uuid.uuid4().hex
                    rev = 1
                    event = body.get("event_at")
                    db.execute(
                        "INSERT INTO imported_documents(owner_id,id,title,ingested_at,event_at,date_basis,created_request_id,timezone) VALUES (?,?,?,?,?,?,?,?)",
                        (
                            owner,
                            sid,
                            body["title"].strip(),
                            now,
                            event,
                            "user_confirmed" if event is not None else "unknown",
                            body["request_id"],
                            self.store.zone.key,
                        ),
                    )
                    content = body["content"]
                    ctype = body.get("content_type", "text/plain")
                else:
                    d = db.execute(
                        "SELECT * FROM imported_documents WHERE owner_id=? AND id=? AND deleted_at IS NULL",
                        (owner, sid),
                    ).fetchone()
                    if not d:
                        fail("document_not_found", 404)
                    if body.get("expected_revision") != d["current_revision"]:
                        fail("revision_conflict")
                    old = db.execute(
                        "SELECT * FROM imported_document_revisions WHERE owner_id=? AND document_id=? AND revision=?",
                        (owner, sid, d["current_revision"]),
                    ).fetchone()
                    rev = d["current_revision"] + 1
                    content = body.get("content", old["content"])
                    ctype = body.get("content_type", old["content_type"])
                    event = body.get("event_at", d["event_at"])
                    self.store.revoke(db, owner, "document", sid)
                    db.execute(
                        "UPDATE imported_documents SET title=?,current_revision=?,event_at=?,date_basis=? WHERE owner_id=? AND id=?",
                        (
                            body.get("title", d["title"]).strip(),
                            rev,
                            event,
                            "user_confirmed" if event is not None else "unknown",
                            owner,
                            sid,
                        ),
                    )
                db.execute(
                    "INSERT INTO imported_document_revisions VALUES (?,?,?,?,?,?,?)",
                    (
                        owner,
                        sid,
                        rev,
                        content,
                        hashlib.sha256(content.encode()).hexdigest(),
                        ctype,
                        now,
                    ),
                )
                if prepared:
                    rich.attach_document(db, owner, sid, rev, prepared, previous)
                self.echo.sources.sync_one(db, owner, "document", sid)
                db.execute(
                    "INSERT INTO echo_outbox(owner_id,source_kind,source_id,event_kind,event_key,created_at) VALUES (?,'document',?,'changed',?,?)",
                    (owner, sid, f"doc:{owner}:{sid}:{rev}", now),
                )
                return {
                    "id": sid,
                    "revision": rev,
                    "ingested_at": now if rev == 1 else d["ingested_at"],
                    "date_basis": "user_confirmed" if event is not None else "unknown",
                }

            return self.store.command(
                db, owner, body.get("request_id"), "documents:" + str(sid), body, operation
            )

    def trash(self, owner, sid, body, restore=False):
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")

            def operation():
                d = db.execute(
                    "SELECT * FROM imported_documents WHERE owner_id=? AND id=?", (owner, sid)
                ).fetchone()
                if not d:
                    fail("document_not_found", 404)
                self.store.revoke(db, owner, "document", sid)
                db.execute(
                    "UPDATE imported_documents SET deleted_at=? WHERE owner_id=? AND id=?",
                    (None if restore else time.time(), owner, sid),
                )
                self.echo.sources.sync_one(db, owner, "document", sid)
                return {"id": sid, "available": restore}

            return self.store.command(
                db,
                owner,
                body.get("request_id"),
                "documents:" + sid + (":restore" if restore else ":trash"),
                body,
                operation,
            )
