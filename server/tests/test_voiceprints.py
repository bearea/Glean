import hashlib
import io
import json
import math
import time
import uuid
import wave

import httpx
import pytest
from fastapi.testclient import TestClient

from glean.account_auth import AccountAuth, password_hash
from glean.core.config import Settings
from glean.core.domain import Problem
from glean.file_asr import FileASR
from glean.simple_asr import create_app, normalized
from glean.simple_asr_store import RecordingStore
from glean.voiceprints import Enrollment, Voiceprints, convert_sample


class Provider:
    def __init__(self):
        self.people = {}
        self.calls = []
        self.timeout_create = False

    def __call__(self, request):
        assert request.headers["X-Api-Key"] == "fixture"
        body = json.loads(request.content)
        action = request.url.params["Action"]
        self.calls.append((action, body))
        if action == "UpdateVoiceprint":
            if body["Action"] == 0:
                identity = str(uuid.uuid4())
                self.people[identity] = {
                    "SpeakID": identity,
                    "SpeakerName": body["SpeakerName"],
                    "Status": 1,
                    "Embedding": [len(self.people) + 1],
                }
                if self.timeout_create:
                    raise httpx.ReadTimeout("ambiguous")
                result = {"Code": 1000, "SpeakID": identity}
            elif body["Action"] == 1:
                self.people[body["SpeakId"]]["Embedding"] = [99]
                result = {"Code": 1000, "SpeakID": body["SpeakId"]}
            else:
                self.people.pop(body["SpeakId"], None)
                result = {"Code": 1000}
        elif action == "GetVoiceprint":
            result = {
                "Code": 1000,
                "AudioEmbedding": [self.people[i] for i in body["SpeakIdList"] if i in self.people],
            }
        else:
            result = {
                "Code": 1000,
                "TotalCount": len(self.people),
                "AudioEmbedding": list(self.people.values()),
            }
        return httpx.Response(
            200, json={"Result": result, "ResponseMetadata": {"RequestId": "fixture"}}
        )


def service(tmp_path, provider=None):
    provider = provider or Provider()
    store = RecordingStore(tmp_path / "r.sqlite3")
    return Voiceprints(
        store,
        Settings(
            public_origin="https://example.test",
            file_asr_provider="doubao",
            file_asr_key="fixture",
            voiceprint_key="fixture",
            doubao_asr_api_key="fixture",
        ),
        transport=httpx.MockTransport(provider),
    ), provider


def sample(v, owner="alice"):
    identity = uuid.uuid4().hex
    (v.root / (identity + ".wav")).write_bytes(b"fixture-sample")
    with v.store.connect() as db:
        db.execute(
            "INSERT INTO voiceprint_samples(id,owner_id,expires_at,duration) VALUES(?,?,?,?)",
            (identity, owner, time.time() + 1800, 10),
        )
    return identity


def body(v, name="同名", owner="alice", request_id=None):
    return Enrollment(
        display_name=name,
        sample_id=sample(v, owner),
        consent=True,
        client_request_id=request_id or uuid.uuid4().hex,
    )


@pytest.mark.asyncio
async def test_multi_person_owner_identity_and_idempotency_history(tmp_path):
    v, p = service(tmp_path)
    first_body = body(v)
    first = await v.enroll("alice", first_body)
    second = await v.enroll("alice", body(v))
    other = await v.enroll("bob", body(v, owner="bob"))
    assert first["state"] == "active" and second["state"] == "active"
    assert first["provider_id"] != second["provider_id"]
    with v.store.connect() as db:
        snap = v.snapshot(db, "alice")
        assert len(snap) == 2 and len({x["provider_name"] for x in snap}) == 2
        assert other["provider_id"] not in {x["provider_id"] for x in snap}
    assert "Embedding" not in str(v.listing("alice")) and "AudioUrl" not in str(v.listing("alice"))
    with pytest.raises(Problem) as exc:
        v.get("bob", first["id"])
    assert exc.value.status == 404
    await v.enroll("alice", body(v), first["id"])
    calls = len(p.calls)
    repeated = await v.enroll("alice", first_body)
    assert repeated["id"] == first["id"] and len(p.calls) == calls
    assert repeated["version"] == 2
    assert not (v.root / (first_body.sample_id + ".wav")).exists()
    deleted = await v.delete("alice", first["id"])
    assert deleted["state"] == "deleted"
    calls = len(p.calls)
    assert (await v.enroll("alice", first_body))["state"] == "deleted" and len(p.calls) == calls


