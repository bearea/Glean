import asyncio
import json

import pytest
from fastapi.testclient import TestClient
from report_input_helpers import parse_report
from test_knowledge_chat import attach_vendor_two, login, seed, setup
from test_meeting_intelligence import SUMMARY, TITLE, prepare

from glean.core.config import Settings
from glean.meeting_intelligence import Intelligence


def minutes(p):
    return p["ai_products"]["minutes_map"]


def seed_published(store, rid, source):
    with store.connect() as db:
        db.execute(
            "INSERT INTO meeting_outputs(recording_id,owner_id,kind,state,source_version,result,revision,published_source) VALUES (?,?,?,?,?,?,?,?)",
            (
                rid,
                "owner",
                "summary",
                "ready",
                source["asr_version"],
                json.dumps(SUMMARY),
                1,
                json.dumps(source),
            ),
        )


@pytest.mark.asyncio
async def test_queued_running_refresh_duplicate_publish_and_midflight_edits(tmp_path):
    from glean.generation_state import source_revision

    store, row = prepare(tmp_path)
    entered = asyncio.Event()
    release = asyncio.Event()
    calls = []

    async def provider(settings, kind, source, *, messages):
        calls.append(parse_report(source))
        entered.set()
        await release.wait()
        yield json.dumps(SUMMARY)

    engine = Intelligence(store, Settings(llm_provider="openai"), provider)
    rid = row["id"]
    seed_published(store, rid, source_revision(store.get(rid)))
    initial = engine.fields(rid)
    assert minutes(initial)["state"] == "current"
    with store.connect() as db:
        db.execute("UPDATE recordings SET mapping_revision=mapping_revision+1 WHERE id=?", (rid,))
    stale = engine.fields(rid)
    assert stale["minutes_update_required"] and minutes(stale)["stale_reasons"] == [
        "mapping_revision_changed"
    ]
    assert stale["ai_state_revision"] > initial["ai_state_revision"]
    assert engine.schedule(store.get(rid), "summary", force=True)
    queued = engine.fields(rid)
    op = minutes(queued)["job"]["operation_id"]
    assert minutes(queued)["job"]["state"] == "queued"
    assert (
        minutes(queued)["job"]["captured_source"]["mapping_revision"] == 1
        and minutes(queued)["published"]["source"]["mapping_revision"] == 0
    )
    assert (
        queued["minutes"] == initial["minutes"]
        and queued["minutes_version"] == 1
        and queued["ai_state_revision"] > stale["ai_state_revision"]
    )
    assert not engine.schedule(store.get(rid), "summary", force=True)
    await entered.wait()
    running = engine.fields(rid)
    assert (
        minutes(running)["state"] == "generating" and minutes(running)["job"]["operation_id"] == op
    )
    # Browser reload/another DB connection sees persisted running with old published content.
    with store.connect() as db:
        raw = dict(
            db.execute(
                "SELECT * FROM meeting_outputs WHERE recording_id=? AND kind=?", (rid, "summary")
            ).fetchone()
        )
    assert (
        raw["state"] == "generating"
        and json.loads(raw["captured_source"])["mapping_revision"] == 1
        and json.loads(raw["published_source"])["mapping_revision"] == 0
    )
    assert engine.fields(rid)["ai_state_revision"] == running["ai_state_revision"]
    # Change source while work is paused; captured source remains frozen.
    with store.connect() as db:
        db.execute(
            "UPDATE recordings SET edited_text='用户修订预算9万元',mapping_revision=2,context_metadata_revision=context_metadata_revision+1 WHERE id=?",
            (rid,),
        )
    release.set()
    await asyncio.gather(*list(engine.tasks))
    done = engine.fields(rid)
    prod = minutes(done)
    assert (
        prod["job"]["state"] == "ready"
        and prod["state"] == "stale"
        and done["minutes_update_required"]
        and done["minutes_version"] == 2
    )
    assert (
        prod["published"]["source"] == prod["job"]["captured_source"]
        and prod["published"]["source"]["mapping_revision"] == 1
    )
    assert set(prod["stale_reasons"]) == {
        "mapping_revision_changed",
        "context_metadata_revision_changed",
        "edited_text_revision_changed",
    }
    assert done["ai_state_revision"] > running["ai_state_revision"]
    assert engine.schedule(store.get(rid), "summary", force=True)
    await asyncio.gather(*list(engine.tasks))
    latest = engine.fields(rid)
    assert (
        minutes(latest)["state"] == "current"
        and not latest["minutes_update_required"]
        and latest["minutes_version"] == 3
        and len(calls) == 2
    )
    assert calls[1]["edited_text"] == "用户修订预算9万元"
    assert latest["ai_state_revision"] > done["ai_state_revision"]


