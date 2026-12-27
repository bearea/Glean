from contextlib import contextmanager
from datetime import date, timedelta

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from glean.account_auth import AccountAuth, password_hash
from glean.core.config import Settings
from glean.echo.contracts import window
from glean.simple_asr_store import RecordingStore


def seed(service, owner, dates, state="ready", visibility="visible", revision=1):
    with service.store.connect() as db:
        for value in dates:
            start, end = window(value)
            db.execute(
                "INSERT INTO echo_days(owner_id,id,local_date,window_start_utc,window_end_utc,state,current_revision,updated_at) VALUES (?,?,?,?,?,?,?,?)",
                (owner, value, value, start, end, state, revision, 1),
            )
            if revision:
                db.execute(
                    "INSERT INTO echo_revisions(owner_id,echo_id,revision,input_hash,generation_key,prompt_version,model,body_json,coverage_json,binding_json,visibility,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        owner,
                        value,
                        revision,
                        "x",
                        value,
                        "x",
                        "fixture",
                        "NOT JSON",
                        "NOT JSON",
                        "NOT JSON",
                        visibility,
                        1,
                    ),
                )


def test_all_history_single_indexed_metadata_query(service, monkeypatch):
    dates = [(date(2000, 1, 1) + timedelta(days=i * 2)).isoformat() for i in range(5000)]
    seed(service, "a", dates)
    seed(service, "b", ["2026-10-17"])
    seed(service, "a", ["1999-01-01"], visibility="revoked")
    seed(service, "a", ["1999-01-02"], state="invalidated")
    seed(service, "a", ["1999-01-03"], state="empty", revision=None)
    monkeypatch.setattr(
        service, "detail", lambda *args, **kwargs: pytest.fail("Index assembled detail")
    )
    original = service.store.connect
    queries = []

    @contextmanager
    def audited():
        with original() as db:
            db.set_trace_callback(queries.append)
            yield db

    monkeypatch.setattr(service.store, "connect", audited)
    result = service.calendar_index("a")
    assert result["complete"] and len(result["items"]) == 5000
    assert result["items"][0]["local_date"] == dates[-1]
    assert set(result["items"][0]) == {
        "local_date",
        "state",
        "current_revision",
        "has_echo",
        "unread",
        "has_update",
    }
    assert len([q for q in queries if q.lstrip().upper().startswith("SELECT")]) == 1
    assert "body_json" not in " ".join(queries) and "source" not in " ".join(queries)
    assert [d["local_date"] for d in service.calendar_index("b")["items"]] == ["2026-10-17"]
    with original() as db:
        plan = db.execute(
            "EXPLAIN QUERY PLAN SELECT d.local_date FROM echo_days d JOIN echo_revisions r ON r.owner_id=d.owner_id AND r.echo_id=d.id AND r.revision=d.current_revision WHERE d.owner_id=? AND d.current_revision>0 AND d.state NOT IN ('empty','invalidated') AND r.visibility='visible' ORDER BY d.local_date DESC",
            ("a",),
        ).fetchall()
    assert any("echo_days_page" in str(tuple(row)) for row in plan)


def test_anchor_page_inclusive_and_cursor_validation(service, monkeypatch):
    seed(service, "a", ["2020-01-01", "2022-02-02", "2026-10-17"])
    monkeypatch.setattr(
        service, "detail", lambda owner, eid, db: {"id": eid, "local_date": eid, "body": None}
    )
    result = service.list_days("a", limit=1, on_or_before="2022-02-02")
    assert [d["local_date"] for d in result["items"]] == ["2022-02-02"]
    assert [d["local_date"] for d in service.list_days("a", result["next_cursor"], 1)["items"]] == [
        "2020-01-01"
    ]
    with pytest.raises(HTTPException):
        service.list_days("a", result["next_cursor"], 1, "2022-02-02")


