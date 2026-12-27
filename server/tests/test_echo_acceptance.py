"""Independent acceptance with synthetic documents and offline provider only."""

import asyncio
import json
import time

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from glean.account_auth import AccountAuth
from glean.core.config import Settings
from glean.documents import DocumentService
from glean.echo.contracts import local_day
from glean.echo.pipeline import LeaseLost
from glean.echo.routes import install_echo
from glean.echo.service import EchoService
from glean.echo.worker import Worker
from glean.simple_asr_store import RecordingStore


@pytest.fixture
def echo(tmp_path):
    recordings = RecordingStore(tmp_path / "synthetic.sqlite3")
    AccountAuth(recordings)
    with recordings.connect() as db:
        db.executemany(
            "INSERT INTO users VALUES (?,?,?)",
            [("alice", "alice", "synthetic"), ("bob", "bob", "synthetic")],
        )
    return EchoService(recordings, Settings(mode="test"))


def create(echo):
    return DocumentService(echo).write(
        "alice",
        {
            "title": "合成文稿",
            "content": "这是一份合成资料，尚未完成测试。",
            "request_id": "create",
        },
    )


def rejected(code, callback):
    with pytest.raises(HTTPException) as exc:
        callback()
    assert exc.value.status_code == code


def test_document_owner_version_idempotency(echo):
    docs = DocumentService(echo)
    first = create(echo)
    sid = first["id"]
    assert create(echo) == first
    rejected(404, lambda: docs.get("bob", sid))
    rejected(
        404,
        lambda: docs.write(
            "bob", {"title": "越权", "expected_revision": 1, "request_id": "edit"}, sid
        ),
    )
    rejected(404, lambda: docs.trash("bob", sid, {"request_id": "trash"}))
    second = docs.write(
        "alice", {"content": "合成新版本正文。", "expected_revision": 1, "request_id": "edit"}, sid
    )
    assert second["revision"] == 2
    assert docs.get("alice", sid, 1)["content"] != docs.get("alice", sid)["content"]
    rejected(
        409,
        lambda: docs.write(
            "alice", {"content": "过期覆盖", "expected_revision": 1, "request_id": "stale"}, sid
        ),
    )
    assert docs.get("alice", sid)["content"] == "合成新版本正文。"


def test_default_off_manual_queue_does_not_enable(echo):
    create(echo)
    eid = local_day(time.time())
    assert echo.settings("alice")["enabled"] is False
    assert echo.queue("alice", eid, {"request_id": "manual"})["state"] == "queued"
    assert echo.settings("alice")["enabled"] is False
    with echo.store.connect() as db:
        assert db.execute("SELECT count(*) FROM echo_settings").fetchone()[0] == 0
        assert (
            json.loads(db.execute("SELECT checkpoint_json FROM echo_jobs").fetchone()[0])["manual"]
            is True
        )
    assert echo.detail("bob", eid)["body"] is None


def test_expired_replaced_lease_cannot_publish(echo):
    eid = local_day(time.time())
    echo.queue("alice", eid, {"request_id": "manual"})
    worker = Worker(echo)
    old = worker.claim()
    with echo.store.connect() as db:
        db.execute("UPDATE echo_jobs SET lease_until=?", (time.time() - 1,))
    assert worker.heartbeat(old) is False
    with pytest.raises(LeaseLost):
        asyncio.run(worker.pipeline.run(old))
    replacement = worker.claim()
    assert replacement["lease_token"] != old["lease_token"]
    with pytest.raises(LeaseLost):
        asyncio.run(worker.pipeline.run(old))
    with echo.store.connect() as db:
        assert db.execute("SELECT count(*) FROM echo_revisions").fetchone()[0] == 0
    asyncio.run(worker.pipeline.run(replacement))  # Empty source set performs no network call.
    assert echo.detail("alice", eid)["current_revision"] == 1


