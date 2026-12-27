import io
import time
import wave
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from glean.account_auth import AccountAuth, password_hash, password_matches
from glean.core.config import Settings
from glean.simple_asr import create_app
from glean.simple_asr_store import RecordingStore
from glean.stream_audio import StreamAudio, audio_status


def setup(tmp_path, exempt_username=None):
    store = RecordingStore(tmp_path / "records.sqlite3")
    auth = AccountAuth(store)
    auth.bootstrap("alice", password_hash("alice-password"))
    auth.bootstrap("bob", password_hash("bob-password"))
    settings = Settings(mode="test", asr_provider="doubao_cloud", doubao_asr_api_key="offline")
    if exempt_username:
        with store.connect() as db:
            uid = db.execute(
                "SELECT id FROM users WHERE username=?", (exempt_username,)
            ).fetchone()[0]
        settings = replace(settings, audio_quota_exempt_owner_ids=frozenset({uid}))
    app = create_app(settings, store, auth_manager=auth)
    return store, auth, app


def signin(c, name):
    r = c.post(
        "/api/auth/login", json={"username": name, "password": name + "-password", "client": "ios"}
    )
    assert r.status_code == 200
    return {"Authorization": "Bearer " + r.json()["access_token"]}


def wav():
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setparams((1, 2, 16000, 0, "NONE", ""))
        w.writeframes(bytes(3200))
    return b.getvalue()


def test_accounts_cookie_revocation_expiry_and_rate(tmp_path):
    store, auth, app = setup(tmp_path)
    with TestClient(app, base_url="https://testserver") as c:
        assert c.get("/api/asr/recordings").status_code == 401
        r = c.post("/api/auth/login", json={"username": "alice", "password": "alice-password"})
        assert r.json()["access_token"] is None
        assert all(
            x in r.headers["set-cookie"].lower() for x in ["secure", "httponly", "samesite=lax"]
        )
        assert c.get("/api/auth/me").json()["user"]["username"] == "alice"
        assert c.post("/api/auth/logout").json() == {"ok": True}
        assert c.get("/api/auth/me").status_code == 401
        h = signin(c, "alice")
        assert c.get("/api/auth/me", headers=h).status_code == 200
        with store.connect() as db:
            db.execute("UPDATE account_sessions SET expires_at=?", (time.time() - 1,))
        assert c.get("/api/auth/me", headers=h).status_code == 401
        for _ in range(5):
            assert (
                c.post("/api/auth/login", json={"username": "bob", "password": "wrong"}).status_code
                == 401
            )
        assert (
            c.post(
                "/api/auth/login", json={"username": "bob", "password": "bob-password"}
            ).status_code
            == 429
        )
        assert (
            "wrong"
            not in c.post(
                "/api/auth/login", json={"username": "bob", "password": "wrong", "client": 123}
            ).text
        )


def test_owner_audio_range_list_and_ws(tmp_path):
    store, auth, app = setup(tmp_path)
    with TestClient(app) as c:
        a = signin(c, "alice")
        b = signin(c, "bob")
        rid = c.post("/api/asr/recordings", json={"client_recording_id": "same"}, headers=a).json()[
            "recording_id"
        ]
        other = c.post(
            "/api/asr/recordings", json={"client_recording_id": "same"}, headers=b
        ).json()["recording_id"]
        assert rid != other
        url = "/api/asr/recordings/" + rid
        for suffix in ["", "/result", "/audio", "/audio-status"]:
            assert c.get(url + suffix, headers=b).status_code == 404
        assert (
            c.put(
                url + "/audio", content=wav(), headers={**b, "Content-Type": "audio/wav"}
            ).status_code
            == 404
        )
        with pytest.raises(WebSocketDisconnect) as exc:
            with c.websocket_connect(url + "/stream", headers=b):
                pass
        assert exc.value.code == 4404
        raw = wav()
        r = c.put(url + "/audio", content=raw, headers={**a, "Content-Type": "audio/wav"})
        assert r.status_code == 200 and r.json()["bytes"] == len(raw)
        assert c.get(url + "/audio", headers=a).content == raw
        r = c.get(url + "/audio", headers={**a, "Range": "bytes=40-49"})
        assert r.status_code == 206 and r.content == raw[40:50]
        assert r.headers["content-range"] == f"bytes 40-49/{len(raw)}"
        assert c.get(url + "/audio", headers={**a, "Range": "bytes=-10"}).content == raw[-10:]
        for value in ["bytes=999999-", "bytes=1-2,4-5", "bytes=-0"]:
            assert c.get(url + "/audio", headers={**a, "Range": value}).status_code == 416
        assert (
            c.put(
                url + "/audio", content=raw[:-10], headers={**a, "Content-Type": "audio/wav"}
            ).status_code
            == 422
        )
        assert c.get(url + "/audio", headers=a).content == raw
        row = c.get("/api/asr/recordings", headers=a).json()["items"][0]
        assert row["recording_id"] == rid and row["has_audio"] and row["duration_ms"] == 100
        assert c.get("/api/asr/recordings", headers=b).json()["items"][0]["recording_id"] == other