def test_http_index_auth_etag_and_revocation(tmp_path):
    from glean.simple_asr import create_app

    store = RecordingStore(tmp_path / "api.sqlite3")
    auth = AccountAuth(store)
    auth.bootstrap("alice", password_hash("AlicePass2026"))
    app = create_app(
        Settings(mode="test", upload_dir=tmp_path), store, auth_manager=auth, secure_cookies=False
    )
    with store.connect() as db:
        owner = db.execute("SELECT id FROM users WHERE username='alice'").fetchone()[0]
    seed(app.state.echo, owner, ["2020-01-01"])
    with TestClient(app) as client:
        assert client.get("/api/echo/calendar-index").status_code == 401
        assert (
            client.post(
                "/api/auth/login", json={"username": "alice", "password": "AlicePass2026"}
            ).status_code
            == 200
        )
        response = client.get("/api/echo/calendar-index")
        assert response.status_code == 200 and len(response.json()["items"]) == 1
        assert response.json()["complete"] is True and "body" not in response.text
        assert (
            client.get(
                "/api/echo/calendar-index", headers={"If-None-Match": response.headers["etag"]}
            ).status_code
            == 304
        )
        with store.connect() as db:
            db.execute("UPDATE echo_revisions SET visibility='revoked'")
        changed = client.get(
            "/api/echo/calendar-index", headers={"If-None-Match": response.headers["etag"]}
        )
        assert changed.status_code == 200 and changed.json()["items"] == []


def test_list_projects_only_card_metadata_in_constant_queries(service, monkeypatch):
    import json

    dates = [(date(2026, 9, 1) + timedelta(days=i)).isoformat() for i in range(25)]
    seed(service, "a", dates)
    seed(service, "b", ["2026-10-19"])
    with service.store.connect() as db:
        db.execute(
            "UPDATE echo_revisions SET body_json=?,coverage_json=?",
            (
                json.dumps(
                    {
                        "headline": "卡片标题",
                        "overview": "PRIVATE OVERVIEW",
                        "items": [{"text": "PRIVATE BODY"}],
                    }
                ),
                '{"included":2,"eligible":2,"complete":true}',
            ),
        )
    monkeypatch.setattr(service, "detail", lambda *a, **k: pytest.fail("list loaded detail"))
    monkeypatch.setattr(service.sources, "bind", lambda *a, **k: pytest.fail("list loaded source"))
    original = service.store.connect
    queries = []

    @contextmanager
    def audited():
        with original() as db:
            db.set_trace_callback(queries.append)
            yield db

    monkeypatch.setattr(service.store, "connect", audited)
    result = service.list_days("a")
    assert len(result["items"]) == 20 and result["next_cursor"]
    assert all(
        d["headline"] == "卡片标题" and d["coverage"]["included"] == 2 for d in result["items"]
    )
    assert all(
        "body" not in d and "follow_ups" not in d and "feedback_version" not in d
        for d in result["items"]
    )
    assert "PRIVATE" not in json.dumps(result)
    selects = [q for q in queries if q.lstrip().upper().startswith("SELECT")]
    assert len(selects) == 4
    assert not any("body_json" in q for q in selects)
    assert not any(
        "echo_revision_sources" in q or "echo_feedback" in q or "recordings" in q for q in selects
    )
    queries.clear()
    service.list_days("a", limit=1)
    assert len([q for q in queries if q.lstrip().upper().startswith("SELECT")]) == 4
    with original() as db:
        db.execute("UPDATE echo_revisions SET visibility='revoked' WHERE owner_id='a'")
    assert all(
        d["headline"] is None and d["state"] == "invalidated"
        for d in service.list_days("a")["items"]
    )


def test_card_metadata_backfills_existing_database_and_stays_in_sync(service):
    import json

    from glean.echo.migrations import install_card_metadata

    seed(service, "a", ["2026-10-17"])
    with service.store.connect() as db:
        db.execute("UPDATE echo_revisions SET body_json=?", (json.dumps({"headline": "original"}),))
        db.execute("DROP TRIGGER echo_card_headline_insert")
        db.execute("DROP TRIGGER echo_card_headline_update")
        db.execute("ALTER TABLE echo_revisions DROP COLUMN headline")
    install_card_metadata(service.store.recordings)
    install_card_metadata(service.store.recordings)
    assert service.list_days("a")["items"][0]["headline"] == "original"
    with service.store.connect() as db:
        db.execute("UPDATE echo_revisions SET body_json=?", (json.dumps({"headline": "changed"}),))
    assert service.list_days("a")["items"][0]["headline"] == "changed"
