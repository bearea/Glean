"""CAS text corrections with immutable result history and recoverable generation."""

import hashlib
import json
import time

from fastapi import HTTPException

from .speakers import generation_source
from .text_import import validate_text
from .text_partition import MAX_SOURCE_BYTES


class TextUpdates:
    def __init__(self, texts):
        self.texts, self.store = texts, texts.store
        with self.store.connect() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS text_import_updates(owner_id TEXT NOT NULL,recording_id TEXT NOT NULL,request_id TEXT NOT NULL,request_hash TEXT NOT NULL,version INTEGER NOT NULL,changed INTEGER NOT NULL,pending INTEGER NOT NULL,created_at REAL NOT NULL,PRIMARY KEY(owner_id,recording_id,request_id))"
            )
            if "previous_effective_text" not in {
                r[1] for r in db.execute("PRAGMA table_info(text_import_updates)")
            }:
                db.execute(
                    "ALTER TABLE text_import_updates ADD COLUMN previous_effective_text TEXT"
                )
            if "title_changed" not in {
                r[1] for r in db.execute("PRAGMA table_info(text_import_updates)")
            }:
                db.execute(
                    "ALTER TABLE text_import_updates ADD COLUMN title_changed INTEGER NOT NULL DEFAULT 0"
                )

    def pending(self, uid, rid):
        with self.store.connect() as db:
            return bool(
                db.execute(
                    "SELECT 1 FROM text_import_updates WHERE owner_id=? AND recording_id=? AND pending=1",
                    (uid, rid),
                ).fetchone()
            )

    def submit(self, uid, rid, body):
        validate_text(body.text)
        payload = body.model_dump()
        if not body.regenerate:
            payload.pop("regenerate")
        # Preserve request hashes for clients predating optional title updates.
        if body.title is None:
            payload.pop("title")
        digest = hashlib.sha256(
            json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest()
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT * FROM recordings WHERE owner_id=? AND id=? AND deleted_at IS NULL",
                (uid, rid),
            ).fetchone()
            imported = db.execute(
                "SELECT 1 FROM text_imports WHERE owner_id=? AND recording_id=?", (uid, rid)
            ).fetchone()
            if not row or not imported:
                raise HTTPException(404, "text_import_not_found")
            prior = db.execute(
                "SELECT * FROM text_import_updates WHERE owner_id=? AND recording_id=? AND request_id=?",
                (uid, rid, body.request_id),
            ).fetchone()
            if prior:
                if prior["request_hash"] != digest:
                    raise HTTPException(409, "text_update_request_conflict")
                return {
                    "request_id": body.request_id,
                    "version": prior["version"],
                    "changed": bool(prior["changed"]),
                    "title_changed": bool(prior["title_changed"]),
                    "replayed": True,
                }
            row = dict(row)
            source = json.loads(row["latest_result"])
            effective = row["edited_text"] if row.get("edited_text") is not None else source["text"]
            if hashlib.sha256(effective.encode()).hexdigest() != body.expected_text_sha256:
                raise HTTPException(409, "text_update_source_conflict")
            changed = effective != body.text
            title_changed = body.title is not None and (
                row["title"] != body.title or not row["title_user_set"]
            )
            if changed or title_changed or body.regenerate:
                if (
                    row["status"] != "completed"
                    or db.execute(
                        "SELECT 1 FROM meeting_outputs WHERE owner_id=? AND recording_id=? AND state IN ('queued','generating')",
                        (uid, rid),
                    ).fetchone()
                    or db.execute(
                        "SELECT 1 FROM text_import_updates WHERE owner_id=? AND recording_id=? AND pending=1",
                        (uid, rid),
                    ).fetchone()
                ):
                    raise HTTPException(409, "import_still_processing")
            if changed:
                source = dict(source, text=body.text, version=row["version"] + 1)
                candidate = dict(row, latest_result=source, edited_text=None)
                if len(generation_source(candidate, compact=True).encode()) > MAX_SOURCE_BYTES:
                    raise HTTPException(413, "text_too_large")
                encoded = json.dumps(source, ensure_ascii=False)
                db.execute(
                    "INSERT INTO result_versions VALUES (?,?,?)", (rid, source["version"], encoded)
                )
                db.execute(
                    "UPDATE recordings SET latest_result=?,version=?,edited_text=NULL WHERE id=? AND owner_id=?",
                    (encoded, source["version"], rid, uid),
                )
            if title_changed:
                db.execute(
                    "UPDATE recordings SET title=?,title_user_set=1 WHERE id=? AND owner_id=?",
                    (body.title, rid, uid),
                )
            db.execute(
                "INSERT INTO text_import_updates(owner_id,recording_id,request_id,request_hash,version,changed,pending,created_at,previous_effective_text,title_changed) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    uid,
                    rid,
                    body.request_id,
                    digest,
                    source["version"],
                    int(changed or title_changed),
                    int(changed or body.regenerate),
                    time.time(),
                    effective if changed else None,
                    int(title_changed),
                ),
            )
        return {
            "request_id": body.request_id,
            "version": source["version"],
            "changed": changed or title_changed,
            "title_changed": title_changed,
            "replayed": False,
        }

    def dispatch(self, uid, rid):
        if not self.pending(uid, rid):
            return
        row = self.store.get(rid, uid)
        if not row:
            return
        try:
            products = self.texts.engine.fields(rid)["ai_products"]
            kinds = [
                kind
                for kind, key in [("title", "title_summary"), ("summary", "minutes_map")]
                if products[key]["update_required"] or products[key]["job"]["state"] == "failed"
            ]
            if kinds:
                self.texts.engine.schedule_many(row, kinds, force=True)
        except Exception:
            import logging

            logging.getLogger("glean.import").warning("text_update_recovery_pending")
            return
        with self.store.connect() as db:
            db.execute(
                "UPDATE text_import_updates SET pending=0 WHERE owner_id=? AND recording_id=?",
                (uid, rid),
            )

    def recover(self):
        with self.store.connect() as db:
            rows = db.execute(
                "SELECT DISTINCT owner_id,recording_id FROM text_import_updates WHERE pending=1"
            ).fetchall()
        for row in rows:
            self.dispatch(row["owner_id"], row["recording_id"])
