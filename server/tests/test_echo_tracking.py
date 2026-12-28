"""Synthetic fixtures: storage/concurrency/privacy, never real-model evidence."""

import asyncio
import json
import time
from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from test_echo_calendar_index import seed

from glean.echo.tracking import analyze, index_report, public_events, publish


def report(service, owner, dates):
    seed(service, owner, dates)
    body = {
        "headline": "合成事项",
        "overview": "合成资料",
        "items": [
            {
                "item_id": "draft",
                "kind": "follow_up",
                "text": "项目蓝图等待设计稿",
                "evidence_refs": ["old"],
            }
        ],
    }
    with service.store.connect() as db:
        db.execute(
            "UPDATE echo_revisions SET body_json=?,coverage_json=?,binding_json=? WHERE owner_id=?",
            (json.dumps(body), "{}", json.dumps({"old": {"excerpt": "项目蓝图等待设计稿"}}), owner),
        )
        for eid in dates:
            index_report(db, owner, eid, 1, body)
    return body


def enable(service):
    with service.store.connect() as db:
        db.execute(
            "INSERT INTO echo_settings(owner_id,tracking_enabled,updated_at) VALUES ('a',1,0)"
        )


def test_off_by_default_and_migration_reopen(service):
    assert service.settings("a")["tracking_enabled"] is False
    from glean.echo.service import EchoService

    assert (
        EchoService(service.store.recordings, service.config).settings("a")["tracking_enabled"]
        is False
    )


def test_authoritative_filter_all_history_updated_order_and_cursor(service, monkeypatch):
    dates = [(date(2020, 1, 1) + timedelta(days=i)).isoformat() for i in range(145)]
    seed(service, "a", dates)
    seed(service, "b", dates[:1])
    with service.store.connect() as db:
        db.execute("UPDATE echo_days SET read_revision=1 WHERE owner_id='a'")
        db.execute(
            "UPDATE echo_days SET change_seq=2,updated_at=9 WHERE owner_id='a' AND id=?",
            (dates[0],),
        )
        db.execute(
            "UPDATE echo_days SET read_revision=0,updated_at=8 WHERE owner_id='a' AND id=?",
            (dates[1],),
        )
    monkeypatch.setattr(service, "detail", lambda owner, eid, db: {"id": eid, "body": None})
    first = service.list_days("a", limit=1, read_state="unread", order="updated")
    assert first["items"][0]["id"] == dates[0]
    second = service.list_days("a", first["next_cursor"], 1, read_state="unread", order="updated")
    assert second["items"][0]["id"] == dates[1] and second["next_cursor"] is None
    assert len(service.list_days("a", limit=50, read_state="read", order="updated")["items"]) == 50
    for kwargs in (
        {"read_state": "bad"},
        {"order": "bad"},
        {"c": first["next_cursor"], "read_state": "read", "order": "updated"},
    ):
        with pytest.raises(HTTPException):
            service.list_days("a", **kwargs)
    with pytest.raises(HTTPException):
        service.list_days("b", first["next_cursor"], order="updated")


def fixture(service, monkeypatch):
    body = report(service, "a", ["2026-10-06", "2026-10-17"])
    enable(service)
    monkeypatch.setattr(service.sources, "safe", lambda *args: True)
    with service.store.connect() as db:
        old = dict(db.execute("SELECT * FROM echo_tracking WHERE echo_id='2026-10-06'").fetchone())
    evidence = {
        "new": {
            "excerpt": "项目蓝图设计稿已收到，接下来安排评审。",
            "source_kind": "document",
            "source_id": "synthetic",
            "offset_start": 0,
            "offset_end": 22,
        }
    }
    return body, old, evidence


