import asyncio
import hashlib
import io
import json
import time
import wave

import httpx
import pytest
from fastapi.testclient import TestClient

from glean.account_auth import AccountAuth, password_hash
from glean.core.config import Settings
from glean.core.doubao_cloud import request_config
from glean.file_asr import FileASR
from glean.simple_asr import create_app
from glean.simple_asr_store import RecordingStore


def audio():
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setparams((1, 2, 16000, 0, "NONE", ""))
        w.writeframes(bytes(3200))
    return b.getvalue()


@pytest.mark.parametrize("duration_ms", [100, 180001, 3600000])
def test_file_original_upload_official_submit_query_owner_hotwords(
    tmp_path, monkeypatch, duration_ms
):
    seen = []
    query = 0

    def official(request):
        nonlocal query
        body = json.loads(request.content)
        seen.append((str(request.url), body))
        assert (
            request.headers["X-Api-Resource-Id"] == "volc.seedasr.auc"
            and request.headers["X-Api-Key"] == "fixture"
        )
        if request.url.path.endswith("submit"):
            assert body["audio"]["format"] == "wav"
            assert body["request"]["ssd_version"] == "300"
            assert "ssd_mode" not in body["request"] and "voiceprints" not in body["request"]
            assert json.loads(body["request"]["corpus"]["context"]) == {
                "hotwords": [{"word": "测试专名"}]
            }
            assert body["audio"]["url"].startswith("https://example.test/api/asr/file-source/")
            return httpx.Response(200, headers={"X-Api-Status-Code": "20000000"}, content=b"")
        query += 1
        return httpx.Response(
            200,
            headers={
                "X-Api-Status-Code": "20000001" if query == 1 else "20000000",
                "X-Tt-Logid": "FIXTURE",
            },
            json={}
            if query == 1
            else {
                "result": {
                    "text": "测试专名",
                    "utterances": [
                        {
                            "text": "测试专名",
                            "start_time": 0,
                            "end_time": 100,
                            "additions": {"speaker_id": "0"},
                            "words": [{"text": "测试", "start_time": 0, "end_time": 50}],
                        }
                    ],
                }
            },
        )

    class FakeFile(FileASR):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw, transport=httpx.MockTransport(official), poll_seconds=0.01)

    monkeypatch.setattr("glean.simple_asr.FileASR", FakeFile)
    store = RecordingStore(tmp_path / "r.sqlite3")
    auth = AccountAuth(store)
    for user in ["alice", "bob"]:
        auth.bootstrap(user, password_hash("password"))
    app = create_app(
        Settings(
            public_origin="https://example.test",
            file_asr_provider="doubao",
            file_asr_key="fixture",
            doubao_asr_api_key="fixture",
        ),
        store,
        auth_manager=auth,
        secure_cookies=False,
    )
    with TestClient(app) as c:

        def login(user):
            return {
                "Authorization": "Bearer "
                + c.post(
                    "/api/auth/login",
                    json={"username": user, "password": "password", "client": "ios"},
                ).json()["access_token"]
            }

        a = login("alice")
        b = login("bob")
        assert c.put(
            "/api/asr/hotwords", json={"items": ["测试专名", "测试专名"]}, headers=a
        ).json()["items"] == ["测试专名"]
        assert c.get("/api/asr/hotwords", headers=b).json()["items"] == []
        rid = c.post("/api/asr/recordings", json={"client_recording_id": "file"}, headers=a).json()[
            "recording_id"
        ]
        base = "/api/asr/recordings/" + rid
        assert (
            c.post(
                "/api/asr/recordings",
                json={"client_recording_id": "bad", "hotwords": ["x" * 51]},
                headers=a,
            ).status_code
            == 422
        )
        raw = audio()
        assert (
            c.put(
                base + "/file", content=raw, headers={**b, "Content-Type": "audio/wav"}
            ).status_code
            == 404
        )
        r = c.put(base + "/file", content=raw, headers={**a, "Content-Type": "audio/wav"})
        assert r.status_code == 200 and r.json()["sha256"] == hashlib.sha256(raw).hexdigest()
        assert c.get(base + "/audio", headers=a).content == raw
        assert (
            c.put(
                base + "/file", content=raw, headers={**a, "Content-Type": "audio/wav"}
            ).status_code
            == 200
        )
        assert (
            c.put(
                base + "/file", content=raw[:-2], headers={**a, "Content-Type": "audio/wav"}
            ).status_code
            == 409
        )
        assert c.get(base, headers=a).json()["status"] == "file_uploaded"
        # Fixture metadata exercises short/long request selection without generating hour-long audio.
        with store.connect() as db:
            db.execute("UPDATE recordings SET duration_ms=? WHERE id=?", (duration_ms, rid))
        assert c.post(base + "/file-transcription", headers=a).status_code == 202
        for _ in range(100):
            status = c.get(base + "/file-transcription", headers=a).json()
            if status["status"] == "completed":
                break
            time.sleep(0.01)
        assert status["status"] == "completed", status
        result = c.get(base + "/result", headers=a).json()["latest_result"]
        assert all(u["definite"] for u in result["utterances"])
        assert "definite" not in result["raw_result"]["utterances"][0]
        assert (
            result["is_final"]
            and result["utterances"][0]["speaker_id"] == "0"
            and result["utterances"][0]["words"][0]["end_ms"] == 50
        )
        assert c.post(base + "/file-transcription", headers=a).status_code == 202
        assert len(seen) == 3
        token = seen[0][1]["audio"]["url"].rsplit("/", 1)[-1]
        assert c.get("/api/asr/file-source/" + token).status_code == 404
        assert c.get(base + "/file-transcription", headers=b).status_code == 404
        assert c.get(base + "/audio", headers={**a, "Range": "bytes=0-43"}).content == raw[:44]
        first = c.get(base + "/audio", headers=a)
        tag = first.headers["etag"]
        assert first.headers["cache-control"] == "private, no-cache"
        cached = c.get(base + "/audio", headers={**a, "If-None-Match": tag})
        assert cached.status_code == 304 and not cached.content
        assert c.get(base + "/audio", headers={**b, "If-None-Match": tag}).status_code == 404
        assert (
            c.get(
                base + "/audio", headers={**a, "Range": "bytes=0-43", "If-Range": tag}
            ).status_code
            == 206
        )
        changed = c.get(base + "/audio", headers={**a, "Range": "bytes=0-43", "If-Range": '"old"'})
        assert changed.status_code == 200 and changed.content == raw

    config = request_config(
        Settings(
            public_origin="https://example.test",
            file_asr_provider="doubao",
            file_asr_key="fixture",
        ),
        ["测试专名"],
    )
    assert json.loads(config["request"]["corpus"]["context"]) == {
        "hotwords": [{"word": "测试专名"}]
    }


