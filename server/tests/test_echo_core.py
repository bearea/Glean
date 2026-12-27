import asyncio
import json
import time

import pytest

from glean.account_auth import AccountAuth
from glean.core.config import Settings
from glean.documents import DocumentService
from glean.echo.contracts import local_day, window
from glean.echo.worker import Worker
from glean.simple_asr_store import RecordingStore


async def provider(settings, kind, source, *, messages):
    prompt = messages[0]["content"]
    if "独立事实" in prompt:
        yield json.dumps({"supported": True, "unsupported_items": []})
        return
    if "每日回响编辑" in prompt:
        data = json.loads(source)
        facts = data["facts"]
        yield json.dumps(
            {
                "headline": "确认实施边界",
                "overview": "资料讨论了实施计划与后续确认。",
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
    yield json.dumps({"facts": [{"quote": source, "kind": "progress"}]}, ensure_ascii=False)


def doc(echo, owner="a", text="计划明天完成部署，今天只是确认边界。"):
    d = DocumentService(echo).write(
        owner, {"request_id": str(time.time_ns()), "title": "合成资料", "content": text}
    )
    return d


def test_off_manual_and_pipeline(echo):
    doc(echo)
    today = local_day(time.time())
    assert echo.settings("a")["enabled"] is False
    echo.queue("a", today, {"request_id": "run"})
    assert asyncio.run(Worker(echo, provider).once())
    d = echo.detail("a", today)
    assert d["body"]["items"]
    assert echo.settings("a")["enabled"] is False
    assert d["coverage"]["registered"] == 1
    assert echo.detail("b", today)["body"] is None
    assert echo.queue("a", today, {"request_id": "same"})["unchanged"]


def test_lease_fence(echo):
    doc(echo)
    echo.queue("a", local_day(time.time()), {"request_id": "r"})
    w = Worker(echo, provider)
    first = w.claim()
    assert w.claim() is None
    with echo.store.connect() as db:
        db.execute("UPDATE echo_jobs SET lease_until=?", (time.time() - 1,))
    second = w.claim()
    assert first["lease_token"] != second["lease_token"]
    assert not w.heartbeat(first)
    from glean.echo.pipeline import LeaseLost

    with echo.store.connect() as db:
        with pytest.raises(LeaseLost):
            w.pipeline.fence(db, first)


def test_deleted_document_revokes_body(echo):
    source = doc(echo)
    today = local_day(time.time())
    echo.queue("a", today, {"request_id": "r"})
    asyncio.run(Worker(echo, provider).once())
    d = echo.detail("a", today)
    assert d["body"]
    DocumentService(echo).trash("a", source["id"], {"request_id": "trash"})
    assert echo.detail("a", today)["body"] is None
    DocumentService(echo).trash("a", source["id"], {"request_id": "restore"}, True)
    assert echo.detail("a", today)["body"] is None


def test_historical_daily_usage_no_longer_blocks_generation(echo):
    with echo.store.connect() as db:
        db.execute(
            "INSERT INTO echo_budget VALUES (?,?,?,?)",
            ("a", local_day(time.time()), 999999999, 999999999),
        )
    doc(echo)
    today = local_day(time.time())
    echo.queue("a", today, {"request_id": "r"})
    asyncio.run(Worker(echo, provider).once())
    d = echo.detail("a", today)
    assert d["body"]["items"] and d["coverage"]["budget_deferred"] == 0
    assert not any("budget" in reason for reason in d["coverage"]["reason_codes"])


def test_dates_and_request_id(echo):
    assert window("2026-10-17") == (1792166400.0, 1792252800.0)
    doc(echo)
    from fastapi import HTTPException

    with pytest.raises(HTTPException):
        DocumentService(echo).write(
            "a", {"request_id": "same", "title": "t", "content": "a"}
        ) if False else echo.patch_settings(
            "a", {"request_id": "r", "expected_settings_version": 9, "enabled": True}
        )


def test_feedback(echo):
    doc(echo)
    today = local_day(time.time())
    echo.queue("a", today, {"request_id": "r"})
    asyncio.run(Worker(echo, provider).once())
    d = echo.detail("a", today)
    result = echo.feedback(
        "a",
        today,
        {
            "request_id": "f",
            "expected_revision": 1,
            "item_id": d["body"]["items"][0]["item_id"],
            "action": "correct",
            "corrected_value": "这只是计划。",
        },
    )
    assert result["body"]["items"][0]["text"] == "这只是计划。"


def test_http_key_capability_and_read_only(tmp_path):
    from fastapi.testclient import TestClient

    from glean.account_auth import password_hash
    from glean.simple_asr import create_app

    store = RecordingStore(tmp_path / "api.sqlite3")
    auth = AccountAuth(store)
    auth.bootstrap("alice", password_hash("AlicePass2026"))
    app = create_app(
        Settings(mode="test", upload_dir=tmp_path), store, auth_manager=auth, secure_cookies=False
    )
    with TestClient(app) as c:
        assert (
            c.post(
                "/api/auth/login", json={"username": "alice", "password": "AlicePass2026"}
            ).status_code
            == 200
        )
        old = c.post("/api/account/api-keys", json={"name": "old"}).json()["key"]
        new = c.post(
            "/api/account/api-keys", json={"name": "echo", "permissions": ["echo:read"]}
        ).json()["key"]
        assert (
            c.get(
                "/api/knowledge/v1/echo/days?date=2026-10-17",
                headers={"Authorization": "Bearer " + old},
            ).status_code
            == 200
        )
        assert (
            c.post(
                "/api/echo/yesterday",
                json={"request_id": "old-notallowed"},
                headers={"Authorization": "Bearer " + old},
            ).status_code
            == 403
        )
        h = {"Authorization": "Bearer " + new}
        assert (
            c.get("/api/knowledge/v1/echo/days?date=2026-10-17", headers=h).json()["state"]
            == "disabled"
        )
        assert (
            c.post("/api/echo/yesterday", json={"request_id": "notallowed"}, headers=h).status_code
            == 403
        )
        assert c.get("/api/knowledge/v1/items?scope_id=nope", headers=h).status_code == 403
        assert c.get("/api/knowledge/v1/capabilities", headers=h).json()["permissions"] == [
            "echo:read"
        ]
        assert (
            "/api/knowledge/v1/echo/days"
            in c.get("/api/knowledge/v1/openapi.json", headers=h).json()["paths"]
        )
        with store.connect() as db:
            assert db.execute("SELECT count(*) FROM echo_jobs").fetchone()[0] == 0


def test_settings_version_scope_and_time(echo):
    from fastapi import HTTPException

    result = echo.patch_settings(
        "a",
        {
            "request_id": "settings",
            "expected_settings_version": 1,
            "enabled": True,
            "generate_time": "02:15",
            "auto_late_days": 3,
            "include_suggestions": False,
            "scope": {"source_kinds": ["document"]},
        },
    )
    assert (
        result["auto_late_days"] == 3 and result["generate_time"] == "02:15" and result["enabled"]
    )
    assert result["enabled_from_day"] == local_day(time.time())
    assert (
        echo.patch_settings(
            "a",
            {
                "request_id": "settings",
                "expected_settings_version": 1,
                "enabled": True,
                "generate_time": "02:15",
                "auto_late_days": 3,
                "include_suggestions": False,
                "scope": {"source_kinds": ["document"]},
            },
        )
        == result
    )
    with pytest.raises(HTTPException):
        echo.patch_settings(
            "a", {"request_id": "timezone", "expected_settings_version": 2, "timezone": "UTC"}
        )


def test_high_risk_extractive_context():
    from glean.echo.extraction import Fact, validate

    binding = {
        "source_kind": "document",
        "source_id": "d",
        "source_stamp": "s",
        "revision": 1,
        "date_basis": "unknown",
    }
    # A quote extracted from a conditional is never promoted as accomplishment.
    text = "如果明天已完成部署，就会通知。"
    facts = validate([Fact(quote="已完成部署", kind="progress")], text, 0, binding)
    assert facts[0]["kind"] != "progress"


def test_ten_documents_writer_normal_path(echo):
    for index in range(10):
        doc(echo, text=f"第{index}个合成项目讨论确认了测试范围，计划明天再补充结果，尚未上线。")
    today = local_day(time.time())
    echo.queue("a", today, {"request_id": "many"})
    asyncio.run(Worker(echo, provider).once())
    d = echo.detail("a", today)
    assert d["coverage"]["included"] == 10
    assert "synthesis_validation_failed" not in d["coverage"]["reason_codes"]
    assert d["body"]["headline"] == "确认实施边界"


def test_writer_keeps_independent_source_context_and_rejects_cross_context(echo):
    doc(echo, text="设计讨论已经确认了接口边界，准备实际开发。")
    doc(echo, text="这是课程示例，如果已完成部署只是条件假设。")
    called = []

    async def cross_context(settings, kind, source, *, messages):
        prompt = messages[0]["content"]
        if "独立事实" in prompt:
            payload = json.loads(source)
            groups = {(r["source_kind"], r["source_id"]) for r in payload["original_contexts"]}
            assert len(groups) == 2
            yield json.dumps({"supported": False, "unsupported_items": [0]})
            return
        if "每日回响编辑" in prompt:
            payload = json.loads(source)
            facts = payload["facts"]
            groups = [i["source_groups"][0] for i in facts]
            assert len({i["source_id"] for i in groups}) == 2
            assert all("date_basis" in i and i["source_kind"] == "document" for i in groups)
            called.append("writer")
            yield json.dumps(
                {
                    "headline": "全部都是课程示例",
                    "overview": "整份内容都是课程讲解。",
                    "items": [
                        {
                            "kind": "follow_up",
                            "text": "设计讨论只是课程示例。",
                            "evidence_refs": [r for i in facts for r in i["evidence_refs"]],
                        }
                    ],
                },
                ensure_ascii=False,
            )
            return
        yield json.dumps({"facts": [{"quote": source, "kind": "observation"}]}, ensure_ascii=False)

    today = local_day(time.time())
    echo.queue("a", today, {"request_id": "cross-context"})
    asyncio.run(Worker(echo, cross_context).once())
    result = echo.detail("a", today)
    assert called == ["writer", "writer", "writer"]
    assert "synthesis_validation_failed" in result["coverage"]["reason_codes"]
    assert result["body"]["headline"] != "全部都是课程示例"
    assert (
        result["body"]["items"] == []
    )  # Failed synthesis never dumps unchecked extractive records.


def test_judge_merges_overlapping_original_contexts(echo):
    from glean.echo.extraction import Fact, validate

    original = "甲项目已确认了设计边界。乙项目仍在准备后续测试。" + "共同讨论细节。" * 30
    source = doc(echo, text=original)
    with echo.store.connect() as db:
        binding = echo.sources.bind(db, "a", "document", source["id"])["binding"]
    facts = validate(
        [
            Fact(quote="甲项目已确认了设计边界。", kind="observation"),
            Fact(quote="乙项目仍在准备后续测试。", kind="observation"),
        ],
        original,
        0,
        binding,
    )
    items = []
    evidence = {}
    for fact in facts:
        ref = fact.pop("_evidence")
        evidence[ref["ref_id"]] = ref
        items.append(fact)
    inspected = []

    async def provider(settings, kind, source, *, messages):
        data = json.loads(source)
        if "独立事实" in messages[0]["content"]:
            contexts = data["original_contexts"]
            assert len(contexts) == 1
            intervals = contexts[0]["intervals"]
            assert len(intervals) == 1
            assert len(contexts[0]["refs"]) == 2 and intervals[0]["original_text"] == original
            assert "original_evidence" not in data and "ref_ids" not in intervals[0]
            assert all(
                isinstance(offsets, list) and len(offsets) == 2
                for offsets in contexts[0]["refs"].values()
            )
            inspected.append(True)
            yield json.dumps({"supported": True, "unsupported_items": []})
            return
        yield json.dumps(
            {
                "headline": "讨论边界",
                "overview": "两项目分别讨论设计与测试。",
                "items": [
                    {
                        "kind": "follow_up",
                        "text": "甲项目设计边界已确认，乙项目仍待测试。",
                        "evidence_refs": list(evidence),
                    }
                ],
            },
            ensure_ascii=False,
        )

    today = local_day(time.time())
    echo.queue("a", today, {"request_id": "merge-context"})
    worker = Worker(echo, provider)
    job = worker.claim()
    result = asyncio.run(
        worker.pipeline.synthesize(job, today, items, evidence, echo.settings("a"))
    )
    assert result["headline"] == "讨论边界" and inspected == [True]


def test_long_judge_context_is_sent_without_echo_input_quota(echo):
    doc(echo, text="".join(chr(0x4E00 + i) for i in range(12000)))
    phases = []

    async def provider(settings, kind, source, *, messages):
        prompt = messages[0]["content"]
        if "独立事实" in prompt:
            phases.append("verify")
            assert len(source.encode()) > 12000
            yield json.dumps({"supported": True, "unsupported_items": []})
            return
        if "每日回响编辑" in prompt:
            phases.append("writer")
            facts = json.loads(source)["facts"]
            yield json.dumps(
                {
                    "headline": "分段合成回顾",
                    "overview": "多段资料的合成内容。",
                    "items": [
                        {
                            "kind": "follow_up",
                            "text": "资料包含多个独立片段。",
                            "evidence_refs": [r for f in facts for r in f["evidence_refs"]],
                        }
                    ],
                },
                ensure_ascii=False,
            )
            return
        phases.append("extract")
        yield json.dumps(
            {"facts": [{"quote": source[500:800], "kind": "observation"}]}, ensure_ascii=False
        )

    today = local_day(time.time())
    echo.queue("a", today, {"request_id": "long-contexts"})
    asyncio.run(Worker(echo, provider).once())
    result = echo.detail("a", today)
    assert "writer" in phases
    assert (
        "verify" in phases
        and "synthesis_validation_failed" not in result["coverage"]["reason_codes"]
    )
    assert result["body"]["headline"] == "分段合成回顾"


def test_ten_extraction_facts_validate_then_select_six_without_losing_source_coverage(echo):
    sentences = [f"第{index}项讨论确定了不同的接口方案。" for index in range(10)]
    doc(echo, text="".join(sentences))

    async def provider(settings, kind, source, *, messages):
        if "每日回响编辑" in messages[0]["content"]:
            raise ValueError("deliberate_writer_unavailable")
        yield json.dumps(
            {"facts": [{"quote": s, "kind": "observation"} for s in sentences]}, ensure_ascii=False
        )

    today = local_day(time.time())
    echo.queue("a", today, {"request_id": "ten-facts"})
    asyncio.run(Worker(echo, provider).once())
    result = echo.detail("a", today)
    assert result["coverage"]["included"] == 1 and result["coverage"]["failed"] == 0
    assert (
        result["coverage"]["selection_limited_sources"] == 1
        and "facts_selection_limited" in result["coverage"]["reason_codes"]
    )
    assert (
        result["body"]["items"] == []
    )  # Extraction stays cached, but is not a finished daily report.
    with echo.store.connect() as db:
        row = db.execute("SELECT facts_json,coverage_json FROM echo_extractions").fetchone()
        assert len(json.loads(row["facts_json"])) == 6
        assert json.loads(row["coverage_json"])["facts_received"] == 10


def test_extraction_schema_quote_and_physical_limits_remain_strict(echo):
    from pydantic import ValidationError

    from glean.echo.extraction import Fact, parse, validate

    with pytest.raises(ValidationError):
        parse(
            json.dumps(
                {"facts": [{"quote": "合法正文", "kind": "observation", "unexpected": True}]}
            )
        )
    with pytest.raises(ValidationError):
        parse(json.dumps({"facts": [{"quote": "合法正文", "kind": "observation"}] * 25}))
    with pytest.raises(ValidationError):
        parse(json.dumps({"facts": [{"quote": "合法正文", "kind": "unsupported"}]}))
    with pytest.raises(ValueError):
        validate([Fact(quote="不存在的引用", kind="observation")], "原始正文", 0, {})
    doc(echo, text="原始正文需要完整读取。")

    async def oversized(*args, **kwargs):
        yield "x" * 4801

    today = local_day(time.time())
    echo.queue("a", today, {"request_id": "oversize"})
    asyncio.run(Worker(echo, oversized).once())
    result = echo.detail("a", today)
    assert result["coverage"]["failed"] == 1 and result["coverage"]["included"] == 0
    with echo.store.connect() as db:
        assert db.execute("SELECT count(*) FROM echo_extractions").fetchone()[0] == 0


def test_synthesis_uses_provider_settings_and_persistent_stages(echo):
    from glean.echo.extraction import Fact, validate

    source = doc(echo, text="讨论已经确认了设计范围。")
    with echo.store.connect() as db:
        binding = echo.sources.bind(db, "a", "document", source["id"])["binding"]
    items = validate(
        [Fact(quote="讨论已经确认了设计范围。", kind="observation")],
        "讨论已经确认了设计范围。",
        0,
        binding,
    )
    evidence = {}
    for item in items:
        ref = item.pop("_evidence")
        evidence[ref["ref_id"]] = ref
    stages = []
    caps = []

    async def provider(settings, kind, source, *, messages):
        with echo.store.connect() as db:
            stages.append(db.execute("SELECT stage FROM echo_jobs").fetchone()[0])
        caps.append(settings.llm_max_tokens)
        if "独立事实" in messages[0]["content"]:
            yield json.dumps({"supported": True, "unsupported_items": []})
            return
        yield json.dumps(
            {
                "headline": "设计范围已确认",
                "overview": "讨论确定设计范围。",
                "items": [
                    {
                        "kind": "follow_up",
                        "text": "讨论已经确认了设计范围。",
                        "evidence_refs": list(evidence),
                    }
                ],
            },
            ensure_ascii=False,
        )

    today = local_day(time.time())
    echo.queue("a", today, {"request_id": "deadline"})
    worker = Worker(echo, provider)
    job = worker.claim()
    asyncio.run(worker.pipeline.synthesize(job, today, items, evidence, echo.settings("a")))
    assert stages == ["write", "verify"] and caps == [echo.config.llm_max_tokens] * 2
    assert worker.heartbeat(job)  # Synthesis remains fenced with normal renewable lease.


def test_provider_timeout_remains_visible_without_fake_raw_report(echo):
    doc(echo, text="讨论已经确认了设计范围。")
    calls = []

    async def timed(settings, kind, source, *, messages):
        if "每日回响编辑" in messages[0]["content"]:
            raise TimeoutError()
        calls.append("extract")
        yield json.dumps(
            {"facts": [{"quote": "讨论已经确认了设计范围。", "kind": "observation"}]},
            ensure_ascii=False,
        )

    today = local_day(time.time())
    echo.queue("a", today, {"request_id": "timeout"})
    asyncio.run(Worker(echo, timed).once())
    result = echo.detail("a", today)
    assert (
        calls == ["extract"] and "synthesis_validation_failed" in result["coverage"]["reason_codes"]
    )
    assert result["body"]["items"] == []


def test_compact_judge_28_refs_five_sources_fits_cap_without_weakening_rejection(echo):
    from pathlib import Path

    from glean.echo.extraction import Fact, validate

    fixture = json.loads(
        (Path(__file__).parent / "fixtures/echo_quality_contexts.json").read_text()
    )
    evidence = {}
    items = []
    for index, d in enumerate(fixture):
        saved = doc(echo, text=d["content"])
        with echo.store.connect() as db:
            binding = echo.sources.bind(db, "a", "document", saved["id"])["binding"]
        # Same five source/28 reference shape as the real synthetic quality corpus.
        paragraphs = d["content"].split("\n\n")[: (4 if index == 4 else 6)]
        facts = validate(
            [Fact(quote=p, kind="observation") for p in paragraphs], d["content"], 0, binding
        )
        for fact in facts:
            ref = fact.pop("_evidence")
            evidence[ref["ref_id"]] = ref
            items.append(fact)
    assert len(evidence) == 28
    observed = []

    async def provider(settings, kind, source, *, messages):
        data = json.loads(source)
        if "独立事实" in messages[0]["content"]:
            size = len(source.encode()) + len(messages[0]["content"].encode()) + 128
            assert size <= 12000
            groups = data["original_contexts"]
            assert len(groups) == 5
            assert sum(len(g["refs"]) for g in groups) == 28
            assert "original_evidence" not in data
            for group in groups:
                current = next(
                    d["content"]
                    for d in fixture
                    if any(i["original_text"] in d["content"] for i in group["intervals"])
                )
                for interval in group["intervals"]:
                    assert (
                        interval["original_text"]
                        == current[interval["offset_start"] : interval["offset_end"]]
                    )
                    assert "ref_ids" not in interval
                for rid, (start, end) in group["refs"].items():
                    assert current[start:end] == evidence[rid]["excerpt"]
            assert "不表示采购已获批" in source
            if not observed:
                assert "未获批" in data["candidate"]["items"][0]["text"]
            else:
                assert all("未获批" not in item["text"] for item in data["candidate"]["items"])
            observed.append(size)
            yield json.dumps(
                {"supported": False, "unsupported_items": [0] if len(observed) == 1 else []}
            )
            return
        refs = list(evidence)
        yield json.dumps(
            {
                "headline": "待核查的合成草稿",
                "overview": "五份独立来源的事实，仍须逐项原文核查。",
                "items": [
                    {
                        "kind": "follow_up",
                        "text": "未获批。"
                        if i == 0 and not observed
                        else "合成草稿条目，待严格原文支持核查。",
                        "evidence_refs": refs[i::6],
                    }
                    for i in range(6)
                ],
            },
            ensure_ascii=False,
        )

    today = local_day(time.time())
    echo.queue("a", today, {"request_id": "compact-28"})
    worker = Worker(echo, provider)
    job = worker.claim()
    with pytest.raises(ValueError, match="unsupported_synthesis"):
        asyncio.run(worker.pipeline.synthesize(job, today, items, evidence, echo.settings("a")))
    assert len(observed) == 3  # Two focused repairs never bypass rejection.


@pytest.mark.parametrize("reject_remainder", [False, True])
def test_failed_item_does_not_discard_verified_remainder(echo, reject_remainder):
    doc(echo, text="甲项目已确认接口边界。乙项目仍在准备测试数据。")

    async def mixed(settings, kind, source, *, messages):
        data = (
            json.loads(source)
            if "独立事实" in messages[0]["content"] or "每日回响编辑" in messages[0]["content"]
            else {}
        )
        if "独立事实" in messages[0]["content"]:
            candidate = data["candidate"]
            if len(candidate["items"]) == 2:
                yield json.dumps(
                    {
                        "supported": False,
                        "unsupported_items": [1],
                        "reasons": ["第二项缺少原文支持"],
                    }
                )
            else:
                yield json.dumps(
                    {
                        "supported": not reject_remainder,
                        "unsupported_items": [0] if reject_remainder else [],
                    }
                )
        elif "每日回响编辑" in messages[0]["content"]:
            refs = data["facts"][0]["evidence_refs"]
            yield json.dumps(
                {
                    "headline": "项目回顾",
                    "overview": "项目讨论。",
                    "items": [
                        {
                            "kind": "follow_up",
                            "text": "甲项目已确认接口边界。",
                            "evidence_refs": refs,
                        },
                        {"kind": "follow_up", "text": "乙项目已上线。", "evidence_refs": refs},
                    ],
                }
            )
        else:
            yield json.dumps({"facts": [{"quote": source, "kind": "observation"}]})

    day = local_day(time.time())
    echo.queue("a", day, {"request_id": "salvage"})
    asyncio.run(Worker(echo, mixed).once())
    result = echo.detail("a", day)
    if reject_remainder:
        assert result["state"] == "failed" and result["job"]["state"] == "failed"
        assert result["job"]["last_error_code"] == "unsupported_synthesis"
        assert result["body"]["items"] == []
    else:
        assert result["state"] == "partial"
        assert len(result["body"]["items"]) == 1
        assert result["body"]["items"][0]["text"] == "甲项目已确认接口边界。"
        assert result["coverage"]["synthesis_items_omitted"] == 1
        assert result["job"]["stage"] == "published_partial"
        assert (
            echo.queue("a", day, {"request_id": "retry-omitted"}, manual=True)["state"] == "queued"
        )
        assert result["job"]["progress"] == {
            "outcome": "partial",
            "items_published": 1,
            "items_omitted": 1,
            "items_removed_by_review": 1,
        }


def test_system_echo_messages_follow_the_output_language(echo):
    from dataclasses import replace

    doc(echo, text="okay")
    today = local_day(time.time())
    echo.config = replace(echo.config, output_language="en")
    echo.queue("a", today, {"request_id": "en"})
    assert asyncio.run(Worker(echo, provider).once())
    result = echo.detail("a", today)
    assert result["body"]["headline"] == "No highlights yet"
    assert "no significant updates" in result["body"]["overview"]
    assert result["coverage"]["verification"].startswith("Available passages")
    echo.config = replace(echo.config, output_language="zh")
    # An existing revision remains unchanged. The next explicit refresh uses Chinese.
    assert echo.detail("a", today)["body"] == result["body"]
    assert echo.queue("a", today, {"request_id": "zh"})["state"] == "queued"
    assert asyncio.run(Worker(echo, provider).once())
    assert echo.detail("a", today)["body"]["headline"] == "留住线索，等待更清楚的回应"