def test_atomic_event_preserves_old_body_rereads_and_deduplicates(service, monkeypatch):
    body, old, evidence = fixture(service, monkeypatch)
    update = {
        "old": old,
        "tracking_id": old["id"],
        "status": "done",
        "text": "设计稿已收到",
        "evidence_refs": ["new"],
    }
    service.history_action("a", {"request_id": "read-before"})
    with service.store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        publish(service, db, "a", "2026-10-17", 1, body, [update], [], time.time())
    original = service.detail("a", "2026-10-06")
    assert original["body"] == body and original["unread"] and original["has_follow_up"]
    assert original["follow_ups"][0]["text"] == "设计稿已收到"
    with service.store.connect() as db:
        publish(service, db, "a", "2026-10-17", 1, body, [update], [], time.time())
        assert db.execute("SELECT count(*) FROM echo_tracking_events").fetchone()[0] == 1
        assert (
            db.execute("SELECT status FROM echo_tracking WHERE id=?", (old["id"],)).fetchone()[0]
            == "done"
        )
        assert (
            db.execute("SELECT count(*) FROM echo_changes WHERE state='follow_up'").fetchone()[0]
            == 1
        )
    service.history_action("a", {"request_id": "read-after"})
    assert not service.detail("a", "2026-10-06")["unread"]
    assert not service.list_days("b", read_state="unread")["items"]


@pytest.mark.parametrize("revoked", ["new", "old", "deleted-new", "deleted-old"])
def test_event_privacy_revocation(service, monkeypatch, revoked):
    body, old, evidence = fixture(service, monkeypatch)
    with service.store.connect() as db:
        publish(
            service,
            db,
            "a",
            "2026-10-17",
            1,
            body,
            [{"old": old, "status": "done", "text": "设计稿已收到", "evidence_refs": ["new"]}],
            [],
            time.time(),
        )
        eid = "2026-10-17" if "new" in revoked else "2026-10-06"
        if revoked.startswith("deleted"):
            db.execute("UPDATE echo_days SET deleted_at=1 WHERE owner_id=? AND id=?", ("a", eid))
        else:
            db.execute(
                "UPDATE echo_revisions SET visibility='revoked' WHERE owner_id=? AND echo_id=?",
                ("a", eid),
            )
        assert public_events(service, db, "a", "2026-10-06") == []
        if revoked in {"new", "deleted-new"}:
            assert (
                db.execute(
                    "SELECT change_seq FROM echo_days WHERE owner_id='a' AND id='2026-10-06'"
                ).fetchone()[0]
                >= 2
            )


def test_concurrent_versions_do_not_overwrite(service, monkeypatch):
    body, old, evidence = fixture(service, monkeypatch)
    with service.store.connect() as db:
        db.execute("UPDATE echo_tracking SET version=2 WHERE id=?", (old["id"],))
    with pytest.raises(ValueError, match="tracking_version_conflict"):
        with service.store.connect() as db:
            publish(
                service,
                db,
                "a",
                "2026-10-17",
                1,
                body,
                [{"old": old, "status": "done", "text": "已收到", "evidence_refs": ["new"]}],
                [],
                time.time(),
            )
    with service.store.connect() as db:
        assert db.execute("SELECT count(*) FROM echo_tracking_events").fetchone()[0] == 0


def today_body():
    return {
        "headline": "项目蓝图进展",
        "overview": "已收到设计稿",
        "items": [
            {
                "item_id": "today-item",
                "kind": "progress",
                "text": "项目蓝图设计稿已收到，接下来安排评审。",
                "evidence_refs": ["raw-ref"],
                "private_raw": "DO_NOT_SEND",
            }
        ],
    }


def test_match_uses_only_published_echo_and_pending_items(service, monkeypatch):
    body, old, evidence = fixture(service, monkeypatch)
    calls = []

    async def call(job, prompt, payload):
        calls.append(payload)
        encoded = json.dumps(payload)
        assert "old_evidence" not in encoded and "new_evidence" not in encoded
        assert "evidence_refs" not in encoded and "private_raw" not in encoded
        assert "原始资料机密" not in encoded
        return {
            "updates": [
                {
                    "tracking_id": old["id"],
                    "status": "done",
                    "text": "设计稿已收到",
                    "basis_item_ids": ["today-item"],
                    "basis_quote": "项目蓝图设计稿已收到，接下来安排评审。",
                }
            ]
        }

    pipeline = SimpleNamespace(service=service, json_call=call)
    updates, checked = asyncio.run(
        analyze(
            pipeline,
            {"owner_id": "a", "echo_id": "2026-10-17", "revision": 3},
            [{"text": "原始资料机密"}],
            {"secret": {"excerpt": "原始资料机密"}},
            today_body(),
        )
    )
    assert len(updates) == 1 and len(calls) == 1 and checked
    assert calls[0]["old_items"][0]["tracking_id"] == old["id"]
    assert updates[0]["evidence_refs"] == []
    assert updates[0]["basis"]["day"] == "2026-10-17" and updates[0]["basis"]["revision"] == 3


