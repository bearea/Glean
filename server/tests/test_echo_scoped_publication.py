"""Real publication races with an offline provider; no sleeps or model calls."""

import asyncio
import hashlib
import time
import uuid

import pytest
from test_echo_core import doc, provider

from glean.echo.contracts import local_day, window
from glean.echo.worker import Worker


def insert_document(echo, day, *, sync):
    sid = uuid.uuid4().hex
    text = "另一日独立资料，已确认测试范围。"
    stamp = window(day)[0] + 3600
    with echo.store.connect() as db:
        db.execute(
            "INSERT INTO imported_documents(owner_id,id,title,ingested_at,created_request_id) VALUES ('a',?,'合成新增文稿',?,?)",
            (sid, stamp, sid),
        )
        db.execute(
            "INSERT INTO imported_document_revisions VALUES ('a',?,1,?,?,'text/plain',?)",
            (sid, text, hashlib.sha256(text.encode()).hexdigest(), time.time()),
        )
        db.execute(
            "INSERT INTO echo_outbox(owner_id,source_kind,source_id,event_kind,event_key,created_at) VALUES ('a','document',?,'changed',?,?)",
            (sid, sid, time.time()),
        )
        if sync:
            echo.sources.sync_one(db, "a", "document", sid)
    return sid


def run_race(echo, mutation):
    source = doc(echo)
    day = local_day(time.time())
    echo.queue("a", day, {"request_id": "scoped-race"})
    worker = Worker(echo, provider)
    original = worker.pipeline.checkpoint
    changed = []

    def checkpoint(job, stage, progress):
        original(job, stage, progress)
        if stage == "publishing" and not changed:
            mutation(source, day)
            changed.append(True)

    worker.pipeline.checkpoint = checkpoint
    asyncio.run(worker.once())
    assert changed
    return echo.detail("a", day)


@pytest.mark.parametrize("sync", [False, True])
def test_other_date_import_does_not_supersede_generation(echo, sync):
    result = run_race(echo, lambda source, day: insert_document(echo, "2020-01-01", sync=sync))
    assert result["job"]["state"] == "succeeded"
    assert result["body"]["items"] and result["current_revision"] == 1
    assert result["coverage"]["registered"] == 1  # Other date remains outside input scope.


@pytest.mark.parametrize("sync", [False, True])
def test_same_day_new_input_still_supersedes(echo, sync):
    result = run_race(echo, lambda source, day: insert_document(echo, day, sync=sync))
    assert result["job"]["state"] == "superseded" and result["body"] is None


@pytest.mark.parametrize("mutation", ["edit", "delete", "move_date"])
def test_actual_dependency_change_before_outbox_consumption_blocks_publication(echo, mutation):
    def change(source, day):
        with echo.store.connect() as db:
            if mutation == "edit":
                db.execute(
                    "UPDATE imported_document_revisions SET content='新的正文，原有说法已不成立。',content_hash='changed' WHERE document_id=?",
                    (source["id"],),
                )
            elif mutation == "delete":
                db.execute(
                    "UPDATE imported_documents SET deleted_at=? WHERE id=?",
                    (time.time(), source["id"]),
                )
            else:
                db.execute(
                    "UPDATE imported_documents SET ingested_at=? WHERE id=?",
                    (window("2020-01-01")[0], source["id"]),
                )

    result = run_race(echo, change)
    assert result["job"]["state"] == "superseded" and result["body"] is None


def test_backfilled_import_membership_is_checked_before_outbox_consumption(echo):
    def incoming(source, day):
        sid = uuid.uuid4().hex
        created = window(day)[0] + 3600
        with echo.store.connect() as db:
            # Import ownership uses created_at; recorded_at can be the later ASR
            # processing time. A COALESCE(recorded_at,created_at) scan misses it.
            db.execute(
                "INSERT INTO recordings(id,client_id,title,owner_id,created_at,recorded_at,status,source_type) VALUES (?,?,'合成补录音频','a',?,?,'created','audio_import')",
                (sid, sid, created, created + 86400),
            )

    result = run_race(echo, incoming)
    assert result["job"]["state"] == "superseded" and result["body"] is None


def test_followup_activity_does_not_supersede_verified_body(echo):
    def followup(source, day):
        with echo.store.connect() as db:
            db.execute(
                "UPDATE echo_days SET change_seq=change_seq+1 WHERE owner_id='a' AND id=?", (day,)
            )

    result = run_race(echo, followup)
    assert result["job"]["state"] == "succeeded" and result["body"]["items"]
