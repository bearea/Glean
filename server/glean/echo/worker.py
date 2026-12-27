import asyncio
import secrets
import time

import httpx

from .pipeline import LeaseLost, Pipeline
from .tracking import TrackingConflict


class Worker:
    job_table = "echo_jobs"

    def __init__(self, service, provider=None):
        self.service = service
        self.store = service.store
        self.pipeline = Pipeline(service, **({"provider": provider} if provider else {}))
        self.stopping = False

    def claim(self, now=None):
        now = time.time() if now is None else now
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            r = db.execute(
                f"SELECT * FROM {self.job_table} WHERE ((state IN ('queued','retry_wait') AND next_run_at<=?) OR (state='leased' AND lease_until<=?)) ORDER BY next_run_at,created_at LIMIT 1",
                (now, now),
            ).fetchone()
            if not r:
                return None
            token = secrets.token_hex(24)
            db.execute(
                f"UPDATE {self.job_table} SET state='leased',lease_token=?,lease_until=?,attempts=attempts+1,updated_at=? WHERE owner_id=? AND id=?",
                (token, now + 120, now, r["owner_id"], r["id"]),
            )
            return dict(
                db.execute(
                    f"SELECT * FROM {self.job_table} WHERE owner_id=? AND id=?",
                    (r["owner_id"], r["id"]),
                ).fetchone()
            )

    def heartbeat(self, job):
        with self.store.connect() as db:
            return bool(
                db.execute(
                    f"UPDATE {self.job_table} SET lease_until=?,updated_at=? WHERE owner_id=? AND id=? AND lease_token=? AND state='leased' AND lease_until>?",
                    (
                        time.time() + 120,
                        time.time(),
                        job["owner_id"],
                        job["id"],
                        job["lease_token"],
                        time.time(),
                    ),
                ).rowcount
            )

    async def renew(self, job):
        while True:
            await asyncio.sleep(30)
            if not self.heartbeat(job):
                return

    async def once(self):
        self.service.sources.outbox()
        job = self.claim()
        if not job:
            return False
        renewal = asyncio.create_task(self.renew(job))
        try:
            await self.pipeline.run(job)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            with self.store.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                try:
                    Pipeline.fence(self.pipeline, db, job)
                except LeaseLost:
                    return True
                if isinstance(exc, LeaseLost):
                    state = "superseded"
                    code = "source_changed"
                    delay = 0
                else:
                    status = getattr(exc, "status", getattr(exc, "status_code", None))
                    transient = isinstance(
                        exc, (TimeoutError, ConnectionError, httpx.TransportError, TrackingConflict)
                    ) or status in {429, 500, 502, 503, 504}
                    state = (
                        "retry_wait"
                        if (transient or self.job_table == "echo_tracking_jobs")
                        and job["attempts"] < (3 if self.job_table == "echo_tracking_jobs" else 4)
                        else "failed"
                    )
                    code = (
                        "tracking_input_changed"
                        if isinstance(exc, TrackingConflict)
                        else "temporary_provider_failure"
                        if transient
                        else "generation_validation_or_configuration"
                    )
                    delay = [60, 300, 1200][min(job["attempts"] - 1, 2)]
                db.execute(
                    f"UPDATE {self.job_table} SET state=?,last_error_code=?,next_run_at=?,updated_at=? WHERE owner_id=? AND id=?",
                    (state, code, time.time() + delay, time.time(), job["owner_id"], job["id"]),
                )
                if state == "failed" and self.job_table == "echo_jobs":
                    db.execute(
                        "UPDATE echo_days SET state=CASE WHEN current_revision IS NULL THEN 'failed' ELSE state END,updated_at=? WHERE owner_id=? AND id=?",
                        (time.time(), job["owner_id"], job["echo_id"]),
                    )
        finally:
            renewal.cancel()
            await asyncio.gather(renewal, return_exceptions=True)
        return True
