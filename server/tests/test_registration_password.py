import concurrent.futures

import pytest
from fastapi.testclient import TestClient

from glean.account_auth import AccountAuth, password_hash, password_matches
from glean.core.config import Settings
from glean.simple_asr import create_app
from glean.simple_asr_store import RecordingStore


@pytest.fixture
def setup(tmp_path):
    store = RecordingStore(tmp_path / "account.sqlite3")
    auth = AccountAuth(store)
    auth.bootstrap("Existing", password_hash("old"))
    app = create_app(
        Settings(mode="test", asr_provider="doubao_cloud", doubao_asr_api_key="offline"),
        store,
        auth_manager=auth,
    )
    return store, auth, app


def payload(username="New_user", password="Secure123!", confirmation=None):
    return {
        "username": username,
        "password": password,
        "password_confirmation": password if confirmation is None else confirmation,
    }


def test_registration_disabled_before_validation_without_creating_account_or_session(setup):
    store, auth, app = setup
    with TestClient(app, base_url="https://testserver") as client:
        for data in [payload(), {}, {"username": "sample", "password": "DoNotEcho123"}]:
            response = client.post("/api/auth/register", json=data)
            assert response.status_code == 403 and response.json() == {
                "error": {"code": "registration_disabled", "message": "暂不支持注册"}
            }
            assert "set-cookie" not in response.headers and "DoNotEcho123" not in response.text
        assert client.post("/api/auth/register", content="not-json").status_code == 403
        assert (
            client.post(
                "/api/auth/login", json={"username": "Existing", "password": "old"}
            ).status_code
            == 200
        )
    with store.connect() as db:
        assert db.execute("SELECT count(*) FROM users").fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM registration_attempts").fetchone()[0] == 0


@pytest.mark.parametrize("name", ["ab", "1abc", "a" * 25, "a b", "张三", "a.b", "admin-name"])
def test_reject_invalid_names(setup, name):
    _, auth, _ = setup
    assert (
        auth.register(name, "Secure123!", "Secure123!", "local")["error"]
        == "invalid_registration_username"
    )


@pytest.mark.parametrize(
    "password", ["short1", "lettersOnly", "123456789", "Hello 123", "密码123456", "A1" + "x" * 63]
)
def test_password_rules_server_side(setup, password):
    _, auth, _ = setup
    assert (
        auth.register("sample", password, password, "local")["error"]
        == "weak_registration_password"
    )


def test_confirmation_duplicate_and_rate(setup):
    _, auth, _ = setup
    assert (
        auth.register("sample", "Secure123!", "Different123", "local")["error"]
        == "password_confirmation_mismatch"
    )
    assert auth.register("existing", "Secure123!", "Secure123!", "local")["status"] == 409
    for _ in range(8):
        assert auth.register("!", "Secure123!", "Secure123!", "local")["status"] == 422
    assert auth.register("sample", "Secure123!", "Secure123!", "local")["status"] == 429


def test_concurrent_same_name_has_one_user(setup):
    store, auth, _ = setup
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        result = list(
            pool.map(
                lambda i: auth.register("Same_name", "Secure123!", "Secure123!", str(i)), range(4)
            )
        )
    assert sum("user" in row for row in result) == 1
    with store.connect() as db:
        assert (
            db.execute("SELECT COUNT(*) FROM users WHERE username='same_name'").fetchone()[0] == 1
        )


def test_change_password_verifies_old_keeps_owner_and_revokes_old_sessions(setup):
    store, auth, app = setup
    with TestClient(app, base_url="https://testserver") as client:
        assert (
            client.post("/api/auth/password", json={"old_password": "x", **payload()}).status_code
            == 401
        )
        registered = auth.register("new_user", "Secure123!", "Secure123!", "fixture")
        uid = registered["user"]["id"]
        assert (
            client.post(
                "/api/auth/login", json={"username": "new_user", "password": "Secure123!"}
            ).status_code
            == 200
        )
        token = client.post(
            "/api/auth/login",
            json={"username": "new_user", "password": "Secure123!", "client": "ios"},
        ).json()["access_token"]
        record = store.create("owned", "Original", uid)
        data = {
            "old_password": "wrong",
            "password": "Updated456!",
            "password_confirmation": "Updated456!",
        }
        assert client.post("/api/auth/password", json=data).status_code == 400
        data["old_password"] = "Secure123!"
        data["password_confirmation"] = "Mismatch456!"
        assert client.post("/api/auth/password", json=data).status_code == 422
        data["password_confirmation"] = data["password"]
        changed = client.post("/api/auth/password", json=data)
        assert changed.status_code == 200 and changed.json()["user"]["id"] == uid
        assert not any(
            value in changed.text for value in ["Secure123!", "Updated456!", "access_token"]
        )
        assert client.get("/api/auth/me").json()["user"]["id"] == uid
        assert auth.resolve(token) is None and store.get(record["id"], uid)["title"] == "Original"
        assert (
            client.post(
                "/api/auth/login", json={"username": "new_user", "password": "Secure123!"}
            ).status_code
            == 401
        )
        assert (
            client.post(
                "/api/auth/login", json={"username": "new_user", "password": "Updated456!"}
            ).status_code
            == 200
        )
        with store.connect() as db:
            assert password_matches(
                "old",
                db.execute("SELECT password_hash FROM users WHERE username='Existing'").fetchone()[
                    0
                ],
            )


def test_old_password_failures_are_limited_and_do_not_change_hash(setup):
    store, auth, _ = setup
    user = auth.register("sample", "Secure123!", "Secure123!", "signup")["user"]
    for _ in range(5):
        assert (
            auth.change_password(user["id"], "wrong", "Updated456!", "Updated456!", "local")[
                "error"
            ]
            == "invalid_old_password"
        )
    assert (
        auth.change_password(user["id"], "Secure123!", "Updated456!", "Updated456!", "local")[
            "status"
        ]
        == 429
    )
    assert auth.login("sample", "Secure123!", "login")["user"]["id"] == user["id"]


def test_foreign_origin_registration_rejected_without_account(setup):
    store, _, app = setup
    with TestClient(app, base_url="https://testserver") as client:
        response = client.post(
            "/api/auth/register", json=payload(), headers={"Origin": "https://foreign.test"}
        )
        assert response.status_code == 403
        response = client.post(
            "/api/auth/register", json={"username": "sample", "password": "DoNotEcho123"}
        )
        assert (
            response.status_code == 403
            and response.json()["error"]["code"] == "registration_disabled"
            and "DoNotEcho123" not in response.text
        )
    with store.connect() as db:
        assert db.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 1