def test_password_hash_and_legacy_not_claimed(tmp_path):
    encoded = password_hash("secret")
    assert password_matches("secret", encoded) and not password_matches("other", encoded)
    import sqlite3

    path = tmp_path / "old.sqlite3"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE recordings(id TEXT PRIMARY KEY,client_id TEXT UNIQUE,title TEXT)")
        db.execute("INSERT INTO recordings VALUES ('old','old','old')")
    store = RecordingStore(path)
    assert store.get("old") is None
    with store.connect() as db:
        assert db.execute("SELECT count(*) FROM recordings_legacy_v0").fetchone()[0] == 1


def test_concurrent_recording_retry_returns_one_owner_recording(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    store = RecordingStore(tmp_path / "r.sqlite3")
    with ThreadPoolExecutor(max_workers=8) as pool:
        rows = list(pool.map(lambda _: store.create("same-client", "title", "owner"), range(16)))
    assert len({r["id"] for r in rows}) == 1
    assert store.create("same-client", "title", "other")["id"] != rows[0]["id"]


def test_active_session_slides_cookie_and_never_revives_expired_or_revoked(tmp_path):
    import hashlib

    store, auth, app = setup(tmp_path)
    with TestClient(app, base_url="https://testserver") as c:
        c.post("/api/auth/login", json={"username": "alice", "password": "alice-password"})
        token = c.cookies.get("glean_session")
        digest = hashlib.sha256(token.encode()).hexdigest()
        with store.connect() as db:
            db.execute(
                "UPDATE account_sessions SET expires_at=? WHERE token_hash=?",
                (int(time.time()) + 60, digest),
            )
        r = c.get("/api/auth/me")
        assert r.status_code == 200
        assert r.json()["expires_at"] > time.time() + 6 * 86400
        assert "Max-Age=" in r.headers["set-cookie"] and "HttpOnly" in r.headers["set-cookie"]
        assert auth.resolve(token)["expires_at"] == r.json()["expires_at"]
        r = c.post("/api/auth/logout")
        assert r.status_code == 200 and "Max-Age=0" in r.headers["set-cookie"]
        assert auth.resolve(token) is None
        token = auth.login("alice", "alice-password", "test")["access_token"]
        with store.connect() as db:
            db.execute("UPDATE account_sessions SET expires_at=?", (time.time() - 1,))
        assert auth.resolve(token) is None


def test_recovery_notice_tracks_owner_deletion_and_restore(tmp_path):
    store, auth, app = setup(tmp_path)
    with TestClient(app) as c:
        a = signin(c, "alice")
        b = signin(c, "bob")
        rid = c.post(
            "/api/asr/recordings", json={"client_recording_id": "recovery-dismissal"}, headers=a
        ).json()["recording_id"]
        url = "/api/asr/recordings/" + rid
        assert c.get(url + "/recovery-status", headers=a).json() == {"dismissed": False}
        assert c.get(url + "/recovery-status", headers=b).status_code == 404
        assert c.post(url + "/trash", headers=a).status_code == 200
        assert c.get(url + "/recovery-status", headers=a).json() == {"dismissed": True}
        assert c.post(url + "/restore", headers=a).status_code == 200
        assert c.get(url + "/recovery-status", headers=a).json() == {"dismissed": False}


@pytest.mark.parametrize("suffix", ["audio", "file", "stream"])
def test_audio_quota_exemption_is_owner_specific(tmp_path, suffix):
    from glean.audio_storage import OWNER_QUOTA

    store, _, app = setup(tmp_path, exempt_username="alice")
    with store.connect() as db:
        exempt_owner_ids = frozenset(
            {db.execute("SELECT id FROM users WHERE username='alice'").fetchone()[0]}
        )
    raw = wav()
    with TestClient(app) as client:
        for name, expected in [("alice", True), ("bob", False)]:
            headers = signin(client, name)
            uid = client.get("/api/auth/me", headers=headers).json()["user"]["id"]
            prior = store.create("earlier", "Earlier audio", uid)
            with store.connect() as db:
                db.execute(
                    "UPDATE recordings SET audio_size=? WHERE id=?", (OWNER_QUOTA, prior["id"])
                )
            rid = store.create("next", "Next audio", uid)["id"]
            if suffix == "stream":
                writer = StreamAudio(store, uid, rid, exempt_owner_ids=exempt_owner_ids)
                try:
                    writer.append(1, 0, raw[44:])
                    if expected:
                        assert writer.commit(1, 1600)["bytes"] == len(raw)
                    else:
                        with pytest.raises(ValueError, match="audio_quota_exceeded"):
                            writer.commit(1, 1600)
                finally:
                    writer.close()
            else:
                response = client.put(
                    f"/api/asr/recordings/{rid}/{suffix}",
                    content=raw,
                    headers={**headers, "Content-Type": "audio/wav"},
                )
                assert response.status_code == (200 if expected else 413), response.text
                if not expected:
                    assert response.json()["error"]["code"] == "audio_quota_exceeded"
            assert audio_status(store, uid, rid)["stored"] == expected
