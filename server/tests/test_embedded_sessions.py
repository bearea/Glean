"""Browser cookie contracts; synthetic accounts only, no external providers."""

import hashlib
import time

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from glean.account_auth import COOKIE, AccountAuth, password_hash
from glean.browser_sessions import EMBEDDED_COOKIE
from glean.core.config import Settings
from glean.simple_asr import create_app
from glean.simple_asr_store import RecordingStore


@pytest.fixture
def runtime(tmp_path):
    store = RecordingStore(tmp_path / "records.sqlite3")
    auth = AccountAuth(store)
    for name in ("alice", "bob"):
        auth.bootstrap(name, password_hash(name + "-password"))
    app = create_app(Settings(mode="test"), store, auth_manager=auth)
    with TestClient(app, base_url="https://testserver") as client:
        yield client, store, auth


def login(client, name="alice", kind="web_embedded"):
    return client.post(
        "/api/auth/login",
        json={
            "username": name,
            "password": name + "-password",
            "client": kind,
        },
    )


def assert_partitioned(response):
    headers = response.headers.get_list("set-cookie")
    value = next(item for item in headers if item.startswith(EMBEDDED_COOKIE + "="))
    for attribute in ("HttpOnly", "Secure", "SameSite=none", "Path=/", "Partitioned"):
        assert attribute in value
    assert "Domain=" not in value
    return value


def test_embedded_login_is_httponly_partitioned_and_normal_login_stays_lax(runtime):
    client, _, _ = runtime
    response = login(client)
    assert response.status_code == 200
    assert response.json()["access_token"] is None
    assert_partitioned(response)
    assert COOKIE not in client.cookies
    assert client.get("/api/auth/me").json()["user"]["username"] == "alice"
    client.cookies.clear()
    response = login(client, kind="web")
    assert response.status_code == 200
    assert "SameSite=lax" in response.headers["set-cookie"]
    assert "Partitioned" not in response.headers["set-cookie"]
    assert EMBEDDED_COOKIE not in client.cookies


def test_embedded_cookie_renews_without_losing_its_partition(runtime):
    client, store, auth = runtime
    login(client)
    token = client.cookies[EMBEDDED_COOKIE]
    digest = hashlib.sha256(token.encode()).hexdigest()
    with store.connect() as db:
        db.execute(
            "UPDATE account_sessions SET expires_at=? WHERE token_hash=?",
            (int(time.time()) + 60, digest),
        )
    response = client.get("/api/auth/me")
    assert response.status_code == 200
    assert_partitioned(response)
    assert response.json()["expires_at"] > time.time() + 6 * 86400
    assert auth.resolve(token)["expires_at"] == response.json()["expires_at"]


def test_embedded_logout_revokes_and_clears_partitioned_cookie(runtime):
    client, _, auth = runtime
    login(client)
    token = client.cookies[EMBEDDED_COOKIE]
    response = client.post("/api/auth/logout")
    assert response.status_code == 200
    assert "Max-Age=0" in assert_partitioned(response)
    assert auth.resolve(token) is None
    assert client.get("/api/auth/me").status_code == 401


def test_cookie_precedence_never_falls_back_to_another_browser_account(runtime):
    client, _, auth = runtime
    login(client, kind="web")
    normal = client.cookies[COOKIE]
    login(client, name="bob")
    assert client.get("/api/auth/me").json()["user"]["username"] == "bob"
    assert (
        client.get("/api/auth/me", headers={"Authorization": "Bearer " + normal}).json()["user"][
            "username"
        ]
        == "alice"
    )
    embedded = client.cookies[EMBEDDED_COOKIE]
    auth.logout(embedded)
    assert auth.resolve(normal) is not None
    assert client.get("/api/auth/me").status_code == 401


def test_embedded_session_cannot_cross_account_or_foreign_origin(runtime):
    client, store, auth = runtime
    response = login(client)
    alice = response.json()["user"]["id"]
    bob = auth.login("bob", "bob-password", "offline")["user"]["id"]
    recording = store.create("bob-recording", "Synthetic private recording", bob)
    assert client.get("/api/asr/recordings/" + recording["id"]).status_code == 404
    assert (
        client.get("/api/auth/me", headers={"Origin": "https://foreign.invalid"}).status_code == 403
    )
    assert (
        client.post(
            "/api/auth/login",
            json={"username": "alice", "password": "alice-password", "client": "web_embedded"},
            headers={"Origin": "https://foreign.invalid"},
        ).status_code
        == 403
    )
    assert (
        client.post("/api/auth/logout", headers={"Origin": "https://foreign.invalid"}).status_code
        == 403
    )
    assert client.get("/api/auth/me").json()["user"]["id"] == alice
    with pytest.raises(WebSocketDisconnect) as error:
        with client.websocket_connect(
            "wss://testserver/api/asr/recordings/" + recording["id"] + "/stream",
            headers={"Origin": "https://testserver"},
        ):
            pass
    assert error.value.code == 4404
    with pytest.raises(WebSocketDisconnect) as error:
        with client.websocket_connect(
            "wss://testserver/api/asr/recordings/missing/stream",
            headers={"Origin": "https://foreign.invalid"},
        ):
            pass
    assert error.value.code == 4403


def test_embedded_password_change_rotates_same_cookie_and_revokes_old_session(runtime):
    client, _, auth = runtime
    login(client)
    previous = client.cookies[EMBEDDED_COOKIE]
    response = client.post(
        "/api/auth/password",
        json={
            "old_password": "alice-password",
            "password": "NewPassword123",
            "password_confirmation": "NewPassword123",
        },
    )
    assert response.status_code == 200
    assert_partitioned(response)
    assert "access_token" not in response.json()
    assert client.cookies[EMBEDDED_COOKIE] != previous
    assert COOKIE not in client.cookies
    assert auth.resolve(previous) is None
    assert client.get("/api/auth/me").json()["user"]["username"] == "alice"


@pytest.mark.parametrize("state", ["valid", "revoked", "expired"])
def test_normal_login_replaces_residual_same_partition_embedded_cookie(runtime, state):
    client, store, auth = runtime
    login(client, name="bob")
    previous = client.cookies[EMBEDDED_COOKIE]
    if state == "revoked":
        auth.logout(previous)
    elif state == "expired":
        digest = hashlib.sha256(previous.encode()).hexdigest()
        with store.connect() as db:
            db.execute(
                "UPDATE account_sessions SET expires_at=? WHERE token_hash=?",
                (int(time.time()) - 1, digest),
            )
    response = login(client, kind="web")
    assert response.status_code == 200
    assert "Max-Age=0" in assert_partitioned(response)
    assert EMBEDDED_COOKIE not in client.cookies
    assert client.get("/api/auth/me").json()["user"]["username"] == "alice"


def test_failed_normal_login_does_not_clear_existing_embedded_session(runtime):
    client, _, _ = runtime
    login(client)
    response = client.post(
        "/api/auth/login",
        json={
            "username": "bob",
            "password": "wrong",
            "client": "web",
        },
    )
    assert response.status_code == 401
    assert "set-cookie" not in response.headers
    assert client.get("/api/auth/me").json()["user"]["username"] == "alice"


def test_ios_session_remains_bearer_only(runtime):
    client, _, _ = runtime
    response = login(client, kind="ios")
    assert response.status_code == 200
    assert response.json()["access_token"]
    assert "set-cookie" not in response.headers
    assert client.get("/api/auth/me").status_code == 401
    assert (
        client.get(
            "/api/auth/me", headers={"Authorization": "Bearer " + response.json()["access_token"]}
        ).status_code
        == 200
    )
