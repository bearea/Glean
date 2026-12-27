import asyncio
import json
import time

import pytest
from fastapi.testclient import TestClient
from test_knowledge_chat import attach_vendor_two, login, seed, setup
from test_meeting_intelligence import SUMMARY, TITLE, prepare

from glean.core.config import Settings
from glean.generation_state import source_revision
from glean.meeting_intelligence import Intelligence


def seed_both(store, rid):
    row = store.get(rid)
    source = json.dumps(source_revision(row))
    with store.connect() as db:
        for kind, result in [("title", TITLE), ("summary", SUMMARY)]:
            db.execute(
                "INSERT INTO meeting_outputs(recording_id,owner_id,kind,state,source_version,result,revision,published_source) VALUES (?,?,?,?,?,?,?,?)",
                (
                    rid,
                    row["owner_id"],
                    kind,
                    "ready",
                    row["version"],
                    json.dumps(result),
                    1,
                    source,
                ),
            )


@pytest.mark.asyncio
async def test_atomic_semantic_idempotency_partial_failure_retry_only_needed(tmp_path):
    store, row = prepare(tmp_path)
    rid = row["id"]
    calls = {"title": 0, "summary": 0}
    fail = True
    release = asyncio.Event()

    async def provider(settings, kind, source, *, messages):
        product = "title" if "标题与摘要" in messages[0]["content"] else "summary"
        calls[product] += 1
        await release.wait()
        if product == "summary" and fail:
            raise RuntimeError("synthetic failure")
        yield json.dumps(TITLE if product == "title" else SUMMARY)

    engine = Intelligence(store, Settings(llm_provider="openai"), provider)
    seed_both(store, rid)
    assert engine.fields(rid)["ai_update"]["state"] == "current"
    for kind in calls:
        assert not engine.schedule(store.get(rid), kind, force=True, only_if_needed=True)
    with store.connect() as db:
        db.execute("UPDATE recordings SET mapping_revision=1 WHERE id=?", (rid,))
    raw = store.get(rid)["latest_result"]
    for kind in calls:
        assert engine.schedule(store.get(rid), kind, force=True, only_if_needed=True)
    queued = engine.fields(rid)
    ids = {key: value["job"]["operation_id"] for key, value in queued["ai_products"].items()}
    assert (
        queued["ai_update"]["state"] == "updating"
        and len(queued["ai_update"]["running_products"]) == 2
    )
    for kind in calls:
        assert not engine.schedule(store.get(rid), kind, force=True, only_if_needed=True)
    assert {
        key: value["job"]["operation_id"]
        for key, value in engine.fields(rid)["ai_products"].items()
    } == ids
    release.set()
    await asyncio.gather(*list(engine.tasks))
    partial = engine.fields(rid)
    assert (
        partial["ai_update"]["state"] == "failed"
        and partial["ai_update"]["pending_products"] == ["minutes_map"]
        and partial["ai_products"]["title_summary"]["state"] == "current"
    )
    # Repeated request after completion must recheck freshness under the write lock.
    fail = False
    assert not engine.schedule(row, "title", force=True, only_if_needed=True)
    assert engine.schedule(row, "summary", force=True, only_if_needed=True)
    await asyncio.gather(*list(engine.tasks))
    done = engine.fields(rid)
    assert (
        done["ai_update"]["state"] == "current"
        and not done["ai_update"]["update_required"]
        and calls == {"title": 1, "summary": 2}
    )
    for kind in calls:
        assert not engine.schedule(row, kind, force=True, only_if_needed=True)
    assert store.get(rid)["latest_result"] == raw


@pytest.mark.asyncio
async def test_change_during_two_jobs_stays_pending_without_automatic_rerun(tmp_path):
    store, row = prepare(tmp_path)
    rid = row["id"]
    release = asyncio.Event()
    calls = []

    async def provider(settings, kind, source, *, messages):
        title = "标题与摘要" in messages[0]["content"]
        calls.append(title)
        await release.wait()
        yield json.dumps(TITLE if title else SUMMARY)

    engine = Intelligence(store, Settings(llm_provider="openai"), provider)
    seed_both(store, rid)
    with store.connect() as db:
        db.execute("UPDATE recordings SET mapping_revision=1 WHERE id=?", (rid,))
    for kind in ["title", "summary"]:
        engine.schedule(store.get(rid), kind, force=True, only_if_needed=True)
    with store.connect() as db:
        db.execute(
            "UPDATE recordings SET context_metadata_revision=context_metadata_revision+1 WHERE id=?",
            (rid,),
        )
    release.set()
    await asyncio.gather(*list(engine.tasks))
    after = engine.fields(rid)
    assert (
        after["ai_update"]["state"] == "update_required"
        and len(after["ai_update"]["pending_products"]) == 2
        and len(calls) == 2
    )
    assert all(
        p["published"]["source"]["context_metadata_revision"] == row["context_metadata_revision"]
        for p in after["ai_products"].values()
    )
    assert not engine.tasks


