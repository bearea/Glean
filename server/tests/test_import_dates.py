import hashlib
import json
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from test_import_api import PREFIX, key, wait


def stamp(day):
    return (
        datetime.fromisoformat(day + "T23:00:00")
        .replace(tzinfo=ZoneInfo("Asia/Shanghai"))
        .timestamp()
    )


def test_date_controls_order_echo_and_immutable_receipt(imported):
    c, store, app = imported
    h = key(c, ["imports:write"])
    before = time.time()
    body = {
        "client_import_id": "dated",
        "title": "Codex 工作记录",
        "text": "今天讨论交付。",
        "import_date": "2026-10-18",
    }
    r = c.post(PREFIX + "/text", headers=h, json=body)
    assert r.status_code == 202, r.text
    rid = r.json()["recording_id"]
    value = wait(c, rid, h)
    assert value["import_complete"]
    assert value["created_at"] == stamp("2026-10-18")
    assert before <= value["import_received_at"] <= time.time()
    assert value["import_date"] == "2026-10-18"
    assert value["document_time"]["display_at"] == value["created_at"]
    assert value["recording_context"]["meeting_at"] is None
    assert c.post(PREFIX + "/text", headers=h, json=body).json()["recording_id"] == rid
    assert (
        c.post(PREFIX + "/text", headers=h, json=body | {"import_date": "2026-10-19"}).status_code
        == 409
    )
    listed = c.get(
        "/api/asr/recordings", params={"date_from": "2026-10-18", "date_to": "2026-10-18"}
    ).json()
    assert any(r["recording_id"] == rid for r in listed["items"])
    owner = store.get(rid)["owner_id"]
    with store.connect() as db:
        app.state.echo.sources.sync_one(db, owner, "recording", rid)
        binding = app.state.echo.sources.bind(db, owner, "recording", rid)
        assert binding["ingestion_day"] == "2026-10-18" and binding["ready_state"] == "ready"


@pytest.mark.parametrize(
    "bad",
    [
        "2026-02-30",
        "2026-1-01",
        "20261018",
        "2026-10-18T23:00:00+08:00",
        "2099-01-01",
        "1969-12-31",
        "",
        123,
        False,
    ],
)
def test_invalid_dates_create_nothing(imported, bad):
    c, store, _ = imported
    h = key(c, ["imports:write"])
    for route, payload in [
        ("/text", {"text": "今天讨论交付。"}),
        ("/audio", {"filename": "x.wav"}),
    ]:
        r = c.post(
            PREFIX + route,
            headers=h,
            json={"client_import_id": "bad", "import_date": bad, **payload},
        )
        assert r.status_code == 422, r.text
    with store.connect() as db:
        assert db.execute("SELECT count(*) FROM recordings").fetchone()[0] == 0


