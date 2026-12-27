"""Full keyset enumeration, immutable source bindings and current visibility checks."""

import json
import logging
import time

from ..library_time import read_clock
from ..material import source_type
from .contracts import digest, dump, local_day
from .editorial import minutes_text


class Sources:
    def __init__(self, store):
        self.store = store

    def bind(self, db, owner, kind, source_id):
        if kind == "document":
            row = db.execute(
                "SELECT d.*,r.content,r.content_hash,r.content_type FROM imported_documents d JOIN imported_document_revisions r ON r.owner_id=d.owner_id AND r.document_id=d.id AND r.revision=d.current_revision WHERE d.owner_id=? AND d.id=?",
                (owner, source_id),
            ).fetchone()
            if not row:
                return None
            r = dict(row)
            text = r["content"]
            stamp_data = r.copy()
            ingested = r["ingested_at"]
            deleted = r["deleted_at"] is not None
            ready = "ready" if text.strip() else "no_content"
            revision = r["current_revision"]
            minutes = None
            if (
                not deleted
                and db.execute("SELECT 1 FROM sqlite_master WHERE name='rich_documents'").fetchone()
                and db.execute(
                    "SELECT 1 FROM rich_documents WHERE owner_id=? AND source_kind='document' AND source_id=?",
                    (owner, source_id),
                ).fetchone()
            ):
                from ..rich_imports import generation_text, rich_snapshot

                rich = rich_snapshot(db, owner, "document", source_id, r["current_revision"])
                text = generation_text(rich)
                stamp_data["rich_document"] = rich
                ready = "ready" if rich["coverage"]["complete"] else "waiting"
        else:
            row = db.execute(
                "SELECT * FROM recordings WHERE owner_id=? AND id=?", (owner, source_id)
            ).fetchone()
            if not row:
                return None
            r = dict(row)
            result = json.loads(r["latest_result"] or "{}")
            text = r["edited_text"] if r["edited_text"] is not None else result.get("text", "")
            is_file = result.get("final_source") == "file" or (
                db.execute("SELECT 1 FROM sqlite_master WHERE name='file_jobs'").fetchone()
                and db.execute(
                    "SELECT 1 FROM file_jobs WHERE recording_id=? AND owner_id=?",
                    (source_id, owner),
                ).fetchone()
            )
            ingested = (
                r["recorded_at"]
                if source_type(r) == "live_recording" and r["recorded_at"] is not None
                else r["created_at"]
                if source_type(r) in {"audio_import", "text_paste", "document_import"} or is_file
                else r["recorded_at"]
                if r["recorded_at"] is not None
                else r["created_at"]
            )
            if result.get("rich_document"):
                from ..rich_imports import generation_text

                text = generation_text(result["rich_document"])
            deleted = r["deleted_at"] is not None or bool(r["is_soft_deleted"])
            revision = r["version"]
            minutes = None
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='meeting_outputs'").fetchone():
                m = db.execute(
                    "SELECT * FROM meeting_outputs WHERE owner_id=? AND recording_id=? AND kind='summary'",
                    (owner, source_id),
                ).fetchone()
                if m:
                    minutes = dict(m)
            ready = (
                "no_content"
                if not text.strip()
                and r["status"] in {"created", "completed", "failed", "cancelled"}
                else "waiting"
            )
            if text.strip() and r["status"] == "completed" and minutes_text(minutes):
                from ..generation_contract import metadata_issue
                from ..generation_state import legacy_source, source_revision

                captured = (
                    json.loads(minutes["published_source"])
                    if minutes.get("published_source")
                    else legacy_source(minutes)
                )
                fresh = all(
                    captured.get(key, 0) == value for key, value in source_revision(r).items()
                )
                payload = json.loads(minutes["result"])
                if fresh and (minutes.get("origin") == "manual" or not metadata_issue(payload, r)):
                    ready = "ready"
            if result.get("rich_document") and not result["rich_document"]["coverage"]["complete"]:
                ready = "waiting"
            stamp_data = {
                k: r.get(k)
                for k in (
                    "version",
                    "edited_text_revision",
                    "mapping_revision",
                    "assignment_revision",
                    "context_metadata_revision",
                    "title",
                    "recorded_at",
                    "meeting_at",
                    "deleted_at",
                    "is_soft_deleted",
                    "folder_id",
                )
            }
            stamp_data.update(text_hash=digest(text), minutes=minutes)
        prior = db.execute(
            "SELECT * FROM echo_source_registry WHERE owner_id=? AND source_kind=? AND source_id=?",
            (owner, kind, source_id),
        ).fetchone()
        excluded = bool(prior["excluded"]) if prior else False
        stamp = digest({"source": stamp_data, "excluded": excluded, "policy": "source-v1"})
        ingestion = (
            prior["ingestion_day"]
            if prior and json.loads(prior["current_binding_json"]).get("day_override")
            else local_day(ingested, self.store.zone if self.store is not None else read_clock(db))
        )
        event_at = (
            r.get("event_at")
            if kind == "document"
            else r.get("meeting_at")
            if r.get("meeting_at") is not None
            else r.get("recorded_at")
        )
        basis = (
            r.get("date_basis", "unknown")
            if kind == "document"
            else "user_confirmed"
            if r.get("meeting_at") is not None
            else "recorded"
            if r.get("recorded_at") is not None
            else "unknown"
        )
        binding = {
            "source_type": source_type(r) if kind == "recording" else "document_import",
            "source_kind": kind,
            "source_id": source_id,
            "source_stamp": stamp,
            "revision": revision,
            "recording_version": revision if kind == "recording" else None,
            "edited_text_revision": r.get("edited_text_revision", 0),
            "mapping_revision": r.get("mapping_revision", 0),
            "assignment_revision": r.get("assignment_revision", 0),
            "context_metadata_revision": r.get("context_metadata_revision", 0),
            "minutes_revision": minutes.get("revision", 0) if minutes else None,
            "published_source": json.loads(minutes["published_source"])
            if minutes and minutes.get("published_source")
            else None,
            "ingestion_day": ingestion,
            "event_at": event_at,
            "date_basis": basis,
            "title": r["title"],
            "folder_id": r.get("folder_id"),
            "day_override": bool(
                prior and json.loads(prior["current_binding_json"]).get("day_override")
            ),
            "day_override_reason": json.loads(prior["current_binding_json"]).get(
                "day_override_reason"
            )
            if prior
            else None,
        }
        return {
            "owner_id": owner,
            "source_kind": kind,
            "source_id": source_id,
            "ingestion_day": ingestion,
            "ingested_at": ingested,
            "event_at": event_at,
            "date_basis": basis,
            "source_stamp": stamp,
            "binding": binding,
            "ready_state": ready,
            "excluded": excluded,
            "deleted": deleted,
            "text": text,
            "minutes": minutes,
            "minutes_text": minutes_text(minutes),
            "title": r["title"],
            "utterances": result.get("utterances", [])
            if kind == "recording" and r["edited_text"] is None
            else [],
            "_stamp_data": stamp_data,
        }

    def matches_snapshot(self, snapshot, current):
        if snapshot["source_stamp"] == current["source_stamp"]:
            return True
        if current["source_kind"] != "recording":
            return False
        binding = json.loads(
            snapshot["binding_json"]
            if "binding_json" in snapshot.keys()
            else snapshot["current_binding_json"]
        )
        # Recompute the complete original hash with only the old folder restored.
        # Text, minutes, revisions, title, timestamps and deletion must all match.
        adjusted = dict(current["_stamp_data"])
        adjusted["folder_id"] = binding.get("folder_id")
        return (
            digest({"source": adjusted, "excluded": current["excluded"], "policy": "source-v1"})
            == snapshot["source_stamp"]
        )

    def allowed_now(self, db, owner, current):
        from .policy import allows, normalize_scope

        row = db.execute(
            "SELECT scope_json FROM echo_settings WHERE owner_id=?", (owner,)
        ).fetchone()
        scope = normalize_scope(json.loads(row[0]) if row else {})
        return allows(scope, current["source_kind"], current["source_id"], current["binding"])

    def sync_one(self, db, owner, kind, sid):
        if not db.execute("SELECT 1 FROM users WHERE id=?", (owner,)).fetchone():
            return
        item = self.bind(db, owner, kind, sid)
        prior = db.execute(
            "SELECT * FROM echo_source_registry WHERE owner_id=? AND source_kind=? AND source_id=?",
            (owner, kind, sid),
        ).fetchone()
        if item is None:
            if prior:
                self.store.revoke(db, owner, kind, sid)
                db.execute(
                    "UPDATE echo_source_registry SET deleted=1,registry_version=registry_version+1,updated_at=? WHERE owner_id=? AND source_kind=? AND source_id=?",
                    (time.time(), owner, kind, sid),
                )
            return
        if (
            prior
            and prior["source_stamp"] == item["source_stamp"]
            and prior["ready_state"] == item["ready_state"]
            and prior["ingestion_day"] == item["ingestion_day"]
        ):
            return
        if prior:
            self.store.revoke(
                db,
                owner,
                kind,
                sid,
                invalidate=not self.matches_snapshot(prior, item)
                or not self.allowed_now(db, owner, item),
            )
        values = (
            owner,
            kind,
            sid,
            item["ingestion_day"],
            item["ingested_at"],
            item["event_at"],
            item["date_basis"],
            item["source_stamp"],
            dump(item["binding"]),
            item["ready_state"],
            int(item["excluded"]),
            int(item["deleted"]),
            time.time(),
        )
        db.execute(
            """INSERT INTO echo_source_registry(owner_id,source_kind,source_id,ingestion_day,ingested_at,event_at,date_basis,source_stamp,current_binding_json,ready_state,excluded,deleted,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(owner_id,source_kind,source_id) DO UPDATE SET ingestion_day=excluded.ingestion_day,ingested_at=excluded.ingested_at,event_at=excluded.event_at,date_basis=excluded.date_basis,source_stamp=excluded.source_stamp,current_binding_json=excluded.current_binding_json,ready_state=excluded.ready_state,excluded=excluded.excluded,deleted=excluded.deleted,registry_version=echo_source_registry.registry_version+1,updated_at=excluded.updated_at""",
            values,
        )
        # Only available content can supplement a report. Pending/empty changes
        # still update coverage metadata without dirtying every historical snapshot.
        if (
            item["ready_state"] == "ready"
            and not item["deleted"]
            and not item["excluded"]
            and self.allowed_now(db, owner, item)
        ):
            days = {
                item["ingestion_day"],
                prior["ingestion_day"] if prior else item["ingestion_day"],
            }
            days.update(
                r[0]
                for r in db.execute(
                    "SELECT s.echo_id FROM echo_revision_sources s JOIN echo_days d ON d.owner_id=s.owner_id AND d.id=s.echo_id AND d.current_revision=s.revision WHERE s.owner_id=? AND s.source_kind=? AND s.source_id=? AND s.disposition!='included'",
                    (owner, kind, sid),
                )
            )
            for value in days:
                d = db.execute(
                    "SELECT current_revision FROM echo_days WHERE owner_id=? AND id=? AND deleted_at IS NULL",
                    (owner, value),
                ).fetchone()
                if d and (not d["current_revision"] or self.update_reasons(db, owner, value)):
                    db.execute(
                        "UPDATE echo_days SET dirty_at=?,change_seq=change_seq+1,updated_at=? WHERE owner_id=? AND id=?",
                        (time.time(), time.time(), owner, value),
                    )

    def update_reasons(self, db, owner, eid):
        """Read-only comparison with the published snapshot, shared by recovery."""
        d = db.execute("SELECT * FROM echo_days WHERE owner_id=? AND id=?", (owner, eid)).fetchone()
        if not d or d["deleted_at"] is not None or not d["current_revision"]:
            return ["no_visible_revision"]
        rev = db.execute(
            "SELECT * FROM echo_revisions WHERE owner_id=? AND echo_id=? AND revision=?",
            (owner, eid, d["current_revision"]),
        ).fetchone()
        if not rev or rev["visibility"] != "visible":
            return ["revision_revoked"]
        reasons = []
        known = set()
        for row in db.execute(
            "SELECT * FROM echo_revision_sources WHERE owner_id=? AND echo_id=? AND revision=?",
            (owner, eid, d["current_revision"]),
        ):
            key = (row["source_kind"], row["source_id"])
            known.add(key)
            current = self.bind(db, owner, *key)
            allowed = bool(
                current
                and not current["deleted"]
                and not current["excluded"]
                and self.allowed_now(db, owner, current)
            )
            same = bool(current and self.matches_snapshot(row, current))
            if row["disposition"] == "included":
                if not allowed or not same:
                    reasons.append("included_source_changed")
                elif (
                    json.loads(row["binding_json"]).get("ingestion_day") != current["ingestion_day"]
                ):
                    reasons.append("source_day_changed")
            elif allowed and current["ready_state"] == "ready":
                if (
                    row["disposition"] in {"waiting", "failed", "changed", "no_content", "excluded"}
                    or not same
                ):
                    reasons.append("supplement_available")
        for row in db.execute(
            "SELECT source_kind,source_id FROM echo_source_registry WHERE owner_id=? AND ingestion_day=?",
            (owner, eid),
        ):
            key = (row["source_kind"], row["source_id"])
            if key in known:
                continue
            current = self.bind(db, owner, *key)
            if (
                current
                and not current["deleted"]
                and not current["excluded"]
                and current["ready_state"] == "ready"
                and self.allowed_now(db, owner, current)
            ):
                reasons.append("new_available_source")
        if db.execute(
            "SELECT 1 FROM echo_feedback WHERE owner_id=? AND echo_id=? AND created_at>? LIMIT 1",
            (owner, eid, rev["created_at"]),
        ).fetchone():
            reasons.append("feedback_pending")
        return sorted(set(reasons))

    def sync_owner(self, owner, from_day=None, to_day=None):
        # Read pages first, then each mutation uses a short transaction. No model/network here.
        for kind, table in [("recording", "recordings"), ("document", "imported_documents")]:
            cursor = ""
            while True:
                with self.store.connect() as db:
                    if from_day:
                        from .contracts import window

                        start = window(from_day, self.store.zone)[0]
                        end = window(to_day or from_day, self.store.zone)[1]
                        clock = (
                            "ingested_at"
                            if kind == "document"
                            else "COALESCE(recorded_at,created_at)"
                        )
                        ids = [
                            r[0]
                            for r in db.execute(
                                f"SELECT id FROM {table} WHERE owner_id=? AND id>? AND {clock}>=? AND {clock}<? ORDER BY id LIMIT 100",
                                (owner, cursor, start, end),
                            )
                        ]
                    else:
                        ids = [
                            r[0]
                            for r in db.execute(
                                f"SELECT id FROM {table} WHERE owner_id=? AND id>? ORDER BY id LIMIT 100",
                                (owner, cursor),
                            )
                        ]
                if not ids:
                    break
                for sid in ids:
                    with self.store.connect() as db:
                        db.execute("BEGIN IMMEDIATE")
                        self.sync_one(db, owner, kind, sid)
                cursor = ids[-1]

    def outbox(self, limit=100):
        with self.store.connect() as db:
            ids = [
                r[0]
                for r in db.execute(
                    "SELECT id FROM echo_outbox WHERE processed_at IS NULL AND attempts<4 ORDER BY id LIMIT ?",
                    (limit,),
                )
            ]
        for eid in ids:
            try:
                with self.store.connect() as db:
                    db.execute("BEGIN IMMEDIATE")
                    r = db.execute(
                        "SELECT * FROM echo_outbox WHERE id=? AND processed_at IS NULL", (eid,)
                    ).fetchone()
                    if not r:
                        continue
                    self.sync_one(db, r["owner_id"], r["source_kind"], r["source_id"])
                    db.execute(
                        "UPDATE echo_outbox SET processed_at=?,attempts=attempts+1 WHERE id=?",
                        (time.time(), eid),
                    )
            except Exception:
                # A poison event must not starve other owners. Privacy was revoked upstream.
                with self.store.connect() as db:
                    db.execute(
                        "UPDATE echo_outbox SET attempts=attempts+1,last_error_code='source_sync_failed' WHERE id=?",
                        (eid,),
                    )
                logging.getLogger("glean.echo").warning("echo_outbox_failed event_id=%d", eid)
        return len(ids)

    def sync_missing_day(self, db, owner, value):
        from .contracts import window

        start, end = window(value, self.store.zone)
        for kind, table, clock in [
            ("recording", "recordings", "COALESCE(recorded_at,created_at)"),
            ("document", "imported_documents", "ingested_at"),
        ]:
            # Metadata membership check closes the enumeration-to-enqueue/publish race.
            missing = db.execute(
                f"SELECT id FROM {table} r WHERE owner_id=? AND {clock}>=? AND {clock}<? AND NOT EXISTS(SELECT 1 FROM echo_source_registry s WHERE s.owner_id=r.owner_id AND s.source_kind=? AND s.source_id=r.id)",
                (owner, start, end, kind),
            ).fetchall()
            for r in missing:
                self.sync_one(db, owner, kind, r["id"])

    def snapshot(self, db, owner, value, settings):
        rows = db.execute(
            "SELECT * FROM echo_source_registry WHERE owner_id=? AND ingestion_day=? ORDER BY source_kind,source_id",
            (owner, value),
        ).fetchall()
        scope = settings.get("scope") or {}
        items = []
        for row in rows:
            r = dict(row)
            binding = json.loads(r["current_binding_json"])
            r["binding"] = binding
            excluded = (
                r["excluded"]
                or r["deleted"]
                or r["source_kind"] not in scope.get("source_kinds", ["recording", "document"])
                or (scope.get("folder_ids") and binding.get("folder_id") not in scope["folder_ids"])
                or r["source_id"] in scope.get("excluded_source_ids", [])
            )
            r["disposition"] = (
                "excluded"
                if excluded
                else r["ready_state"]
                if r["ready_state"] in {"waiting", "no_content"}
                else "included"
            )
            items.append(r)
        return items

    def safe(self, db, owner, echo_id, revision):
        for r in db.execute(
            "SELECT * FROM echo_revision_sources WHERE owner_id=? AND echo_id=? AND revision=?",
            (owner, echo_id, revision),
        ):
            if r["disposition"] != "included":
                continue
            current = self.bind(db, owner, r["source_kind"], r["source_id"])
            if (
                not current
                or current["deleted"]
                or current["excluded"]
                or not self.matches_snapshot(r, current)
                or not self.allowed_now(db, owner, current)
            ):
                return False
        return True
