"""Short-transaction commands and privacy-aware account reads."""

import json
import time
import uuid
from datetime import datetime, timedelta
from datetime import time as daytime

from .contracts import cursor, day, digest, dump, fail, local_day, uncursor, window
from .editorial import EDITORIAL_VERSION
from .model_routes import route_key
from .policy import allows, normalize_scope
from .sources import Sources
from .store import EchoStore
from .tracking import TRACKING_VERSION


class EchoService:
    def __init__(self, recordings, settings=None):
        self.store = EchoStore(recordings)
        self.sources = Sources(self.store)
        self.config = settings

    def text(self, en, zh):
        """Localize system-authored prose only. Preserve excerpts and user corrections."""
        return en if getattr(self.config, "output_language", "zh") == "en" else zh

    def settings(self, owner, db=None):
        if db is None:
            with self.store.connect() as connection:
                return self.settings(owner, connection)
        r = db.execute("SELECT * FROM echo_settings WHERE owner_id=?", (owner,)).fetchone()
        if not r:
            return {
                "tracking_enabled": False,
                "enabled": False,
                "timezone": self.store.zone.key,
                "generate_time": "01:30",
                "enabled_from_day": None,
                "include_suggestions": True,
                "auto_late_days": 7,
                "scope": {},
                "settings_version": 1,
            }
        out = dict(r)
        # The checksummed v1 schema only allowed one literal in this column.
        # Keep old rows readable and use the installation clock for all scheduling.
        out["timezone"] = self.store.zone.key
        out["tracking_enabled"] = bool(out["tracking_enabled"])
        out["scope"] = json.loads(out.pop("scope_json"))
        out["enabled"] = bool(out["enabled"])
        out["include_suggestions"] = bool(out["include_suggestions"])
        return out

    def next_due(self, now, clock):
        h, m = map(int, clock.split(":"))
        today = datetime.fromtimestamp(now, self.store.zone).date()
        due = datetime.combine(today, daytime(h, m), self.store.zone)
        if due.timestamp() <= now:
            due += timedelta(days=1)
        return due.timestamp()

    def patch_settings(self, owner, body):
        if body.get("timezone", self.store.zone.key) != self.store.zone.key:
            fail("unsupported_timezone", 422)
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")

            def operation():
                old = self.settings(owner, db)
                if body.get("expected_settings_version") != old["settings_version"]:
                    fail("settings_version_conflict")
                tracking = body.get("tracking_enabled", old.get("tracking_enabled", False))
                if type(tracking) is not bool:
                    fail("invalid_tracking_enabled", 422)
                enabled = body.get("enabled", old["enabled"])
                suggestions = body.get("include_suggestions", old["include_suggestions"])
                late = body.get("auto_late_days", old["auto_late_days"])
                clock = body.get("generate_time", old["generate_time"])
                if type(enabled) is not bool or type(suggestions) is not bool:
                    fail("invalid_settings", 422)
                if self.config is not None and not self.config.echo_enabled:
                    # Keep history, scope controls and opting out available without a model.
                    if (enabled and not old["enabled"]) or (
                        tracking and not old["tracking_enabled"]
                    ):
                        fail("echo_disabled", 503)
                if type(late) is not int or not 0 <= late <= 30:
                    fail("invalid_auto_late_days", 422)
                try:
                    h, m = map(int, clock.split(":"))
                    if clock != f"{h:02}:{m:02}" or not 0 <= h < 24 or not 0 <= m < 60:
                        raise ValueError()
                except Exception:
                    fail("invalid_generate_time", 422)
                before = normalize_scope(old["scope"])
                scope = normalize_scope(body.get("scope", old["scope"]))
                if (enabled, suggestions, late, clock, scope, tracking) == (
                    old["enabled"],
                    old["include_suggestions"],
                    old["auto_late_days"],
                    old["generate_time"],
                    before,
                    old.get("tracking_enabled", False),
                ):
                    return old
                now = time.time()
                start = (
                    local_day(now, self.store.zone)
                    if enabled and not old["enabled"]
                    else old["enabled_from_day"]
                )
                due = (old.get("next_due_at") or self.next_due(now, clock)) if enabled else None
                if enabled and (not old["enabled"] or clock != old["generate_time"]):
                    due = self.next_due(now, clock)
                db.execute(
                    """INSERT INTO echo_settings(owner_id,enabled,generate_time,enabled_from_day,include_suggestions,auto_late_days,scope_json,settings_version,updated_at,next_due_at) VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT(owner_id) DO UPDATE SET enabled=excluded.enabled,generate_time=excluded.generate_time,enabled_from_day=excluded.enabled_from_day,include_suggestions=excluded.include_suggestions,auto_late_days=excluded.auto_late_days,scope_json=excluded.scope_json,settings_version=excluded.settings_version,updated_at=excluded.updated_at,next_due_at=excluded.next_due_at""",
                    (
                        owner,
                        int(enabled),
                        clock,
                        start,
                        int(suggestions),
                        late,
                        dump(scope),
                        old["settings_version"] + 1,
                        now,
                        due,
                    ),
                )
                db.execute(
                    "UPDATE echo_settings SET tracking_enabled=? WHERE owner_id=?",
                    (int(tracking), owner),
                )
                if tracking and not old.get("tracking_enabled"):
                    from .tracking import bootstrap

                    bootstrap(self, db, owner)
                # Closing automatic work never cancels a user-requested generation.
                if not enabled and old["enabled"]:
                    db.execute(
                        "UPDATE echo_jobs SET state='cancelled',lease_token=NULL,lease_until=NULL,updated_at=? WHERE owner_id=? AND state IN ('queued','leased','retry_wait') AND COALESCE(json_extract(checkpoint_json,'$.manual'),0)=0",
                        (now, owner),
                    )
                if scope != before:
                    self.apply_scope_change(db, owner, before, scope, now)
                return self.settings(owner, db)

            return self.store.command(
                db, owner, body.get("request_id"), "settings", body, operation
            )

    def apply_scope_change(self, db, owner, before, after, now):
        affected = set()
        revoked = set()
        # Registry membership finds newly included inputs, including days without a revision.
        for r in db.execute(
            "SELECT * FROM echo_source_registry WHERE owner_id=? AND deleted=0 AND excluded=0",
            (owner,),
        ):
            binding = json.loads(r["current_binding_json"])
            if r["ready_state"] == "ready" and allows(
                before, r["source_kind"], r["source_id"], binding
            ) != allows(after, r["source_kind"], r["source_id"], binding):
                affected.add(r["ingestion_day"])
        # Published snapshots also cover imported/historical reports whose source day differs.
        for r in db.execute(
            "SELECT s.* FROM echo_revision_sources s JOIN echo_days d ON d.owner_id=s.owner_id AND d.id=s.echo_id WHERE s.owner_id=? AND d.deleted_at IS NULL",
            (owner,),
        ):
            binding = json.loads(r["binding_json"])
            was = allows(before, r["source_kind"], r["source_id"], binding)
            allowed = allows(after, r["source_kind"], r["source_id"], binding)
            if was != allowed and r["disposition"] == "included":
                affected.add(r["echo_id"])
            if r["disposition"] == "included" and was and not allowed:
                revoked.add((r["echo_id"], r["revision"]))
        for eid, revision in revoked:
            changed = db.execute(
                "UPDATE echo_revisions SET visibility='revoked' WHERE owner_id=? AND echo_id=? AND revision=? AND visibility='visible'",
                (owner, eid, revision),
            ).rowcount
            if changed:
                db.execute(
                    "INSERT INTO echo_changes(owner_id,echo_id,revision,state,created_at) VALUES (?,?,?,'revoked',?)",
                    (owner, eid, revision, now),
                )
        for eid in affected:
            db.execute(
                "UPDATE echo_days SET change_seq=change_seq+1,dirty_at=?,updated_at=? WHERE owner_id=? AND id=? AND deleted_at IS NULL",
                (now, now, owner, eid),
            )
            db.execute(
                "UPDATE echo_jobs SET state='cancelled',lease_token=NULL,lease_until=NULL,updated_at=? WHERE owner_id=? AND echo_id=? AND state IN ('queued','leased','retry_wait')",
                (now, owner, eid),
            )

    def feedback_version(self, db, owner, eid):
        return db.execute(
            "SELECT COALESCE(max(feedback_version),0) FROM echo_feedback WHERE owner_id=? AND echo_id=?",
            (owner, eid),
        ).fetchone()[0]

    def inputs(self, db, owner, eid):
        self.sources.sync_missing_day(db, owner, eid)
        settings = self.settings(owner, db)
        sources = self.sources.snapshot(db, owner, eid, settings)
        data = {
            "owner": owner,
            "day": eid,
            "window": window(eid, self.store.zone),
            "sources": [
                (
                    s["source_kind"],
                    s["source_id"],
                    s["source_stamp"],
                    s["registry_version"],
                    s["disposition"],
                )
                for s in sources
            ],
            "include_suggestions": settings["include_suggestions"],
            "feedback_version": self.feedback_version(db, owner, eid),
            "policy": EDITORIAL_VERSION,
            "tracking_policy": TRACKING_VERSION,
            "model": route_key(self.config),
        }
        if getattr(self.config, "output_language", "zh") == "en":
            data["output_language"] = "en"
        return digest(data), sources, settings

    def queue(self, owner, eid, body, manual=True):
        day(eid)
        if day(eid) > datetime.now(self.store.zone).date():
            fail("future_date", 422)
        self.sources.sync_owner(owner, eid, eid)
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")

            def operation():
                return self.enqueue(db, owner, eid, body.get("expected_revision"), manual)

            return self.store.command(
                db, owner, body.get("request_id"), "refresh:" + eid, body, operation
            )

    def enqueue(self, db, owner, eid, expected=None, manual=False):
        if self.config is not None and not self.config.echo_enabled:
            fail("echo_disabled", 503)
        prior_day = db.execute(
            "SELECT deleted_at FROM echo_days WHERE owner_id=? AND id=?", (owner, eid)
        ).fetchone()
        if prior_day and prior_day["deleted_at"] is not None:
            if manual:
                fail("echo_deleted", 410)
            return {"id": eid, "state": "deleted"}
        settings = self.settings(owner, db)
        if not manual and (
            not settings["enabled"]
            or not settings["enabled_from_day"]
            or eid < settings["enabled_from_day"]
        ):
            return {"id": eid, "state": "disabled"}
        existing = self.store.ensure_day(db, owner, eid)
        if existing["deleted_at"] is not None:
            if manual:
                fail("echo_deleted", 410)
            return {"id": eid, "state": "deleted"}
        hashed, sources, settings = self.inputs(db, owner, eid)
        d = dict(
            db.execute("SELECT * FROM echo_days WHERE owner_id=? AND id=?", (owner, eid)).fetchone()
        )
        if expected is not None and expected != (d["current_revision"] or 0):
            fail("revision_conflict")
        current = db.execute(
            "SELECT * FROM echo_revisions WHERE owner_id=? AND echo_id=? AND revision=?",
            (owner, eid, d["current_revision"]),
        ).fetchone()
        if (
            current
            and current["input_hash"] == hashed
            and current["visibility"] == "visible"
            and not d["dirty_at"]
            and not (
                json.loads(current["coverage_json"]).get("budget_deferred")
                or json.loads(current["coverage_json"]).get("failed")
                or json.loads(current["coverage_json"]).get("chunks_failed")
                or any(
                    r
                    in {
                        "synthesis_validation_failed",
                        "synthesis_budget_exhausted",
                        "synthesis_items_omitted",
                    }
                    for r in json.loads(current["coverage_json"]).get("reason_codes", [])
                )
            )
        ):
            return {"id": eid, "unchanged": True, "state": d["state"]}
        prior = db.execute(
            "SELECT * FROM echo_jobs WHERE owner_id=? AND echo_id=? AND state IN ('queued','leased','retry_wait')",
            (owner, eid),
        ).fetchone()
        if prior and prior["input_hash"] == hashed:
            return {"id": eid, "job_id": prior["id"], "state": prior["state"], "reused": True}
        if prior:
            db.execute(
                "UPDATE echo_jobs SET state='superseded' WHERE owner_id=? AND id=?",
                (owner, prior["id"]),
            )
        # An explicit retry is a new generation, never mutates a completed attempt.
        epoch = db.execute(
            "SELECT count(*) FROM echo_jobs WHERE owner_id=? AND echo_id=? AND input_hash=?",
            (owner, eid, hashed),
        ).fetchone()[0]
        jid = uuid.uuid4().hex
        now = time.time()
        key = digest([hashed, epoch])
        db.execute(
            "INSERT INTO echo_jobs(owner_id,id,echo_id,generation_key,input_hash,expected_change_seq,stage,state,next_run_at,checkpoint_json,created_at,updated_at) VALUES (?,?,?,?,?,?,'enumerate','queued',?,?,?,?)",
            (
                owner,
                jid,
                eid,
                key,
                hashed,
                d["change_seq"],
                now,
                dump(
                    {
                        "manual": manual,
                        "settings_version": settings["settings_version"],
                        "outbox_highwater": db.execute(
                            "SELECT COALESCE(max(id),0) FROM echo_outbox WHERE owner_id=?", (owner,)
                        ).fetchone()[0],
                    }
                ),
                now,
                now,
            ),
        )
        db.execute(
            "UPDATE echo_days SET state=CASE WHEN current_revision IS NULL THEN 'queued' ELSE state END,updated_at=? WHERE owner_id=? AND id=?",
            (now, owner, eid),
        )
        return {"id": eid, "job_id": jid, "state": "queued", "reused": False}

    def detail(self, owner, eid, db=None):
        day(eid)
        if db is None:
            with self.store.connect() as connection:
                return self.detail(owner, eid, connection)
        row = db.execute(
            "SELECT * FROM echo_days WHERE owner_id=? AND id=?", (owner, eid)
        ).fetchone()
        if not row:
            return {
                "id": eid,
                "local_date": eid,
                "timezone": self.store.zone.key,
                "state": "not_generated",
                "body": None,
                "coverage": None,
                "current_revision": None,
                "read_revision": 0,
                "has_update": False,
                "job": None,
            }
        d = dict(row)
        if d["deleted_at"] is not None:
            fail("echo_deleted", 410)
        r = db.execute(
            "SELECT * FROM echo_revisions WHERE owner_id=? AND echo_id=? AND revision=?",
            (owner, eid, d["current_revision"]),
        ).fetchone()
        body = None
        coverage = None
        safe = bool(
            r and r["visibility"] == "visible" and self.sources.safe(db, owner, eid, r["revision"])
        )
        if r:
            coverage = json.loads(r["coverage_json"])
            if safe:
                body = json.loads(r["body_json"])
            else:
                d["state"] = "invalidated"
        feedbacks = db.execute(
            "SELECT * FROM echo_feedback WHERE owner_id=? AND echo_id=? ORDER BY feedback_version",
            (owner, eid),
        ).fetchall()
        if body:
            overlay = {f["evidence_key"]: dict(f) for f in feedbacks}
            result = []
            for i in body["items"]:
                f = overlay.get(i.get("evidence_key", ""))
                if f and f["action"] in {"hide", "ignore"}:
                    continue
                if f and f["action"] == "correct":
                    i = i | {"text": json.loads(f["corrected_json"]), "corrected": True}
                result.append(i)
            body["items"] = result
            # Overview is source-derived extractive text, feedback must not leave contradicted prose.
            if feedbacks:
                body["overview"] = self.text(
                    "Corrections applied. The items below reflect your edits.",
                    "已应用你的纠错，请以以下条目为准。",
                )
        job = db.execute(
            "SELECT id,state,stage,attempts,progress_json,last_error_code,next_run_at FROM echo_jobs WHERE owner_id=? AND echo_id=? ORDER BY created_at DESC LIMIT 1",
            (owner, eid),
        ).fetchone()
        if job:
            job = dict(job)
            job["job_id"] = job["id"]
            job["progress"] = json.loads(job.pop("progress_json"))
        tracking_job = db.execute(
            "SELECT id,state,stage,attempts,progress_json,last_error_code,next_run_at FROM echo_tracking_jobs WHERE owner_id=? AND echo_id=? AND revision=?",
            (owner, eid, d["current_revision"]),
        ).fetchone()
        if tracking_job:
            tracking_job = dict(tracking_job)
            tracking_job["progress"] = json.loads(tracking_job.pop("progress_json"))
        d["tracking_job"] = tracking_job
        d.update(
            unread=(d["current_revision"] or 0) > d["read_revision"]
            or d["change_seq"] > d["read_change_seq"],
            body=body,
            coverage=coverage,
            job=job,
            feedback_version=self.feedback_version(db, owner, eid),
            has_update=bool(d["dirty_at"]),
            etag=digest(
                [
                    owner,
                    eid,
                    d["current_revision"],
                    safe,
                    d["change_seq"],
                    d["read_revision"],
                    d["read_change_seq"],
                    len(feedbacks),
                    job,
                    tracking_job,
                ]
            ),
            next_action="refresh" if d["dirty_at"] else None,
        )
        from .tracking import public_events

        d["follow_ups"] = public_events(self, db, owner, eid) if safe else []
        d["has_follow_up"] = any(event["origin_day"] == eid for event in d["follow_ups"])
        d["etag"] = digest([d["etag"], [event["id"] for event in d["follow_ups"]]])
        return d

    def calendar_index(self, owner):
        # One indexed metadata query for the entire account history. Never assemble
        # detail/source/feedback data or read a revision's body_json here.
        with self.store.connect() as db:
            rows = db.execute(
                """SELECT d.local_date,d.state,d.current_revision,d.read_revision,d.dirty_at,d.change_seq,d.read_change_seq
                FROM echo_days d JOIN echo_revisions r
                  ON r.owner_id=d.owner_id AND r.echo_id=d.id AND r.revision=d.current_revision
                WHERE d.owner_id=? AND d.deleted_at IS NULL AND d.current_revision>0 AND d.state NOT IN ('empty','invalidated')
                  AND r.visibility='visible'
                ORDER BY d.local_date DESC""",
                (owner,),
            ).fetchall()
        items = [
            {
                "local_date": r["local_date"],
                "state": r["state"],
                "current_revision": r["current_revision"],
                "has_echo": True,
                "unread": r["current_revision"] > r["read_revision"]
                or r["change_seq"] > r["read_change_seq"],
                "has_update": bool(r["dirty_at"]),
            }
            for r in rows
        ]
        return {"items": items, "complete": True, "etag": digest(items)}

    def list_days(self, owner, c=None, limit=20, on_or_before=None, read_state="all", order="date"):
        limit = max(1, min(limit, 50))
        after = uncursor(owner, c)
        if read_state not in {"all", "unread", "read"} or order not in {"date", "updated"}:
            fail("invalid_list_filter", 422)
        if on_or_before is not None:
            day(on_or_before)
            if c:
                fail("conflicting_date_cursor", 422)
        where = "owner_id=? AND deleted_at IS NULL AND state!='empty'"
        args = [owner]
        unread = "(COALESCE(current_revision,0)>read_revision OR change_seq>read_change_seq)"
        if read_state != "all":
            where += " AND " + ("" if read_state == "unread" else "NOT ") + unread
        if on_or_before:
            where += " AND local_date<=?"
            args.append(on_or_before)
        if order == "updated":
            if after:
                if (
                    not isinstance(after, dict)
                    or after.get("filter") != read_state
                    or not isinstance(after.get("at"), (int, float))
                    or not isinstance(after.get("id"), str)
                ):
                    fail("invalid_cursor", 400)
                where += " AND (updated_at<? OR (updated_at=? AND id<?))"
                args.extend([after["at"], after["at"], after["id"]])
            sort = "updated_at DESC,id DESC"
        else:
            if after:
                if not isinstance(after, str):
                    fail("invalid_cursor", 400)
                where += " AND local_date<?"
                args.append(after)
            sort = "local_date DESC"
        with self.store.connect() as db:
            db.execute("BEGIN")
            rows = db.execute(
                "SELECT id,updated_at FROM echo_days WHERE "
                + where
                + " ORDER BY "
                + sort
                + " LIMIT ?",
                (*args, limit + 1),
            ).fetchall()
            items = []
            # Project card metadata only. Source mutations synchronously revoke
            # published revisions through the existing database triggers.
            ids = [row["id"] for row in rows[:limit]]
            cards = {}
            if ids:
                projected = db.execute(
                    """SELECT d.id,d.local_date,d.state,d.current_revision,d.read_revision,
                    d.read_change_seq,d.change_seq,d.dirty_at,d.updated_at,r.visibility,
                    CASE WHEN r.visibility='visible' THEN r.headline END AS headline,
                    CASE WHEN json_valid(r.coverage_json) THEN r.coverage_json END AS coverage_json
                    FROM echo_days d LEFT JOIN echo_revisions r ON r.owner_id=d.owner_id
                    AND r.echo_id=d.id AND r.revision=d.current_revision
                    WHERE d.owner_id=? AND d.id IN ("""
                    + ",".join("?" for _ in ids)
                    + ")",
                    (owner, *ids),
                ).fetchall()
                cards = {r["id"]: dict(r) for r in projected}
                jobs = db.execute(
                    "SELECT echo_id,id AS job_id,state,stage FROM echo_jobs j WHERE owner_id=? AND echo_id IN ("
                    + ",".join("?" for _ in ids)
                    + ") AND id=(SELECT id FROM echo_jobs latest WHERE latest.owner_id=j.owner_id AND latest.echo_id=j.echo_id ORDER BY created_at DESC LIMIT 1)",
                    (owner, *ids),
                ).fetchall()
                job_map = {
                    r["echo_id"]: {k: r[k] for k in ("job_id", "state", "stage")} for r in jobs
                }
                flags = db.execute(
                    """SELECT DISTINCT e.origin_day FROM echo_tracking_events e
                    JOIN echo_days n ON n.owner_id=e.owner_id AND n.id=e.new_day AND n.deleted_at IS NULL
                    JOIN echo_revisions nr ON nr.owner_id=e.owner_id AND nr.echo_id=e.new_day AND nr.revision=e.new_revision AND nr.visibility='visible'
                    JOIN echo_tracking t ON t.owner_id=e.owner_id AND t.id=e.tracking_id
                    JOIN echo_revisions tr ON tr.owner_id=t.owner_id AND tr.echo_id=t.echo_id AND tr.revision=t.revision AND tr.visibility='visible'
                    WHERE e.owner_id=? AND e.origin_day IN ("""
                    + ",".join("?" for _ in ids)
                    + ") AND e.dismissed_at IS NULL",
                    (owner, *ids),
                ).fetchall()
                follow_up_ids = {r[0] for r in flags}
            for row in rows[:limit]:
                d = cards[row["id"]]
                visibility = d.pop("visibility")
                if d["current_revision"] and visibility != "visible":
                    d["state"] = "invalidated"
                d["coverage"] = json.loads(d.pop("coverage_json") or "null")
                d["unread"] = (d["current_revision"] or 0) > d["read_revision"] or d[
                    "change_seq"
                ] > d["read_change_seq"]
                d["has_update"] = bool(d["dirty_at"]) or (
                    (d["current_revision"] or 0) > 1
                    and (d["current_revision"] or 0) > d["read_revision"]
                )
                d["next_action"] = "refresh" if d["dirty_at"] else None
                d["job"] = job_map.get(d["id"])
                d["has_follow_up"] = visibility == "visible" and d["id"] in follow_up_ids
                items.append(d)
            key = (
                (
                    {
                        "at": rows[limit - 1]["updated_at"],
                        "id": rows[limit - 1]["id"],
                        "filter": read_state,
                    }
                    if order == "updated"
                    else rows[limit - 1]["id"]
                )
                if len(rows) > limit
                else None
            )
            return {"items": items, "next_cursor": cursor(owner, key) if key is not None else None}

    def mark_unread(self, owner, eid, body):
        day(eid)
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")

            def operation():
                d = self.detail(owner, eid, db)
                if not d["body"]:
                    fail("echo_not_readable", 409)
                db.execute(
                    "UPDATE echo_days SET read_revision=0,read_change_seq=0 WHERE owner_id=? AND id=?",
                    (owner, eid),
                )
                return {"read_revision": 0, "read_change_seq": 0, "unread": True}

            return self.store.command(
                db, owner, body.get("request_id"), "unread:" + eid, body, operation
            )

    def feedback(self, owner, eid, body):
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")

            def operation():
                d = self.detail(owner, eid, db)
                if not d["body"] or d["current_revision"] != body.get("expected_revision"):
                    fail("revision_conflict")
                item = next(
                    (i for i in d["body"]["items"] if i["item_id"] == body.get("item_id")), None
                )
                # Restore may target a previously hidden item from the immutable published body.
                if not item:
                    raw = db.execute(
                        "SELECT body_json FROM echo_revisions WHERE owner_id=? AND echo_id=? AND revision=?",
                        (owner, eid, d["current_revision"]),
                    ).fetchone()
                    item = (
                        next(
                            (
                                i
                                for i in json.loads(raw[0])["items"]
                                if i["item_id"] == body.get("item_id")
                            ),
                            None,
                        )
                        if raw
                        else None
                    )
                if not item:
                    fail("item_not_found", 404)
                action = body.get("action")
                correct = body.get("corrected_value")
                if (
                    action not in {"correct", "hide", "ignore", "restore"}
                    or action == "correct"
                    and (not isinstance(correct, str) or not 1 <= len(correct) <= 2000)
                ):
                    fail("invalid_feedback", 422)
                version = d["feedback_version"] + 1
                db.execute(
                    "INSERT INTO echo_feedback VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (
                        owner,
                        uuid.uuid4().hex,
                        eid,
                        d["current_revision"],
                        item["item_id"],
                        item["evidence_key"],
                        action,
                        dump(correct),
                        version,
                        time.time(),
                    ),
                )
                db.execute(
                    "UPDATE echo_days SET change_seq=change_seq+1,dirty_at=?,updated_at=? WHERE owner_id=? AND id=?",
                    (time.time(), time.time(), owner, eid),
                )
                return self.detail(owner, eid, db)

            return self.store.command(
                db, owner, body.get("request_id"), "feedback:" + eid, body, operation
            )

    def history_action(self, owner, body, trash=False):
        ids = body.get("ids")
        if trash:
            if not isinstance(ids, list) or not ids or any(not isinstance(eid, str) for eid in ids):
                fail("invalid_echo_ids", 422)
            ids = list(dict.fromkeys(ids))
            for eid in ids:
                day(eid)
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")

            def operation():
                if not trash:
                    count = db.execute(
                        "UPDATE echo_days SET read_revision=COALESCE(current_revision,0),read_change_seq=change_seq WHERE owner_id=? AND deleted_at IS NULL AND state!='empty'",
                        (owner,),
                    ).rowcount
                    return {"count": count}
                now = time.time()
                removed = []
                for start in range(0, len(ids), 400):
                    batch = ids[start : start + 400]
                    marks = ",".join("?" for _ in batch)
                    existing = [
                        r[0]
                        for r in db.execute(
                            f"SELECT id FROM echo_days WHERE owner_id=? AND deleted_at IS NULL AND id IN ({marks})",
                            (owner, *batch),
                        )
                    ]
                    db.execute(
                        f"UPDATE echo_days SET deleted_at=?,change_seq=change_seq+1,updated_at=? WHERE owner_id=? AND deleted_at IS NULL AND id IN ({marks})",
                        (now, now, owner, *batch),
                    )
                    db.execute(
                        f"UPDATE echo_jobs SET state='cancelled',lease_token=NULL,lease_until=NULL,updated_at=? WHERE owner_id=? AND echo_id IN ({marks}) AND state IN ('queued','leased','retry_wait')",
                        (now, owner, *batch),
                    )
                    for eid in existing:
                        db.execute(
                            "INSERT INTO echo_changes(owner_id,echo_id,revision,state,created_at) SELECT owner_id,id,current_revision,'deleted',? FROM echo_days WHERE owner_id=? AND id=?",
                            (now, owner, eid),
                        )
                    removed.extend(existing)
                return {"ids": removed, "count": len(removed)}

            return self.store.command(
                db, owner, body.get("request_id"), "trash" if trash else "read-all", body, operation
            )
