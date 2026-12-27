"""Atomic checksummed migration; never executescript on an active transaction."""

import hashlib
import sqlite3
import time
from pathlib import Path

VERSION = "daily-echo-v1"


def install(store, backup=True):
    source = Path(__file__).with_name("schema.sql").read_text()
    checksum = hashlib.sha256(source.encode()).hexdigest()
    with store.connect() as db:
        exists = db.execute("SELECT 1 FROM sqlite_master WHERE name='echo_migrations'").fetchone()
        if exists:
            prior = db.execute(
                "SELECT checksum FROM echo_migrations WHERE version=?", (VERSION,)
            ).fetchone()
            if prior:
                if prior[0] != checksum:
                    raise RuntimeError("echo_migration_checksum_mismatch")
                return
        if backup:
            destination = Path(str(store.path) + ".before-daily-echo.sqlite3")
            if not destination.exists():
                with sqlite3.connect(destination) as target:
                    db.backup(target)
                destination.chmod(0o600)
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE")
        statement = ""
        for line in source.splitlines(True):
            statement += line
            if sqlite3.complete_statement(statement):
                db.execute(statement)
                statement = ""
        if statement.strip():
            db.execute(statement)
        db.execute("INSERT INTO echo_migrations VALUES (?,?,?)", (VERSION, checksum, time.time()))
        if db.execute("PRAGMA foreign_key_check").fetchone():
            raise RuntimeError("echo_foreign_key_check_failed")


# Lightweight SQL outbox and immediate privacy revocation live in upstream transactions.
def install_triggers(store):
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            "CREATE INDEX IF NOT EXISTS echo_recording_day ON recordings(owner_id,COALESCE(recorded_at,created_at),id)"
        )

        def event(table, event, kind, id_expr, owner_expr, when="", revoke_when="1"):
            name = "echo_" + table + "_" + event.lower().replace(" ", "_")
            db.execute(f"DROP TRIGGER IF EXISTS {name}")
            db.execute(f"""CREATE TRIGGER {name} AFTER {event} ON {table} {when} BEGIN
              INSERT INTO echo_outbox(owner_id,source_kind,source_id,event_kind,event_key,created_at)
              VALUES ({owner_expr},'{kind}',{id_expr},'changed',lower(hex(randomblob(16))),((julianday('now')-2440587.5)*86400.0));
              INSERT INTO echo_changes(owner_id,echo_id,revision,state,created_at) SELECT d.owner_id,d.id,d.current_revision,CASE WHEN EXISTS(SELECT 1 FROM echo_revision_sources used WHERE used.owner_id=d.owner_id AND used.echo_id=d.id AND used.revision=d.current_revision AND used.source_kind='{kind}' AND used.source_id={id_expr} AND used.disposition='included' AND ({revoke_when})) THEN 'revoked' ELSE d.state END,((julianday('now')-2440587.5)*86400.0) FROM echo_days d WHERE owner_id={owner_expr} AND EXISTS(SELECT 1 FROM echo_revision_sources s WHERE s.owner_id=d.owner_id AND s.echo_id=d.id AND s.revision=d.current_revision AND s.disposition='included' AND ({revoke_when}) AND s.source_kind='{kind}' AND s.source_id={id_expr});
              UPDATE echo_revisions SET visibility='revoked' WHERE owner_id={owner_expr} AND ({revoke_when}) AND EXISTS
                (SELECT 1 FROM echo_revision_sources s WHERE s.owner_id=echo_revisions.owner_id AND s.echo_id=echo_revisions.echo_id AND s.revision=echo_revisions.revision AND s.disposition='included' AND s.source_kind='{kind}' AND s.source_id={id_expr});
              UPDATE echo_days SET dirty_at=((julianday('now')-2440587.5)*86400.0),change_seq=change_seq+1,updated_at=((julianday('now')-2440587.5)*86400.0)
                WHERE owner_id={owner_expr} AND EXISTS(SELECT 1 FROM echo_revision_sources s WHERE s.owner_id=echo_days.owner_id AND s.echo_id=echo_days.id AND s.revision=echo_days.current_revision AND s.disposition='included' AND ({revoke_when}) AND s.source_kind='{kind}' AND s.source_id={id_expr});
            END""")

        event("recordings", "INSERT", "recording", "NEW.id", "NEW.owner_id")
        event(
            "recordings",
            "UPDATE",
            "recording",
            "NEW.id",
            "NEW.owner_id",
            "WHEN (NEW.status!='streaming' AND OLD.version IS NOT NEW.version) OR OLD.status IS NOT NEW.status OR OLD.edited_text IS NOT NEW.edited_text OR OLD.mapping_revision IS NOT NEW.mapping_revision OR OLD.assignment_revision IS NOT NEW.assignment_revision OR OLD.context_metadata_revision IS NOT NEW.context_metadata_revision OR OLD.deleted_at IS NOT NEW.deleted_at OR OLD.is_soft_deleted IS NOT NEW.is_soft_deleted OR OLD.title IS NOT NEW.title",
        )
        event("recordings", "DELETE", "recording", "OLD.id", "OLD.owner_id")
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='meeting_outputs'").fetchone():
            event(
                "meeting_outputs",
                "INSERT",
                "recording",
                "NEW.recording_id",
                "NEW.owner_id",
                "WHEN NEW.kind='summary'",
            )
            event(
                "meeting_outputs",
                "UPDATE",
                "recording",
                "NEW.recording_id",
                "NEW.owner_id",
                "WHEN NEW.kind='summary' AND (OLD.revision IS NOT NEW.revision OR OLD.state IS NOT NEW.state)",
            )
        if "folder_id" in {r[1] for r in db.execute("PRAGMA table_info(recordings)")}:
            # Folder classification is metadata unless it moves an input outside scope.
            denied = """EXISTS(SELECT 1 FROM echo_settings cfg,json_each(cfg.scope_json,'$.folder_ids') f WHERE cfg.owner_id=NEW.owner_id)
                AND NOT EXISTS(SELECT 1 FROM echo_settings cfg,json_each(cfg.scope_json,'$.folder_ids') f WHERE cfg.owner_id=NEW.owner_id AND f.value=NEW.folder_id)"""
            event(
                "recordings",
                "UPDATE OF folder_id",
                "recording",
                "NEW.id",
                "NEW.owner_id",
                "WHEN OLD.folder_id IS NOT NEW.folder_id",
                denied,
            )


