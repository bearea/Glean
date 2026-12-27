import time

import pytest

from glean.account_auth import AccountAuth, password_hash
from glean.echo.contracts import local_day
from glean.material import source_type


def submit(client, **kw):
    return client.post(
        "/api/asr/text-imports",
        json={"client_import_id": "import-fixture", "text": "今天讨论交付。\n负责人李明🙂。", **kw},
    )


def test_paste_atomic_idempotent_preserves_source_and_real_terminal(imported):
    c, store, app = imported
    r = submit(c, title="人工标题")
    assert r.status_code == 202, r.text
    item = r.json()
    rid = item["recording_id"]
    assert (
        item["source_type"] == "text_paste"
        and item["status"] == "completed"
        and item["asr_status"] == "not_applicable"
    )
    assert item["latest_result"]["utterances"] == [] and item["has_audio"] is False
    assert (
        item["recording_context"]["participants"] == []
        and item["recording_context"]["meeting_at"] is None
    )
    assert (
        item["document_time"]["time_source"] == "imported"
        and not item["document_time"]["is_event_time"]
    )
    assert item["text_length"] == len("今天讨论交付。\n负责人李明🙂。")
    assert submit(c, title="人工标题").json()["recording_id"] == rid
    assert submit(c, text="修改了文本").status_code == 409
    for _ in range(100):
        value = c.get("/api/asr/recordings/" + rid + "/summary").json()
        if value["summary_status"] in {"ready", "failed"}:
            break
        time.sleep(0.01)
    assert value["summary_status"] == "ready", value
    assert c.get("/api/asr/recordings/" + rid).json()["title"] == "人工标题"
    assert value["chat_ready"]
    with store.connect() as db:
        assert db.execute("SELECT count(*) FROM recordings").fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM file_jobs").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM result_versions").fetchone()[0] == 1
        owner = store.get(rid)["owner_id"]
        app.state.echo.sources.sync_one(db, owner, "recording", rid)
        binding = app.state.echo.sources.bind(db, owner, "recording", rid)
        assert binding["ready_state"] == "ready" and binding["ingestion_day"] == local_day(
            item["created_at"]
        )
        assert binding["binding"]["source_type"] == "text_paste" and binding["event_at"] is None
    assert c.post("/api/asr/recordings/" + rid + "/conversations", json={}).status_code in {
        200,
        201,
    }
    assert (
        c.put(
            "/api/asr/recordings/" + rid + "/audio",
            content=b"RIFF",
            headers={"Content-Type": "audio/wav"},
        ).status_code
        == 409
    )
    assert (
        c.put(
            "/api/asr/recordings/" + rid + "/file",
            content=b"x",
            headers={"Content-Type": "audio/wav"},
        ).status_code
        == 409
    )


def test_file_preview_confirm_original_and_owner(imported):
    c, store, app = imported
    raw = b"\xef\xbb\xbf" + "今天讨论交付。\r\n负责人李明🙂。".encode()
    response = c.post(
        "/api/asr/text-imports/preview?filename=notes.md&client_preview_id=file-fixture",
        content=raw,
    )
    assert response.status_code == 200, response.text
    preview = response.json()
    assert not preview["text"].startswith("\ufeff")
    assert c.get("/api/asr/recordings").json()["items"] == []
    payload = {"client_import_id": "file-import", "preview_id": preview["preview_id"]}
    response = c.post("/api/asr/text-imports", json=payload)
    assert response.status_code == 202, response.text
    rid = response.json()["recording_id"]
    assert response.json()["source_type"] == "document_import"
    assert c.get("/api/asr/recordings/" + rid + "/source-file").content == raw
    assert c.post("/api/asr/text-imports", json=payload).json()["recording_id"] == rid
    assert (
        c.post(
            "/api/asr/text-imports", json={**payload, "client_import_id": "duplicate-preview"}
        ).status_code
        == 409
    )
    auth = AccountAuth(store)
    auth.bootstrap("other", password_hash("other-password"))
    c.post("/api/auth/logout")
    c.post("/api/auth/login", json={"username": "other", "password": "other-password"})
    assert c.post("/api/asr/text-imports", json=payload).status_code == 404
    assert c.get("/api/asr/recordings/" + rid + "/source-file").status_code == 404


@pytest.mark.parametrize(
    "text,code", [("", 422), ("  \n", 422), ("nul\0body", 422), ("汉" * 400000, 413)]
)
def test_invalid_text_never_creates_record(imported, text, code):
    c, store, _ = imported
    r = submit(c, text=text)
    assert r.status_code == code, r.text
    with store.connect() as db:
        assert db.execute("SELECT count(*) FROM recordings").fetchone()[0] == 0


@pytest.mark.parametrize(
    "filename,raw,code",
    [
        ("a.pdf", b"plain", 415),
        ("a.txt", b"\xff\xfe", 422),
        ("a.txt", b" ", 422),
        ("a.txt", b"x" * (5 * 1024 * 1024 + 1), 413),
    ],
)
def test_invalid_file_never_creates_record(imported, filename, raw, code):
    c, store, _ = imported
    assert (
        c.post(
            "/api/asr/text-imports/preview?filename=" + filename + "&client_preview_id=bad",
            content=raw,
        ).status_code
        == code
    )
    assert c.get("/api/asr/recordings").json()["items"] == []


def test_historical_and_recovered_audio_keep_identity():
    assert (
        source_type({"recorded_at": 1, "latest_result": {"final_source": "file"}})
        == "live_recording"
    )
    assert source_type({"latest_result": {"final_source": "file"}}) == "audio_import"
    assert source_type({}) == "unknown"


def test_dispatch_failure_keeps_material_and_recovers_once(imported, monkeypatch):
    c, store, app = imported
    service = app.state.text_imports
    original = service.engine.schedule_many

    def fail(*args):
        raise RuntimeError("offline scheduler fixture")

    monkeypatch.setattr(service.engine, "schedule_many", fail)
    response = submit(c)
    assert response.status_code == 202
    rid = response.json()["recording_id"]
    with store.connect() as db:
        assert (
            db.execute("SELECT pending FROM text_imports WHERE recording_id=?", (rid,)).fetchone()[
                0
            ]
            == 1
        )
    monkeypatch.setattr(service.engine, "schedule_many", original)
    assert submit(c).json()["recording_id"] == rid
    with store.connect() as db:
        assert (
            db.execute("SELECT pending FROM text_imports WHERE recording_id=?", (rid,)).fetchone()[
                0
            ]
            == 0
        )
        assert db.execute("SELECT count(*) FROM recordings").fetchone()[0] == 1
    assert c.get("/api/asr/text-imports/status/import-fixture").json()["recording_id"] == rid
