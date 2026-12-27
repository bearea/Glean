import asyncio
import time
from datetime import datetime, timedelta

from test_echo_core import doc, provider

from glean.echo.contracts import ZONE, local_day
from glean.echo.scheduler import Scheduler
from glean.echo.worker import Worker


def save(echo, **values):
    return echo.patch_settings(
        "a",
        {
            "request_id": str(time.time_ns()),
            "expected_settings_version": echo.settings("a")["settings_version"],
            **values,
        },
    )


def report(echo):
    d = doc(echo)
    eid = local_day(time.time())
    echo.queue("a", eid, {"request_id": str(time.time_ns())})
    assert asyncio.run(Worker(echo, provider).once())
    return d, echo.detail("a", eid)


def test_first_enable_and_time_save_preserve_report_and_input_hash(echo):
    _, d = report(echo)
    eid = d["id"]
    with echo.store.connect() as db:
        before = echo.inputs(db, "a", eid)[0]
    s = save(
        echo,
        enabled=True,
        scope={
            "source_kinds": ["recording", "document"],
            "folder_ids": [],
            "excluded_source_ids": [],
        },
    )
    assert s["enabled_from_day"] == eid
    save(echo, generate_time="06:00")
    after = echo.detail("a", eid)
    for key in ["body", "state", "dirty_at", "change_seq", "current_revision", "has_update"]:
        assert after[key] == d[key]
    with echo.store.connect() as db:
        assert echo.inputs(db, "a", eid)[0] == before
    version = echo.settings("a")["settings_version"]
    same = save(
        echo,
        scope={
            "source_kinds": ["recording", "document", "document"],
            "folder_ids": [],
            "excluded_source_ids": [],
        },
    )
    assert same["settings_version"] == version


def test_execution_time_does_not_cancel_or_fence_manual_generation(echo):
    doc(echo)
    eid = local_day(time.time())
    job = echo.queue("a", eid, {"request_id": "manual"})
    worker = Worker(echo, provider)
    claimed = worker.claim()
    save(echo, enabled=True)
    save(echo, generate_time="08:00")
    save(echo, enabled=False)
    with echo.store.connect() as db:
        assert (
            db.execute("SELECT state FROM echo_jobs WHERE id=?", (job["job_id"],)).fetchone()[0]
            == "leased"
        )
    asyncio.run(worker.pipeline.run(claimed))
    assert echo.detail("a", eid)["body"]


def test_policy_changes_apply_on_next_generation_without_hiding_old_report(echo):
    _, d = report(echo)
    save(echo, include_suggestions=False)
    after = echo.detail("a", d["id"])
    assert after["body"] == d["body"] and after["dirty_at"] == d["dirty_at"]
    queued = echo.queue("a", d["id"], {"request_id": "policy-update"})
    assert queued.get("job_id")


def test_narrowing_only_revokes_reports_using_removed_sources(echo):
    source, d = report(echo)
    eid = d["id"]
    # An unrelated owner/report must remain visible.
    doc(echo, "b")
    echo.queue("b", eid, {"request_id": "other"})
    asyncio.run(Worker(echo, provider).once())
    save(echo, scope={"source_kinds": ["recording"]})
    assert echo.detail("a", eid)["body"] is None
    assert echo.detail("b", eid)["body"]
    assert echo.detail("a", eid)["dirty_at"]
    # Widening doesn't revive withdrawn prose without generation.
    save(echo, scope={})
    assert echo.detail("a", eid)["body"] is None


def test_unrelated_scope_change_preserves_report_and_pending_manual_work(echo):
    _, d = report(echo)
    save(echo, scope={"excluded_source_ids": ["not-in-this-report"]})
    after = echo.detail("a", d["id"])
    assert after["body"] == d["body"] and after["change_seq"] == d["change_seq"]


def test_scope_expansion_marks_only_available_source_days_without_revocation(echo):
    save(echo, scope={"source_kinds": ["document"]})
    _, d = report(echo)
    save(echo, scope={})
    after = echo.detail("a", d["id"])
    assert (
        after["body"] == d["body"] and after["dirty_at"] == d["dirty_at"]
    )  # no recordings on this day


