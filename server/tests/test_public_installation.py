"""Exercise the real, one-owner application with isolated storage and fake transports."""

import json
import secrets
import stat
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from glean.__main__ import build
from glean.core.config import Settings
from glean.echo.worker import Worker
from glean.file_asr import FileASR
from glean.providers import ProviderStore, endpoint

API = "/api/settings/providers"
RECORDINGS = "/api/asr/recordings"
SAMPLE = Path(__file__).resolve().parents[2] / "web/public/examples"


@pytest.fixture(autouse=True)
def private_environment(monkeypatch):
    monkeypatch.delenv("GLEAN_MASTER_KEY", raising=False)


def config(**options):
    return replace(
        Settings(
            mode="private",
            allow_setup=True,
            output_language="en",
            asr_provider="disabled",
            llm_provider="extractive",
        ),
        **options,
    )


def app_at(tmp_path, **options):
    web = tmp_path / "web"
    web.mkdir(exist_ok=True)
    (web / "index.html").write_text("test app")
    return build(config(**options), tmp_path / "data", web)


def make_login(name="reader"):
    password = secrets.token_hex(16) + "A1"
    return dict(username=name, password=password, password_confirmation=password)


@pytest.fixture
def owner(tmp_path):
    with TestClient(app_at(tmp_path), base_url="http://localhost") as client:
        response = client.post("/api/auth/register", json=make_login())
        assert response.status_code == 200
        yield client


def provider(secret, **changes):
    return (
        dict(
            provider="openai",
            api_key=secret,
            base_url="https://gateway.example/v1",
            model="example-model",
        )
        | changes
    )


def example_file(client):
    response = client.post(
        RECORDINGS,
        json={
            "title": "Why did the beta move?",
            "source_type": "audio_import",
            "client_recording_id": uuid.uuid4().hex,
        },
    )
    assert response.status_code == 201
    url = RECORDINGS + "/" + response.json()["recording_id"]
    res = client.put(
        url + "/file",
        content=(SAMPLE / "release.mp3").read_bytes(),
        headers={"Content-Type": "audio/mpeg"},
    )
    assert res.is_success, res.text
    return url


def wait_until(check, seconds=10):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if result := check():
            return result
        time.sleep(0.05)
    raise AssertionError("Operation did not finish in time")


def test_first_setup_one_owner_even_on_concurrent_registration(tmp_path):
    with TestClient(app_at(tmp_path), base_url="http://127.0.0.1") as client:
        assert client.get("/api/setup").json()["first_run"]
        assert client.get(API).status_code == 401
        assert client.get("/").text == "test app"
        assert client.get("/", headers={"host": "wrong.example"}).status_code == 400
        assert (
            client.post(
                "/api/auth/register", json=make_login(), headers={"Origin": "https://other.example"}
            ).status_code
            == 403
        )
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(
                pool.map(
                    lambda user: client.post("/api/auth/register", json=make_login(user)),
                    ["reader", "author"],
                )
            )
        assert sum(r.status_code == 200 for r in responses) == 1
        assert not client.get("/api/setup").json()["first_run"]
        assert client.post("/api/auth/register", json=make_login("extra")).status_code == 403


def test_public_host_requires_local_setup(tmp_path):
    with pytest.raises(SystemExit, match="local setup"):
        app_at(tmp_path, allow_setup=False, public_origin="https://notes.example")


def test_encrypted_slots_and_independent_language_survive_restart(owner, tmp_path):
    keys = {
        slot: secrets.token_urlsafe(24) for slot in ("text", "vision", "live", "voiceprint", "file")
    }
    for name, secret in keys.items():
        value = (
            provider(secret)
            if name in ("text", "vision", "file")
            else dict(provider="doubao", api_key=secret)
        )
        response = owner.put(API + "/" + name, json=value)
        assert response.is_success, response.text
        assert secret not in response.text and "api_key" not in response.text
    assert owner.put("/api/settings/language", json={"language": "zh"}).is_success
    runtime = owner.app.state.runtime
    assert runtime.llm_key == keys["text"] and runtime.vision_settings().llm_key == keys["vision"]
    assert runtime.file_asr_key == keys["file"] and runtime.voiceprint_key == keys["voiceprint"]
    assert runtime.doubao_asr_api_key == keys["live"]
    assert owner.get("/api/asr/dictation-config").json()["enabled"]
    assert owner.get("/api/setup").json()["voiceprint"] is False  # no HTTPS origin yet
    assert owner.get("/api/setup").json()["ai"] is True
    directory = tmp_path / "data"
    for path in [directory / "providers.key", directory / "providers.enc"]:
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    for secret in keys.values():
        assert secret not in owner.get(API).text
        assert secret not in repr(runtime)
        assert all(
            secret.encode() not in file.read_bytes()
            for file in directory.glob("*")
            if file.is_file()
        )
    assert owner.get("/providers.enc").status_code == 404
    restarted = app_at(tmp_path).state.runtime
    assert restarted.output_language == "zh"
    assert restarted.llm_key == keys["text"]
    assert restarted.file_asr_key == keys["file"]
    assert restarted.vision_key == keys["vision"]
    assert owner.delete(API + "/text").is_success
    assert not owner.app.state.runtime.llm_key
    assert owner.app.state.runtime.file_asr_key == keys["file"]
    assert owner.app.state.runtime.llm_provider == "extractive"
    assert not owner.get("/api/setup").json()["echo"]


