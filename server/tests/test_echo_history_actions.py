import json
import time
from datetime import date, timedelta

import pytest
from fastapi import HTTPException
from test_echo_calendar_index import seed

from glean.echo.pipeline import LeaseLost, Pipeline
from glean.echo.service import EchoService


def test_read_all_covers_unloaded_history_without_clearing_dirty(service):
    dates = [(date(2020, 1, 1) + timedelta(days=i)).isoformat() for i in range(135)]
    seed(service, "a", dates)
    seed(service, "b", dates[:2])
    with service.store.connect() as db:
        db.execute("UPDATE echo_days SET dirty_at=12,change_seq=3")
    body = {"request_id": "all-1"}
    assert service.history_action("a", body) == {"count": 135}
    assert service.history_action("a", body) == {"count": 135}
    with service.store.connect() as db:
        assert (
            db.execute(
                "SELECT count(*) FROM echo_days WHERE owner_id=? AND read_revision=1 AND read_change_seq=3 AND dirty_at=12",
                ("a",),
            ).fetchone()[0]
            == 135
        )
        assert (
            db.execute(
                "SELECT max(read_revision) FROM echo_days WHERE owner_id=?", ("b",)
            ).fetchone()[0]
            == 0
        )
        db.execute("UPDATE echo_days SET change_seq=4 WHERE owner_id=? AND id=?", ("a", dates[0]))
    assert sum(d["unread"] for d in service.calendar_index("a")["items"]) == 1
    assert all(d["has_update"] for d in service.calendar_index("a")["items"])


def test_trash_is_owner_scoped_idempotent_retains_rows_and_fences_jobs(service, monkeypatch):
    dates = ["2020-01-01", "2020-01-02"]
    seed(service, "a", dates)
    seed(service, "b", dates)
    now = time.time()
    with service.store.connect() as db:
        db.execute(
            "INSERT INTO echo_jobs(owner_id,id,echo_id,generation_key,input_hash,expected_change_seq,stage,state,lease_token,lease_until,next_run_at,created_at,updated_at) VALUES ('a','job',?,'k','h',0,'write','leased','token',?,?,?,?)",
            (dates[0], now + 600, now, now, now),
        )
    job = {"owner_id": "a", "id": "job", "echo_id": dates[0], "lease_token": "token"}
    with service.store.connect() as db:
        Pipeline(service).fence(db, job)
    body = {"ids": [dates[0], dates[0], "2020-01-03"], "request_id": "trash-1"}
    assert service.history_action("a", body, True) == {"ids": [dates[0]], "count": 1}
    assert service.history_action("a", body, True)["count"] == 1
    assert len(service.calendar_index("a")["items"]) == 1
    assert len(service.calendar_index("b")["items"]) == 2
    monkeypatch.setattr(service, "detail_original", service.detail, raising=False)
    with pytest.raises(HTTPException) as error:
        service.detail("a", dates[0])
    assert error.value.status_code == 410
    with service.store.connect() as db:
        assert db.execute("SELECT count(*) FROM echo_revisions").fetchone()[0] == 4
        assert db.execute("SELECT count(*) FROM echo_days").fetchone()[0] == 4
        assert db.execute("SELECT state FROM echo_jobs WHERE id='job'").fetchone()[0] == "cancelled"
        with pytest.raises(LeaseLost):
            Pipeline(service).fence(db, job)
        assert service.enqueue(db, "a", dates[0], manual=False)["state"] == "deleted"
        with pytest.raises(HTTPException):
            service.enqueue(db, "a", dates[0], manual=True)
    monkeypatch.setattr(service, "detail", lambda owner, eid, db: {"id": eid, "body": None})
    assert [d["id"] for d in service.list_days("a")["items"]] == [dates[1]]
    # Reopening the existing database runs the additive migration without changing schema checksum.
    reopened = EchoService(service.store.recordings, service.config)
    assert len(reopened.calendar_index("a")["items"]) == 1


def test_invalid_batch_rolls_back_before_mutation(service):
    seed(service, "a", ["2020-01-01"])
    with pytest.raises(HTTPException):
        service.history_action("a", {"ids": ["2020-01-01", "invalid"], "request_id": "bad"}, True)
    assert len(service.calendar_index("a")["items"]) == 1


def test_http_history_actions_auth_and_unread(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from glean.account_auth import AccountAuth, password_hash
    from glean.core.config import Settings
    from glean.simple_asr import create_app
    from glean.simple_asr_store import RecordingStore

    store = RecordingStore(tmp_path / "http.sqlite3")
    auth = AccountAuth(store)
    auth.bootstrap("alice", password_hash("AlicePass2026"))
    app = create_app(
        Settings(mode="test", upload_dir=tmp_path), store, auth_manager=auth, secure_cookies=False
    )
    with store.connect() as db:
        owner = db.execute("SELECT id FROM users WHERE username='alice'").fetchone()[0]
    seed(app.state.echo, owner, ["2020-01-01", "2020-01-02"])
    monkeypatch.setattr(app.state.echo.sources, "safe", lambda *args: True)
    with store.connect() as db:
        db.execute(
            "UPDATE echo_revisions SET body_json=?,coverage_json=?",
            (json.dumps({"items": [], "headline": "test", "overview": "test"}), "{}"),
        )
        db.execute("UPDATE echo_days SET change_seq=3,dirty_at=12")
    with TestClient(app) as client:
        assert client.post("/api/echo/read-all", json={"request_id": "all"}).status_code == 401
        assert (
            client.post(
                "/api/echo/batch/trash", json={"request_id": "del", "ids": ["2020-01-01"]}
            ).status_code
            == 401
        )
        assert (
            client.post(
                "/api/auth/login", json={"username": "alice", "password": "AlicePass2026"}
            ).status_code
            == 200
        )
        assert client.get("/api/echo/unread").json()["count"] == 2
        assert client.post("/api/echo/read-all", json={"request_id": "all"}).json()["count"] == 2
        assert client.get("/api/echo/unread").json()["count"] == 0
        with store.connect() as db:
            db.execute("UPDATE echo_days SET change_seq=4 WHERE id='2020-01-01'")
        assert client.get("/api/echo/unread").json()["count"] == 1
        response = client.post(
            "/api/echo/days/2020-01-01/read", json={"revision": 1, "change_seq": 3}
        )
        assert response.json()["read_change_seq"] == 3
        assert client.get("/api/echo/unread").json()["count"] == 1
        assert (
            client.post(
                "/api/echo/days/2020-01-01/read", json={"revision": 1, "change_seq": 4}
            ).status_code
            == 200
        )
        assert client.get("/api/echo/unread").json()["count"] == 0
        assert (
            client.post(
                "/api/echo/batch/trash", json={"request_id": "del", "ids": ["2020-01-01"]}
            ).json()["count"]
            == 1
        )
        for suffix in ["", "/sources", "/sources/ref"]:
            assert client.get("/api/echo/days/2020-01-01" + suffix).status_code == 410
        assert [d["id"] for d in client.get("/api/echo/days").json()["items"]] == ["2020-01-02"]
        assert (
            client.post(
                "/api/echo/days/2020-01-01/refresh", json={"request_id": "regen"}
            ).status_code
            == 410
        )
