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
from glean.file_asr import FileASR
from glean.simple_asr import create_app
from glean.simple_asr_store import RecordingStore

PREFIX = "/api/import/v1"


def key(c, permissions):
    r = c.post("/api/account/api-keys", json={"name": "fixture", "permissions": permissions})
    assert r.status_code == 201, r.text
    return {"Authorization": "Bearer " + r.json()["key"]}


def wait(c, rid, h):
    for _ in range(200):
        r = c.get(PREFIX + "/recordings/" + rid, headers=h)
        assert r.status_code == 200, r.text
        value = r.json()
        if value["import_complete"] or value["summary_status"] == "failed":
            return value
        time.sleep(0.01)
    return value


def test_permissions_text_owner_idempotency_and_terminal(imported):
    c, store, app = imported
    read = key(c, ["knowledge:read"])
    write = key(c, ["knowledge:read", "imports:write"])
    body = {
        "client_import_id": "daily-project-a",
        "text": "今天讨论交付。负责人李明。",
        "title": "Codex 每日工作记录",
    }
    assert c.post(PREFIX + "/text", headers=read, json=body).status_code == 403
    assert c.get(PREFIX + "/folders", headers=read).status_code == 403
    assert c.post("/api/asr/text-imports", headers=write, json=body).status_code == 403
    r = c.post(PREFIX + "/text", headers=write, json=body)
    assert r.status_code == 202, r.text
    rid = r.json()["recording_id"]
    assert wait(c, rid, write)["import_complete"]
    assert c.post(PREFIX + "/text", headers=write, json=body).json()["recording_id"] == rid
    assert (
        c.post(PREFIX + "/text", headers=write, json=body | {"text": "different"}).status_code
        == 409
    )
    assert (
        c.get(PREFIX + "/text/status/daily-project-a", headers=write).json()["recording_id"] == rid
    )
    assert c.post("/api/account/api-keys", headers=write, json={"name": "no"}).status_code == 403
    auth = AccountAuth(store)
    auth.bootstrap("other", password_hash("other-password"))
    c.post("/api/auth/logout")
    c.post("/api/auth/login", json={"username": "other", "password": "other-password"})
    other = key(c, ["imports:write"])
    assert c.get(PREFIX + "/recordings/" + rid, headers=other).status_code == 404
    assert c.get(PREFIX + "/text/status/daily-project-a", headers=other).status_code == 404
    assert c.get("/api/knowledge/v1/items?scope_id=x", headers=other).status_code == 403
    assert c.post(PREFIX + "/text", headers=other, json=body).status_code == 202


def test_document_folder_original_and_openapi(imported):
    c, store, _ = imported
    h = key(c, ["imports:write"])
    folder = c.post("/api/folders", json={"name": "工程"})
    assert folder.status_code in {200, 201}, folder.text
    fid = folder.json()["id"]
    assert any(f["id"] == fid for f in c.get(PREFIX + "/folders", headers=h).json()["items"])
    raw = b"\xef\xbb\xbf" + "今天讨论交付。\r\n负责人李明。".encode()
    p = c.post(
        PREFIX + "/documents/preview?filename=daily.md&client_preview_id=preview",
        content=raw,
        headers=h,
    )
    assert p.status_code == 200, p.text
    b = {"client_import_id": "doc", "preview_id": p.json()["preview_id"], "folder_id": fid}
    r = c.post(PREFIX + "/text", headers=h, json=b)
    assert r.status_code == 202, r.text
    rid = r.json()["recording_id"]
    value = wait(c, rid, h)
    assert value["import_complete"] and value["folder_id"] == fid
    with store.connect() as db:
        assert (
            bytes(
                db.execute(
                    "SELECT original FROM text_source_files WHERE recording_id=?", (rid,)
                ).fetchone()[0]
            )
            == raw
        )
    schema = c.get(PREFIX + "/openapi.json", headers=h).json()
    assert PREFIX + "/audio/{rid}/file" in schema["paths"]
    assert "security" in schema["paths"][PREFIX + "/text"]["post"]
    assert "requestBody" in schema["paths"][PREFIX + "/documents/preview"]["post"]
    assert (
        c.post(
            PREFIX + "/text",
            headers=h,
            json={"client_import_id": "missing", "folder_id": "not-owned", "text": "今天讨论交付"},
        ).status_code
        == 404
    )