@pytest.mark.parametrize(
    "bad",
    [
        {"basis_item_ids": ["foreign"]},
        {"basis_quote": "今日回响并没有这句话"},
        {"tracking_id": "foreign"},
        {"status": "reopened"},
        {"continuing_item_ids": ["today-item"]},
    ],
)
def test_wrong_report_basis_is_rejected(service, monkeypatch, bad):
    body, old, evidence = fixture(service, monkeypatch)

    async def call(*args):
        return {
            "updates": [
                {
                    "tracking_id": old["id"],
                    "status": "done",
                    "text": "已收到",
                    "basis_item_ids": ["today-item"],
                    "basis_quote": "项目蓝图设计稿已收到，接下来安排评审。",
                    **bad,
                }
            ]
        }

    pipeline = SimpleNamespace(service=service, json_call=call)
    with pytest.raises(ValueError, match="invalid_tracking_output"):
        asyncio.run(
            analyze(
                pipeline,
                {"owner_id": "a", "echo_id": "2026-10-17", "revision": 1},
                body=today_body(),
            )
        )


def test_windows_are_original_date_based_and_have_no_keyword_or_pin_escape(service, monkeypatch):
    dates = [
        "2026-10-17",
        "2026-10-16",
        "2026-10-10",
        "2026-10-09",
        "2026-10-03",
        "2026-10-02",
        "2026-01-01",
    ]
    report(service, "a", dates)
    enable(service)
    monkeypatch.setattr(service.sources, "safe", lambda *args: True)
    with service.store.connect() as db:
        db.execute("UPDATE echo_tracking SET activity_day='2026-10-16',pinned=1")
        db.execute(
            "UPDATE echo_tracking SET last_checked_day='2026-10-11' WHERE echo_id='2026-10-09'"
        )
        db.execute(
            "UPDATE echo_tracking SET last_checked_day='2026-10-10' WHERE echo_id='2026-10-03'"
        )
    calls = []

    async def call(job, prompt, payload):
        calls.extend(i["echo_id"] for i in payload["old_items"])
        return {"updates": []}

    pipeline = SimpleNamespace(service=service, json_call=call)
    job = {"owner_id": "a", "echo_id": "2026-10-17", "revision": 1}
    asyncio.run(analyze(pipeline, job, body=today_body()))
    assert set(calls) == {"2026-10-16", "2026-10-10", "2026-10-03"}
    # Recent success suppresses the 8-14-day tier, even if today's headline matches.
    with service.store.connect() as db:
        db.execute(
            "UPDATE echo_tracking SET last_checked_day='2026-10-17' WHERE echo_id='2026-10-03'"
        )
    calls.clear()
    asyncio.run(analyze(pipeline, job, body=today_body()))
    assert set(calls) == {"2026-10-16", "2026-10-10"}


def test_explicit_enable_bootstraps_existing_history_once(service, monkeypatch):
    report(service, "a", ["2020-01-01"])
    monkeypatch.setattr(service.sources, "safe", lambda *args: True)
    with service.store.connect() as db:
        db.execute("DELETE FROM echo_tracking")
        db.execute("DELETE FROM echo_tracking_terms")
    result = service.patch_settings(
        "a", {"expected_settings_version": 1, "tracking_enabled": True, "request_id": "on"}
    )
    assert result["tracking_enabled"] and not result["enabled"]
    with service.store.connect() as db:
        assert db.execute("SELECT count(*) FROM echo_tracking").fetchone()[0] == 1
    service.patch_settings(
        "a", {"expected_settings_version": 2, "tracking_enabled": False, "request_id": "off"}
    )
    with service.store.connect() as db:
        assert db.execute("SELECT count(*) FROM echo_tracking").fetchone()[0] == 1


def test_tracking_disabled_never_calls_model(service):
    async def call(*args):
        pytest.fail("disabled tracking called model")

    assert asyncio.run(
        analyze(
            SimpleNamespace(service=service, json_call=call),
            {"owner_id": "a", "echo_id": "2026-10-17"},
            [],
            {"x": {}},
        )
    ) == ([], [])


