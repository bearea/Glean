"""Text/metadata only. No audio payload, chunk receipt, lease or task graph."""

import base64
import hashlib
import json
import os
import sqlite3
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta
from datetime import time as daytime
from pathlib import Path

from .library_time import install_clock


class RecordingStore:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.path.is_symlink():
            raise ValueError("ASR database cannot be a symlink")
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        os.close(fd)
        self.path.chmod(0o600)
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            self.zone = install_clock(db)
            columns = {r[1] for r in db.execute("PRAGMA table_info(recordings)")}
            if columns and "owner_id" not in columns:
                db.execute("ALTER TABLE recordings RENAME TO recordings_legacy_v0")
            db.executescript("""CREATE TABLE IF NOT EXISTS recordings(
              id TEXT PRIMARY KEY,client_id TEXT NOT NULL,title TEXT NOT NULL,owner_id TEXT NOT NULL DEFAULT '__legacy__',
              created_at REAL NOT NULL,status TEXT NOT NULL,version INTEGER NOT NULL DEFAULT 0,
              latest_result TEXT,error TEXT,stable_hash TEXT,audio_size INTEGER NOT NULL DEFAULT 0,audio_sha256 TEXT,duration_ms REAL,UNIQUE(owner_id,client_id));
              CREATE TABLE IF NOT EXISTS result_versions(
              recording_id TEXT NOT NULL,version INTEGER NOT NULL,result TEXT NOT NULL,
              PRIMARY KEY(recording_id,version));""")
            if "deleted_at" not in {r[1] for r in db.execute("PRAGMA table_info(recordings)")}:
                db.execute("ALTER TABLE recordings ADD COLUMN deleted_at REAL")
            if "summary_search" not in {r[1] for r in db.execute("PRAGMA table_info(recordings)")}:
                db.execute(
                    "ALTER TABLE recordings ADD COLUMN summary_search TEXT NOT NULL DEFAULT ''"
                )
                if db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='meeting_outputs'"
                ).fetchone():
                    db.execute(
                        "UPDATE recordings SET summary_search=COALESCE((SELECT json_extract(m.result,'$.summary') FROM meeting_outputs m WHERE m.recording_id=recordings.id AND m.owner_id=recordings.owner_id AND m.kind='title' AND m.state='ready'),'')"
                    )
            if "stream_segment" not in {r[1] for r in db.execute("PRAGMA table_info(recordings)")}:
                db.execute("ALTER TABLE recordings ADD COLUMN stream_segment TEXT")
            db.execute(
                "CREATE TABLE IF NOT EXISTS asr_segments(recording_id TEXT NOT NULL,segment_id TEXT NOT NULL,owner_id TEXT NOT NULL,offset_ms REAL NOT NULL,base_result TEXT,prior_error TEXT,PRIMARY KEY(recording_id,segment_id))"
            )
            if "prior_error" not in {r[1] for r in db.execute("PRAGMA table_info(asr_segments)")}:
                db.execute("ALTER TABLE asr_segments ADD COLUMN prior_error TEXT")
            db.execute(
                "CREATE INDEX IF NOT EXISTS recordings_owner_order ON recordings(owner_id,created_at DESC,id DESC)"
            )
            if "edited_text" not in {r[1] for r in db.execute("PRAGMA table_info(recordings)")}:
                db.execute("ALTER TABLE recordings ADD COLUMN edited_text TEXT")
            if "title_user_set" not in {r[1] for r in db.execute("PRAGMA table_info(recordings)")}:
                db.execute(
                    "ALTER TABLE recordings ADD COLUMN title_user_set INTEGER NOT NULL DEFAULT 0"
                )
            for name, definition in [
                ("speaker_mapping", "TEXT NOT NULL DEFAULT '{}'"),
                ("mapping_revision", "INTEGER NOT NULL DEFAULT 0"),
                ("is_soft_deleted", "INTEGER NOT NULL DEFAULT 0"),
                ("deleted_previous_status", "TEXT"),
                ("local_speakers", "TEXT NOT NULL DEFAULT '{}'"),
                ("utterance_assignments", "TEXT NOT NULL DEFAULT '{}'"),
                ("assignment_revision", "INTEGER NOT NULL DEFAULT 0"),
                ("recorded_at", "REAL"),
                ("meeting_at", "REAL"),
                ("meeting_timezone", "TEXT NOT NULL DEFAULT 'Asia/Shanghai'"),
                ("context_metadata_revision", "INTEGER NOT NULL DEFAULT 0"),
                ("edited_text_revision", "INTEGER NOT NULL DEFAULT 0"),
                ("ai_state_revision", "INTEGER NOT NULL DEFAULT 0"),
            ]:
                if name not in {r[1] for r in db.execute("PRAGMA table_info(recordings)")}:
                    db.execute("ALTER TABLE recordings ADD COLUMN " + name + " " + definition)
            for name in ("source_type", "original_filename"):
                if name not in {r[1] for r in db.execute("PRAGMA table_info(recordings)")}:
                    db.execute("ALTER TABLE recordings ADD COLUMN " + name + " TEXT")
            db.executescript("""CREATE TRIGGER IF NOT EXISTS recording_ai_state_change AFTER UPDATE OF mapping_revision,assignment_revision,context_metadata_revision,edited_text,version,status,title,summary_search ON recordings BEGIN UPDATE recordings SET ai_state_revision=ai_state_revision+1 WHERE id=NEW.id; END;
            CREATE TRIGGER IF NOT EXISTS recording_edited_revision AFTER UPDATE OF edited_text ON recordings WHEN OLD.edited_text IS NOT NEW.edited_text BEGIN UPDATE recordings SET edited_text_revision=edited_text_revision+1 WHERE id=NEW.id; END;""")

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=3)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def create(
        self, client_id, title, owner_id="__legacy__", folder_id=None, source_type="live_recording"
    ):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if (
                folder_id is not None
                and not db.execute(
                    "SELECT 1 FROM folders WHERE deleted_at IS NULL AND id=? AND owner_id=?",
                    (folder_id, owner_id),
                ).fetchone()
            ):
                raise ValueError("folder_not_found")
            prior = db.execute(
                "SELECT * FROM recordings WHERE client_id=? AND owner_id=?", (client_id, owner_id)
            ).fetchone()
            if prior:
                return dict(prior)
            rid = uuid.uuid4().hex
            if folder_id is not None:
                db.execute(
                    "INSERT INTO recordings(id,client_id,title,owner_id,created_at,status,meeting_timezone,folder_id,folder_source,folder_revision) VALUES (?,?,?,?,?,'created',?,?,'manual',1)",
                    (rid, client_id, title, owner_id, time.time(), self.zone.key, folder_id),
                )
                db.execute("UPDATE recordings SET source_type=? WHERE id=?", (source_type, rid))
                return dict(db.execute("SELECT * FROM recordings WHERE id=?", (rid,)).fetchone())
            db.execute(
                "INSERT OR IGNORE INTO recordings(id,client_id,title,owner_id,created_at,status,meeting_timezone) VALUES (?,?,?,?,?,?,?)",
                (rid, client_id, title, owner_id, time.time(), "created", self.zone.key),
            )
            db.execute("UPDATE recordings SET source_type=? WHERE id=?", (source_type, rid))
            return dict(
                db.execute(
                    "SELECT * FROM recordings WHERE client_id=? AND owner_id=?",
                    (client_id, owner_id),
                ).fetchone()
            )

    def get(self, rid, owner_id=None):
        with self.connect() as db:
            row = db.execute(
                "SELECT * FROM recordings WHERE id=? AND deleted_at IS NULL"
                + (" AND owner_id=?" if owner_id is not None else ""),
                (rid, owner_id) if owner_id is not None else (rid,),
            ).fetchone()
        if not row:
            return None
        value = dict(row)
        for key in ["latest_result", "error"]:
            if value[key]:
                value[key] = json.loads(value[key])
        return value

    def begin(self, rid, owner_id=None):
        with self.connect() as db:
            return (
                db.execute(
                    "UPDATE recordings SET status='streaming',recorded_at=COALESCE(recorded_at,?),context_metadata_revision=context_metadata_revision+1 WHERE id=? AND status='created' AND deleted_at IS NULL"
                    + (" AND owner_id=?" if owner_id is not None else ""),
                    (time.time(), rid, owner_id)
                    if owner_id is not None
                    else (
                        time.time(),
                        rid,
                    ),
                ).rowcount
                == 1
            )

    def segment_exists(self, rid, segment_id):
        with self.connect() as db:
            return bool(
                db.execute(
                    "SELECT 1 FROM asr_segments WHERE recording_id=? AND segment_id=?",
                    (rid, segment_id),
                ).fetchone()
            )

    def claim_segment(self, rid, uid, segment_id, offset_ms, resume=False):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT * FROM recordings WHERE id=? AND owner_id=? AND deleted_at IS NULL",
                (rid, uid),
            ).fetchone()
            allowed = (
                {"created", "streaming", "disconnected", "failed", "cancelled"}
                if resume
                else {"streaming"}
            )
            if not row or row["status"] not in allowed:
                return None
            if db.execute(
                "SELECT 1 FROM asr_segments WHERE recording_id=? AND segment_id=?",
                (rid, segment_id),
            ).fetchone():
                return None
            base = json.loads(row["latest_result"]) if resume and row["latest_result"] else None
            db.execute(
                "INSERT INTO asr_segments VALUES (?,?,?,?,?,?)",
                (
                    rid,
                    segment_id,
                    uid,
                    offset_ms,
                    json.dumps(base, ensure_ascii=False) if base else None,
                    row["error"],
                ),
            )
            db.execute(
                "UPDATE recordings SET status='streaming',error=NULL,stream_segment=? WHERE id=? AND owner_id=?",
                (segment_id, rid, uid),
            )
            return {"base": base}

    def save(self, rid, result, segment_id=None):
        # Store and send exactly the same revision. Stable snapshots are versions,
        # transient revisions replace latest_result rather than quadratic history.
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM recordings WHERE id=?", (rid,)).fetchone()
            if (
                not row
                or row["status"] != "streaming"
                or row["deleted_at"] is not None
                or segment_id is not None
                and row["stream_segment"] != segment_id
            ):
                return None
            result = {**result, "recording_id": rid, "version": row["version"] + 1}
            encoded = json.dumps(result, ensure_ascii=False, separators=(",", ":"))
            stable = [u for u in result["utterances"] if u["definite"]]
            digest = (
                hashlib.sha256(
                    json.dumps(stable, sort_keys=True, ensure_ascii=False).encode()
                ).hexdigest()
                if stable
                else None
            )
            db.execute(
                "UPDATE recordings SET version=?,latest_result=?,status=?,stable_hash=? WHERE id=?",
                (
                    result["version"],
                    encoded,
                    "completed" if result["is_final"] else "streaming",
                    digest,
                    rid,
                ),
            )
            if result["is_final"] or (digest and digest != row["stable_hash"]):
                db.execute(
                    "INSERT INTO result_versions VALUES (?,?,?)", (rid, result["version"], encoded)
                )
            return result

    def stop(self, rid, status, error=None, segment_id=None):
        with self.connect() as db:
            db.execute(
                "UPDATE recordings SET status=?,error=? WHERE id=? AND status='streaming' AND (? IS NULL OR stream_segment=?)",
                (status, json.dumps(error) if error else None, rid, segment_id, segment_id),
            )

    def listing(
        self,
        owner_id,
        limit=20,
        cursor=None,
        folder=None,
        query="",
        date_from=None,
        date_to=None,
        folder_ids=None,
    ):
        scope_values = [owner_id, folder or "all", query]
        if date_from or date_to:
            scope_values.extend(
                [str(date_from) if date_from else None, str(date_to) if date_to else None]
            )
        if folder_ids:
            scope_values.append(sorted(set(folder_ids)))
        scope = hashlib.sha256(json.dumps(scope_values, ensure_ascii=False).encode()).hexdigest()
        clauses = ["owner_id=?", "deleted_at IS NULL"]
        params = [owner_id]
        for day, operator, add_day in [(date_from, ">=", False), (date_to, "<", True)]:
            if day:
                boundary = day + timedelta(days=1) if add_day else day
                clauses.append("created_at" + operator + "?")
                params.append(datetime.combine(boundary, daytime(), self.zone).timestamp())
        if folder == "unfiled":
            clauses.append("folder_id IS NULL")
        elif folder and folder != "all":
            clauses.append("folder_id=?")
            params.append(folder)
        if folder_ids:
            ids = sorted(set(folder_ids) - {"unfiled"})
            choices = []
            if ids:
                choices.append("folder_id IN (" + ",".join("?" for _ in ids) + ")")
                params.extend(ids)
            if "unfiled" in folder_ids:
                choices.append("folder_id IS NULL")
            clauses.append("(" + " OR ".join(choices) + ")")
        if query:
            pattern = (
                "%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            )
            clauses.append(
                "(title LIKE ? ESCAPE '\\' OR summary_search LIKE ? ESCAPE '\\' OR COALESCE(json_extract(latest_result,'$.text'),'') LIKE ? ESCAPE '\\')"
            )
            params.extend([pattern] * 3)
        with self.connect() as db:
            if cursor:
                try:
                    decoded = json.loads(
                        base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
                    )
                    if (
                        not isinstance(decoded, list)
                        or len(decoded) != 2
                        or decoded[1] != scope
                        or not isinstance(decoded[0], str)
                    ):
                        raise ValueError("invalid_cursor")
                    prior = db.execute(
                        "SELECT created_at,id FROM recordings WHERE id=? AND owner_id=?",
                        (decoded[0], owner_id),
                    ).fetchone()
                    if not prior:
                        raise ValueError("invalid_cursor")
                except (ValueError, TypeError, UnicodeError) as exc:
                    raise ValueError("invalid_cursor") from exc
                clauses.append("(created_at<? OR (created_at=? AND id<?))")
                params.extend([prior["created_at"], prior["created_at"], prior["id"]])
            rows = db.execute(
                "SELECT * FROM recordings WHERE "
                + " AND ".join(clauses)
                + " ORDER BY created_at DESC,id DESC LIMIT ?",
                (*params, limit + 1),
            ).fetchall()
        next_cursor = (
            base64.urlsafe_b64encode(
                json.dumps([rows[limit - 1]["id"], scope], separators=(",", ":")).encode()
            )
            .decode()
            .rstrip("=")
            if len(rows) > limit
            else None
        )
        return [dict(x) for x in rows[:limit]], next_cursor