def install_history_actions(store):
    """Additive migration; preserve the original schema checksum and report bodies."""
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        columns = {r[1] for r in db.execute("PRAGMA table_info(echo_days)")}
        if "deleted_at" not in columns:
            db.execute("ALTER TABLE echo_days ADD COLUMN deleted_at REAL")
        if "read_change_seq" not in columns:
            db.execute(
                "ALTER TABLE echo_days ADD COLUMN read_change_seq INTEGER NOT NULL DEFAULT 0"
            )


def install_card_metadata(store):
    """Extract titles once on write; list reads never open report bodies."""
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        columns = {r[1] for r in db.execute("PRAGMA table_info(echo_revisions)")}
        if "headline" not in columns:
            db.execute("ALTER TABLE echo_revisions ADD COLUMN headline TEXT")
            db.execute(
                "UPDATE echo_revisions SET headline=CASE WHEN json_valid(body_json) THEN json_extract(body_json,'$.headline') END"
            )
        for event in ("INSERT", "UPDATE OF body_json"):
            name = "echo_card_headline_" + event.split()[0].lower()
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS {name} AFTER {event} ON echo_revisions BEGIN
                UPDATE echo_revisions SET headline=CASE WHEN json_valid(NEW.body_json) THEN json_extract(NEW.body_json,'$.headline') END
                WHERE owner_id=NEW.owner_id AND echo_id=NEW.echo_id AND revision=NEW.revision;
            END""")
        db.execute(
            "CREATE INDEX IF NOT EXISTS echo_jobs_card_latest ON echo_jobs(owner_id,echo_id,created_at DESC)"
        )