def test_credential_cannot_follow_endpoint_change_or_leak_on_error(owner, caplog):
    secret = secrets.token_urlsafe(26)
    assert owner.put(API + "/text", json=provider(secret)).is_success
    assert owner.put(API + "/text", json=provider(None, model="replacement")).is_success
    assert owner.app.state.runtime.llm_key == secret
    request = owner.put(API + "/text", json=provider(None, base_url="https://other.example/v1"))
    assert request.status_code == 422 and request.json()["detail"] == "new_key_required"
    invalid = owner.put(API + "/vision", json=provider(secret, model="x" * 240))
    assert invalid.status_code == 422
    assert secret not in caplog.text + invalid.text + request.text
    assert owner.put(API + "/live", json=provider(secret)).status_code == 422
    assert (
        owner.put(
            API + "/text", headers={"Origin": "https://other.example"}, json=provider(secret)
        ).status_code
        == 403
    )
    assert owner.app.state.runtime.llm_url == "https://gateway.example/v1"


def test_library_keys_never_manage_model_credentials(owner):
    res = owner.post(
        "/api/account/api-keys",
        json={"name": "CLI", "permissions": ["knowledge:read", "imports:write"]},
    )
    token = res.json()["key"]
    assert token.startswith("gln_")
    auth = {"Authorization": "Bearer " + token}
    assert owner.get("/api/knowledge/v1/capabilities", headers=auth).status_code == 200
    assert owner.get(API, headers=auth).status_code == 403
    assert owner.delete(API + "/file", headers=auth).status_code == 403
    assert (
        owner.put("/api/settings/language", headers=auth, json={"language": "zh"}).status_code
        == 403
    )


def test_operator_controls_secrets_and_uses_an_external_key(tmp_path, monkeypatch):
    monkeypatch.setenv("GLEAN_MASTER_KEY", Fernet.generate_key().decode())
    settings = dict(
        llm_provider="openai",
        llm_model="private-model",
        llm_key=secrets.token_hex(25),
        llm_url="https://gateway.example/v1",
    )
    with TestClient(app_at(tmp_path, **settings), base_url="http://localhost") as client:
        assert client.post("/api/auth/register", json=make_login()).is_success
        overview = client.get(API)
        assert overview.json()["slots"]["text"]["locked"]
        assert "private-model" not in overview.text and "gateway.example" not in overview.text
        assert client.delete(API + "/text").status_code == 409
        assert client.put(API + "/file", json=provider(secrets.token_hex(25))).is_success
        assert not (tmp_path / "data/providers.key").exists()
    monkeypatch.setenv("GLEAN_MASTER_KEY", Fernet.generate_key().decode())
    with pytest.raises(RuntimeError, match="matching provider key"):
        ProviderStore(tmp_path / "data", config())


@pytest.mark.parametrize(
    "url",
    [
        "https://user@host.example",
        "http://host.example",
        "https://host.example:0",
        "https://host.example?q=1",
        "https://host.example/#fragment",
        "https://",
        "https://host.example/ bad",
        "https://host.example:65536",
    ],
)
def test_invalid_provider_urls(url):
    with pytest.raises(ValueError, match="invalid_provider_url"):
        endpoint(url)