def test_real_pipeline_synthetic_documents_old_new_atomic_follow_up(tmp_path):
    from glean.account_auth import AccountAuth
    from glean.core.config import Settings
    from glean.documents import DocumentService
    from glean.echo.contracts import window
    from glean.echo.service import EchoService
    from glean.echo.worker import Worker
    from glean.simple_asr_store import RecordingStore

    store = RecordingStore(tmp_path / "business.sqlite3")
    AccountAuth(store)
    with store.connect() as db:
        db.execute("INSERT INTO users VALUES ('a','synthetic','x')")
    service = EchoService(store, Settings(mode="test"))
    docs = DocumentService(service)
    service.patch_settings(
        "a", {"tracking_enabled": True, "expected_settings_version": 1, "request_id": "enable"}
    )
    old_text = "项目蓝图的设计稿仍待交付，目前等待设计团队提供文件。"
    new_text = "项目蓝图的设计稿已经收到，接下来需要安排设计评审。"

    async def provider(config, kind, text, *, messages):
        prompt = messages[0]["content"]
        payload = json.loads(text) if text.startswith("{") else None
        if "跨日事项跟进分析员" in prompt:
            old = payload["old_items"][0]
            item = payload["today_echo"]["items"][0]
            yield json.dumps(
                {
                    "updates": [
                        {
                            "tracking_id": old["tracking_id"],
                            "status": "done",
                            "text": "项目蓝图设计稿已收到，等待交付这一轮已结束。",
                            "basis_item_ids": [item["item_id"]],
                            "basis_quote": item["text"],
                        }
                    ]
                },
                ensure_ascii=False,
            )
        elif "独立跨日" in prompt:
            yield '{"supported":true}'
        elif "独立事实" in prompt:
            yield '{"supported":true,"unsupported_items":[]}'
        elif prompt.startswith("你是中文每日回响编辑"):
            fact = payload["facts"][0]
            yield json.dumps(
                {
                    "headline": "项目蓝图进展",
                    "overview": "合成文稿的项目进展。",
                    "items": [
                        {
                            "kind": fact["source_classification"],
                            "text": fact["text"],
                            "evidence_refs": fact["evidence_refs"],
                        }
                    ],
                },
                ensure_ascii=False,
            )
        else:
            yield json.dumps(
                {
                    "facts": [
                        {"quote": old_text if "仍待交付" in text else new_text, "kind": "follow_up"}
                    ]
                },
                ensure_ascii=False,
            )

    for n, (eid, text) in enumerate([("2026-10-06", old_text), ("2026-10-17", new_text)]):
        doc = docs.write(
            "a",
            {
                "title": "合成设计讨论",
                "content": text,
                "content_type": "text/plain",
                "request_id": f"doc-{n}",
            },
        )
        with store.connect() as db:
            db.execute(
                "UPDATE imported_documents SET ingested_at=? WHERE id=?",
                (window(eid)[0] + 3600, doc["id"]),
            )
        service.queue("a", eid, {"request_id": f"queue-{n}"})
        worker = Worker(service, provider)
        assert asyncio.run(worker.once())
        from glean.echo.tracking_jobs import TrackingWorker

        assert asyncio.run(TrackingWorker(service, provider).once())
        result = service.detail("a", eid)
        assert result["job"]["state"] == "succeeded", result["job"]
        if n == 0:
            old_body = result["body"]
            service.history_action("a", {"request_id": "read-old"})
    result = service.detail("a", "2026-10-06")
    assert result["body"] == old_body and result["unread"]
    assert result["follow_ups"][0]["status"] == "done"
    assert "依据 2026-10-17 第 1 版回响" in result["follow_ups"][0]["text"]
    update = result["follow_ups"][0]
    assert update["update_text"] == update["text"].split("（依据 ")[0]
    assert update["basis"]["kind"] == "echo"
    assert result["follow_ups"][0]["evidence_refs"] == []
    assert service.detail("a", "2026-10-17")["follow_ups"][0]["origin_day"] == "2026-10-06"
    service.queue("a", "2026-10-17", {"request_id": "same-input"})
    with store.connect() as db:
        assert db.execute("SELECT count(*) FROM echo_tracking_events").fetchone()[0] == 1