@pytest.mark.asyncio
async def test_timeout_is_durable_and_read_only_reconciliation_no_duplicate(tmp_path):
    p = Provider()
    p.timeout_create = True
    v, p = service(tmp_path, p)
    b = body(v)
    unknown = await v.enroll("alice", b)
    assert unknown["state"] == "uncertain" and not unknown["enabled"]
    assert (await v.enroll("alice", b))["id"] == unknown["id"]
    with v.store.connect() as db:
        assert not v.snapshot(db, "alice")
    verified = await v.reconcile("alice", unknown["id"])
    assert verified["state"] == "active"
    assert len([c for c in p.calls if c[0] == "UpdateVoiceprint"]) == 1
    assert not (v.root / (b.sample_id + ".wav")).exists()


@pytest.mark.asyncio
async def test_scope_consent_limit_and_foreign_sample(tmp_path):
    v, p = service(tmp_path)
    with pytest.raises(Problem):
        await v.enroll("alice", body(v, owner="bob"))
    b = body(v)
    b.consent = False
    with pytest.raises(Problem):
        await v.enroll("alice", b)
    assert p.calls == []
    with v.store.connect() as db:
        for n in range(50):
            db.execute(
                "INSERT INTO voiceprints(id,owner_id,display_name,provider_name,state,updated_at) VALUES(?,?,?,?,?,?)",
                (str(n), "alice", "人", "name" + str(n), "active", time.time()),
            )
    with pytest.raises(Problem) as e:
        await v.enroll("alice", body(v))
    assert e.value.code == "voiceprint_limit" and p.calls == []


def wav_bytes(seconds=6, silent=False):
    import struct

    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setparams((1, 2, 16000, 0, "NONE", ""))
        w.writeframes(
            b"".join(
                struct.pack("<h", 0 if silent else int(3000 * math.sin(i * 0.17)))
                for i in range(int(seconds * 16000))
            )
        )
    return b.getvalue()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "seconds,silent,code",
    [
        (2, False, "voiceprint_duration"),
        (31, False, "voiceprint_duration"),
        (6, True, "voiceprint_silent"),
    ],
)
async def test_invalid_samples_rejected_before_provider(tmp_path, seconds, silent, code):
    source = tmp_path / "in.wav"
    source.write_bytes(wav_bytes(seconds, silent))
    with pytest.raises(Problem) as e:
        await convert_sample(source, tmp_path / "out.wav")
    assert e.value.code == code


@pytest.mark.asyncio
async def test_disabled_and_renamed_snapshot_is_frozen(tmp_path):
    v, p = service(tmp_path)
    first = await v.enroll("alice", body(v))
    with v.store.connect() as db:
        before = v.snapshot(db, "alice")
        db.execute(
            "UPDATE voiceprints SET enabled=0,display_name=? WHERE id=?", ("新姓名", first["id"])
        )
        assert v.snapshot(db, "alice") == []
    assert before[0]["display_name"] == "同名"


