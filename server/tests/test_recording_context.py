import json
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from report_input_helpers import parse_report
from test_knowledge_chat import ask, attach_vendor_two, conv, login, seed, setup

from glean.recording_context import runtime_context
from glean.speakers import generation_source


def test_real_start_unknown_upload_and_context_cas(tmp_path, monkeypatch):
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        h, uid = login(c)
        other, _ = login(c, "bob")
        rid = seed(store, uid, "合成来源：准备去办理业务")
        url = "/api/asr/recordings/" + rid
        initial = c.get(url + "/context", headers=h).json()
        assert (
            initial["recorded_at"] is None
            and initial["meeting_at"] is None
            and initial["time_source"] == "unknown"
            and initial["local_date"] is None
        )
        edit = {
            "meeting_at": datetime(2025, 12, 31, 16, 5, tzinfo=timezone.utc).timestamp(),
            "timezone": "Asia/Shanghai",
            "expected_context_metadata_revision": 0,
        }
        first = c.patch(url + "/context", json=edit, headers=h)
        assert first.status_code == 200
        b = first.json()["recording_context"]
        assert (
            b["confirmed"]
            and b["time_source"] == "user_confirmed"
            and b["local_date"] == "2026-01-01"
            and b["context_metadata_revision"] == 1
        )
        assert c.patch(url + "/context", json=edit, headers=h).json()["recording_context"] == b
        assert (
            c.patch(
                url + "/context", json={**edit, "meeting_at": edit["meeting_at"] + 1}, headers=h
            ).json()["error"]["code"]
            == "recording_context_conflict"
        )
        assert c.patch(url + "/context", json=edit, headers=other).status_code == 404
        assert (
            c.patch(
                url + "/context", json={**edit, "timezone": "invalid/example"}, headers=h
            ).status_code
            == 422
        )
        cleared = c.patch(
            url + "/context",
            json={**edit, "meeting_at": None, "expected_context_metadata_revision": 1},
            headers=h,
        ).json()["recording_context"]
        assert cleared["time_source"] == "unknown" and not cleared["confirmed"]
        live = store.create("actual-live", "合成实时录音", uid)["id"]
        assert store.get(live)["recorded_at"] is None
        monkeypatch.setattr("glean.simple_asr_store.time.time", lambda: 1700000000)
        assert store.begin(live, uid)
        assert store.get(live)["recorded_at"] == 1700000000
        assert not store.begin(live, uid)
        assert store.get(live)["context_metadata_revision"] == 1
        assert calls == []


def test_context_sources_versions_meeting_stale_and_server_clock(tmp_path, monkeypatch):
    clock_calls = []

    def clock(**options):
        assert options["timezone"] == "Asia/Shanghai"
        clock_calls.append(1)
        return runtime_context(datetime(2025, 12, 31, 16, 3, tzinfo=timezone.utc))

    monkeypatch.setattr("glean.meeting_chat.runtime_context", clock)
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        h, uid = login(c)
        ids = [
            seed(store, uid, "今天准备办理年度手续，尚未办理。"),
            seed(store, uid, "今天已完成年度手续。"),
        ]
        for rid, year in zip(ids, [2024, 2025]):
            attach_vendor_two(store, rid)
            with store.connect() as db:
                db.execute(
                    "UPDATE recordings SET recorded_at=?,summary_search=? WHERE id=?",
                    (
                        datetime(year, 6, 2, 1, 21, tzinfo=timezone.utc).timestamp(),
                        "独立内容摘要",
                        rid,
                    ),
                )
        cid = conv(c, h)["id"]
        first = ask(c, h, cid, "今年是哪年？资料里的今天分别是哪日？", key="frozen")
        assert len(clock_calls) == 1 and "2026-01-01T00:03:00+08:00" in calls[-1][0]["content"]
        assert "计划" in calls[-1][0]["content"] and "实际" in calls[-1][0]["content"]
        context = calls[-1][-1]["content"]
        assert "2024-06-02" in context and "2025-06-02" in context and "独立内容摘要" in context
        card = next(v["items"][0] for k, v in first if k == "sources")
        old = c.get(card["view_url"], headers=h).json()
        rid = card["recording_id"]
        url = "/api/asr/recordings/" + rid
        meeting = c.post(url + "/conversations", json={}, headers=h).json()
        assert not meeting["stale"]
        before = len(calls)
        changed = c.patch(
            url + "/context",
            headers=h,
            json={
                "meeting_at": datetime(2023, 4, 5, tzinfo=timezone.utc).timestamp(),
                "timezone": "Asia/Shanghai",
                "expected_context_metadata_revision": 0,
            },
        ).json()
        assert (
            changed["minutes_update_required"]
            and changed["minutes_update_reason"] == "recording_context_changed"
            and len(calls) == before
        )
        assert c.get("/api/chat/conversations", headers=h).json()["items"]
        with store.connect() as db:
            conversation = dict(
                db.execute("SELECT * FROM conversations WHERE id=?", (meeting["id"],)).fetchone()
            )
        assert json.loads(conversation["context"])["recording_context"]["meeting_at"] is None
        # Global retrieval updates metadata without rewriting old references.
        ask(c, h, cid)
        assert "2023-04-05" in calls[-1][-1]["content"]
        frozen = c.get(card["view_url"], headers=h).json()
        assert (
            frozen["source"] == old["source"]
            and frozen["current_recording_context"]["local_date"] == "2023-04-05"
        )
        assert c.post("/api/chat/index/rebuild", headers=h).status_code == 200
        assert c.get(card["view_url"], headers=h).json()["source"] == old["source"]
        with store.connect() as db:
            user = db.execute(
                "SELECT content FROM chat_messages WHERE scope=? AND role='user' AND client_id='frozen'",
                (cid,),
            ).fetchone()
        assert user["content"] == "今年是哪年？资料里的今天分别是哪日？"
        named = c.patch(
            url + "/speakers/2",
            json={"display_name": "王工", "expected_mapping_revision": 0},
            headers=h,
        )
        assert named.status_code == 200
        ask(c, h, cid, "谁的发言？")
        assert "王工" in calls[-1][-1]["content"]