def test_local_example_works_without_any_provider(owner, monkeypatch):
    async def unexpected(*args, **kwargs):
        raise AssertionError("No network needed")

    monkeypatch.setattr(httpx.AsyncClient, "send", unexpected)
    url = example_file(owner)
    assert owner.post(url + "/file-transcription").status_code == 503
    captions = (SAMPLE / "release.vtt").read_bytes()
    assert owner.put(url + "/captions", content=captions).is_success
    assert owner.put(url + "/captions", content=captions).is_success
    assert (
        owner.put(url + "/captions", content=captions.replace(b"offline", b"online")).status_code
        == 409
    )

    def ready():
        item = owner.get(url).json()
        return item if item.get("chat_ready") else None

    row = wait_until(ready)
    result = row["latest_result"]
    assert result["final_source"] == "captions"
    turn = result["utterances"][2]
    assert "offline" in turn["text"] and "断网" in turn["text"]
    assert 5900 <= turn["start_ms"] <= 6500
    answer = owner.post(
        url + "/chat/messages", json={"client_message_id": uuid.uuid4().hex, "message": "offline"}
    )
    assert answer.status_code == 200
    events = [
        json.loads(line[5:].strip())
        for line in answer.text.splitlines()
        if line.startswith("data:")
    ]
    card = next(event["items"][0] for event in events if event.get("items"))
    assert card["view_url"].endswith("/sources/S1")
    preview = owner.get(card["view_url"])
    assert preview.status_code == 200 and "offline" in preview.text
    assert preview.json()["source"]["start_ms"] == turn["start_ms"]
    assert "Matching passages" in answer.text and "S1" in answer.text
    assert "offline on the train" in answer.text
    assert '"start_ms":' + str(turn["start_ms"]) in answer.text.replace(" ", "")


def test_direct_transcription_sends_only_for_explicit_request(tmp_path, monkeypatch):
    seen = []
    secret = secrets.token_urlsafe(25)

    def receive(request):
        seen.append(request.url)
        assert str(request.url) == "https://gateway.example/v1/audio/transcriptions"
        assert request.headers["authorization"] == "Bearer " + secret
        assert b"whisper-1" in request.content and b"verbose_json" in request.content
        assert b'filename="recording.mp3"' in request.content
        assert b"Why did the beta" not in request.content
        return httpx.Response(
            200,
            json={
                "text": "Two lines",
                "segments": [
                    {"start": 0.12, "end": 1.22, "text": "Two"},
                    {"start": 1.25, "end": 1.9, "text": "lines"},
                ],
            },
        )

    init = FileASR.__init__

    def local(self, *args, **kwargs):
        init(self, *args, transport=httpx.MockTransport(receive), **kwargs)

    monkeypatch.setattr(FileASR, "__init__", local)
    with TestClient(app_at(tmp_path), base_url="http://localhost") as client:
        client.post("/api/auth/register", json=make_login())
        assert client.put(API + "/file", json=provider(secret, model="whisper-1")).is_success
        url = example_file(client)
        assert seen == []
        assert client.post(url + "/file-transcription").status_code == 202
        wait_until(
            lambda: (
                client.get(url + "/file-transcription").json()["status"] in ("completed", "failed")
            )
        )
        record = client.get(url).json()
        assert record["status"] == "completed", record.get("error")
        assert record["latest_result"]["utterances"][1]["start_ms"] == 1250
        assert client.post(url + "/file-transcription").status_code == 202
        assert len(seen) == 1


def test_record_only_keeps_original_and_allows_later_captions(owner):
    import wave
    from io import BytesIO

    buf = BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", ""))
        wav.writeframes(bytes(32000))
    original = buf.getvalue()
    rid = owner.post(
        RECORDINGS, json={"record_only": True, "client_recording_id": uuid.uuid4().hex}
    ).json()["recording_id"]
    root = RECORDINGS + "/" + rid
    assert owner.get(root).json()["status"] == "capture_only"

    def upload():
        return owner.put(root + "/audio", headers={"Content-Type": "audio/wav"}, content=original)

    assert upload().is_success
    assert owner.get(root).json()["status"] == "file_uploaded"
    assert owner.get(root + "/audio").content == original
    assert owner.get(root).json()["latest_result"] is None
    assert owner.put(
        root + "/captions", content=b"1\n00:00:00,000 --> 00:00:00,900\nLocal"
    ).is_success
    assert owner.get(root).json()["latest_result"]["text"] == "Local"
    assert upload().status_code == 409


