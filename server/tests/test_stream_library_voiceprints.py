import asyncio
import json
import time
import uuid
from contextlib import asynccontextmanager

import pytest
from fastapi.testclient import TestClient

from glean.account_auth import AccountAuth, password_hash
from glean.core.config import Settings
from glean.core.doubao_cloud import request_config
from glean.simple_asr import create_app
from glean.simple_asr_store import RecordingStore


def test_no_stream_voiceprint_setting(monkeypatch):
    monkeypatch.setattr("glean.core.environment.load_project_env", lambda: None)
    monkeypatch.setenv("DOUBAO_ASR_STREAM_ALL_VOICEPRINTS", "1")
    assert not hasattr(Settings.from_env(), "doubao_asr_stream_all_voiceprints")
    wire = request_config(Settings(doubao_asr_speaker_info=True))["request"]
    assert wire["enable_speaker_info"] and wire["show_utterances"] and wire["enable_nonstream"]
    assert "voiceprints" not in wire and "ssd_mode" not in wire


def test_unrelated_env_file_is_rejected_without_loading(tmp_path, monkeypatch):
    from glean.core.environment import load_project_env

    monkeypatch.delenv("DOUBAO_ASR_STREAM_ALL_VOICEPRINTS", raising=False)
    env = tmp_path / "runtime.env"
    env.write_text("DOUBAO_ASR_STREAM_ALL_VOICEPRINTS=1\n")
    env.chmod(0o600)
    with pytest.raises(ValueError):
        load_project_env(env)
    import os

    assert "DOUBAO_ASR_STREAM_ALL_VOICEPRINTS" not in os.environ


@pytest.mark.parametrize("legacy_snapshot", [False, True])
def test_http_ws_ignores_voiceprint_library(tmp_path, monkeypatch, legacy_snapshot):
    store = RecordingStore(tmp_path / "r.sqlite3")
    auth = AccountAuth(store)
    auth.bootstrap("alice", password_hash("password"))
    seen = []
    finished = asyncio.Event()

    @asynccontextmanager
    async def provider(settings, task):
        seen.append(task)

        class Upstream:
            request_id = "fixture"
            logid = "fixture"

            async def send_audio(self, *args):
                pass

            async def end(self, *args):
                finished.set()

            async def messages(self):
                await finished.wait()
                yield {
                    "type": "final",
                    "request_id": "fixture",
                    "logid": "fixture",
                    "raw_result": {
                        "text": "本人、第二人、未知。",
                        "utterances": [
                            {"text": text, "additions": {"speaker_id": sid}}
                            for text, sid in [
                                ("本人", "opaque-self"),
                                ("第二人", "opaque-other"),
                                ("未知", "3"),
                            ]
                        ],
                    },
                }

        yield Upstream()

    app = create_app(
        Settings(doubao_asr_api_key="fixture"),
        store,
        auth_manager=auth,
        secure_cookies=False,
        session_factory=provider,
    )
    monkeypatch.setattr("glean.meeting_intelligence.Intelligence.schedule", lambda *a: None)
    with TestClient(app) as c:
        login = c.post(
            "/api/auth/login", json={"username": "alice", "password": "password", "client": "ios"}
        ).json()
        headers = {"Authorization": "Bearer " + login["access_token"]}
        uid = login["user"]["id"]
        ids = [uuid.uuid4().hex for _ in range(3)]
        with store.connect() as db:
            for i, (name, vendor, enabled) in enumerate(
                [
                    ("本人姓名", "opaque-self", 1),
                    ("第二人姓名", "opaque-other", 1),
                    ("关闭的人", "opaque-off", 0),
                ]
            ):
                db.execute(
                    "INSERT INTO voiceprints(id,owner_id,display_name,provider_name,provider_id,state,enabled,is_self,updated_at,before_fingerprint) VALUES(?,?,?,?,?,'active',?,?,?,?)",
                    (
                        ids[i],
                        uid,
                        name,
                        vendor,
                        "vendor-" + str(i),
                        enabled,
                        int(i == 0),
                        time.time(),
                        "fp",
                    ),
                )
        assert c.get("/api/asr/voiceprints", headers=headers).json()["stream_mode"] == "disabled"
        item = c.post(
            "/api/asr/recordings", json={"client_recording_id": "one"}, headers=headers
        ).json()
        rid = item["recording_id"]
        if legacy_snapshot:
            with store.connect() as db:
                db.execute(
                    "INSERT INTO recording_stream_voiceprints VALUES(?,?,?,1,?)",
                    (
                        rid,
                        uid,
                        json.dumps(
                            {
                                "person": {
                                    "id": ids[0],
                                    "provider_id": "vendor-0",
                                    "provider_name": "opaque-self",
                                },
                                "reason": None,
                            }
                        ),
                        "old-segment",
                    ),
                )
        with c.websocket_connect(item["stream_url"], headers=headers) as ws:
            opened = ws.receive_json()
            assert "stream_voiceprint" not in opened
            assert c.delete("/api/asr/voiceprints/" + ids[1], headers=headers).status_code == 200
            ws.send_bytes(bytes(4800))
            ws.send_json({"type": "finish"})
            while True:
                result = ws.receive_json()
                if result.get("is_final"):
                    break
            assert result["utterances"][0]["speaker_id"] == "opaque-self"
            assert result["utterances"][1]["speaker_id"] == "opaque-other"
            assert result["utterances"][2]["speaker_id"] == "3"
        assert "voiceprint_ids" not in seen[0] and "voiceprint_id" not in seen[0]
        saved = c.get(item["result_url"], headers=headers).json()["latest_result"]
        assert saved["is_final"]
        with store.connect() as db:
            assert db.execute("SELECT COUNT(*) FROM recording_stream_voiceprints").fetchone()[
                0
            ] == int(legacy_snapshot)
