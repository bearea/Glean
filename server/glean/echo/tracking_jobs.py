"""Revision-bound follow-up queue. Never writes a report body or generation status."""

import asyncio
import json
import time

from . import tracking
from .contracts import digest, dump
from .model_routes import route_key
from .pipeline import LeaseLost, Pipeline
from .worker import Worker


def enqueue(service, db, owner, eid, revision, body, now):
    if not service.settings(owner, db).get("tracking_enabled"):
        return
    payload = dump({"body": tracking.compact_echo(body), "policy": tracking.FOLLOWUP_VERSION})
    db.execute(
        "INSERT OR IGNORE INTO echo_tracking_jobs(owner_id,id,echo_id,revision,next_run_at,payload_json,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?)",
        (owner, digest([owner, eid, revision, "tracking"]), eid, revision, now, payload, now, now),
    )


class TrackingPipeline(Pipeline):
    job_table = "echo_tracking_jobs"

    def fence(self, db, job):
        row = super().fence(db, job)
        report = db.execute(
            "SELECT d.current_revision,r.visibility FROM echo_days d JOIN echo_revisions r ON r.owner_id=d.owner_id AND r.echo_id=d.id AND r.revision=? WHERE d.owner_id=? AND d.id=?",
            (job["revision"], job["owner_id"], job["echo_id"]),
        ).fetchone()
        if (
            not report
            or report["current_revision"] != job["revision"]
            or report["visibility"] != "visible"
            or not self.service.sources.safe(db, job["owner_id"], job["echo_id"], job["revision"])
        ):
            raise LeaseLost()
        return row

    async def json_call(self, job, prompt, payload):
        key = digest([route_key(self.service.config), prompt, payload])
        with self.store.connect() as db:
            self.fence(db, job)
            cached = db.execute(
                "SELECT result_json FROM echo_tracking_call_cache WHERE owner_id=? AND job_id=? AND call_key=?",
                (job["owner_id"], job["id"], key),
            ).fetchone()
        if cached:
            return json.loads(cached[0])
        result = await super().json_call(job, prompt, payload)
        tracking.validate_updates(result, payload)
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self.fence(db, job)
            db.execute(
                "INSERT OR IGNORE INTO echo_tracking_call_cache VALUES (?,?,?,?)",
                (job["owner_id"], job["id"], key, dump(result)),
            )
            count = db.execute(
                "SELECT count(*) FROM echo_tracking_call_cache WHERE owner_id=? AND job_id=?",
                (job["owner_id"], job["id"]),
            ).fetchone()[0]
            db.execute(
                "UPDATE echo_tracking_jobs SET progress_json=?,updated_at=? WHERE owner_id=? AND id=?",
                (
                    dump({"calls_completed": count, "revision": job["revision"]}),
                    time.time(),
                    job["owner_id"],
                    job["id"],
                ),
            )
        return result

    async def run(self, job):
        with self.store.connect() as db:
            self.fence(db, job)
        with self.store.connect() as db:
            report = self.service.detail(job["owner_id"], job["echo_id"], db)
        body = tracking.compact_echo(report["body"])
        body_hash = digest(body)
        self.checkpoint(job, "tracking", {"revision": job["revision"]})
        # Independent bounded attempt. A stalled follow-up can never occupy the
        # body worker; timeout/invalid output retries only this durable queue.
        updates, checked = await asyncio.wait_for(tracking.analyze(self, job, body=body), 600)
        if self.tracking_diagnostics.get("invalid_updates"):
            raise ValueError("invalid_tracking_output")
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self.fence(db, job)
            latest = self.service.detail(job["owner_id"], job["echo_id"], db)
            if digest(tracking.compact_echo(latest["body"])) != body_hash:
                raise tracking.TrackingConflict("tracking_report_changed")
            tracking.publish(
                self.service,
                db,
                job["owner_id"],
                job["echo_id"],
                job["revision"],
                body,
                updates,
                checked,
                time.time(),
            )
            db.execute(
                "UPDATE echo_tracking_jobs SET state='succeeded',stage='published',last_error_code=NULL,progress_json=?,updated_at=? WHERE owner_id=? AND id=?",
                (dump(self.tracking_diagnostics), time.time(), job["owner_id"], job["id"]),
            )


class TrackingWorker(Worker):
    job_table = "echo_tracking_jobs"

    def __init__(self, service, provider=None):
        super().__init__(service, provider)
        self.pipeline = TrackingPipeline(service, **({"provider": provider} if provider else {}))
