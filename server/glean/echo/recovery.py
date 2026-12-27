"""Conservative, owner/window-scoped reconciliation; never rewrites a report."""

import hashlib
import sqlite3
import time
from pathlib import Path

from .sources import Sources


def reconcile(database, owner, start, end, *, apply=False, backup=None):
    database = Path(database).resolve()
    db = sqlite3.connect(
        database.as_uri() + "?mode=" + ("rw" if apply else "ro"), uri=True, timeout=10
    )
    db.row_factory = sqlite3.Row
    try:
        if apply:
            assert backup, "fresh backup required"
            destination = Path(backup).resolve()
            assert not destination.exists() and destination != database, "backup must be new"
            with sqlite3.connect(destination) as target:
                db.backup(target)
                assert target.execute("PRAGMA quick_check").fetchone()[0] == "ok"
            destination.chmod(0o600)
        db.execute("BEGIN IMMEDIATE" if apply else "BEGIN")

        def immutable():
            h = hashlib.sha256()
            for table in (
                "echo_revisions",
                "echo_revision_sources",
                "echo_feedback",
                "echo_tracking_events",
            ):
                for row in db.execute(f"SELECT * FROM {table} ORDER BY rowid"):
                    h.update(repr(tuple(row)).encode())
            return h.hexdigest()

        before = immutable()
        sources = Sources(None)
        result = {"restored": [], "preserved": [], "apply": apply}
        days = db.execute(
            "SELECT * FROM echo_days WHERE owner_id=? AND deleted_at IS NULL AND current_revision IS NOT NULL AND dirty_at BETWEEN ? AND ? ORDER BY id",
            (owner, start, end),
        ).fetchall()
        for day in days:
            eid = day["id"]
            reasons = sources.update_reasons(db, owner, eid)
            if db.execute(
                "SELECT 1 FROM echo_jobs WHERE owner_id=? AND echo_id=? AND state IN ('queued','leased','retry_wait')",
                (owner, eid),
            ).fetchone():
                reasons.append("active_job")
            if reasons:
                result["preserved"].append({"day": eid, "reasons": sorted(set(reasons))})
                continue
            false_events = db.execute(
                "SELECT count(*) FROM echo_changes WHERE owner_id=? AND echo_id=? AND revision=? AND created_at BETWEEN ? AND ? AND state=?",
                (owner, eid, day["current_revision"], start, end, day["state"]),
            ).fetchone()[0]
            if not false_events:
                result["preserved"].append({"day": eid, "reasons": ["unattributed_dirty"]})
                continue
            # Sequences remain monotonic. Suppress only false unread signals when
            # all pre-incident changes were already read; genuine unread stays unread.
            read_seq = day["read_change_seq"]
            if read_seq >= day["change_seq"] - false_events:
                read_seq = day["change_seq"]
            result["restored"].append(
                {
                    "day": eid,
                    "revision": day["current_revision"],
                    "false_events": false_events,
                    "read_seq_before": day["read_change_seq"],
                    "read_seq_after": read_seq,
                }
            )
            if apply:
                db.execute(
                    "UPDATE echo_days SET dirty_at=NULL,read_change_seq=? WHERE owner_id=? AND id=? AND current_revision=? AND change_seq=? AND dirty_at=?",
                    (
                        read_seq,
                        owner,
                        eid,
                        day["current_revision"],
                        day["change_seq"],
                        day["dirty_at"],
                    ),
                )
                db.execute(
                    "INSERT INTO echo_changes(owner_id,echo_id,revision,state,created_at) VALUES (?,?,?,?,?)",
                    (owner, eid, day["current_revision"], day["state"], time.time()),
                )
        assert immutable() == before, (
            "immutable reports, sources, feedback and tracking must not change"
        )
        result["immutable_content_preserved"] = True
        if apply:
            db.commit()
        else:
            db.rollback()
        return result
    finally:
        db.close()
