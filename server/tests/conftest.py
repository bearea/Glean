"""Shared fixtures use temporary SQLite databases, local accounts and synthetic providers."""

import json

import pytest
from fastapi.testclient import TestClient

from glean.account_auth import AccountAuth, password_hash
from glean.core.config import Settings
from glean.echo.service import EchoService
from glean.meeting_intelligence import Intelligence
from glean.simple_asr import create_app
from glean.simple_asr_store import RecordingStore


@pytest.fixture(autouse=True)
def isolated_environment(monkeypatch, tmp_path):
    # Tests must never use an operator's providers, CLI key or files, even on a development machine.
    import os

    from glean.core import environment

    monkeypatch.setattr(environment, "PROJECT_ENV", tmp_path / "test.env")
    for name in tuple(os.environ):
        if name.startswith("GLEAN_"):
            monkeypatch.delenv(name, raising=False)


@pytest.fixture
def echo(tmp_path):
    store = RecordingStore(tmp_path / "test.sqlite3")
    AccountAuth(store)
    with store.connect() as db:
        db.execute("INSERT INTO users VALUES ('a','alice','x')")
        db.execute("INSERT INTO users VALUES ('b','bob','x')")
    return EchoService(store, Settings(llm_model="fixture"))


@pytest.fixture
def editorial_service(tmp_path):
    store = RecordingStore(tmp_path / "editorial.sqlite3")
    AccountAuth(store)
    with store.connect() as db:
        db.execute("INSERT INTO users VALUES ('a','alice','x')")
    settings = Settings(llm_model="synthetic-editorial")
    Intelligence(store, settings)
    return EchoService(store, settings)


@pytest.fixture
def service(tmp_path):
    store = RecordingStore(tmp_path / "calendar.sqlite3")
    AccountAuth(store)
    with store.connect() as db:
        db.execute("INSERT INTO users VALUES ('a','alice','x')")
        db.execute("INSERT INTO users VALUES ('b','bob','x')")
    return EchoService(store, Settings(mode="test"))


@pytest.fixture
def imported(tmp_path):
    store = RecordingStore(tmp_path / "recordings.sqlite3")
    auth = AccountAuth(store)
    auth.bootstrap("fixture", password_hash("fixture-password"))
    app = create_app(
        Settings(mode="test", llm_provider="openai"), store, auth_manager=auth, secure_cookies=False
    )
    engine = app.state.text_imports.engine

    async def complete(instruction, source):
        assert "【说话人映射】\n{}" in source and "今天" in source
        if "简短主题标题" in instruction:
            return json.dumps(
                {
                    "title": "资料概述",
                    "summary": "今天讨论交付，日期未确认。",
                    "summary_blocks": [{"text": "今天讨论交付，日期未确认。", "speaker_ids": []}],
                },
                ensure_ascii=False,
            )
        return json.dumps(
            {
                "minutes": {
                    "sections": [
                        {"heading": "交付讨论", "content": "今天讨论交付，负责人李明，日期未确认。"}
                    ],
                    "decisions": [],
                    "action_items": [],
                    "open_questions": [],
                },
                "mindmap": {"label": "交付讨论", "children": []},
            },
            ensure_ascii=False,
        )

    engine.complete = complete
    with TestClient(app) as client:
        assert (
            client.post(
                "/api/auth/login", json={"username": "fixture", "password": "fixture-password"}
            ).status_code
            == 200
        )
        yield client, store, app