def test_initial_enable_never_backfills_late_history(echo):
    _, d = report(echo)
    local_day(time.time())
    old = (datetime.now(ZONE).date() - timedelta(days=1)).isoformat()
    with echo.store.connect() as db:
        echo.store.ensure_day(db, "a", old)
        db.execute(
            "UPDATE echo_days SET dirty_at=?,change_seq=1 WHERE owner_id=? AND id=?",
            (time.time() - 300, "a", old),
        )
    save(echo, enabled=True)
    Scheduler(echo).scan(time.time())
    with echo.store.connect() as db:
        assert not db.execute(
            "SELECT 1 FROM echo_jobs WHERE owner_id=? AND echo_id=?", ("a", old)
        ).fetchone()
        assert echo.enqueue(db, "a", old, manual=False)["state"] == "disabled"
    # History still supports explicit manual commands.
    assert echo.queue("a", old, {"request_id": "old-manual"}).get("job_id")


def test_actual_expansion_keeps_old_body_and_marks_only_affected_day(echo):
    doc(echo)
    second = doc(echo, text="项目评审已经确认，负责人仍需要补充清单。")
    save(echo, scope={"excluded_source_ids": [second["id"]]})
    eid = local_day(time.time())
    echo.queue("a", eid, {"request_id": "limited"})
    assert asyncio.run(Worker(echo, provider).once())
    before = echo.detail("a", eid)
    save(echo, scope={})
    after = echo.detail("a", eid)
    assert (
        after["body"] == before["body"]
        and after["dirty_at"] is not None
        and after["change_seq"] == before["change_seq"] + 1
    )


def test_narrowing_does_not_revoke_other_days_in_same_account(echo):
    first, d = report(echo)
    eid = d["id"]
    second = doc(echo, text="昨天已经确认实施边界，仍需要安排评审。")
    yesterday = (datetime.now(ZONE).date() - timedelta(days=1)).isoformat()
    from glean.echo.contracts import window

    with echo.store.connect() as db:
        db.execute(
            "UPDATE imported_documents SET ingested_at=? WHERE owner_id=? AND id=?",
            (window(yesterday)[0] + 60, "a", second["id"]),
        )
    echo.queue("a", yesterday, {"request_id": "yesterday"})
    assert asyncio.run(Worker(echo, provider).once())
    before = echo.detail("a", yesterday)
    save(echo, scope={"excluded_source_ids": [first["id"]]})
    assert echo.detail("a", eid)["body"] is None
    after = echo.detail("a", yesterday)
    assert (
        after["body"] == before["body"]
        and after["change_seq"] == before["change_seq"]
        and after["dirty_at"] == before["dirty_at"]
    )


def test_disabling_only_cancels_automatic_work(echo):
    save(echo, enabled=True)
    doc(echo)
    eid = local_day(time.time())
    with echo.store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        result = echo.enqueue(db, "a", eid, manual=False)
    save(echo, enabled=False)
    with echo.store.connect() as db:
        assert (
            db.execute("SELECT state FROM echo_jobs WHERE id=?", (result["job_id"],)).fetchone()[0]
            == "cancelled"
        )


def test_preserved_versions_do_not_collide_after_restoring_current_pointer(echo):
    _, d = report(echo)
    eid = d["id"]
    save(echo, include_suggestions=False)
    echo.queue("a", eid, {"request_id": "second"})
    assert asyncio.run(Worker(echo, provider).once())
    assert echo.detail("a", eid)["current_revision"] == 2
    with echo.store.connect() as db:
        db.execute(
            "UPDATE echo_days SET current_revision=1,dirty_at=?,change_seq=change_seq+1 WHERE owner_id=? AND id=?",
            (time.time(), "a", eid),
        )
    echo.queue("a", eid, {"request_id": "after-restore"})
    assert asyncio.run(Worker(echo, provider).once())
    assert echo.detail("a", eid)["current_revision"] == 3
    with echo.store.connect() as db:
        assert (
            db.execute(
                "SELECT count(*) FROM echo_revisions WHERE owner_id=? AND echo_id=?", ("a", eid)
            ).fetchone()[0]
            == 3
        )