def test_audio_same_business_path_without_hidden_retry(tmp_path, monkeypatch):
    seen = []

    def official(req):
        seen.append(req.url.path)
        return httpx.Response(
            200,
            headers={"X-Api-Status-Code": "20000000"},
            json={}
            if req.url.path.endswith("submit")
            else {"result": {"text": "今天讨论交付。", "utterances": []}},
        )

    class FakeFile(FileASR):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw, transport=httpx.MockTransport(official), poll_seconds=0.01)

    monkeypatch.setattr("glean.simple_asr.FileASR", FakeFile)
    store = RecordingStore(tmp_path / "r.sqlite3")
    auth = AccountAuth(store)
    auth.bootstrap("fixture", password_hash("password"))
    app = create_app(
        Settings(
            public_origin="https://example.test",
            file_asr_provider="doubao",
            file_asr_key="fixture",
            mode="test",
            doubao_asr_api_key="fixture",
        ),
        store,
        auth_manager=auth,
        secure_cookies=False,
    )
    engine = app.state.text_imports.engine

    async def complete(instruction, source):
        if "简短主题标题" in instruction:
            return json.dumps(
                {
                    "title": "交付讨论",
                    "summary": "今天讨论交付。",
                    "summary_blocks": [{"text": "今天讨论交付。", "speaker_ids": []}],
                },
                ensure_ascii=False,
            )
        return json.dumps(
            {
                "minutes": {
                    "sections": [{"heading": "交付", "content": "今天讨论交付。"}],
                    "decisions": [],
                    "action_items": [],
                    "open_questions": [],
                },
                "mindmap": {"label": "交付", "children": []},
            },
            ensure_ascii=False,
        )

    engine.complete = complete
    with TestClient(app) as c:
        c.post("/api/auth/login", json={"username": "fixture", "password": "password"})
        h = key(c, ["imports:write"])
        b = {"client_import_id": "audio", "filename": "fixture.wav"}
        r = c.post(PREFIX + "/audio", headers=h, json=b)
        assert r.status_code == 201, r.text
        rid = r.json()["recording_id"]
        assert c.post(PREFIX + "/audio", headers=h, json=b).json()["recording_id"] == rid
        assert (
            c.post(PREFIX + "/audio", headers=h, json=b | {"title": "changed"}).status_code == 409
        )
        stream = io.BytesIO()
        with wave.open(stream, "wb") as w:
            w.setparams((1, 2, 16000, 0, "NONE", ""))
            w.writeframes(bytes(3200))
        raw = stream.getvalue()
        url = PREFIX + "/audio/" + rid
        assert (
            c.put(
                url + "/file", headers=h | {"Content-Type": "audio/wav"}, content=b"bad"
            ).status_code
            == 422
        )
        assert (
            c.put(url + "/file", headers=h | {"Content-Type": "audio/wav"}, content=raw).status_code
            == 200
        )
        assert c.post(url + "/transcription", headers=h).status_code == 202
        value = wait(c, rid, h)
        assert value["import_complete"], value
        assert value["audio_sha256"] == hashlib.sha256(raw).hexdigest()
        assert c.post(url + "/transcription", headers=h).status_code == 202
        assert len(seen) == 2
        with store.connect() as db:
            db.execute("UPDATE file_jobs SET state='failed' WHERE recording_id=?", (rid,))
        assert c.post(url + "/transcription", headers=h).status_code == 409
        assert len(seen) == 2
        # Exercise SDK streaming upload over actual TCP, not a TestClient adapter.
        import socket
        import sys
        import threading
        from pathlib import Path

        import uvicorn

        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/glean/scripts"))
        from glean_client import Client, ClientError

        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, port=port, log_level="error", lifespan="off"))
        thread = threading.Thread(target=lambda: server.run(sockets=[sock]), daemon=True)
        thread.start()
        try:
            for _ in range(200):
                if server.started:
                    break
                time.sleep(0.01)
            sdk = Client(h["Authorization"][7:], f"http://127.0.0.1:{port}")
            path = tmp_path / "source.wav"
            path.write_bytes(raw)
            item = sdk.import_audio(path, "sdk-audio")
            assert sdk.import_wait(item["recording_id"], 5, 0.02)["import_complete"]
            assert sdk.import_audio(path, "sdk-audio")["recording_id"] == item["recording_id"]
            assert len(seen) == 4
            path.write_bytes(raw[:-2])
            with pytest.raises(ClientError, match="import_conflict"):
                sdk.import_audio(path, "sdk-audio")
            assert len(seen) == 4
        finally:
            server.should_exit = True
            thread.join(5)
            sock.close()