def test_soft_delete_revokes_published_body_and_old_document(echo):
    doc = create(echo)
    eid = local_day(time.time())
    echo.queue("alice", eid, {"request_id": "manual"})

    async def provider(*args, **kwargs):
        prompt = kwargs["messages"][0]["content"]
        if "独立事实" in prompt:
            yield '{"supported":true,"unsupported_items":[]}'
            return
        if "你是中文每日回响编辑" in prompt:
            facts = json.loads(kwargs["messages"][1]["content"])["facts"]
            yield json.dumps(
                {
                    "headline": "测试仍待继续",
                    "overview": "测试尚未完成。",
                    "items": [
                        {
                            "kind": "follow_up",
                            "text": facts[0]["text"],
                            "evidence_refs": facts[0]["evidence_refs"],
                        }
                    ],
                },
                ensure_ascii=False,
            )
            return
        yield json.dumps(
            {"facts": [{"quote": "尚未完成测试", "kind": "observation"}]}, ensure_ascii=False
        )

    worker = Worker(echo, provider=provider)
    asyncio.run(worker.pipeline.run(worker.claim()))
    published = echo.detail("alice", eid)
    assert "尚未完成测试" in published["body"]["items"][0]["text"]
    ref = published["body"]["items"][0]["evidence_refs"][0]
    DocumentService(echo).trash("alice", doc["id"], {"request_id": "trash"})
    rejected(404, lambda: DocumentService(echo).get("alice", doc["id"], 1))
    after = echo.detail("alice", eid)
    assert after["body"] is None and after["state"] == "invalidated"
    with echo.store.connect() as db:
        assert db.execute("SELECT visibility FROM echo_revisions").fetchone()[0] == "revoked"
    app = FastAPI()
    install_echo(app, echo.store.recordings, Settings(mode="test"), lambda request: "alice")
    with TestClient(app) as client:
        response = client.get("/api/echo/days/" + eid + "/sources?revision=1")
        assert response.status_code == 410 or response.json().get("items") == [], (
            "Deleted source binding/title remains readable through source list"
        )
        assert (
            client.get("/api/echo/days/" + eid + "/sources/" + ref + "?revision=1").status_code
            == 410
        )


def test_existing_knowledge_key_reads_own_echo_but_never_writes(tmp_path, monkeypatch):
    from test_knowledge_chat import login, setup

    recordings, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as client:
        headers, alice = login(client)
        _, bob = login(client, "bob")
        service = app.state.echo
        with service.store.connect() as db:
            service.store.ensure_day(db, alice, "2026-10-16")
            service.store.ensure_day(db, bob, "2026-10-17")
        response = client.post(
            "/api/account/api-keys",
            json={"name": "existing knowledge key", "expires_in_days": 7},
            headers=headers,
        )
        assert response.status_code == 201, response.text
        key = response.json()
        kh = {"Authorization": "Bearer " + key["key"]}
        with service.store.connect() as db:
            db.execute(
                "UPDATE library_api_keys SET permissions_json=? WHERE id=?",
                (json.dumps(["knowledge:read"]), key["id"]),
            )
        listing = client.get("/api/knowledge/v1/echo/days", headers=kh)
        assert listing.status_code == 200, listing.text
        assert [d["id"] for d in listing.json()["items"]] == ["2026-10-16"]
        foreign = client.get("/api/knowledge/v1/echo/days/2026-10-17", headers=kh)
        assert foreign.status_code == 200 and foreign.json()["state"] == "not_generated"
        assert foreign.json()["body"] is None
        assert client.get("/api/knowledge/v1/echo/changes", headers=kh).status_code == 200
        for path, body, method in [
            ("/api/echo/yesterday", {"request_id": "forbidden"}, "post"),
            ("/api/echo/days/2026-10-16/read", {"revision": 1}, "post"),
            ("/api/echo/settings", {"enabled": True}, "patch"),
            (
                "/api/documents",
                {"title": "forbidden", "content": "synthetic", "request_id": "forbidden"},
                "post",
            ),
        ]:
            assert getattr(client, method)(path, json=body, headers=kh).status_code == 403
        with service.store.connect() as db:
            assert db.execute("SELECT count(*) FROM echo_jobs").fetchone()[0] == 0
            assert db.execute("SELECT sum(read_revision) FROM echo_days").fetchone()[0] == 0
        assert calls == []