@pytest.mark.asyncio
async def test_failure_keeps_published_retry_and_independent_title_summary(tmp_path):
    from glean.generation_state import source_revision

    store, row = prepare(tmp_path)
    fail = True

    async def provider(settings, kind, source, *, messages):
        if fail:
            raise RuntimeError("synthetic provider error")
        yield json.dumps(TITLE if "标题与摘要" in messages[0]["content"] else SUMMARY)

    engine = Intelligence(store, Settings(llm_provider="openai"), provider)
    rid = row["id"]
    seed_published(store, rid, source_revision(store.get(rid)))
    with store.connect() as db:
        db.execute(
            "INSERT INTO meeting_outputs(recording_id,owner_id,kind,state,source_version,result,revision,published_source) VALUES (?,?,?,?,?,?,?,?)",
            (
                rid,
                "owner",
                "title",
                "ready",
                1,
                json.dumps(TITLE),
                1,
                json.dumps(source_revision(store.get(rid))),
            ),
        )
        db.execute("UPDATE recordings SET mapping_revision=1 WHERE id=?", (rid,))
    old = engine.fields(rid)
    assert engine.schedule(store.get(rid), "summary", force=True)
    await asyncio.gather(*list(engine.tasks))
    failed = engine.fields(rid)
    assert (
        minutes(failed)["state"] == "failed"
        and minutes(failed)["published"] == minutes(old)["published"]
        and failed["minutes"] == old["minutes"]
    )
    assert minutes(failed)["job"]["finished_at"] is not None
    fail = False
    assert engine.schedule(store.get(rid), "summary", force=True)
    await asyncio.gather(*list(engine.tasks))
    current = engine.fields(rid)
    assert not current["minutes_update_required"] and minutes(current)["state"] == "current"
    assert (
        current["ai_products"]["title_summary"]["state"] == "stale"
        and current["ai_products"]["title_summary"]["update_required"]
    )
    assert current["summary"] == TITLE["summary"] and current["summary_status"] == "ready"


def test_generation_get_is_canonical_and_draft_idempotency(tmp_path, monkeypatch):
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        h, uid = login(c)
        rid = seed(store, uid, "合成纪要")
        attach_vendor_two(store, rid)
        url = "/api/asr/recordings/" + rid
        first = c.get(url + "/summary", headers=h).json()
        detail = c.get(url, headers=h).json()
        assert (
            first["ai_products"] == detail["ai_products"]
            and first["ai_state_revision"] == detail["ai_state_revision"]
        )
        assert "minutes_update_required" in first and first["chat_ready"] == detail["chat_ready"]
        edit = c.patch(url, json={"edited_text": "用户修订文本"}, headers=h).json()
        assert (
            edit["ai_products"]["minutes_map"]["current_source"]["edited_text_revision"] == 1
            and edit["minutes_update_required"]
        )
        repeat = c.patch(url, json={"edited_text": "用户修订文本"}, headers=h).json()
        assert repeat["ai_products"]["minutes_map"]["current_source"]["edited_text_revision"] == 1
        assert (
            c.get(url + "/summary", headers=h).json()["ai_state_revision"]
            >= edit["ai_state_revision"]
        )
        assert calls == []


def test_one_read_snapshot_prevents_new_revision_with_old_body(tmp_path):
    from contextlib import contextmanager

    from glean.generation_state import source_revision

    store, row = prepare(tmp_path)
    engine = Intelligence(store, Settings(llm_provider="openai"))
    rid = row["id"]
    seed_published(store, rid, source_revision(row))
    original = store.connect
    interleaved = []

    @contextmanager
    def connection():
        with original() as db:

            def trace(statement):
                if statement.startswith("SELECT * FROM recordings WHERE id=") and not interleaved:
                    interleaved.append(True)
                    with original() as other:
                        fresh = json.loads(json.dumps(SUMMARY))
                        fresh["minutes"]["sections"][0]["content"] = "新发布的合成预算内容"
                        other.execute(
                            "UPDATE meeting_outputs SET result=?,revision=2 WHERE recording_id=? AND kind='summary'",
                            (json.dumps(fresh), rid),
                        )

            db.set_trace_callback(trace)
            yield db

    store.connect = connection
    before = engine.fields(rid)
    after = engine.fields(rid)
    assert interleaved and before["minutes_version"] == 1 and after["minutes_version"] == 2
    assert before["ai_state_revision"] < after["ai_state_revision"]
    assert before["minutes"]["sections"][0]["content"] != after["minutes"]["sections"][0]["content"]


