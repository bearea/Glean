"""One canonical meeting conversation; legacy conversations remain read-only."""

import json
import time
import uuid

from glean.core.domain import Problem

from .meeting_intelligence import minutes_usable
from .recording_context import background


class RecordingChats:
    def __init__(self, store, engine, titles, cancellations):
        self.store = store
        self.engine = engine
        self.titles = titles
        self.cancellations = cancellations
        with store.connect() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS recording_chat_canonical(owner_id TEXT,recording_id TEXT,conversation_id TEXT UNIQUE,PRIMARY KEY(owner_id,recording_id))"
            )
            if "cleared_from_conversation_id" not in {
                r[1] for r in db.execute("PRAGMA table_info(conversations)")
            }:
                db.execute("ALTER TABLE conversations ADD COLUMN cleared_from_conversation_id TEXT")
            if "context_revision" not in {
                r[1] for r in db.execute("PRAGMA table_info(conversations)")
            }:
                db.execute(
                    "ALTER TABLE conversations ADD COLUMN context_revision INTEGER NOT NULL DEFAULT 0"
                )

    def snapshot(self, record):
        fields = self.engine.fields(record["id"])
        raw = record.get("latest_result") or {}
        raw = json.loads(raw) if isinstance(raw, str) else raw
        if raw.get("rich_document"):
            from .transcript_evidence import document

            return fields.get("minutes_version") or 0, json.dumps(
                {
                    "title": record["title"],
                    "minutes": document(record),
                    "recording_context": background(record),
                },
                ensure_ascii=False,
            )
        if not minutes_usable(record, fields):
            return None, None
        return fields["minutes_version"], json.dumps(
            {
                "title": record["title"],
                "minutes": fields["minutes"],
                "recording_context": background(record),
            },
            ensure_ascii=False,
        )

    def resolve(self, uid, rid, create=False):
        record = self.store.get(rid, uid)
        if not record:
            raise Problem("not_found", "录音不可用", 404)
        version, context = self.snapshot(record)
        if create and version is None:
            if self.engine.fields(rid).get("summary_quality_issue"):
                raise Problem(
                    "minutes_quality_issue", "当前纪要需更新，请先重新生成纪要和导图后再提问", 409
                )
            raise Problem("minutes_not_ready", "会议纪要尚未就绪，请等待整理完成后再提问", 409)
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute(
                "SELECT 1 FROM recordings WHERE id=? AND owner_id=? AND deleted_at IS NULL",
                (rid, uid),
            ).fetchone():
                raise Problem("not_found", "录音不可用", 404)
            row = db.execute(
                "SELECT c.* FROM recording_chat_canonical k JOIN conversations c ON c.id=k.conversation_id AND c.owner_id=k.owner_id WHERE k.owner_id=? AND k.recording_id=? AND c.deleted_at IS NULL",
                (uid, rid),
            ).fetchone()
            if not row:
                # Prefer latest conversation with content, then latest empty one; stable tie-break.
                row = db.execute(
                    "SELECT c.* FROM conversations c WHERE c.owner_id=? AND c.recording_id=? AND c.scope_type='recording' AND c.deleted_at IS NULL ORDER BY EXISTS(SELECT 1 FROM chat_messages m WHERE m.owner_id=c.owner_id AND m.scope=c.id) DESC,c.updated_at DESC,c.created_at DESC,c.id DESC LIMIT 1",
                    (uid, rid),
                ).fetchone()
                if not row and create:
                    cid = uuid.uuid4().hex
                    now = time.time()
                    db.execute(
                        "INSERT INTO conversations(id,owner_id,recording_id,title,minutes_version,context,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?)",
                        (cid, uid, rid, "会议问答", version, context, now, now),
                    )
                    row = db.execute("SELECT * FROM conversations WHERE id=?", (cid,)).fetchone()
                if row:
                    db.execute(
                        "INSERT OR REPLACE INTO recording_chat_canonical VALUES (?,?,?)",
                        (uid, rid, row["id"]),
                    )
            if row and create and row["minutes_version"] is None:
                db.execute(
                    "UPDATE conversations SET minutes_version=?,context=? WHERE id=? AND owner_id=?",
                    (version, context, row["id"], uid),
                )
                row = db.execute("SELECT * FROM conversations WHERE id=?", (row["id"],)).fetchone()
        return dict(row) if row else None

    def canonical(self, row):
        if row["scope_type"] == "global":
            return True
        chosen = self.resolve(row["owner_id"], row["recording_id"])
        return bool(chosen and chosen["id"] == row["id"])

    def legacy_count(self, uid, rid):
        with self.store.connect() as db:
            total = db.execute(
                "SELECT count(*) FROM conversations WHERE owner_id=? AND recording_id=? AND scope_type='recording' AND deleted_at IS NULL",
                (uid, rid),
            ).fetchone()[0]
            selected = db.execute(
                "SELECT 1 FROM recording_chat_canonical WHERE owner_id=? AND recording_id=?",
                (uid, rid),
            ).fetchone()
        return max(0, total - bool(selected))

    def cancel(self, cid):
        for (conversation_id, mid), event in list(self.cancellations.items()):
            if conversation_id == cid:
                event.set()
        self.titles.cancel(cid)

    def clear(self, uid, rid):
        row = self.resolve(uid, rid)
        if not row:
            return None, 0
        record = self.store.get(rid, uid)
        if not record:
            raise Problem("not_found", "录音不可用", 404)
        version, context = self.snapshot(record)
        cid = row["id"]
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            count = db.execute(
                "SELECT count(*) FROM chat_messages WHERE owner_id=? AND scope=?", (uid, cid)
            ).fetchone()[0]
            # Keep the canonical ID stable, but move its cleared generation to
            # an owner-scoped tombstoned conversation. No message/evidence is erased.
            current = db.execute(
                "SELECT * FROM conversations WHERE id=? AND owner_id=? AND deleted_at IS NULL",
                (cid, uid),
            ).fetchone()
            if not current:
                raise Problem("not_found", "对话不可用", 404)
            if current["context_revision"] != row["context_revision"]:
                raise Problem("context_changed_retry", "对话已变化，请重试", 409)
            has_history = count or any(
                db.execute(
                    "SELECT 1 FROM " + table + " WHERE owner_id=? AND conversation_id=? LIMIT 1",
                    (uid, cid),
                ).fetchone()
                for table in ["knowledge_answers", "chat_scope_changes", "chat_title_jobs"]
            )
            if has_history:
                archived = dict(current)
                archived["id"] = uuid.uuid4().hex
                archived["deleted_at"] = time.time()
                archived["cleared_from_conversation_id"] = cid
                columns = list(archived)
                db.execute(
                    "INSERT INTO conversations("
                    + ",".join(columns)
                    + ") VALUES ("
                    + ",".join("?" for _ in columns)
                    + ")",
                    [archived[key] for key in columns],
                )
                db.execute(
                    "UPDATE chat_messages SET scope=? WHERE owner_id=? AND scope=?",
                    (archived["id"], uid, cid),
                )
                for table in ["knowledge_answers", "chat_title_jobs", "chat_scope_changes"]:
                    db.execute(
                        "UPDATE "
                        + table
                        + " SET conversation_id=? WHERE owner_id=? AND conversation_id=?",
                        (archived["id"], uid, cid),
                    )
            db.execute(
                "UPDATE conversations SET context_revision=context_revision+1,minutes_version=?,context=?,updated_at=? WHERE id=? AND owner_id=?",
                (version, context or "{}", time.time(), cid, uid),
            )
        self.cancel(cid)
        return self.resolve(uid, rid), count