def test_new_same_day_recording_during_provider_await_cannot_be_omitted(echo):
    create(echo)
    eid = local_day(time.time())
    echo.queue("alice", eid, {"request_id": "manual"})
    entered = asyncio.Event()
    resume = asyncio.Event()

    async def provider(*args, **kwargs):
        entered.set()
        await resume.wait()
        yield '{"facts":[]}'

    async def race():
        worker = Worker(echo, provider=provider)
        task = asyncio.create_task(worker.pipeline.run(worker.claim()))
        await asyncio.wait_for(entered.wait(), 2)
        echo.store.recordings.create("new-during-model", "新合成录音", "alice")
        # Deliberately do not consume the outbox before the old job publishes.
        resume.set()
        try:
            await task
        except LeaseLost:
            pass

    asyncio.run(race())
    result = echo.detail("alice", eid)
    assert result["body"] is None or not result["coverage"]["complete"], (
        "New same-day membership was silently omitted from complete coverage"
    )


def test_scheduler_first_enable_includes_predeployment_same_day_sources(echo):
    from datetime import datetime, timedelta

    from glean.echo.contracts import ZONE
    from glean.echo.scheduler import Scheduler

    recording = echo.store.recordings.create("predeployment", "部署前当天录音", "alice")
    with echo.store.connect() as db:
        db.execute("DELETE FROM echo_outbox")
        db.execute("DELETE FROM echo_source_registry")
    eid = local_day(time.time())
    echo.patch_settings(
        "alice", {"enabled": True, "expected_settings_version": 1, "request_id": "enable"}
    )
    tomorrow = datetime.now(ZONE).date() + timedelta(days=1)
    now = datetime.combine(tomorrow, datetime.min.time(), ZONE).timestamp() + 2 * 3600
    Scheduler(echo).scan(now=now)
    with echo.store.connect() as db:
        sources = [
            r[0]
            for r in db.execute(
                "SELECT source_id FROM echo_source_registry WHERE owner_id=? AND ingestion_day=?",
                ("alice", eid),
            )
        ]
        assert recording["id"] in sources, (
            "First automatic run omitted existing same-day source without an outbox event"
        )


def test_source_exclusion_revokes_old_source_list_and_excerpt(echo):
    doc = create(echo)
    eid = local_day(time.time())
    echo.queue("alice", eid, {"request_id": "manual"})

    async def provider(*args, **kwargs):
        prompt = kwargs["messages"][0]["content"]
        if "独立事实" in prompt:
            yield '{"supported":true,"unsupported_items":[]}'
            return
        if "你是中文每日回响编辑" in prompt:
            facts = json.loads(kwargs["messages"][1]["content"])["facts"]
            yield json.dumps(
                {
                    "headline": "测试仍待继续",
                    "overview": "测试尚未完成。",
                    "items": [
                        {
                            "kind": "follow_up",
                            "text": facts[0]["text"],
                            "evidence_refs": facts[0]["evidence_refs"],
                        }
                    ],
                },
                ensure_ascii=False,
            )
            return
        yield json.dumps(
            {"facts": [{"quote": "尚未完成测试", "kind": "observation"}]}, ensure_ascii=False
        )

    worker = Worker(echo, provider=provider)
    asyncio.run(worker.pipeline.run(worker.claim()))
    ref = echo.detail("alice", eid)["body"]["items"][0]["evidence_refs"][0]
    with echo.store.connect() as db:
        version = db.execute("SELECT registry_version FROM echo_source_registry").fetchone()[0]
    app = FastAPI()
    install_echo(app, echo.store.recordings, Settings(mode="test"), lambda request: "alice")
    with TestClient(app) as client:
        response = client.patch(
            "/api/echo/sources/document/" + doc["id"],
            json={"expected_registry_version": version, "excluded": True, "request_id": "exclude"},
        )
        assert response.status_code == 200, response.text
        assert echo.detail("alice", eid)["body"] is None
        response = client.get("/api/echo/days/" + eid + "/sources?revision=1")
        assert response.status_code == 410 or response.json().get("items") == [], (
            "Excluded source binding/title remains readable"
        )
        assert (
            client.get("/api/echo/days/" + eid + "/sources/" + ref + "?revision=1").status_code
            == 410
        )