@pytest.mark.parametrize("duration_ms", [6000, 600000])
def test_http_management_source_capability_and_file_matching(tmp_path, monkeypatch, duration_ms):
    provider = Provider()
    seen = []

    class Library(Voiceprints):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw, transport=httpx.MockTransport(provider))

    def official(req):
        payload = json.loads(req.content)
        seen.append(payload)
        if req.url.path.endswith("submit"):
            assert len(payload["request"]["voiceprints"]) == 2
            assert payload["request"]["ssd_version"] == "300"
            assert "ssd_mode" not in payload["request"]
            names = [x["SpeakerName"] for x in provider.people.values()]
            official.names = names
            return httpx.Response(200, headers={"X-Api-Status-Code": "20000000"}, json={})
        return httpx.Response(
            200,
            headers={"X-Api-Status-Code": "20000000"},
            json={
                "result": {
                    "text": "第一人。第二人。陌生人。",
                    "utterances": [
                        {"text": "第一人。", "additions": {"speaker": official.names[0]}},
                        {"text": "第二人。", "additions": {"speaker": official.names[1]}},
                        {"text": "陌生人。", "additions": {"speaker": "3"}},
                    ],
                }
            },
        )

    class Files(FileASR):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw, transport=httpx.MockTransport(official), poll_seconds=0.001)

    monkeypatch.setattr("glean.simple_asr.Voiceprints", Library)
    monkeypatch.setattr("glean.simple_asr.FileASR", Files)
    monkeypatch.setattr("glean.meeting_intelligence.Intelligence.schedule", lambda *a: None)
    store = RecordingStore(tmp_path / "r.sqlite3")
    auth = AccountAuth(store)
    for user in ["alice", "bob"]:
        auth.bootstrap(user, password_hash("password"))
    app = create_app(
        Settings(
            public_origin="https://example.test",
            file_asr_provider="doubao",
            file_asr_key="fixture",
            voiceprint_key="fixture",
            doubao_asr_api_key="fixture",
        ),
        store,
        auth_manager=auth,
        secure_cookies=False,
    )
    with TestClient(app) as c:

        def login(name):
            return {
                "Authorization": "Bearer "
                + c.post(
                    "/api/auth/login",
                    json={"username": name, "password": "password", "client": "ios"},
                ).json()["access_token"]
            }

        a = login("alice")
        b = login("bob")
        base = "/api/asr/voiceprints"
        assert c.get(base).status_code == 401
        assert c.post(base + "/samples", content=wav_bytes(2), headers=a).status_code == 422
        ids = []
        for n in range(2):
            uploaded = c.post(
                base + "/samples", content=wav_bytes(), headers={**a, "Content-Type": "audio/wav"}
            ).json()
            enroll = {
                "display_name": "同名",
                "sample_id": uploaded["sample_id"],
                "consent": True,
                "client_request_id": uuid.uuid4().hex,
            }
            assert c.post(base, json=enroll, headers=b).status_code == 409
            r = c.post(base, json=enroll, headers=a)
            assert r.status_code == 200, r.text
            ids.append(r.json()["id"])
        assert (
            len(c.get(base, headers=a).json()["items"]) == 2
            and not c.get(base, headers=b).json()["items"]
        )
        assert (
            c.patch(
                base + "/" + ids[0] + "/enabled", json={"enabled": False}, headers=b
            ).status_code
            == 404
        )
        assert (
            c.patch(
                base + "/" + ids[0] + "/name", json={"display_name": "新姓名"}, headers=a
            ).json()["display_name"]
            == "新姓名"
        )
        rid = c.post(
            "/api/asr/recordings",
            json={"client_recording_id": "import", "source_type": "audio_import"},
            headers=a,
        ).json()["recording_id"]
        url = "/api/asr/recordings/" + rid
        assert (
            c.put(
                url + "/file", content=wav_bytes(), headers={**a, "Content-Type": "audio/wav"}
            ).status_code
            == 200
        )
        # Vary metadata only: this fixture verifies the application request, not cloud accuracy.
        with store.connect() as db:
            db.execute("UPDATE recordings SET duration_ms=? WHERE id=?", (duration_ms, rid))
        assert c.post(url + "/file-transcription", headers=a).status_code == 202
        for _ in range(100):
            if c.get(url + "/file-transcription", headers=a).json()["status"] == "completed":
                break
            time.sleep(0.005)
        result = c.get(url + "/result", headers=a).json()["latest_result"]
        assert result["is_final"]
        assert (
            result["utterances"][0]["speaker_id"].startswith("person:")
            and result["utterances"][2]["speaker_id"] == "3"
        )
        assert result["raw_result"]["utterances"][0]["additions"]["speaker"].startswith("vp_")
        speakers = c.get(url + "/speakers", headers=a).json()
        assert {"新姓名", "同名"} <= {p["display_name"] for p in speakers["participants"]}
        with store.connect() as db:
            token = "a" * 43
            identity = uuid.uuid4().hex
            path = app.state.voiceprints.root / (identity + ".wav")
            path.write_bytes(wav_bytes())
            db.execute(
                "INSERT INTO voiceprint_samples(id,owner_id,expires_at,duration,token_hash) VALUES(?,?,?,?,?)",
                (
                    identity,
                    "alice",
                    time.time() + 60,
                    6,
                    hashlib.sha256(token.encode()).hexdigest(),
                ),
            )
            db.execute(
                "UPDATE voiceprints SET state='pending',sample_id=? WHERE id=?", (identity, ids[0])
            )
        assert c.get("/api/asr/voiceprint-source/" + token).status_code == 200
        assert c.get("/api/asr/voiceprint-source/" + "b" * 43).status_code == 404
        with store.connect() as db:
            db.execute("UPDATE voiceprints SET state='active' WHERE id=?", (ids[0],))
        assert c.get("/api/asr/voiceprint-source/" + token).status_code == 404
        assert c.delete(base + "/" + ids[0], headers=a).json()["state"] == "deleted"
        assert len(c.get(base, headers=a).json()["items"]) == 1


