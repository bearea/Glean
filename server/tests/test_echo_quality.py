"""Synthetic behavioral checks, separate from real-account model evaluation."""

import asyncio
import json
import time

from test_echo_editorial import recording

from glean.echo.contracts import local_day
from glean.echo.extraction import Fact, validate
from glean.echo.worker import Worker


def test_progress_not_limited_to_completed_verb_and_reported_speech():
    text = "测试员说接口评审通过，联调进入第二阶段。"
    facts = validate(
        [Fact(quote=text, kind="progress", topic="模型接口")],
        text,
        0,
        {
            "source_kind": "document",
            "source_id": "fixture",
            "source_stamp": "v1",
            "revision": 1,
            "date_basis": "unknown",
            "title": "接口联调",
        },
    )
    assert facts[0]["kind"] == "progress"
    assert facts[0]["_evidence"]["source_title"] == "接口联调"


def test_review_failure_rewrites_then_reverifies(editorial_service):
    recording(editorial_service)
    writes = []
    reviews = []

    async def provider(settings, kind, source, *, messages):
        prompt = messages[0]["content"]
        payload = json.loads(source) if "facts" in source or "candidate" in source else None
        if "独立事实" in prompt:
            reviews.append(payload["candidate"]["headline"])
            yield json.dumps(
                {
                    "supported": len(writes) > 1,
                    "unsupported_items": [],
                    "reasons": [] if len(writes) > 1 else ["标题夸大为全部完成"],
                }
            )
            return
        if "每日回响编辑" in prompt:
            writes.append(payload)
            if len(writes) == 2:
                assert "标题夸大" in payload["repair_instruction"]
            yield json.dumps(
                {
                    "headline": "接口已定，预算待核对" if len(writes) > 1 else "全部完成",
                    "overview": "接口方案已确认，预算仍需核对。",
                    "items": [
                        {
                            "kind": "progress",
                            "text": "已确认接口方案。",
                            "evidence_refs": payload["facts"][0]["evidence_refs"],
                        }
                    ],
                },
                ensure_ascii=False,
            )
            return
        assert "合成录音" in messages[1]["content"]
        yield '{"facts":[{"quote":"已确认接口方案。","kind":"progress"}]}'

    eid = local_day(time.time())
    editorial_service.queue("a", eid, {"request_id": "rewrite"})
    asyncio.run(Worker(editorial_service, provider).once())
    result = editorial_service.detail("a", eid)
    assert len(writes) == len(reviews) == 2 and result["body"]["headline"] == "接口已定，预算待核对"


def test_failed_regeneration_preserves_valid_report(editorial_service):
    recording(editorial_service)
    reject = False

    async def provider(settings, kind, source, *, messages):
        prompt = messages[0]["content"]
        if "独立事实" in prompt:
            yield json.dumps({"supported": not reject, "unsupported_items": []})
            return
        if "每日回响编辑" in prompt:
            refs = json.loads(source)["facts"][0]["evidence_refs"]
            yield json.dumps(
                {
                    "headline": "接口已定",
                    "overview": "接口方案已确认。",
                    "items": [
                        {"kind": "progress", "text": "已确认接口方案。", "evidence_refs": refs}
                    ],
                },
                ensure_ascii=False,
            )
            return
        yield '{"facts":[{"quote":"已确认接口方案。","kind":"progress"}]}'

    eid = local_day(time.time())
    editorial_service.queue("a", eid, {"request_id": "first"})
    asyncio.run(Worker(editorial_service, provider).once())
    before = editorial_service.detail("a", eid)
    reject = True
    # A policy change makes a fresh job without changing or invalidating evidence.
    import glean.echo.service as sm

    prior = sm.EDITORIAL_VERSION
    try:
        sm.EDITORIAL_VERSION = "quality-test-rerun"
        editorial_service.queue("a", eid, {"request_id": "second"})
        asyncio.run(Worker(editorial_service, provider).once())
    finally:
        sm.EDITORIAL_VERSION = prior
    after = editorial_service.detail("a", eid)
    assert (
        after["current_revision"] == before["current_revision"] and after["body"] == before["body"]
    )
    assert after["job"]["state"] == "failed"


def test_hidden_extraction_discovery_is_not_tracked_in_report_only_policy(editorial_service):
    recording(editorial_service)
    with editorial_service.store.connect() as db:
        db.execute(
            "INSERT INTO echo_settings(owner_id,tracking_enabled,updated_at) VALUES ('a',1,0)"
        )

    async def provider(settings, kind, source, *, messages):
        prompt = messages[0]["content"]
        if "独立事实" in prompt:
            yield '{"supported":true,"unsupported_items":[]}'
            return
        if "每日回响编辑" in prompt:
            refs = next(
                i["evidence_refs"]
                for i in json.loads(source)["facts"]
                if i["source_classification"] == "progress"
            )
            yield json.dumps(
                {
                    "headline": "接口已定",
                    "overview": "接口方案已确认。",
                    "items": [
                        {"kind": "progress", "text": "已确认接口方案。", "evidence_refs": refs}
                    ],
                },
                ensure_ascii=False,
            )
            return
        yield '{"facts":[{"quote":"已确认接口方案。","kind":"progress"},{"quote":"预算仍待核对。","kind":"follow_up","topic":"接口预算","completion_scope":"预算核对完成"}]}'

    eid = local_day(time.time())
    editorial_service.queue("a", eid, {"request_id": "discover"})
    asyncio.run(Worker(editorial_service, provider).once())
    result = editorial_service.detail("a", eid)
    assert len(result["body"]["items"]) == 1
    from glean.echo.tracking_jobs import TrackingWorker

    assert asyncio.run(TrackingWorker(editorial_service, provider).once())
    with editorial_service.store.connect() as db:
        tracking = db.execute("SELECT * FROM echo_tracking WHERE owner_id='a'").fetchall()
        assert tracking == []  # Not present in the published Echo, so not a tracking input.


