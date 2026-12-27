"""Skill client behavior through a synthetic HTTP server; no real account or model."""

import json
import os
import subprocess
import sys
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from echo_monitor import check, check_error, compact
from glean_client import Client, ClientError

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/glean/scripts"


@pytest.fixture(autouse=True)
def language(monkeypatch):
    monkeypatch.setenv("GLEAN_CLI_LANGUAGE", "en")


@pytest.fixture
def server():
    calls = []
    responses = {}
    cap = {
        "api_version": "1",
        "permissions": ["knowledge:read", "echo:read"],
        "echo": {"version": "1"},
        "user": {"id": "owner-a"},
    }

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            calls.append(("GET", self.path, self.headers.get("Authorization")))
            value = responses.get(
                self.path,
                cap
                if self.path == "/api/knowledge/v1/capabilities"
                else {
                    "local_date": "2026-10-17",
                    "state": "ready",
                    "current_revision": 1,
                    "coverage": {"complete": True, "included": 1},
                    "body": {"headline": "合成回顾", "overview": "计划仍待完成。", "items": []},
                },
            )
            code, value = value if isinstance(value, tuple) else (200, value)
            raw = json.dumps(value, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_POST(self):
            calls.append(("POST", self.path, ""))
            self.send_response(500)
            self.end_headers()

        def log_message(self, *args):
            pass

    http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=http.serve_forever, daemon=True)
    thread.start()
    yield "http://127.0.0.1:" + str(http.server_port), calls, responses, cap
    http.shutdown()
    http.server_close()
    thread.join()


def test_sdk_date_capabilities_sources_and_cursor_all_get(server):
    base, calls, _, _ = server
    client = Client("gln_synthetic", base)
    # UTC16:10 is already Shanghai tomorrow: yesterday must remain October17.
    result = client.echo_yesterday(datetime(2026, 10, 17, 16, 10, tzinfo=timezone.utc))
    assert result["current_revision"] == 1
    client.echo_changes("cursor+/=日", 3)
    client.echo_source("2026-10-17", "ref/escaped", 2)
    assert [p for _, p, _ in calls] == [
        "/api/knowledge/v1/capabilities",
        "/api/knowledge/v1/echo/days?date=2026-10-17",
        "/api/knowledge/v1/echo/changes?cursor=cursor%2B%2F%3D%E6%97%A5&limit=3",
        "/api/knowledge/v1/echo/days/2026-10-17/sources/ref%2Fescaped?revision=2",
    ]
    assert all(method == "GET" for method, _, _ in calls)
    assert all(auth == "Bearer gln_synthetic" for _, _, auth in calls)


def test_existing_knowledge_key_reads_echo_without_mutation_and_bad_date_no_http(server):
    base, calls, _, cap = server
    cap["permissions"] = ["knowledge:read"]
    client = Client("gln_old", base)
    assert client.echo_get("2026-10-17")["state"] == "ready"
    assert len(calls) == 2 and cap["permissions"] == ["knowledge:read"]
    with pytest.raises(ClientError):
        client.echo_get("2026-1-1")
    assert len(calls) == 2
    with pytest.raises(ClientError):
        client.request("/api/knowledge/v1/echo/days/2026-10-17/refresh", {})
    assert len(calls) == 2


def test_retries_bounded_and_errors_preserved(server, monkeypatch):
    base, calls, responses, _ = server
    monkeypatch.setattr("glean_client.time.sleep", lambda _: None)
    responses["/api/knowledge/v1/echo/days?date=2026-10-17"] = (
        503,
        {"error": {"code": "temporary_unavailable"}},
    )
    with pytest.raises(ClientError) as e:
        Client("gln_t", base).echo_get("2026-10-17")
    assert e.value.status == 503 and e.value.code == "temporary_unavailable"
    assert len(calls) == 4  # Capabilities + initial GET + two retries.
    calls.clear()
    responses["/api/knowledge/v1/echo/days?date=2026-10-17"] = (
        401,
        {"error": {"code": "unauthenticated"}},
    )
    with pytest.raises(ClientError):
        Client("gln_t", base).echo_get("2026-10-17")
    assert len(calls) == 2


def test_monitor_quiet_dedup_partial_update_revocation_and_no_private_state(server, tmp_path):
    base, _, responses, _ = server
    client = Client("gln_secret_synthetic", base)
    path = tmp_path / "state.json"
    endpoint = "/api/knowledge/v1/echo/days?date=2026-10-17"
    responses[endpoint] = {
        "local_date": "2026-10-17",
        "state": "disabled",
        "body": None,
        "current_revision": None,
    }
    assert not check(client, path, "2026-10-17")["notify"]
    report = {
        "local_date": "2026-10-17",
        "state": "partial",
        "current_revision": 1,
        "coverage": {"complete": False, "waiting": 1},
        "body": {"headline": "private-headline", "overview": "private-content", "items": []},
    }
    responses[endpoint] = report
    first = check(client, path, "2026-10-17")
    assert first["notify"] and first["reason"] == "partial"
    assert not check(client, path, "2026-10-17")["notify"]
    responses[endpoint] = report | {"current_revision": 2, "state": "ready"}
    assert check(client, path, "2026-10-17")["notify"]
    responses[endpoint] = report | {"current_revision": 2, "state": "revoked", "body": None}
    assert check(client, path, "2026-10-17")["notify"]
    assert not check(client, path, "2026-10-17")["notify"]
    raw = path.read_text()
    assert all(
        word not in raw
        for word in ["private-content", "private-headline", "gln_secret_synthetic", base]
    )
    assert path.stat().st_mode & 0o777 == 0o600
    assert "coverage:" in compact(report) and "partial" in compact(report)


