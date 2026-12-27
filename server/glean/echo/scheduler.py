"""Persistent due dates, bounded seven-day recovery and late-source debouncing."""

import time
from datetime import datetime, timedelta


class Scheduler:
    def __init__(self, service):
        self.service = service
        self.store = service.store

    def scan(self, now=None, batch=100):
        now = time.time() if now is None else now
        self.service.sources.outbox(limit=100)
        count = 0
        with self.store.connect() as db:
            owners = [
                r[0]
                for r in db.execute(
                    "SELECT owner_id FROM echo_settings WHERE enabled=1 AND next_due_at<=? ORDER BY next_due_at,owner_id LIMIT ?",
                    (now, batch),
                )
            ]
        for owner in owners:
            s = self.service.settings(owner)
            if not s["enabled"] or s["next_due_at"] > now:
                continue
            first = datetime.fromtimestamp(s["next_due_at"], self.store.zone).date() - timedelta(
                days=1
            )
            yesterday = datetime.fromtimestamp(now, self.store.zone).date() - timedelta(days=1)
            first = max(first, yesterday - timedelta(days=6))
            while first <= yesterday:
                value = first.isoformat()
                if value >= s["enabled_from_day"]:
                    self.service.sources.sync_owner(owner, value, value)
                    with self.store.connect() as db:
                        db.execute("BEGIN IMMEDIATE")
                        current = self.service.settings(owner, db)
                        if current["enabled"]:
                            self.service.enqueue(db, owner, value, manual=False)
                            count += 1
                first += timedelta(days=1)
            with self.store.connect() as db:
                db.execute(
                    "UPDATE echo_settings SET next_due_at=? WHERE owner_id=? AND settings_version=?",
                    (self.service.next_due(now, s["generate_time"]), owner, s["settings_version"]),
                )
        # Limited late updates: no active job, debounce, nearest seven days, <=3 supplements.
        with self.store.connect() as db:
            dirty = [
                dict(r)
                for r in db.execute(
                    "SELECT d.* FROM echo_days d JOIN echo_settings s ON s.owner_id=d.owner_id WHERE d.deleted_at IS NULL AND s.enabled=1 AND s.enabled_from_day IS NOT NULL AND d.local_date>=s.enabled_from_day AND d.dirty_at<=? ORDER BY d.dirty_at LIMIT ?",
                    (now - 120, batch),
                )
            ]
        for d in dirty:
            self.service.sources.sync_owner(d["owner_id"], d["local_date"], d["local_date"])
            with self.store.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                s = self.service.settings(d["owner_id"], db)
                age = (
                    datetime.fromtimestamp(now, self.store.zone).date()
                    - datetime.fromisoformat(d["local_date"]).date()
                ).days
                if (
                    not s["enabled"]
                    or not s["enabled_from_day"]
                    or d["local_date"] < s["enabled_from_day"]
                    or not 0 < age <= s["auto_late_days"]
                ):
                    continue
                versions = db.execute(
                    "SELECT count(*) FROM echo_revisions WHERE owner_id=? AND echo_id=?",
                    (d["owner_id"], d["id"]),
                ).fetchone()[0]
                if versions >= 4:
                    continue
                self.service.enqueue(db, d["owner_id"], d["id"], manual=False)
                count += 1
        return {"queued": count, "due_owners": len(owners)}