@pytest.mark.asyncio
async def test_capture_is_queue_time_not_provider_start_time(tmp_path):
    store, row = prepare(tmp_path)
    seen = []

    async def provider(settings, kind, source, *, messages):
        seen.append(parse_report(source))
        yield json.dumps(SUMMARY)

    engine = Intelligence(store, Settings(llm_provider="openai"), provider)
    rid = row["id"]
    assert engine.schedule(row, "summary")
    captured = minutes(engine.fields(rid))["job"]["captured_source"]
    with store.connect() as db:
        db.execute("UPDATE recordings SET mapping_revision=7 WHERE id=?", (rid,))
    await asyncio.gather(*list(engine.tasks))
    value = engine.fields(rid)
    assert (
        "speaker_mapping_revision" not in seen[0]
        and minutes(value)["published"]["source"] == captured
        and captured["mapping_revision"] == 0
    )
    assert minutes(value)["state"] == "stale" and value["minutes_update_required"]


def test_outer_stale_record_cannot_override_canonical_chat_participants_or_turns(
    tmp_path, monkeypatch
):
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        h, uid = login(c)
        rid = seed(store, uid, "合成纪要")
        attach_vendor_two(store, rid)
        with store.connect() as db:
            db.execute(
                "UPDATE recordings SET speaker_mapping=?,mapping_revision=1 WHERE id=?",
                (json.dumps({"2": "王工"}), rid),
            )
        real_get = store.get

        def stale_get(key, owner_id=None):
            value = real_get(key, owner_id)
            if key == rid and value:
                value.update(
                    status="disconnected",
                    speaker_mapping="{}",
                    mapping_revision=0,
                    latest_result={"is_final": False, "utterances": []},
                )
            return value

        monkeypatch.setattr(store, "get", stale_get)
        canonical = c.get("/api/asr/recordings/" + rid + "/summary", headers=h).json()
        detail = c.get("/api/asr/recordings/" + rid, headers=h).json()
        speakers = c.get("/api/asr/recordings/" + rid + "/speakers", headers=h).json()
        assert (
            detail["chat_ready"] is True
            and canonical["chat_ready"] is True
            and detail["status"] == "completed"
        )
        assert detail["latest_result"]["is_final"] and len(speakers["utterances"]) == 2
        assert (
            detail["participants"]
            == canonical["participants"]
            == speakers["participants"]
            == [{"speaker_id": "2", "display_name": "王工"}]
        )
        assert (
            detail["ai_state_revision"]
            == speakers["ai_state_revision"]
            == canonical["ai_state_revision"]
        )


def test_large_transcript_is_decoded_once_per_metadata_read(tmp_path, monkeypatch):
    store, row = prepare(tmp_path)
    rid = row["id"]
    source = {
        "text": "正文" * 4000,
        "utterances": [
            {
                "text": "正文",
                "speaker_id": str(i % 4),
                "start_ms": i * 100,
                "end_ms": i * 100 + 100,
                "words": [],
            }
            for i in range(550)
        ],
        "is_final": True,
        "version": 1,
    }
    source["raw_result"] = {"padding": "x" * 700000}
    with store.connect() as db:
        db.execute("UPDATE recordings SET latest_result=? WHERE id=?", (json.dumps(source), rid))
    engine = Intelligence(store, Settings())
    original = json.loads
    large = []

    def counted(value, *args, **kwargs):
        if isinstance(value, (str, bytes)) and len(value) > 700000:
            large.append(len(value))
        return original(value, *args, **kwargs)

    monkeypatch.setattr(json, "loads", counted)
    result = engine.fields(rid)
    assert len(large) == 1
    assert (
        len(result["participants"]) == 4
        and sum(person["utterance_count"] for person in result["speakers"]) == 550
    )
