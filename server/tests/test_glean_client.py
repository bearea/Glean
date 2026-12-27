import importlib.util
import json
import os
import pathlib
import socket
import subprocess
import sys
import threading
import time

import pytest
import uvicorn
from fastapi.testclient import TestClient
from test_knowledge_chat import login, seed, setup
from test_progressive_library import attach_raw

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "skills/glean/scripts"
spec = importlib.util.spec_from_file_location("glean_client", SCRIPT / "glean_client.py")
client = importlib.util.module_from_spec(spec)
spec.loader.exec_module(client)


def test_python_cli_actual_http_configuration_and_pagination(tmp_path, monkeypatch):
    store, auth, app, _ = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        h, uid = login(c)
        rid = seed(store, uid, "合同咨询")
        attach_raw(store, rid)
        key = c.post(
            "/api/account/api-keys", headers=h, json={"name": "SDK test", "expires_in_days": 7}
        ).json()
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, log_level="critical"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    deadline = time.time() + 10
    while not server.started and thread.is_alive() and time.time() < deadline:
        time.sleep(0.01)
    assert server.started
    config = tmp_path / "client/credentials.json"
    monkeypatch.setenv("GLEAN_CLI_CONFIG", str(config))
    try:
        configured = client.configure(key["key"], "http://127.0.0.1:" + str(port))
        assert configured["configured"]
        assert config.stat().st_mode & 0o077 == 0
        sdk = client.Client()
        scope = sdk.open_scope(recording_ids=[rid])
        found = sdk.search(scope["scope_id"], "报价")
        ev = next(
            s
            for s in found["items"]
            if s["source_kind"] == "transcript" and s["speaker_ids"] == ["1"]
        )
        assert sdk.read([ev["evidence_id"]], 1, 1)["items"]
        batches = list(sdk.iter_scan(scope["scope_id"], limit=1))
        assert len(batches) == 4 and batches[-1]["scan_complete"]
        env = {**os.environ, "GLEAN_CLI_CONFIG": str(config)}
        done = subprocess.run(
            [
                sys.executable,
                str(SCRIPT / "glean.py"),
                "search",
                "报价",
                "--scope",
                scope["scope_id"],
            ],
            capture_output=True,
            text=True,
            env=env,
            timeout=10,
        )
        assert done.returncode == 0, done.stderr
        assert json.loads(done.stdout)["items"]
        assert key["key"] not in done.stdout + done.stderr
        with store.connect() as db:
            db.execute(
                "UPDATE library_api_keys SET revoked_at=? WHERE id=?", (time.time(), key["id"])
            )
        failed = subprocess.run(
            [sys.executable, str(SCRIPT / "glean.py"), "auth", "status"],
            capture_output=True,
            text=True,
            env=env,
            timeout=10,
        )
        assert failed.returncode == 1 and json.loads(failed.stderr)["error"]["status"] == 401
        assert key["key"] not in failed.stdout + failed.stderr
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        sock.close()


def test_client_rejects_insecure_remote_and_unsafe_config(tmp_path, monkeypatch):
    with pytest.raises(client.ClientError):
        client.Client("gln_test", "http://example.com")
    path = tmp_path / "credentials.json"
    path.write_text("{}")
    path.chmod(0o644)
    monkeypatch.setenv("GLEAN_CLI_CONFIG", str(path))
    monkeypatch.delenv("GLEAN_CLI_KEY", raising=False)
    with pytest.raises(client.ClientError):
        client.Client()


@pytest.mark.parametrize(
    "locale,expected", [("zh-CN", "资料查询"), ("de", "Search Glean"), ("en", "Search Glean")]
)
def test_help_is_localized_without_reading_credentials(locale, expected, tmp_path):
    result = subprocess.run(
        [sys.executable, str(SCRIPT / "glean.py"), "--help"],
        capture_output=True,
        text=True,
        env={
            **os.environ,
            "GLEAN_CLI_LANGUAGE": locale,
            "GLEAN_CLI_CONFIG": str(tmp_path / "missing"),
        },
        check=True,
    )
    assert expected in result.stdout