@pytest.mark.asyncio
async def test_restart_submitting_only_queries_never_resubmits(tmp_path):
    from glean.simple_asr import normalized

    store = RecordingStore(tmp_path / "r.sqlite3")
    row = store.create("one", "", "owner")

    class Engine:
        def schedule(self, *a):
            pass

    calls = []

    def remote(request):
        calls.append(request.url.path)
        return httpx.Response(200, headers={"X-Api-Status-Code": "20000003"}, json={})

    service = FileASR(
        store,
        Settings(
            public_origin="https://example.test",
            file_asr_provider="doubao",
            file_asr_key="fixture",
            doubao_asr_api_key="fixture",
        ),
        Engine(),
        normalized,
        transport=httpx.MockTransport(remote),
    )
    with store.connect() as db:
        db.execute("UPDATE recordings SET status='file_processing' WHERE id=?", (row["id"],))
        db.execute(
            "INSERT INTO file_jobs VALUES (?,?,?,?,?,?,?,?)",
            (
                row["id"],
                "owner",
                "submitting",
                "durable-request-id",
                None,
                time.time() + 100,
                None,
                None,
            ),
        )
    await service.recover()
    await asyncio.gather(*service.tasks.values())
    assert calls == ["/api/v3/auc/bigmodel/query"]
    assert service.status(row["id"], "owner")["status"] == "completed"