def test_single_update_all_http_owner_guards_and_no_duplicate_completed_jobs(tmp_path, monkeypatch):
    async def reply(messages):
        title = "标题与摘要" in messages[0]["content"]
        value = (
            {**TITLE, "summary_blocks": [{"speaker_ids": ["2"], "text": "预算9万元。"}]}
            if title
            else SUMMARY
        )
        yield json.dumps(value, ensure_ascii=False)

    store, auth, app, calls = setup(tmp_path, monkeypatch, reply=reply)
    with TestClient(app) as c:
        h, uid = login(c)
        other, _ = login(c, "bob")
        rid = seed(store, uid, "合成预算9万元。")
        attach_vendor_two(store, rid)
        url = "/api/asr/recordings/" + rid
        assert c.post(url + "/update-all", headers=other).status_code == 404
        created = store.create("not-final", "合成未完成录音", uid)["id"]
        assert (
            c.post("/api/asr/recordings/" + created + "/update-all", headers=h).json()["error"][
                "code"
            ]
            == "final_required"
        )
        assert (
            c.patch(
                url + "/speakers/2",
                json={"display_name": "王工", "expected_mapping_revision": 0},
                headers=h,
            ).status_code
            == 200
            and calls == []
        )
        first = c.post(url + "/update-all", headers=h)
        assert first.status_code == 202 and "ai_update" in first.json()
        for _ in range(100):
            result = c.get(url + "/summary", headers=h).json()
            if not result["ai_update"]["running_products"]:
                break
            time.sleep(0.01)
        assert result["ai_update"]["state"] == "current", result
        before = len(calls)
        second = c.post(url + "/update-all", headers=h)
        assert (
            second.status_code == 200
            and second.json()["ai_update"]["state"] == "current"
            and len(calls) == before == 2
        )
        assert all(
            p["published"]["source"] == p["current_source"] for p in result["ai_products"].values()
        )


@pytest.mark.asyncio
async def test_atomic_enqueue_rolls_back_both_products_on_second_failure(tmp_path):
    import sqlite3

    store, row = prepare(tmp_path)
    engine = Intelligence(store, Settings(llm_provider="openai"))
    rid = row["id"]
    before = engine.fields(rid)["ai_state_revision"]
    with store.connect() as db:
        db.execute(
            "CREATE TRIGGER synthetic_second_failure BEFORE INSERT ON meeting_outputs WHEN NEW.kind='summary' BEGIN SELECT RAISE(ABORT,'synthetic enqueue failure'); END"
        )
    with pytest.raises(sqlite3.IntegrityError):
        engine.schedule_many(row, ["title", "summary"], force=True, only_if_needed=True)
    with store.connect() as db:
        assert (
            db.execute(
                "SELECT count(*) FROM meeting_outputs WHERE recording_id=?", (rid,)
            ).fetchone()[0]
            == 0
        )
    assert not engine.tasks and engine.fields(rid)["ai_state_revision"] == before


@pytest.mark.asyncio
async def test_two_product_capture_blocks_interleaved_source_writer(tmp_path):
    import threading
    from contextlib import contextmanager

    store, row = prepare(tmp_path)
    rid = row["id"]
    original = store.connect
    started = threading.Event()
    done = threading.Event()
    threads = []

    async def provider(settings, kind, source, *, messages):
        yield json.dumps(TITLE if "标题与摘要" in messages[0]["content"] else SUMMARY)

    engine = Intelligence(store, Settings(llm_provider="openai"), provider)

    def writer():
        started.set()
        with original() as db:
            db.execute("UPDATE recordings SET mapping_revision=99 WHERE id=?", (rid,))
        done.set()

    @contextmanager
    def connection():
        with original() as db:

            def trace(statement):
                if (
                    statement.startswith("SELECT * FROM meeting_outputs")
                    and "'summary'" in statement
                    and not threads
                ):
                    thread = threading.Thread(target=writer)
                    threads.append(thread)
                    thread.start()
                    assert started.wait(1)
                    assert not done.wait(0.02)

            db.set_trace_callback(trace)
            yield db

    store.connect = connection
    result = engine.schedule_many(row, ["title", "summary"], force=True, only_if_needed=True)
    assert result == {"title": True, "summary": True}
    await asyncio.to_thread(threads[0].join)
    assert done.is_set()
    await asyncio.gather(*list(engine.tasks))
    value = engine.fields(rid)
    captured = [p["job"]["captured_source"] for p in value["ai_products"].values()]
    assert captured[0] == captured[1] and captured[0]["mapping_revision"] == 0
    assert value["ai_update"]["state"] == "update_required" and all(
        p["current_source"]["mapping_revision"] == 99 for p in value["ai_products"].values()
    )