def test_correction_preserves_generated_outputs_and_legacy_retry(imported, monkeypatch):
    c, store, app = imported
    h = key(c, ["imports:write"])
    body = {"client_import_id": "legacy", "title": "Codex 工作记录", "text": "今天讨论交付。"}
    rid = c.post(PREFIX + "/text", headers=h, json=body).json()["recording_id"]
    value = wait(c, rid, h)
    assert value["import_complete"]
    old = value["created_at"]
    owner = store.get(rid)["owner_id"]
    with store.connect() as db:
        # A pre-upgrade import has no audit row and its original payload hash excludes date.
        db.execute("DELETE FROM import_dates WHERE recording_id=?", (rid,))
        legacy = body | {"folder_id": None, "preview_id": None}
        digest = hashlib.sha256(
            json.dumps(legacy, sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest()
        db.execute("UPDATE text_imports SET request_hash=? WHERE recording_id=?", (digest, rid))
        app.state.echo.sources.sync_one(db, owner, "recording", rid)
        outputs = [
            tuple(r)
            for r in db.execute(
                "SELECT * FROM meeting_outputs WHERE recording_id=? ORDER BY kind", (rid,)
            )
        ]

    def no_dispatch(*a, **kw):
        raise AssertionError("Date correction must not dispatch generation")

    monkeypatch.setattr(app.state.text_imports.engine, "schedule_many", no_dispatch)
    route = PREFIX + "/recordings/" + rid + "/date"
    change = {"import_date": "2026-10-18", "expected_created_at": old}
    assert c.patch(route, headers=h, json=change | {"expected_created_at": 0}).status_code == 409
    read = key(c, ["knowledge:read"])
    assert c.patch(route, headers=read, json=change).status_code == 403
    c.post("/api/auth/logout")
    from glean.account_auth import AccountAuth, password_hash

    AccountAuth(store).bootstrap("other", password_hash("other-password"))
    c.post("/api/auth/login", json={"username": "other", "password": "other-password"})
    other = key(c, ["imports:write"])
    assert c.patch(route, headers=other, json=change).status_code == 404
    r = c.patch(route, headers=h, json=change)
    assert r.status_code == 200, r.text
    fixed = r.json()
    assert fixed["import_complete"] and fixed["summary_status"] == "ready"
    assert fixed["created_at"] == stamp("2026-10-18") and fixed["import_received_at"] == old
    assert c.patch(route, headers=h, json=change).status_code == 200
    assert c.post(PREFIX + "/text", headers=h, json=body).json()["recording_id"] == rid
    assert (
        c.patch(
            route, headers=h, json={"import_date": "2026-10-19", "expected_created_at": old}
        ).status_code
        == 409
    )
    with store.connect() as db:
        assert [
            tuple(r)
            for r in db.execute(
                "SELECT * FROM meeting_outputs WHERE recording_id=? ORDER BY kind", (rid,)
            )
        ] == outputs
        row = db.execute(
            "SELECT * FROM echo_source_registry WHERE owner_id=? AND source_id=?", (owner, rid)
        ).fetchone()
        assert row["ingestion_day"] == "2026-10-18" and row["ready_state"] == "ready"
        assert (
            db.execute("SELECT count(*) FROM import_dates WHERE recording_id=?", (rid,)).fetchone()[
                0
            ]
            == 1
        )
        db.execute(
            "UPDATE meeting_outputs SET state='generating' WHERE recording_id=? AND kind='summary'",
            (rid,),
        )
    assert (
        c.patch(
            route,
            headers=h,
            json={"import_date": "2026-10-19", "expected_created_at": fixed["created_at"]},
        ).status_code
        == 409
    )


def test_audio_date_and_old_clients(imported):
    c, store, _ = imported
    h = key(c, ["imports:write"])
    body = {"client_import_id": "audio-date", "filename": "x.wav", "import_date": "2026-10-18"}
    r = c.post(PREFIX + "/audio", headers=h, json=body)
    assert r.status_code == 201
    rid = r.json()["recording_id"]
    value = c.get(PREFIX + "/recordings/" + rid, headers=h).json()
    assert value["created_at"] == stamp("2026-10-18")
    assert value["import_received_at"] > value["created_at"]
    assert c.post(PREFIX + "/audio", headers=h, json=body).json()["recording_id"] == rid
    assert (
        c.post(PREFIX + "/audio", headers=h, json=body | {"import_date": "2026-10-19"}).status_code
        == 409
    )
    start = time.time()
    old = c.post(
        PREFIX + "/text", headers=h, json={"client_import_id": "no-date", "text": "今天讨论交付。"}
    ).json()
    assert start <= old["created_at"] <= time.time()


def test_date_change_keeps_published_echo_and_dirties_both_days(imported):
    c, store, app = imported
    h = key(c, ["imports:write"])
    echo = app.state.echo
    body = {"client_import_id": "move-echo", "text": "今天讨论交付。", "import_date": "2026-10-19"}
    rid = c.post(PREFIX + "/text", headers=h, json=body).json()["recording_id"]
    assert wait(c, rid, h)["import_complete"]
    owner = store.get(rid)["owner_id"]
    from glean.echo.contracts import dump

    with store.connect() as db:
        echo.sources.sync_one(db, owner, "recording", rid)
        bound = echo.sources.bind(db, owner, "recording", rid)
        for day in ("2026-10-18", "2026-10-19"):
            echo.store.ensure_day(db, owner, day)
        db.execute(
            "INSERT INTO echo_revisions(owner_id,echo_id,revision,input_hash,generation_key,prompt_version,model,body_json,coverage_json,binding_json,created_at) VALUES (?,'2026-10-19',1,'fixture','fixture','test','fixture',?,'{}','{}',?)",
            (
                owner,
                dump({"headline": "交付", "overview": "已确认交付。", "items": []}),
                time.time(),
            ),
        )
        db.execute(
            "INSERT INTO echo_revision_sources VALUES (?,'2026-10-19',1,'recording',?,?,?,'included',0,0)",
            (owner, rid, bound["source_stamp"], dump(bound["binding"])),
        )
        db.execute(
            "UPDATE echo_days SET current_revision=1,state='ready',dirty_at=NULL WHERE owner_id=? AND id='2026-10-19'",
            (owner,),
        )
    before = echo.detail(owner, "2026-10-19")["body"]
    assert before
    r = c.patch(
        PREFIX + "/recordings/" + rid + "/date",
        headers=h,
        json={"import_date": "2026-10-18", "expected_created_at": stamp("2026-10-19")},
    )
    assert r.status_code == 200, r.text
    assert echo.detail(owner, "2026-10-19")["body"] == before
    with store.connect() as db:
        assert all(
            r["dirty_at"]
            for r in db.execute("SELECT dirty_at FROM echo_days WHERE owner_id=?", (owner,))
        )
        assert (
            db.execute(
                "SELECT visibility FROM echo_revisions WHERE owner_id=?", (owner,)
            ).fetchone()[0]
            == "visible"
        )