def test_monitor_auth_failure_repeated_across_days_is_quiet(tmp_path):
    path = tmp_path / "state.json"
    error = ClientError("configure_api_key_first")
    assert check_error(path, error)["notify"]
    assert not check_error(path, error)["notify"]


def test_cli_json_and_text_uses_get_and_hidden_config(server, tmp_path):
    base, calls, _, _ = server
    config = tmp_path / "credentials.json"
    config.write_text(json.dumps({"api_key": "gln_private_test", "base_url": base}))
    config.chmod(0o600)
    env = os.environ.copy()
    env.pop("GLEAN_CLI_KEY", None)
    env.pop("GLEAN_CLI_URL", None)
    env["GLEAN_CLI_CONFIG"] = str(config)
    command = [sys.executable, str(SCRIPTS / "glean.py"), "echo", "get", "--date", "2026-10-17"]
    result = subprocess.run(command, env=env, capture_output=True, text=True)
    assert result.returncode == 0 and json.loads(result.stdout)["state"] == "ready"
    text = subprocess.run(command + ["--format", "text"], env=env, capture_output=True, text=True)
    assert "coverage:" in text.stdout and "revision 1" in text.stdout
    assert "gln_private_test" not in result.stdout + result.stderr + text.stdout + text.stderr
    assert all(method == "GET" for method, _, _ in calls)


def test_incompatible_top_level_version_rejected(server):
    base, calls, _, cap = server
    cap["api_version"] = "2"
    with pytest.raises(ClientError) as e:
        Client("gln_test", base).echo_get("2026-10-17")
    assert e.value.code == "echo_api_version_unsupported" and len(calls) == 1


def test_monitor_concurrency_lock_prevents_duplicate_decision(server, tmp_path):
    import fcntl

    base, _, _, _ = server
    path = tmp_path / "state.json"
    with open(str(path) + ".lock", "w") as locked:
        fcntl.flock(locked, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(ClientError) as e:
            check(Client("gln_test", base), path, "2026-10-17")
        assert e.value.code == "monitor_busy"
    assert check(Client("gln_test", base), path, "2026-10-17")["notify"]


def test_monitor_failure_across_dates_and_recovery(server, tmp_path):
    base, _, responses, _ = server
    client = Client("gln_test", base)
    path = tmp_path / "state.json"

    def failure(value):
        return {
            "local_date": value,
            "state": "failed",
            "current_revision": None,
            "body": None,
            "job": {"last_error_code": "provider_auth"},
        }

    responses["/api/knowledge/v1/echo/days?date=2026-10-17"] = failure("2026-10-17")
    assert check(client, path, "2026-10-17")["notify"]
    responses["/api/knowledge/v1/echo/days?date=2026-10-18"] = failure("2026-10-18")
    assert not check(client, path, "2026-10-18")["notify"]
    responses["/api/knowledge/v1/echo/days?date=2026-10-18"] = {
        "local_date": "2026-10-18",
        "state": "ready",
        "current_revision": 1,
        "body": {"items": []},
    }
    assert check(client, path, "2026-10-18")["notify"]
    responses["/api/knowledge/v1/echo/days?date=2026-10-19"] = failure("2026-10-19")
    assert check(client, path, "2026-10-19")["notify"]


def test_missing_credentials_cli_check_dedup_and_explicit_date(tmp_path):
    env = os.environ.copy()
    env.pop("GLEAN_CLI_KEY", None)
    env["GLEAN_CLI_CONFIG"] = str(tmp_path / "no-config.json")
    command = [
        sys.executable,
        str(SCRIPTS / "glean.py"),
        "echo",
        "check",
        "--date",
        "2026-10-17",
        "--state-file",
        str(tmp_path / "state.json"),
    ]
    first = subprocess.run(command, env=env, capture_output=True, text=True)
    second = subprocess.run(command, env=env, capture_output=True, text=True)
    assert first.returncode == second.returncode == 0
    assert json.loads(first.stdout)["notify"] and not json.loads(second.stdout)["notify"]
    assert json.loads(first.stdout)["date"] == "2026-10-17"


def test_monitor_follow_up_same_revision_new_sequence_once(server, tmp_path, monkeypatch):
    base, calls, responses, _ = server
    client = Client("gln_fixture", base)
    path = tmp_path / "state.json"
    endpoint = "/api/knowledge/v1/echo/days?date=2026-10-17"
    value = {
        "local_date": "2026-10-17",
        "state": "ready",
        "current_revision": 1,
        "change_seq": 2,
        "body": {"headline": "合成", "items": []},
        "follow_ups": [
            {
                "origin_day": "2026-09-01",
                "new_day": "2026-10-17",
                "new_revision": 1,
                "status": "done",
                "text": "合成进展",
                "evidence_refs": ["new"],
            }
        ],
    }
    responses[endpoint] = value
    assert check(client, path, "2026-10-17")["notify"]
    assert not check(client, path, "2026-10-17")["notify"]
    responses[endpoint] = value | {"change_seq": 3}
    assert check(client, path, "2026-10-17")["notify"]
    assert not check(client, path, "2026-10-17")["notify"]
    assert "Follow-up" in compact(value)
    monkeypatch.setenv("GLEAN_CLI_LANGUAGE", "zh-CN")
    assert "后来的消息" in compact(value) and "2026-09-01" in compact(value)
    assert "合成进展" not in path.read_text()
    assert all(method == "GET" for method, _, _ in calls)