@pytest.mark.parametrize("language", ["en", "zh"])
async def test_provider_prompts_use_the_selected_language_and_keep_sources(tmp_path, language):
    from glean.meeting_intelligence import MAP, Intelligence
    from glean.report_prompts import ENGLISH_CHUNK, ENGLISH_MINUTES, ENGLISH_TITLE, SUMMARY, TITLE
    from glean.simple_asr_store import RecordingStore

    source = "Friday 改为 Tuesday"
    sent = []

    async def capture(settings, purpose, text, *, messages):
        assert purpose == "minutes" and text == source
        assert messages[1] == {"role": "user", "content": source}
        sent.append(messages[0]["content"])
        yield "ok"

    service = Intelligence(
        RecordingStore(tmp_path / "library.sqlite3"),
        config(llm_provider="openai", llm_model="example", output_language=language),
        capture,
    )
    for instruction in (TITLE, SUMMARY, MAP):
        assert await service.complete(instruction, source) == "ok"
    if language == "en":
        assert sent == [ENGLISH_TITLE, ENGLISH_MINUTES, ENGLISH_CHUNK]
    else:
        for actual, instruction in zip(sent, (TITLE, SUMMARY, MAP), strict=True):
            assert actual.startswith(instruction)


def test_only_valid_seek_ranges_are_exposed_from_file_providers():
    from glean.transcription import parse_transcript

    text = "First line"
    for invalid in (
        None,
        {"unknown": 1},
        [
            None,
            8,
            {"text": text, "start": 1, "end": 1.2},
            {"text": text, "start": 0.7001, "end": 0.7002},
            {"text": text, "start": 0, "end": True},
        ],
    ):
        assert parse_transcript({"text": text, "segments": invalid}, 1000)["utterances"] == [
            {"text": text, "definite": True}
        ]
    result = parse_transcript(
        {"text": text, "segments": [{"text": text, "start": 0.3, "end": 1.12}]}, 1000
    )
    assert result["utterances"] == [
        {"text": text, "definite": True, "start_time": 300, "end_time": 1000}
    ]


def test_daily_echo_keeps_history_and_settings_when_text_is_removed(owner):
    setup = owner.get("/api/setup").json()
    assert not setup["echo"] and not setup["echo_paused"]
    assert owner.get("/api/echo/settings").json()["enabled"] is False
    for option in ("enabled", "tracking_enabled"):
        result = owner.patch(
            "/api/echo/settings",
            json={"expected_settings_version": 1, "request_id": option, option: True},
        )
        assert result.status_code == 503 and result.json()["error"]["code"] == "echo_disabled"
    assert owner.put(API + "/text", json=provider(secrets.token_hex(16))).is_success
    assert owner.get("/api/setup").json()["echo"]
    assert owner.get("/api/echo/settings").json()["enabled"] is False
    linked = owner.patch(
        "/api/echo/settings",
        json={"expected_settings_version": 1, "request_id": "schedule", "enabled": True},
    ).json()
    assert linked["enabled"]
    # A pending job would block removal in some configurations. Finish the
    # empty day locally, without a provider call.
    submission = owner.post("/api/echo/yesterday", json={"request_id": "review"}).json()
    owner.portal.call(Worker(owner.app.state.echo).once)
    day = "/api/echo/days/" + submission["id"]
    assert owner.get(day).json()["state"] == "empty"
    assert owner.delete(API + "/text").is_success
    assert not owner.get("/api/setup").json()["echo"]
    assert owner.get(day).json()["state"] == "empty"
    assert owner.get("/api/echo/days").is_success
    assert owner.get("/api/echo/calendar-index").is_success
    assert owner.get("/api/echo/unread").is_success
    assert owner.post("/api/echo/yesterday", json={"request_id": "again"}).status_code == 503
    assert owner.get("/api/echo/settings").json()["enabled"]
    stop = owner.patch(
        "/api/echo/settings",
        json={
            "expected_settings_version": linked["settings_version"],
            "request_id": "stop",
            "enabled": False,
        },
    )
    assert not stop.json()["enabled"]


def test_operator_can_pause_echo_without_hiding_history_or_requesting_a_new_key(tmp_path):
    with TestClient(app_at(tmp_path, echo_allowed=False), base_url="http://localhost") as client:
        assert client.post("/api/auth/register", json=make_login()).is_success
        assert client.get("/api/setup").json()["echo_paused"]
        result = client.put(API + "/text", json=provider(secrets.token_hex(16))).json()
        assert result["capabilities"]["ai"] and result["capabilities"]["echo_paused"]
        assert not result["capabilities"]["echo"]
        assert client.get("/api/echo/days").is_success
        assert client.get("/api/echo/settings").is_success
        assert client.post("/api/echo/yesterday", json={"request_id": "test"}).status_code == 503
