import json
import time

from fastapi.testclient import TestClient
from test_knowledge_chat import ask, attach_vendor_two, bundle, conv, login, seed, setup

from glean.report_time import display_time, published_time


def archive(store, rid, uid, stamp, reliable=True):
    with store.connect() as db:
        db.execute(
            "INSERT OR REPLACE INTO meeting_revisions VALUES (?,?,?,?,?,?)",
            (rid, uid, 1, json.dumps(bundle("合成旧版纪要")), 1, stamp),
        )
        db.execute(
            "INSERT OR REPLACE INTO meeting_revision_sources VALUES (?,?,?,?)",
            (
                rid,
                uid,
                1,
                json.dumps({"published_at": stamp} if reliable else {"origin": "unknown"}),
            ),
        )


def test_priority_epoch_zero_and_no_wall_clock_fallback():
    base = {"meeting_at": None, "recorded_at": None, "timezone": "Asia/Shanghai"}
    fallback = display_time(base, 100, 3)
    assert (
        fallback["display_at"] == 100
        and fallback["is_reference"]
        and fallback["time_source"] == "report_generated_fallback"
        and not fallback["confirmed"]
    )
    assert display_time({**base, "recorded_at": 0}, 100, 3)["time_source"] == "recorded"
    assert (
        display_time({**base, "recorded_at": 200, "meeting_at": 0}, 100, 3)["time_source"]
        == "user_confirmed"
    )
    assert (
        display_time(base, None, 3)["display_at"] is None
        and display_time(base, None, 3)["time_source"] == "unknown"
    )


def test_published_reference_stable_during_failed_attempt_and_context_not_changed(
    tmp_path, monkeypatch
):
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        h, uid = login(c)
        rid = seed(store, uid, "合成旧版纪要")
        attach_vendor_two(store, rid)
        archive(store, rid, uid, 100)
        url = "/api/asr/recordings/" + rid
        first = c.get(url + "/summary", headers=h).json()
        original_context = first["recording_context"]
        seq = first["ai_state_revision"]
        assert first["report_time"]["display_at"] == 100
        for _ in range(2):
            again = c.get(url + "/summary", headers=h).json()
            assert (
                again["report_time"] == first["report_time"] and again["ai_state_revision"] == seq
            )
        for state in ["queued", "generating", "failed"]:
            with store.connect() as db:
                db.execute(
                    "UPDATE meeting_outputs SET state=?,finished_at=999 WHERE recording_id=? AND kind='summary'",
                    (state, rid),
                )
            view = c.get(url + "/summary", headers=h).json()
            assert (
                view["report_time"] == first["report_time"]
                and view["ai_products"]["minutes_map"]["published"]["generated_at"] == 100
            )
            assert (
                view["recording_context"] == original_context
                and original_context["time_source"] == "unknown"
                and original_context["meeting_at"] is None
            )
        confirmed = c.patch(
            url + "/context",
            headers=h,
            json={"meeting_at": 500, "expected_context_metadata_revision": 0},
        ).json()
        assert (
            confirmed["report_time"]["display_at"] == 500 and confirmed["report_time"]["confirmed"]
        )
        cleared = c.patch(
            url + "/context",
            headers=h,
            json={"meeting_at": None, "expected_context_metadata_revision": 1},
        ).json()
        assert (
            cleared["report_time"]["display_at"] == 100 and not cleared["report_time"]["confirmed"]
        )
        assert calls == []


def test_new_publication_changes_reference_old_source_freezes_and_model_sees_no_fallback(
    tmp_path, monkeypatch
):
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        h, uid = login(c)
        rid = seed(store, uid, "合成旧版纪要")
        attach_vendor_two(store, rid)
        archive(store, rid, uid, 100)
        url = "/api/asr/recordings/" + rid
        cid = conv(c, h)["id"]
        response = ask(c, h, cid)
        card = next(v["items"][0] for k, v in response if k == "sources")
        old = c.get(card["view_url"], headers=h).json()
        assert old["report_time"]["display_at"] == 100
        assert all(
            "report_generated_fallback" not in m["content"] and "report_time" not in m["content"]
            for call in calls
            for m in call
        )
        now = time.time() + 10
        monkeypatch.setattr("glean.meeting_intelligence.time.time", lambda: now)
        published = c.patch(url + "/minutes", json=bundle("合成新版纪要"), headers=h)
        assert published.status_code == 200
        value = published.json()
        assert (
            value["report_time"]["display_at"] == now
            and value["report_time"]["report_revision"] == 2
        )
        assert value["ai_products"]["minutes_map"]["published"]["generated_at"] == now
        fixed = c.get(card["view_url"], headers=h).json()
        assert fixed["report_time"] == old["report_time"] and fixed["minutes"] == old["minutes"]
        assert (
            value["recording_context"]["time_source"] == "unknown"
            and value["recording_context"]["context_metadata_revision"] == 0
        )


def test_legacy_migration_time_is_not_generation_time(tmp_path, monkeypatch):
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        h, uid = login(c)
        rid = seed(store, uid, "合成旧版纪要")
        attach_vendor_two(store, rid)
        archive(store, rid, uid, 12345, reliable=False)
        value = c.get("/api/asr/recordings/" + rid + "/summary", headers=h).json()
        assert (
            value["report_time"]["time_source"] == "unknown"
            and value["report_time"]["display_at"] is None
        )
        assert value["ai_products"]["minutes_map"]["published"]["generated_at"] is None
        # Existing full publication captures prove archive timestamps are genuine.
        with store.connect() as db:
            db.execute(
                "UPDATE meeting_revision_sources SET source_info=? WHERE recording_id=?",
                (json.dumps({"recording_context": {"created_at": 123}}), rid),
            )
        with store.connect() as db:
            assert published_time(db, rid, uid, 1) == 12345