def test_optional_corrections_pin_stop_and_reject_are_owner_scoped(service, monkeypatch):
    from glean.echo.tracking import adjust

    body, old, evidence = fixture(service, monkeypatch)
    with service.store.connect() as db:
        publish(
            service,
            db,
            "a",
            "2026-10-17",
            1,
            body,
            [{"old": old, "status": "done", "text": "设计稿已收到", "evidence_refs": ["new"]}],
            [],
            time.time(),
        )
    for action in ["pin", "unpin", "stop", "resume"]:
        assert adjust(service, "a", old["id"], {"action": action, "request_id": action})["saved"]
    with service.store.connect() as db:
        event = db.execute("SELECT id FROM echo_tracking_events").fetchone()[0]
    result = adjust(
        service, "a", old["id"], {"action": "reject", "event_id": event, "request_id": "reject"}
    )
    assert result["saved"] and service.detail("a", "2026-10-06")["follow_ups"] == []
    with pytest.raises(HTTPException):
        adjust(service, "b", old["id"], {"action": "pin", "request_id": "foreign"})
    with service.store.connect() as db:
        assert db.execute("SELECT count(*) FROM echo_tracking_events").fetchone()[0] == 1


def test_worker_retries_tracking_cas_conflict_without_publishing(service, monkeypatch):
    from glean.echo.tracking import TrackingConflict
    from glean.echo.worker import Worker

    service.queue("a", "2020-01-01", {"request_id": "queue-conflict"})
    worker = Worker(service)

    async def conflict(job):
        raise TrackingConflict("tracking_version_conflict")

    monkeypatch.setattr(worker.pipeline, "run", conflict)
    assert asyncio.run(worker.once())
    with service.store.connect() as db:
        job = db.execute("SELECT state,last_error_code FROM echo_jobs").fetchone()
        assert tuple(job) == ("retry_wait", "tracking_input_changed")
        assert db.execute("SELECT count(*) FROM echo_revisions").fetchone()[0] == 0


def test_unchanged_mention_keeps_one_loop_and_never_notifies(service, monkeypatch):
    body, old, evidence = fixture(service, monkeypatch)
    service.history_action("a", {"request_id": "read-all-unchanged"})
    next_body = {
        **body,
        "items": [
            {
                "item_id": "next-item",
                "kind": "follow_up",
                "text": old["text"],
                "evidence_refs": ["new"],
            }
        ],
    }
    with service.store.connect() as db:
        publish(
            service,
            db,
            "a",
            "2026-10-17",
            1,
            next_body,
            [
                {
                    "old": old,
                    "status": "unchanged",
                    "text": "仍等待设计稿",
                    "evidence_refs": ["new"],
                    "continuing_item_ids": ["next-item"],
                }
            ],
            [],
            time.time(),
        )
        assert db.execute("SELECT count(*) FROM echo_tracking_events").fetchone()[0] == 0
        assert (
            db.execute("SELECT count(*) FROM echo_tracking WHERE item_id='next-item'").fetchone()[0]
            == 0
        )
    assert not service.detail("a", "2026-10-06")["unread"]