@pytest.mark.parametrize(
    "zone,expected", [("Asia/Shanghai", "2026-01-01"), ("America/Los_Angeles", "2025-12-31")]
)
def test_runtime_timezone_fixed_boundary(zone, expected):
    value = runtime_context(datetime(2025, 12, 31, 16, 1, tzinfo=timezone.utc), zone)
    assert expected in value and zone in value


def test_generation_input_contains_background_even_no_diarization():
    row = {
        "id": "synthetic",
        "created_at": 123,
        "recorded_at": None,
        "meeting_at": None,
        "summary_search": "独立摘要",
        "latest_result": {"text": "明天计划去办理，还没办。", "utterances": []},
    }
    source = json.loads(generation_source(row))
    assert (
        source["recording_context"]["time_source"] == "unknown"
        and source["original_text"] == "明天计划去办理，还没办。"
    )


@pytest.mark.asyncio
async def test_generation_freezes_date_revision_across_edit(tmp_path):
    import asyncio

    from test_meeting_intelligence import SUMMARY

    from glean.core.config import Settings
    from glean.meeting_intelligence import Intelligence
    from glean.simple_asr_store import RecordingStore
    from glean.speakers import fields

    store = RecordingStore(tmp_path / "freeze.sqlite3")
    rid = store.create("date-freeze", "合成", "owner")["id"]
    store.begin(rid)
    store.save(rid, {"is_final": True, "text": "明天计划复查，尚未去。", "utterances": []})
    entered = asyncio.Event()
    release = asyncio.Event()
    inputs = []

    async def provider(settings, kind, source, *, messages):
        inputs.append(parse_report(source))
        entered.set()
        await release.wait()
        yield json.dumps(SUMMARY, ensure_ascii=False)

    engine = Intelligence(store, Settings(llm_provider="openai"), provider)
    assert engine.schedule(store.get(rid), "summary")
    await entered.wait()
    with store.connect() as db:
        db.execute(
            "UPDATE recordings SET meeting_at=1700000000,context_metadata_revision=context_metadata_revision+1 WHERE id=?",
            (rid,),
        )
    release.set()
    await asyncio.gather(*list(engine.tasks))
    result = engine.fields(rid)
    assert (
        result["summary_status"] == "ready"
        and fields(store.get(rid), result)["minutes_update_reason"] == "recording_context_changed"
    )
    with store.connect() as db:
        frozen = json.loads(
            db.execute(
                "SELECT source_info FROM meeting_revision_sources WHERE recording_id=?", (rid,)
            ).fetchone()[0]
        )
    assert (
        frozen["recording_context"]["meeting_at"] is None
        and inputs[0]["recording_context"]["meeting_at"] is None
    )
    assert engine.schedule(store.get(rid), "summary", force=True)
    await asyncio.gather(*list(engine.tasks))
    assert not fields(store.get(rid), engine.fields(rid))["minutes_update_required"]


def test_duplicate_text_turns_have_distinct_stable_keys_and_old_unknown_context(
    tmp_path, monkeypatch
):
    from glean.speakers import projected_utterances

    row = {
        "id": "synthetic-repeat",
        "latest_result": {
            "version": 7,
            "utterances": [
                {"speaker_id": "0", "text": "同意。"},
                {"speaker_id": "0", "text": "同意。"},
            ],
        },
    }
    keys = [u["utterance_id"] for u in projected_utterances(row)]
    assert keys[0] != keys[1] and keys == [
        u["utterance_id"] for u in projected_utterances({**row, "speaker_mapping": {"0": "王工"}})
    ]