def test_skill_real_http_import_and_cli(imported, tmp_path):
    import os
    import socket
    import subprocess
    import sys
    import threading
    from pathlib import Path

    import uvicorn

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/glean/scripts"))
    from glean_client import Client, ClientError

    c, store, app = imported
    h = key(c, ["knowledge:read", "imports:write"])
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error", lifespan="off")
    )
    thread = threading.Thread(target=lambda: server.run(sockets=[sock]), daemon=True)
    thread.start()
    try:
        for _ in range(200):
            if server.started:
                break
            time.sleep(0.01)
        assert server.started
        client = Client(h["Authorization"][7:], f"http://127.0.0.1:{port}")
        body = "今天讨论交付。负责人李明。"
        value = client.import_text(
            body, "sdk-text", title="Codex 工作记录", import_date="2026-10-18"
        )
        rid = value["recording_id"]
        assert client.import_wait(rid, 5, 0.02)["import_complete"]
        assert (
            client.import_text(body, "sdk-text", title="Codex 工作记录", import_date="2026-10-18")[
                "recording_id"
            ]
            == rid
        )
        assert client.import_status(rid)["import_date"] == "2026-10-18"
        current = client.import_status(rid)
        renamed = client.import_update_text(
            rid, body, "sdk-title-update", current["effective_text_sha256"], title="SDK新标题"
        )
        assert renamed["title"] == "SDK新标题" and renamed["text_update"]["title_changed"]
        source_file = tmp_path / "prepared.md"
        source_file.write_text(body)
        env_title = os.environ.copy()
        env_title["GLEAN_CLI_KEY"] = client.key
        env_title["GLEAN_CLI_URL"] = client.base
        script_title = Path(__file__).resolve().parents[1] / "skills/glean/scripts/glean.py"
        sync = [
            sys.executable,
            str(script_title.with_name("sync.py")),
            "-",
            "--source",
            "email",
            "--apply",
            "--wait",
        ]
        event = dict(
            source="email",
            id="release-1",
            date="2025-05-05",
            title="Test result",
            text="今天讨论交付。All twenty notes synced after the offline test.",
        )

        def deliver(value, env=env_title):
            return subprocess.run(
                sync, input=json.dumps(value), text=True, env=env, capture_output=True, timeout=15
            )

        readonly = key(c, ["knowledge:read"])
        blocked = deliver(event, env_title | {"GLEAN_CLI_KEY": readonly["Authorization"][7:]})
        assert blocked.returncode == 1 and "imports_capability_required" in blocked.stderr
        first = deliver(event)
        assert first.returncode == 0, first.stderr
        receipt = json.loads(first.stdout)
        assert receipt["complete"] and "twenty" not in first.stdout
        assert json.loads(deliver(event).stdout)["recording_id"] == receipt["recording_id"]
        assert client.import_status(receipt["recording_id"])["import_date"] == event["date"]
        conflict = deliver(event | {"text": "New result"})
        assert conflict.returncode == 1 and "import_conflict" in conflict.stderr
        scope = client.open_scope(recording_ids=[receipt["recording_id"]])
        found = client.search(scope["scope_id"], "twenty")
        assert "twenty" in json.dumps(found)
        renamed_cli = subprocess.run(
            [
                sys.executable,
                str(script_title),
                "import",
                "update-text",
                "--recording",
                rid,
                "--text-file",
                str(source_file),
                "--title",
                "CLI新标题",
                "--request-id",
                "cli-title-update",
                "--expected-text-sha256",
                current["effective_text_sha256"],
                "--wait",
                "--timeout",
                "5",
            ],
            capture_output=True,
            text=True,
            env=env_title,
        )
        assert renamed_cli.returncode == 0, renamed_cli.stderr + renamed_cli.stdout
        renamed_cli = json.loads(renamed_cli.stdout)
        assert renamed_cli["title"] == "CLI新标题" and renamed_cli["import_complete"]
        assert renamed_cli["minutes_version"] == current["minutes_version"]
        file = tmp_path / "note.md"
        file.write_text(body)
        document = client.import_document(file, "sdk-document", import_date="2026-10-18")
        assert client.import_wait(document["recording_id"], 5, 0.02)["import_complete"]
        with store.connect() as db:
            db.execute("UPDATE text_import_previews SET expires_at=0")
        assert (
            client.import_document(file, "sdk-document", import_date="2026-10-18")["recording_id"]
            == document["recording_id"]
        )
        file.write_text(body + " changed")
        with pytest.raises(ClientError, match="import_conflict"):
            client.import_document(file, "sdk-document", import_date="2026-10-18")
        env = os.environ.copy()
        env["GLEAN_CLI_KEY"] = client.key
        env["GLEAN_CLI_URL"] = client.base
        script = Path(__file__).resolve().parents[1] / "skills/glean/scripts/glean.py"
        result = subprocess.run(
            [
                sys.executable,
                str(script),
                "import",
                "text",
                "--stdin",
                "--id",
                "cli-daily",
                "--date",
                "2026-10-18",
                "--wait",
                "--timeout",
                "5",
            ],
            input=body,
            text=True,
            capture_output=True,
            env=env,
        )
        assert result.returncode == 0, result.stderr + result.stdout
        assert json.loads(result.stdout)["import_complete"]
        item = json.loads(result.stdout)
        assert item["import_date"] == "2026-10-18"
        result = subprocess.run(
            [
                sys.executable,
                str(script),
                "import",
                "set-date",
                "--recording",
                item["recording_id"],
                "--date",
                "2026-10-19",
                "--expected-created-at",
                str(item["created_at"]),
            ],
            text=True,
            capture_output=True,
            env=env,
        )
        assert result.returncode == 0, result.stderr + result.stdout
        assert json.loads(result.stdout)["import_date"] == "2026-10-19"
        assert client.key not in result.stdout + result.stderr
        readonly = key(c, ["knowledge:read"])
        read = Client(readonly["Authorization"][7:], client.base)
        with pytest.raises(ClientError, match="imports_capability_required"):
            read.import_text(body, "must-not-import")
        with store.connect() as db:
            assert (
                db.execute(
                    "SELECT count(*) FROM text_imports WHERE client_import_id='must-not-import'"
                ).fetchone()[0]
                == 0
            )
    finally:
        server.should_exit = True
        thread.join(5)
        sock.close()