def test_http_filters_unread_mutation_and_original_readonly_key(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from glean.account_auth import AccountAuth, password_hash
    from glean.core.config import Settings
    from glean.simple_asr import create_app
    from glean.simple_asr_store import RecordingStore

    store = RecordingStore(tmp_path / "http-cross.sqlite3")
    auth = AccountAuth(store)
    auth.bootstrap("alice", password_hash("AlicePass2026"))
    app = create_app(
        Settings(mode="test", upload_dir=tmp_path), store, auth_manager=auth, secure_cookies=False
    )
    with store.connect() as db:
        owner = db.execute("SELECT id FROM users WHERE username='alice'").fetchone()[0]
    report(app.state.echo, owner, ["2020-01-01", "2020-01-02"])
    monkeypatch.setattr(app.state.echo.sources, "safe", lambda *args: True)
    with TestClient(app) as client:
        assert (
            client.post(
                "/api/auth/login", json={"username": "alice", "password": "AlicePass2026"}
            ).status_code
            == 200
        )
        assert (
            len(client.get("/api/echo/days?read_state=unread&order=updated").json()["items"]) == 2
        )
        assert client.post("/api/echo/read-all", json={"request_id": "all"}).status_code == 200
        assert client.get("/api/echo/days?read_state=unread&order=updated").json()["items"] == []
        assert (
            client.post(
                "/api/echo/days/2020-01-01/unread", json={"request_id": "unread"}
            ).status_code
            == 200
        )
        assert [
            d["id"]
            for d in client.get("/api/echo/days?read_state=unread&order=updated").json()["items"]
        ] == ["2020-01-01"]
        assert [
            d["id"]
            for d in client.get("/api/echo/days?read_state=read&order=updated").json()["items"]
        ] == ["2020-01-02"]
        key = client.post(
            "/api/account/api-keys", json={"name": "synthetic-old-key", "expires_in_days": 7}
        ).json()
        token = key.get("api_key", key.get("key"))
        if isinstance(token, dict):
            token = token.get("key")
        # Existing key response is token; do not write it to test output.
        token = key.get("token", token)
        assert isinstance(token, str)
        client.cookies.clear()
        headers = {"Authorization": "Bearer " + token}
        assert (
            client.get("/api/knowledge/v1/echo/days/2020-01-01", headers=headers).status_code == 200
        )
        assert (
            client.post(
                "/api/echo/days/2020-01-01/unread", json={"request_id": "denied"}, headers=headers
            ).status_code
            == 403
        )
        assert (
            client.patch(
                "/api/echo/tracking/unknown",
                json={"action": "pin", "request_id": "denied"},
                headers=headers,
            ).status_code
            == 403
        )


def test_tracking_preference_does_not_rewrite_daily_report_or_fingerprint(service, monkeypatch):
    body = report(service, "a", ["2020-01-01"])
    monkeypatch.setattr(service.sources, "safe", lambda *args: True)
    with service.store.connect() as db:
        before = service.inputs(db, "a", "2020-01-01")[0]
    service.patch_settings(
        "a",
        {
            "tracking_enabled": True,
            "expected_settings_version": 1,
            "request_id": "enable-independent",
        },
    )
    d = service.detail("a", "2020-01-01")
    assert d["body"] == body and d["change_seq"] == 0 and not d["dirty_at"]
    with service.store.connect() as db:
        assert service.inputs(db, "a", "2020-01-01")[0] == before


def test_explicit_mock_history_is_never_treated_as_real_followup(service, monkeypatch):
    body, old, evidence = fixture(service, monkeypatch)
    with service.store.connect() as db:
        db.execute(
            "UPDATE echo_revisions SET model='seeded-data',coverage_json=? WHERE owner_id='a'",
            (json.dumps({"mock": True}),),
        )
        index_report(
            db,
            "a",
            "2026-10-06",
            1,
            {
                "items": [
                    {
                        "item_id": "new-example",
                        "kind": "follow_up",
                        "text": "样例问题未解决",
                        "evidence_refs": ["old"],
                    }
                ]
            },
        )
        assert (
            db.execute("SELECT count(*) FROM echo_tracking WHERE item_id='new-example'").fetchone()[
                0
            ]
            == 0
        )

    async def unexpected(*args):
        raise AssertionError("Sample history must not reach matcher")

    pipeline = SimpleNamespace(service=service, json_call=unexpected)
    updates, checked = asyncio.run(
        analyze(pipeline, {"owner_id": "a", "echo_id": "2026-10-17"}, [], evidence)
    )
    assert updates == checked == [] and pipeline.tracking_diagnostics["excluded_samples"] == 1


def test_regeneration_does_not_close_an_unmentioned_unresolved_loop(service):
    report(service, "a", ["2026-10-06"])
    with service.store.connect() as db:
        original = dict(db.execute("SELECT * FROM echo_tracking WHERE owner_id='a'").fetchone())
        changed = {
            "items": [
                {
                    "item_id": "new-wording",
                    "kind": "follow_up",
                    "text": "蓝图待完成最终签核",
                    "evidence_refs": ["old"],
                }
            ]
        }
        index_report(db, "a", "2026-10-06", 2, changed)
        assert (
            db.execute("SELECT status FROM echo_tracking WHERE id=?", (original["id"],)).fetchone()[
                0
            ]
            == "open"
        )
        assert (
            db.execute("SELECT count(*) FROM echo_tracking WHERE status='open'").fetchone()[0] == 2
        )
        # Idempotent same revision does not create extra loops.
        index_report(db, "a", "2026-10-06", 2, changed)
        assert db.execute("SELECT count(*) FROM echo_tracking").fetchone()[0] == 2
        # A user-pinned loop survives a subsequent report that does not display it.
        db.execute("UPDATE echo_tracking SET pinned=1 WHERE status='open'")
        index_report(db, "a", "2026-10-06", 3, {"items": []})
        assert (
            db.execute("SELECT count(*) FROM echo_tracking WHERE status='open'").fetchone()[0] == 2
        )


def test_same_day_is_never_its_own_historical_todo(service, monkeypatch):
    body, old, evidence = fixture(service, monkeypatch)

    async def unexpected(*args):
        pytest.fail("same-day item reached matcher")

    pipeline = SimpleNamespace(service=service, json_call=unexpected)
    updates, checked = asyncio.run(
        analyze(
            pipeline,
            {"owner_id": "a", "echo_id": "2026-10-06", "revision": 2},
            body=today_body(),
            include_same_day=True,
        )
    )
    assert updates == checked == []


def test_successful_check_throttles_weekly_tier_and_preserves_all_report_snapshots(
    service, monkeypatch
):
    body, old, evidence = fixture(service, monkeypatch)
    with service.store.connect() as db:
        before = [
            tuple(r)
            for r in db.execute(
                "SELECT echo_id,revision,body_json,binding_json FROM echo_revisions ORDER BY echo_id,revision"
            )
        ]

    async def call(job, prompt, payload):
        return {"updates": []}

    pipeline = SimpleNamespace(service=service, json_call=call)
    job = {"owner_id": "a", "echo_id": "2026-10-17", "revision": 1}
    updates, checked = asyncio.run(analyze(pipeline, job, body=today_body()))
    assert checked
    with service.store.connect() as db:
        publish(service, db, "a", "2026-10-17", 1, body, updates, checked, time.time())
    updates, checked = asyncio.run(analyze(pipeline, job, body=today_body()))
    assert updates == checked == []
    with service.store.connect() as db:
        after = [
            tuple(r)
            for r in db.execute(
                "SELECT echo_id,revision,body_json,binding_json FROM echo_revisions ORDER BY echo_id,revision"
            )
        ]
    assert before == after


def test_stopped_done_and_hidden_todos_never_reach_model(service, monkeypatch):
    report(service, "a", ["2026-10-14", "2026-10-15", "2026-10-16"])
    enable(service)
    monkeypatch.setattr(service.sources, "safe", lambda *args: True)
    with service.store.connect() as db:
        db.execute("UPDATE echo_tracking SET status='done' WHERE echo_id='2026-10-14'")
        db.execute("UPDATE echo_tracking SET status='stopped' WHERE echo_id='2026-10-15'")
        db.execute(
            "UPDATE echo_revisions SET body_json=? WHERE echo_id='2026-10-16'",
            (json.dumps({"items": []}),),
        )

    async def unexpected(*args):
        pytest.fail("ineligible todo reached matcher")

    pipeline = SimpleNamespace(service=service, json_call=unexpected)
    assert asyncio.run(
        analyze(
            pipeline, {"owner_id": "a", "echo_id": "2026-10-17", "revision": 1}, body=today_body()
        )
    ) == ([], [])


def test_backfilled_echo_cannot_regress_a_later_followup(service, monkeypatch):
    body, old, evidence = fixture(service, monkeypatch)
    with service.store.connect() as db:
        db.execute("UPDATE echo_tracking SET activity_day='2026-10-20'")

    async def unexpected(*args):
        pytest.fail("older report tried to update a newer follow-up")

    pipeline = SimpleNamespace(service=service, json_call=unexpected)
    assert asyncio.run(
        analyze(
            pipeline, {"owner_id": "a", "echo_id": "2026-10-17", "revision": 1}, body=today_body()
        )
    ) == ([], [])
