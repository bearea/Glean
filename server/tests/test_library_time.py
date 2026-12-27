"""Civil days belong to a single library, even when the browser travels."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
from test_import_api import PREFIX, key
from test_public_installation import RECORDINGS, app_at, make_login

from glean.echo.contracts import local_day, window
from glean.echo.service import EchoService
from glean.simple_asr_store import RecordingStore

WEST = "America/Los_Angeles"


def test_timezone_is_fixed_at_first_registration_and_private(tmp_path):
    credentials = make_login()
    with TestClient(app_at(tmp_path), base_url="http://localhost") as client:
        for name in ["Invalid/Place", "+08:00", "localtime", "../UTC", "", "right/UTC"]:
            response = client.post("/api/auth/register", json=credentials | {"timezone": name})
            assert response.status_code == 422
            assert response.json()["error"]["code"] == "invalid_timezone"
        result = client.post("/api/auth/register", json=credentials | {"timezone": WEST})
        assert result.json()["library_timezone"] == WEST
        assert (
            client.post(
                "/api/auth/register", json=make_login("other") | {"timezone": "UTC"}
            ).status_code
            == 403
        )
        assert client.get("/api/auth/me").json()["library_timezone"] == WEST
        assert client.get("/api/echo/settings").json()["timezone"] == WEST
        bad = client.patch(
            "/api/echo/settings",
            json={"timezone": "UTC", "expected_settings_version": 1, "request_id": "other"},
        )
        assert bad.status_code == 422
        result = client.patch(
            "/api/echo/settings",
            json={
                "timezone": WEST,
                "expected_settings_version": 1,
                "generate_time": "02:30",
                "request_id": "update",
            },
        )
        assert result.json()["timezone"] == WEST
    with TestClient(app_at(tmp_path), base_url="http://localhost") as client:
        assert WEST not in client.get("/api/setup").text
        assert client.get("/api/auth/me").status_code == 401
        assert client.post("/api/auth/login", json=credentials).is_success
        assert client.get("/api/auth/me").json()["library_timezone"] == WEST
        assert client.get("/api/echo/settings").json()["timezone"] == WEST
        assert client.get("/api/asr/capabilities").json()["chat_runtime_timezone"] == WEST


def test_one_zone_for_backdating_filters_context_and_echo(tmp_path):
    app = app_at(tmp_path)
    with TestClient(app, base_url="http://localhost") as client:
        user = client.post("/api/auth/register", json=make_login() | {"timezone": WEST}).json()[
            "user"
        ]["id"]
        headers = key(client, ["knowledge:read", "imports:write"])
        assert (
            client.get(PREFIX + "/capabilities", headers=headers).json()["import_date"]["timezone"]
            == WEST
        )
        assert (
            client.get("/api/knowledge/v1/capabilities", headers=headers).json()["timezone"] == WEST
        )
        day = "2025-03-09"
        result = client.post(
            PREFIX + "/text",
            headers=headers,
            json={"client_import_id": "spring", "text": "After the show.", "import_date": day},
        )
        rid = result.json()["recording_id"]
        context = client.get(RECORDINGS + "/" + rid + "/context").json()
        assert context["timezone"] == WEST
        assert context["created_at"] == datetime(2025, 3, 9, 23, tzinfo=ZoneInfo(WEST)).timestamp()
        for date, want in [(day, True), ("2025-03-10", False)]:
            rows = client.get(RECORDINGS, params={"date_from": date, "date_to": date}).json()[
                "items"
            ]
            assert any(row["recording_id"] == rid for row in rows) is want
        echo = app.state.echo
        with echo.store.connect() as db:
            item = echo.sources.bind(db, user, "recording", rid)
            assert item["ingestion_day"] == day
            stored = echo.store.ensure_day(db, user, day)
            assert stored["timezone"] == WEST
            assert stored["window_end_utc"] - stored["window_start_utc"] == 23 * 3600
        tomorrow = (datetime.now(ZoneInfo(WEST)).date() + timedelta(days=1)).isoformat()
        result = client.post(
            PREFIX + "/text",
            headers=headers,
            json={"client_import_id": "future", "text": "Tomorrow", "import_date": tomorrow},
        )
        assert result.status_code == 422


def test_civil_midnights_follow_dst_and_fractional_offsets():
    for zone, day, hours in [
        (WEST, "2025-03-09", 23),
        (WEST, "2025-11-02", 25),
        ("Asia/Kathmandu", "2025-03-09", 24),
        ("Australia/Lord_Howe", "2025-04-06", 24.5),
    ]:
        tz = ZoneInfo(zone)
        start, end = window(day, tz)
        assert end - start == hours * 3600
        assert local_day(start - 1, tz) != day
        assert local_day(start, tz) == day == local_day(end - 1, tz)
        assert local_day(end, tz) != day


def test_existing_databases_keep_their_calendar(tmp_path):
    store = RecordingStore(tmp_path / "old.sqlite3")
    with store.connect() as db:
        db.execute("DROP TABLE IF EXISTS library_clock")
    reopened = RecordingStore(store.path)
    assert reopened.zone.key == "Asia/Shanghai"
    assert EchoService(reopened).settings("old")["timezone"] == "Asia/Shanghai"


def test_cli_uses_server_calendar_and_preserves_older_servers(monkeypatch):
    from glean_client import Client

    client = Client(api_key="gln_example")
    monkeypatch.setattr(client, "echo_get", lambda value: value)
    moment = datetime.fromisoformat("2025-10-04T00:30:00+00:00")
    monkeypatch.setattr(client, "echo_capabilities", lambda: {"timezone": WEST})
    assert client.echo_yesterday(moment) == "2025-10-02"
    monkeypatch.setattr(client, "echo_capabilities", lambda: {})
    assert client.echo_yesterday(moment) == "2025-10-03"


def test_repeated_and_skipped_scheduler_hours(tmp_path):
    store = RecordingStore(tmp_path / "dst.sqlite3")
    store.zone = ZoneInfo(WEST)
    service = EchoService(store)

    def due(value, clock):
        stamp = service.next_due(datetime.fromisoformat(value).timestamp(), clock)
        return datetime.fromtimestamp(stamp, store.zone).isoformat()

    assert due("2025-03-09T00:00:00-08:00", "02:30") == "2025-03-09T03:30:00-07:00"
    assert due("2025-11-02T00:00:00-07:00", "01:30") == "2025-11-02T01:30:00-07:00"
    assert due("2025-11-02T01:30:00-07:00", "01:30") == "2025-11-03T01:30:00-08:00"