@pytest.mark.parametrize(
    "source",
    [
        "如果明天已完成部署，就安排下一阶段。",
        "并未确认已完成部署，仍需要验收。",
        "他说，已完成部署，但这只是引用。",
        "张三说：已完成部署。",
        "尚不能证实已完成部署。",
    ],
)
def test_truncated_conditional_negation_and_quoted_claim_not_progress(echo, source):
    DocumentService(echo).write(
        "alice", {"title": "合成反例", "content": source, "request_id": "counterexample"}
    )
    eid = local_day(time.time())
    echo.queue("alice", eid, {"request_id": "manual"})

    async def provider(*args, **kwargs):
        if kwargs["messages"][0]["content"].startswith("你是每日回响的资料筛选编辑"):
            yield '{"facts":[{"quote":"已完成部署","kind":"progress"}]}'
        else:
            yield "{}"  # Force writer validation failure and exercise actual published fallback.

    worker = Worker(echo, provider=provider)
    asyncio.run(worker.pipeline.run(worker.claim()))
    result = echo.detail("alice", eid)
    assert "synthesis_validation_failed" in result["coverage"]["reason_codes"]
    assert result["body"]["items"] == [], "Failed synthesis must not publish an achievement"
    with echo.store.connect() as db:
        facts = json.loads(db.execute("SELECT facts_json FROM echo_extractions").fetchone()[0])
        assert facts[0]["kind"] != "progress"
        assert facts[0]["text"] == source, (
            "Validated evidence discarded conditional, negation or attribution context"
        )


def test_multisource_writer_judge_succeed_with_bounded_context(echo):
    for index in range(3):
        DocumentService(echo).write(
            "alice",
            {
                "title": f"合成文稿{index}",
                "content": f"项目{index}尚未完成测试，需要继续核对。",
                "request_id": f"doc{index}",
            },
        )
    closed = time.time() - 86400
    with echo.store.connect() as db:
        db.execute("UPDATE imported_documents SET ingested_at=?", (closed,))
        ids = [r[0] for r in db.execute("SELECT id FROM imported_documents")]
        for sid in ids:
            echo.sources.sync_one(db, "alice", "document", sid)
    eid = local_day(closed)
    echo.queue("alice", eid, {"request_id": "manual"})
    stages = []

    async def provider(*args, **kwargs):
        prompt = kwargs["messages"][0]["content"]
        payload = kwargs["messages"][1]["content"]
        if prompt.startswith("你是每日回响的资料筛选编辑"):
            stages.append("extract")
            yield json.dumps(
                {"facts": [{"quote": args[2], "kind": "observation"}]}, ensure_ascii=False
            )
        elif prompt.startswith("你是中文每日回响编辑"):
            stages.append("write")
            facts = json.loads(payload)["facts"]
            yield json.dumps(
                {
                    "headline": "合成项目核对",
                    "overview": "三个项目仍待核对。",
                    "items": [
                        {
                            "kind": "follow_up",
                            "text": fact["text"],
                            "evidence_refs": fact["evidence_refs"],
                        }
                        for fact in facts
                    ],
                },
                ensure_ascii=False,
            )
        else:
            stages.append("judge")
            assert len(payload.encode()) < 12000
            yield '{"supported":true,"unsupported_items":[]}'

    worker = Worker(echo, provider=provider)
    asyncio.run(worker.pipeline.run(worker.claim()))
    result = echo.detail("alice", eid)
    assert (
        stages.count("extract") == 3 and stages.count("write") == 1 and stages.count("judge") == 1
    )
    assert result["state"] == "ready" and result["coverage"]["complete"] is True
    assert len(result["body"]["items"]) == 3
    assert not result["coverage"]["reason_codes"]