@pytest.mark.parametrize("prior_status", ["failed", "disconnected"])
def test_interrupted_original_recovery_preserves_provenance_and_is_idempotent(
    tmp_path, monkeypatch, prior_status
):
    seen = []
    scheduled = []

    def official(request):
        seen.append(request.url.path)
        return httpx.Response(
            200,
            headers={"X-Api-Status-Code": "20000000"},
            json={}
            if request.url.path.endswith("submit")
            else {"result": {"text": "文件补全真实结果", "utterances": []}},
        )

    class FakeFile(FileASR):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw, transport=httpx.MockTransport(official), poll_seconds=0.001)

    monkeypatch.setattr("glean.simple_asr.FileASR", FakeFile)
    # Generation is a stub; no ASR/LLM cloud is contacted.
    monkeypatch.setattr(
        "glean.meeting_intelligence.Intelligence.schedule",
        lambda self, row, kind: scheduled.append(kind),
    )
    store = RecordingStore(tmp_path / "r.sqlite3")
    auth = AccountAuth(store)
    auth.bootstrap("alice", password_hash("password"))
    auth.bootstrap("bob", password_hash("password"))
    app = create_app(
        Settings(
            public_origin="https://example.test",
            file_asr_provider="doubao",
            file_asr_key="fixture",
            doubao_asr_api_key="fixture",
        ),
        store,
        auth_manager=auth,
        secure_cookies=False,
    )
    with TestClient(app) as c:

        def login(user):
            return {
                "Authorization": "Bearer "
                + c.post(
                    "/api/auth/login",
                    json={"username": user, "password": "password", "client": "ios"},
                ).json()["access_token"]
            }

        a = login("alice")
        b = login("bob")
        rid = c.post(
            "/api/asr/recordings", json={"client_recording_id": "recover"}, headers=a
        ).json()["recording_id"]
        base = "/api/asr/recordings/" + rid
        assert store.begin(rid)
        draft = store.save(rid, {"text": "原直播暂稿", "utterances": [], "is_final": False})
        raw = audio()
        assert (
            c.put(
                base + "/audio", content=raw, headers={**a, "Content-Type": "audio/wav"}
            ).status_code
            == 200
        )
        # Live sessions are forbidden, even with an uploaded WAV.
        assert c.post(base + "/file-transcription", headers=a).status_code == 409
        store.stop(rid, prior_status, {"code": "ASR_CLOUD_ERROR", "stage": "receive"})
        assert c.post(base + "/file-transcription", headers=b).status_code == 404
        for _ in range(3):
            assert c.post(base + "/file-transcription", headers=a).status_code == 202
        for _ in range(100):
            result = c.get(base + "/file-transcription", headers=a).json()
            if result["status"] == "completed":
                break
            time.sleep(0.005)
        assert result["status"] == "completed", result
        assert result["recovery"]["realtime_final"] is False
        assert result["recovery"]["capture_complete"] == "unknown"
        assert result["recovery"]["captured_audio_ms"] == 100
        assert result["recovery"]["final_source"] == "file"
        assert "realtime_result" not in result["recovery"]
        assert seen.count("/api/v3/auc/bigmodel/submit") == 1
        assert scheduled == ["title", "summary"]
        row = c.get(base, headers=a).json()
        assert (
            row["latest_result"]["is_final"]
            and row["latest_result"]["final_source"] == "file"
            and row["error"] is None
        )
        with store.connect() as db:
            provenance = json.loads(
                db.execute(
                    "SELECT payload FROM recording_recoveries WHERE recording_id=?", (rid,)
                ).fetchone()[0]
            )
        assert (
            provenance["realtime_result"] == draft
            and provenance["realtime_error"]["code"] == "ASR_CLOUD_ERROR"
        )
        assert c.get(base + "/audio", headers=a).content == raw