@pytest.mark.asyncio
async def test_active_file_jobs_block_reenrollment_and_delete(tmp_path):
    v, p = service(tmp_path)
    person = await v.enroll("alice", body(v))

    class Engine:
        def schedule(self, *a):
            pass

    FileASR(
        v.store,
        Settings(
            public_origin="https://example.test",
            file_asr_provider="doubao",
            file_asr_key="fixture",
            voiceprint_key="fixture",
        ),
        Engine(),
        normalized,
    )
    with v.store.connect() as db:
        db.execute(
            "INSERT INTO file_voiceprint_snapshots VALUES(?,?)",
            ("r", json.dumps([{"id": person["id"]}])),
        )
        db.execute(
            "INSERT INTO file_jobs VALUES(?,?,?,?,?,?,?,?)",
            ("r", "alice", "queued", "request", None, time.time() + 100, None, None),
        )
    with pytest.raises(Problem) as error:
        await v.delete("alice", person["id"])
    assert error.value.code == "voiceprint_in_use"
    with pytest.raises(Problem):
        await v.enroll("alice", body(v), person["id"])
    assert v.get("alice", person["id"])["state"] == "active"


@pytest.mark.asyncio
async def test_uploaded_playlist_cannot_read_server_audio(tmp_path):
    private = tmp_path / "private.wav"
    private.write_bytes(wav_bytes())
    playlist = tmp_path / "sample.input"
    playlist.write_text("#EXTM3U\n#EXTINF:6,private\n" + str(private) + "\n")
    with pytest.raises(Problem) as error:
        await convert_sample(playlist, tmp_path / "out.wav")
    assert error.value.code == "voiceprint_invalid_audio"


@pytest.mark.asyncio
async def test_reenrollment_preserves_disabled_preference_and_records_consent(tmp_path):
    v, p = service(tmp_path)
    person = await v.enroll("alice", body(v))
    with v.store.connect() as db:
        db.execute("UPDATE voiceprints SET enabled=0 WHERE id=?", (person["id"],))
    updated = await v.enroll("alice", body(v), person["id"])
    assert updated["state"] == "active" and updated["enabled"] == 0
    with v.store.connect() as db:
        operations = db.execute(
            "SELECT consented_at FROM voiceprint_operations WHERE person_id=?", (person["id"],)
        ).fetchall()
    assert len(operations) == 2 and all(r["consented_at"] > 0 for r in operations)
