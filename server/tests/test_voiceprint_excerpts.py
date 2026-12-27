import hashlib
import io
import json
import math
import time
import wave

import httpx
import pytest
from fastapi.testclient import TestClient
from test_voiceprints import Provider, service

from glean.account_auth import AccountAuth, password_hash
from glean.core.config import Settings
from glean.core.domain import Problem
from glean.simple_asr import create_app
from glean.simple_asr_store import RecordingStore
from glean.speakers import projected_utterances
from glean.voiceprint_excerpts import ExcerptRequest, generate_excerpt, plan_excerpt
from glean.voiceprints import Enrollment


def seed(store, owner="alice", turns=None, silent=False):
    row = store.create("excerpt-" + str(time.time_ns()), "片段测试", owner)
    rid = row["id"]
    path = store.path.parent / "audio" / owner
    path.mkdir(parents=True, exist_ok=True)
    samples = (
        bytes(12 * 32000)
        if silent
        else b"".join(
            int(math.sin(i * 2 * math.pi * 220 / 16000) * 6000).to_bytes(2, "little", signed=True)
            for i in range(12 * 16000)
        )
    )
    stream = io.BytesIO()
    with wave.open(stream, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(samples)
    data = stream.getvalue()
    (path / (rid + ".wav")).write_bytes(data)
    turns = turns or [
        (0, 2000, "a", "第一句话"),
        (2000, 4000, "b", "其他人发言"),
        (5000, 9000, "a", "同一个人补充的完整内容"),
    ]
    result = {
        "recording_id": rid,
        "version": 1,
        "text": "测试",
        "is_final": True,
        "utterances": [
            {"start_ms": a, "end_ms": b, "speaker_id": sid, "text": text}
            for a, b, sid, text in turns
        ],
    }
    with store.connect() as db:
        db.execute(
            "UPDATE recordings SET status='completed',latest_result=?,version=1,audio_size=?,audio_sha256=?,duration_ms=12000,speaker_mapping=? WHERE id=?",
            (
                json.dumps(result),
                len(data),
                hashlib.sha256(data).hexdigest(),
                json.dumps({"a": "测试姓名", "b": "其他人"}),
                rid,
            ),
        )
    row = store.get(rid, owner)
    body = ExcerptRequest(
        utterance_id=projected_utterances(row)[0]["utterance_id"], version=1, assignment_revision=0
    )
    return row, body, samples


def read(v, meta):
    with wave.open(str(v.root / (meta["sample_id"] + ".wav")), "rb") as w:
        assert (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (16000, 1, 2)
        return w.readframes(w.getnframes())


@pytest.mark.asyncio
async def test_short_auto_uses_other_same_speaker_actual_audio_and_repeat_option(tmp_path):
    v, _ = service(tmp_path)
    row, body, pcm = seed(v.store)
    result = await generate_excerpt(v, "alice", row["id"], body)
    assert (
        result["supplemented_count"] == 1
        and result["repeat_count"] == 0
        and result["duration"] == 6
        and result["display_name"] == "测试姓名"
    )
    assert read(v, result) == pcm[:64000] + pcm[160000:288000]
    direct = await generate_excerpt(
        v, "alice", row["id"], body.model_copy(update={"strategy": "repeat"})
    )
    assert (
        direct["supplemented_count"] == 0
        and direct["repeat_count"] == 2
        and read(v, direct) == pcm[:64000] * 3
    )


@pytest.mark.asyncio
async def test_auto_still_short_repeats_current_after_real_supplement(tmp_path):
    v, _ = service(tmp_path)
    row, body, pcm = seed(v.store, turns=[(0, 2000, "a", "目标"), (5000, 6000, "a", "补充")])
    r = await generate_excerpt(v, "alice", row["id"], body)
    assert r["real_duration"] == 3 and r["duration"] == 5 and r["repeat_count"] == 1
    assert read(v, r) == pcm[:64000] + pcm[160000:192000] + pcm[:64000]


@pytest.mark.asyncio
@pytest.mark.parametrize("unknown", [None, ""])
async def test_unknown_not_merged_and_silence_rejected(tmp_path, unknown):
    v, _ = service(tmp_path)
    row, body, _ = seed(
        v.store, turns=[(0, 2000, unknown, "目标"), (5000, 9000, unknown, "不明身份")]
    )
    r = await generate_excerpt(v, "alice", row["id"], body)
    assert r["supplemented_count"] == 0 and r["repeat_count"] == 2
    row, body, _ = seed(v.store, silent=True)
    with pytest.raises(Problem) as e:
        await generate_excerpt(v, "alice", row["id"], body)
    assert e.value.code == "voiceprint_silent"


@pytest.mark.asyncio
async def test_source_revision_guard_and_stale_sample_no_provider_call(tmp_path):
    v, p = service(tmp_path)
    row, body, _ = seed(v.store)
    meta = await generate_excerpt(v, "alice", row["id"], body)
    with v.store.connect() as db:
        db.execute("UPDATE recordings SET assignment_revision=1 WHERE id=?", (row["id"],))
    with pytest.raises(Problem) as e:
        await v.enroll(
            "alice",
            Enrollment(
                display_name="新姓名",
                sample_id=meta["sample_id"],
                consent=True,
                client_request_id="request-original",
            ),
        )
    assert e.value.code == "voiceprint_source_changed" and p.calls == []
    with pytest.raises(Problem):
        await generate_excerpt(v, "alice", row["id"], body)


@pytest.mark.parametrize(
    "turns",
    [
        [(-100, 2000, "a", "非法")],
        [(0, 13000, "a", "越界")],
        [(0, 4000, "a", "甲"), (3000, 6000, "b", "重叠")],
        [(0, 200, "a", "短")],
    ],
)
def test_invalid_time_and_overlap_never_prepare(turns, tmp_path):
    v, _ = service(tmp_path)
    row, body, _ = seed(v.store, turns=turns)
    with pytest.raises(Problem):
        plan_excerpt(row, body)


@pytest.mark.asyncio
async def test_no_audio_final_or_cross_owner_and_limit(tmp_path):
    v, _ = service(tmp_path)
    row, body, _ = seed(v.store)
    with pytest.raises(Problem) as e:
        await generate_excerpt(v, "bob", row["id"], body)
    assert e.value.status == 404
    for _ in range(5):
        await generate_excerpt(v, "alice", row["id"], body)
    with pytest.raises(Problem) as e:
        await generate_excerpt(v, "alice", row["id"], body)
    assert e.value.status == 429
    with v.store.connect() as db:
        db.execute("UPDATE recordings SET audio_size=0 WHERE id=?", (row["id"],))
    with pytest.raises(Problem):
        plan_excerpt(v.store.get(row["id"]), body)


@pytest.mark.asyncio
async def test_registration_existing_update_and_idempotency_expiry(tmp_path):
    v, p = service(tmp_path)
    row, body, _ = seed(v.store)
    meta = await generate_excerpt(v, "alice", row["id"], body)
    b = Enrollment(
        display_name="已记住",
        sample_id=meta["sample_id"],
        consent=True,
        client_request_id="idempotent-register",
    )
    person = await v.enroll("alice", b)
    assert person["state"] == "active" and person["enabled"] and not person["is_self"]
    assert (await v.enroll("alice", b))["id"] == person["id"]
    assert len([c for c in p.calls if c[0] == "UpdateVoiceprint"]) == 1
    await v.set_self("alice", person["id"])
    meta = await generate_excerpt(v, "alice", row["id"], body)
    updated = await v.enroll(
        "alice",
        Enrollment(
            display_name="不要改姓名",
            sample_id=meta["sample_id"],
            consent=True,
            client_request_id="update-register",
        ),
        person["id"],
    )
    assert updated["is_self"] and updated["display_name"] == "已记住"
    assert not (v.root / (meta["sample_id"] + ".wav")).exists()
    with v.store.connect() as db:
        assert db.execute("SELECT count(*) FROM voiceprint_excerpt_sources").fetchone()[0] == 0


def test_http_menu_contract_preview_discard_and_real_registration_flow(tmp_path, monkeypatch):
    store = RecordingStore(tmp_path / "db.sqlite3")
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
    p = Provider()
    app.state.voiceprints.transport = httpx.MockTransport(p)
    monkeypatch.setattr("glean.meeting_intelligence.Intelligence.schedule", lambda *a: None)
    with TestClient(app) as c:

        def login(who):
            return c.post(
                "/api/auth/login", json={"username": who, "password": "password", "client": "ios"}
            ).json()

        a = login("alice")
        b = login("bob")
        ha = {"Authorization": "Bearer " + a["access_token"]}
        hb = {"Authorization": "Bearer " + b["access_token"]}
        row, body, _ = seed(store, a["user"]["id"])
        url = "/api/asr/recordings/" + row["id"] + "/voiceprint-samples"
        assert c.post(url, json=body.model_dump(), headers=hb).status_code == 404
        assert c.post(url, json={**body.model_dump(), "start_ms": 0}, headers=ha).status_code == 422
        response = c.post(url, json=body.model_dump(), headers=ha)
        assert response.status_code == 201
        meta = response.json()
        assert c.get(meta["audio_url"], headers=hb).status_code == 404
        r = c.get(meta["audio_url"], headers=ha)
        assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
        assert (
            c.delete("/api/asr/voiceprint-samples/" + meta["sample_id"], headers=hb).status_code
            == 204
        )
        assert c.get(meta["audio_url"], headers=ha).status_code == 200
        enrolled = c.post(
            "/api/asr/voiceprints",
            json={
                "display_name": "片段人物",
                "sample_id": meta["sample_id"],
                "client_request_id": "sample-register",
                "consent": True,
            },
            headers=ha,
        ).json()
        assert enrolled["state"] == "active"
        assert c.get(meta["audio_url"], headers=ha).status_code == 404
        fresh = c.post(url, json=body.model_dump(), headers=ha).json()
        assert (
            c.delete("/api/asr/voiceprint-samples/" + fresh["sample_id"], headers=ha).status_code
            == 204
        )
        assert c.get(fresh["audio_url"], headers=ha).status_code == 404