def test_recovery_file_failure_keeps_original_draft_audio_and_does_not_auto_resubmit(
    tmp_path, monkeypatch
):
    calls = []

    def official(request):
        calls.append(request.url.path)
        return httpx.Response(
            200,
            headers={
                "X-Api-Status-Code": "20000000"
                if request.url.path.endswith("submit")
                else "45000081"
            },
            json={},
        )

    class FakeFile(FileASR):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw, transport=httpx.MockTransport(official), poll_seconds=0.001)

    monkeypatch.setattr("glean.simple_asr.FileASR", FakeFile)
    store = RecordingStore(tmp_path / "r.sqlite3")
    auth = AccountAuth(store)
    auth.bootstrap("alice", password_hash("password"))
    app = create_app(
        Settings(
            public_origin="https://example.test",
            file_asr_provider="doubao",
            file_asr_key="fixture",
            doubao_asr_api_key="fixture",
        ),
        store,
        auth_manager=auth,
        secure_cookies=False,
    )
    with TestClient(app) as c:
        a = {
            "Authorization": "Bearer "
            + c.post(
                "/api/auth/login",
                json={"username": "alice", "password": "password", "client": "ios"},
            ).json()["access_token"]
        }
        rid = c.post(
            "/api/asr/recordings", json={"client_recording_id": "failure"}, headers=a
        ).json()["recording_id"]
        base = "/api/asr/recordings/" + rid
        store.begin(rid)
        draft = store.save(rid, {"text": "真实暂稿", "utterances": [], "is_final": False})
        raw = audio()
        c.put(base + "/audio", content=raw, headers={**a, "Content-Type": "audio/wav"})
        store.stop(rid, "disconnected")
        assert c.post(base + "/file-transcription", headers=a).status_code == 202
        for _ in range(100):
            result = c.get(base + "/file-transcription", headers=a).json()
            if result["status"] == "failed":
                break
            time.sleep(0.005)
        assert result["status"] == "failed" and result["recovery"]["final_source"] is None
        for _ in range(5):
            assert c.get(base + "/file-transcription", headers=a).json()["status"] == "failed"
        assert calls.count("/api/v3/auc/bigmodel/submit") == 1
        assert c.get(base, headers=a).json()["latest_result"] == draft
        assert c.get(base + "/audio", headers=a).content == raw
        # Only explicit POST can create another attempt.
        assert c.post(base + "/file-transcription", headers=a).status_code == 202


def test_recovered_file_final_reaches_real_summary_pipeline_ready_with_stub_models(
    tmp_path, monkeypatch
):
    from glean.meeting_intelligence import Intelligence

    calls = []

    def official(request):
        return httpx.Response(
            200,
            headers={"X-Api-Status-Code": "20000000"},
            json={}
            if request.url.path.endswith("submit")
            else {"result": {"text": "预算9万元，不增加预算。", "utterances": []}},
        )

    async def model(settings, kind, source, *, messages):
        calls.append(kind)
        title = {"title": "预算会议", "summary": "预算9万元，不增加预算。"}
        summary = {
            "minutes": {
                "sections": [{"heading": "预算", "content": "预算9万元，不增加预算。"}],
                "decisions": ["不增加预算"],
                "action_items": [],
                "open_questions": [],
            },
            "mindmap": {"label": "预算会议", "children": []},
        }
        yield json.dumps(
            title if "标题与摘要" in messages[0]["content"] else summary, ensure_ascii=False
        )

    class FakeEngine(Intelligence):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw, provider=model)

    class FakeFile(FileASR):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw, transport=httpx.MockTransport(official), poll_seconds=0.001)

    monkeypatch.setattr("glean.simple_asr.Intelligence", FakeEngine)
    monkeypatch.setattr("glean.simple_asr.FileASR", FakeFile)
    store = RecordingStore(tmp_path / "r.sqlite3")
    auth = AccountAuth(store)
    auth.bootstrap("alice", password_hash("password"))
    app = create_app(
        Settings(
            public_origin="https://example.test",
            file_asr_provider="doubao",
            file_asr_key="fixture",
            doubao_asr_api_key="fixture",
            llm_provider="openai",
        ),
        store,
        auth_manager=auth,
        secure_cookies=False,
    )
    with TestClient(app) as c:
        a = {
            "Authorization": "Bearer "
            + c.post(
                "/api/auth/login",
                json={"username": "alice", "password": "password", "client": "ios"},
            ).json()["access_token"]
        }
        rid = c.post(
            "/api/asr/recordings", json={"client_recording_id": "summary-ready"}, headers=a
        ).json()["recording_id"]
        base = "/api/asr/recordings/" + rid
        store.begin(rid)
        store.save(rid, {"text": "旧暂稿", "utterances": [], "is_final": False})
        c.put(base + "/audio", content=audio(), headers={**a, "Content-Type": "audio/wav"})
        store.stop(rid, "failed", {"code": "ASR_CLOUD_ERROR"})
        assert c.post(base + "/file-transcription", headers=a).status_code == 202
        for _ in range(100):
            summary = c.get(base + "/summary", headers=a).json()
            if summary.get("summary_status") == "ready":
                break
            time.sleep(0.01)
        assert summary["summary_status"] == "ready", summary
        assert summary["minutes"]["sections"][0]["content"] == "预算9万元，不增加预算。"
        assert len(calls) == 2
        assert c.get(base, headers=a).json()["latest_result"]["final_source"] == "file"
        assert (
            c.get(base + "/file-transcription", headers=a).json()["recovery"]["realtime_final"]
            is False
        )