def test_source_extraction_parallelism_is_bounded(editorial_service):
    from glean.documents import DocumentService

    for n in range(7):
        DocumentService(editorial_service).write(
            "a",
            {
                "title": f"项目{n}",
                "content": f"项目{n}预算仍待核对。",
                "request_id": f"parallel-{n}",
            },
        )
    active = peak = 0

    async def provider(settings, kind, source, *, messages):
        nonlocal active, peak
        prompt = messages[0]["content"]
        if "独立事实" in prompt:
            yield '{"supported":true,"unsupported_items":[]}'
            return
        if "每日回响编辑" in prompt:
            refs = json.loads(source)["facts"][0]["evidence_refs"]
            yield json.dumps(
                {
                    "headline": "预算待核对",
                    "overview": "项目预算仍需核对。",
                    "items": [
                        {"kind": "follow_up", "text": "项目预算仍待核对。", "evidence_refs": refs}
                    ],
                },
                ensure_ascii=False,
            )
            return
        active += 1
        peak = max(peak, active)
        try:
            await asyncio.sleep(0.01)
            yield json.dumps(
                {"facts": [{"quote": source, "kind": "follow_up"}]}, ensure_ascii=False
            )
        finally:
            active -= 1

    eid = local_day(time.time())
    editorial_service.queue("a", eid, {"request_id": "parallel"})
    asyncio.run(Worker(editorial_service, provider).once())
    assert (
        peak == 3
        and active == 0
        and editorial_service.detail("a", eid)["coverage"]["included"] == 7
    )


def test_focused_repair_cannot_change_a_supported_item(editorial_service):
    recording(editorial_service)
    writes = 0

    async def provider(settings, kind, source, *, messages):
        nonlocal writes
        prompt = messages[0]["content"]
        if "独立事实" in prompt:
            out = json.loads(source)["candidate"]
            assert out["items"][0]["text"] == "已确认接口方案。"
            yield json.dumps(
                {
                    "supported": writes == 2,
                    "unsupported_items": [] if writes == 2 else [1],
                    "reasons": [] if writes == 2 else ["预算仍待核对，不能写完成"],
                }
            )
            return
        if "每日回响编辑" in prompt:
            writes += 1
            p = json.loads(source)
            refs = p["facts"][0]["evidence_refs"]
            if writes == 2:
                assert p["previous_candidate"]["items"][0]["text"] == "已确认接口方案。"
            yield json.dumps(
                {
                    "headline": "方案确认，预算待核对",
                    "overview": "接口方案已确认，预算仍待核对。",
                    "items": [
                        {
                            "kind": "progress",
                            "text": "已确认接口方案。"
                            if writes == 1
                            else "模型试图擅自改为全部上线。",
                            "evidence_refs": refs,
                        },
                        {
                            "kind": "follow_up",
                            "text": "预算已经完成。" if writes == 1 else "预算仍待核对。",
                            "evidence_refs": refs,
                        },
                    ],
                },
                ensure_ascii=False,
            )
            return
        yield '{"facts":[{"quote":"已确认接口方案。","kind":"progress"},{"quote":"预算仍待核对。","kind":"follow_up"}]}'

    eid = local_day(time.time())
    editorial_service.queue("a", eid, {"request_id": "focused-repair"})
    asyncio.run(Worker(editorial_service, provider).once())
    result = editorial_service.detail("a", eid)
    assert writes == 2 and result["body"]["items"][0]["text"] == "已确认接口方案。"


def test_tracking_failure_does_not_discard_a_verified_daily_report(editorial_service, monkeypatch):
    recording(editorial_service)

    async def failed_tracking(*args, **kwargs):
        raise ValueError("invalid_tracking_output")

    monkeypatch.setattr("glean.echo.tracking.analyze", failed_tracking)

    async def provider(settings, kind, source, *, messages):
        prompt = messages[0]["content"]
        if "独立事实" in prompt:
            yield '{"supported":true,"unsupported_items":[]}'
            return
        if "每日回响编辑" in prompt:
            refs = json.loads(source)["facts"][0]["evidence_refs"]
            yield json.dumps(
                {
                    "headline": "接口方案已确认",
                    "overview": "接口方案已确认，预算仍待核对。",
                    "items": [
                        {"kind": "progress", "text": "已确认接口方案。", "evidence_refs": refs}
                    ],
                },
                ensure_ascii=False,
            )
            return
        yield '{"facts":[{"quote":"已确认接口方案。","kind":"progress"}]}'

    eid = local_day(time.time())
    editorial_service.queue("a", eid, {"request_id": "tracking-failure"})
    asyncio.run(Worker(editorial_service, provider).once())
    result = editorial_service.detail("a", eid)
    assert result["job"]["state"] == "succeeded" and result["body"]["items"]
    assert "tracking_analysis_incomplete" not in result["coverage"]["reason_codes"]
