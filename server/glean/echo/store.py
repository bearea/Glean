import sqlite3
import time
from contextlib import contextmanager

from .contracts import digest, dump, fail, window
from .migrations import install, install_card_metadata, install_history_actions, install_triggers


class EchoStore:
    def __init__(self, recordings):
        self.recordings = recordings
        self.path = recordings.path
        install(recordings)
        install_history_actions(recordings)
        install_triggers(recordings)
        install_card_metadata(recordings)
        from .tracking import install as install_tracking

        install_tracking(recordings)

    @property
    def zone(self):
        return self.recordings.zone

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=3)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA busy_timeout=3000")
        try:
            with db:
                yield db
        finally:
            db.close()

    def ensure_day(self, db, owner, value):
        start, end = window(value, self.zone)
        now = time.time()
        db.execute(
            "INSERT OR IGNORE INTO echo_days(owner_id,id,local_date,timezone,window_start_utc,window_end_utc,state,updated_at) VALUES (?,?,?,?,?,?,'scheduled',?)",
            (owner, value, value, self.zone.key, start, end, now),
        )
        return dict(
            db.execute(
                "SELECT * FROM echo_days WHERE owner_id=? AND id=?", (owner, value)
            ).fetchone()
        )

    def command(self, db, owner, request_id, route, body, operation):
        if not isinstance(request_id, str) or not 1 <= len(request_id) <= 128:
            fail("request_id_required", 422)
        hashed = digest(body)
        prior = db.execute(
            "SELECT * FROM echo_commands WHERE owner_id=? AND request_id=?", (owner, request_id)
        ).fetchone()
        if prior:
            if prior["body_hash"] != hashed or prior["route"] != route:
                fail("request_id_conflict")
            import json

            return json.loads(prior["response_json"])
        result = operation()
        db.execute(
            "INSERT INTO echo_commands VALUES (?,?,?,?,?,?)",
            (owner, request_id, route, hashed, dump(result), time.time()),
        )
        return result

    def revoke(self, db, owner, kind, source_id, *, invalidate=True):
        if not invalidate:
            return
        now = time.time()
        db.execute(
            """INSERT INTO echo_changes(owner_id,echo_id,revision,state,created_at)
            SELECT d.owner_id,d.id,d.current_revision,
                CASE WHEN EXISTS(SELECT 1 FROM echo_revision_sources s
                    WHERE s.owner_id=d.owner_id AND s.echo_id=d.id AND s.revision=d.current_revision
                    AND s.source_kind=? AND s.source_id=? AND s.disposition='included' AND ?)
                THEN 'revoked' ELSE d.state END,?
            FROM echo_days d WHERE owner_id=? AND EXISTS(SELECT 1 FROM echo_revision_sources s
                WHERE s.owner_id=d.owner_id AND s.echo_id=d.id AND s.revision=d.current_revision
                AND s.source_kind=? AND s.source_id=? AND s.disposition='included')""",
            (kind, source_id, invalidate, now, owner, kind, source_id),
        )
        if invalidate:
            db.execute(
                "UPDATE echo_revisions SET visibility='revoked' WHERE owner_id=? AND EXISTS(SELECT 1 FROM echo_revision_sources s WHERE s.owner_id=echo_revisions.owner_id AND s.echo_id=echo_revisions.echo_id AND s.revision=echo_revisions.revision AND s.disposition='included' AND s.source_kind=? AND s.source_id=?)",
                (owner, kind, source_id),
            )
        db.execute(
            "UPDATE echo_days SET change_seq=change_seq+1,dirty_at=?,updated_at=? WHERE owner_id=? AND EXISTS(SELECT 1 FROM echo_revision_sources s WHERE s.owner_id=echo_days.owner_id AND s.echo_id=echo_days.id AND s.revision=echo_days.current_revision AND s.disposition=? AND s.source_kind=? AND s.source_id=?)",
            (now, now, owner, "included", kind, source_id),
        )
