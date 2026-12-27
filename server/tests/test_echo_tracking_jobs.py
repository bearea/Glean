import asyncio
import time

from test_echo_core import doc, provider

from glean.echo.contracts import local_day
from glean.echo.tracking_jobs import TrackingWorker
from glean.echo.worker import Worker


def prepared(echo):
    with echo.store.connect() as db:
        db.execute(
            "INSERT INTO echo_settings(owner_id,tracking_enabled,updated_at) VALUES ('a',1,0)"
        )
    doc(echo)
    eid = local_day(time.time())
    echo.queue("a", eid, {"request_id": "split"})
    assert asyncio.run(Worker(echo, provider).once())
    return eid, echo.detail("a", eid)


def test_tracking_failure_retries_three_times_without_touching_body(echo, monkeypatch):
    calls = []

    async def broken(*args, **kwargs):
        calls.append(1)
        raise ValueError("invalid_tracking_output")

    monkeypatch.setattr("glean.echo.tracking.analyze", broken)
    eid, before = prepared(echo)
    assert calls == [] and before["tracking_job"]["state"] == "queued"
    worker = TrackingWorker(echo, provider)
    for attempt in range(3):
        assert asyncio.run(worker.once())
        after = echo.detail("a", eid)
        assert after["body"] == before["body"] and after["state"] == before["state"]
        assert (
            after["current_revision"] == before["current_revision"]
            and after["job"] == before["job"]
        )
        assert after["tracking_job"]["state"] == ("failed" if attempt == 2 else "retry_wait")
        with echo.store.connect() as db:
            db.execute("UPDATE echo_tracking_jobs SET next_run_at=0")
    assert len(calls) == 3 and not asyncio.run(worker.once())


def test_tracking_success_does_not_create_body_revision(echo):
    eid, before = prepared(echo)
    assert asyncio.run(TrackingWorker(echo, provider).once())
    after = echo.detail("a", eid)
    assert after["tracking_job"]["state"] == "succeeded"
    assert (
        after["body"] == before["body"] and after["current_revision"] == before["current_revision"]
    )


def test_replaced_revision_supersedes_only_tracking_job(echo):
    eid, before = prepared(echo)
    with echo.store.connect() as db:
        db.execute("UPDATE echo_revisions SET visibility='revoked'")
    assert asyncio.run(TrackingWorker(echo, provider).once())
    with echo.store.connect() as db:
        assert db.execute("SELECT state FROM echo_tracking_jobs").fetchone()[0] == "superseded"
        assert db.execute("SELECT state FROM echo_jobs").fetchone()[0] == "succeeded"


def test_slow_tracking_does_not_block_another_body(echo, monkeypatch):
    eid, before = prepared(echo)

    async def scenario():
        entered = asyncio.Event()
        release = asyncio.Event()

        async def slow(pipeline, *args, **kwargs):
            entered.set()
            await release.wait()
            pipeline.tracking_diagnostics = {}
            return [], []

        monkeypatch.setattr("glean.echo.tracking.analyze", slow)
        task = asyncio.create_task(TrackingWorker(echo, provider).once())
        await entered.wait()
        doc(echo, text="第二份资料仍需要确认部署计划。")
        echo.queue("a", eid, {"request_id": "second"})
        assert await Worker(echo, provider).once()
        assert echo.detail("a", eid)["current_revision"] == 2
        release.set()
        await task

    asyncio.run(scenario())
    assert echo.detail("a", eid)["job"]["state"] == "succeeded"


def test_followup_call_checkpoint_survives_worker_restart(echo):
    eid, before = prepared(echo)
    calls = []

    async def matching(*args, **kwargs):
        calls.append(1)
        yield '{"updates":[]}'

    from glean.echo.tracking import MATCH_PROMPT

    worker = TrackingWorker(echo, matching)
    job = worker.claim()
    assert asyncio.run(
        worker.pipeline.json_call(job, MATCH_PROMPT, {"old_items": [], "today_echo": {"items": []}})
    ) == {"updates": []}
    with echo.store.connect() as db:
        db.execute("UPDATE echo_tracking_jobs SET lease_until=0")
    restarted = TrackingWorker(echo, matching)
    new_job = restarted.claim()
    assert asyncio.run(
        restarted.pipeline.json_call(
            new_job, MATCH_PROMPT, {"old_items": [], "today_echo": {"items": []}}
        )
    ) == {"updates": []}
    assert len(calls) == 1
