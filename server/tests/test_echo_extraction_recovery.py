"""Chunk isolation, bounded recovery, private diagnostics and immutable caches."""

import asyncio
import hashlib
import json
import time
from collections import Counter

import pytest
from test_echo_core import doc

from glean.core.domain import Problem
from glean.echo.contracts import local_day
from glean.echo.extraction_recovery import CHUNK_ATTEMPTS, DIAGNOSTIC_CHARACTERS
from glean.echo.pipeline import LeaseLost
from glean.echo.worker import Worker

TEXT = "甲项目接口设计已经确认。\n乙项目联调数据仍待准备。\n丙项目测试已经通过。"


def setup(echo, monkeypatch, text=TEXT):
    def chunks(text):
        offset = 0
        for part in text.splitlines(True):
            yield offset, part
            offset += len(part)

    monkeypatch.setattr("glean.echo.pipeline.chunks", chunks)
    # Close the date for pipeline coverage without relying on the wall clock.
    monkeypatch.setattr("glean.echo.pipeline.local_day", lambda now, zone: "2099-01-01")
    source = doc(echo, text=text)
    return source, local_day(time.time())


def provider_for(broken, calls):
    async def provider(settings, kind, source, *, messages):
        prompt = messages[0]["content"]
        if "独立事实" in prompt:
            calls["review"] += 1
            yield json.dumps({"supported": True, "unsupported_items": []})
            return
        if "每日回响编辑" in prompt:
            calls["write"] += 1
            p = json.loads(source)
            yield json.dumps(
                {
                    "headline": "项目进展",
                    "overview": "",
                    "items": [
                        {"kind": "progress", "text": f["text"], "evidence_refs": f["evidence_refs"]}
                        for f in p["facts"]
                    ],
                },
                ensure_ascii=False,
            )
            return
        calls[source] += 1
        result = broken(source, calls[source], messages)
        yield result if isinstance(result, str) else json.dumps(result, ensure_ascii=False)

    return provider


def good(source):
    return {"facts": [{"quote": source, "kind": "observation"}]}


def run(echo, day, provider, request="first", revision=None):
    result = echo.queue(
        "a", day, {"request_id": request, **({"expected_revision": revision} if revision else {})}
    )
    assert "job_id" in result  # A partial chunk must remain explicitly retryable.
    asyncio.run(Worker(echo, provider).once())
    return echo.detail("a", day)


def diagnostics(echo):
    with echo.store.connect() as db:
        return json.loads(
            db.execute(
                "SELECT checkpoint_json FROM echo_jobs ORDER BY created_at DESC LIMIT 1"
            ).fetchone()[0]
        ).get("extraction_diagnostics", [])


@pytest.mark.parametrize("position", [0, 1, 2])
def test_one_bad_chunk_keeps_other_chunks_and_retries_only_the_gap(echo, monkeypatch, position):
    source, day = setup(echo, monkeypatch)
    parts = TEXT.splitlines(True)
    bad = parts[position]
    calls = Counter()
    provider = provider_for(
        lambda text, n, msg: "{broken-json" if text == bad else good(text), calls
    )
    result = run(echo, day, provider)
    assert result["state"] == "partial" and result["job"]["stage"] == "published_partial"
    coverage = result["coverage"]
    assert coverage["included"] == coverage["eligible"] == coverage["partially_included"] == 1
    assert coverage["failed"] == 0 and coverage["chunks_failed"] == 1
    assert (
        coverage["chunks_processed"] == 2
        and coverage["chunks_total"] == 3
        and not coverage["complete"]
    )
    assert result["job"]["last_error_code"] == "extraction_chunks_failed"
    assert calls[bad] == CHUNK_ATTEMPTS and all(calls[t] == 1 for t in parts if t != bad)
    assert {i["text"] for i in result["body"]["items"]} == set(parts) - {bad}
    assert calls["review"] == 1
    private = diagnostics(echo)
    assert len(private) == CHUNK_ATTEMPTS and private[-1]["outcome"] == "failed"
    assert private[-1]["source_id"] == source["id"] and private[-1]["offset"] == sum(
        map(len, parts[:position])
    )
    assert (
        private[-1]["raw_output"] == "{broken-json"
        and private[-1]["error_code"] == "invalid_extraction_json"
    )
    assert "extraction_diagnostics" not in json.dumps(result)
    with echo.store.connect() as db:
        before = [tuple(r) for r in db.execute("SELECT * FROM echo_extractions ORDER BY chunk_id")]
        rev1 = tuple(db.execute("SELECT * FROM echo_revisions WHERE revision=1").fetchone())
    follow = Counter()
    full = run(echo, day, provider_for(lambda t, n, m: good(t), follow), "retry-gap", 1)
    assert follow[bad] == 1 and all(follow[t] == 0 for t in parts if t != bad)
    assert full["state"] == "ready" and full["coverage"]["complete"]
    assert full["coverage"]["chunks_processed"] == 3 and full["coverage"]["chunks_failed"] == 0
    with echo.store.connect() as db:
        assert tuple(db.execute("SELECT * FROM echo_revisions WHERE revision=1").fetchone()) == rev1
        after = [tuple(r) for r in db.execute("SELECT * FROM echo_extractions ORDER BY chunk_id")]
    assert all(row in after for row in before)


@pytest.mark.parametrize("failure", ["json", "schema", "quote", "timeout", "provider"])
def test_targeted_chunk_repair_records_precise_diagnostics_and_can_complete(
    echo, monkeypatch, failure
):
    setup(echo, monkeypatch)
    calls = Counter()
    bad = TEXT.splitlines(True)[1]

    def broken(text, n, messages):
        if text != bad or n > 1:
            if text == bad:
                assert "上次提取校验失败" in messages[1]["content"]
            return good(text)
        if failure == "json":
            return "{invalid"
        if failure == "schema":
            return {"facts": [{"quote": text, "kind": "wrong_kind"}]}
        if failure == "quote":
            return {"facts": [{"quote": "没有在原文出现的完成结论", "kind": "progress"}]}
        if failure == "timeout":
            raise TimeoutError("must-not-leak-provider-url-or-secret")
        raise Problem("LLM_INCOMPLETE", "private provider response", 502)

    result = run(echo, local_day(time.time()), provider_for(broken, calls))
    assert result["state"] == "ready" and result["coverage"]["complete"]
    assert (
        result["coverage"]["chunks_processed"] == 3 and result["coverage"]["chunks_recovered"] == 1
    )
    assert result["coverage"]["chunks_failed"] == 0 and result["job"]["last_error_code"] is None
    private = diagnostics(echo)
    assert len(private) == 1 and private[0]["outcome"] == "recovered"
    record = private[0]
    assert record["input_sha256"] == hashlib.sha256(bad.encode()).hexdigest()
    if failure in {"schema", "quote"}:
        assert record["issues"][0]["path"] == (
            "facts.0.kind" if failure == "schema" else "facts[0].quote"
        )
        assert record["raw_output"] and "facts" in record["raw_output"]
    assert "must-not-leak" not in json.dumps(
        private
    ) and "private provider response" not in json.dumps(private)


def test_all_chunks_bad_persists_every_failure_without_fake_completion(echo, monkeypatch):
    _, day = setup(echo, monkeypatch)
    calls = Counter()
    result = run(echo, day, provider_for(lambda t, n, m: "{bad", calls))
    assert result["state"] == "failed" and result["body"]["items"] == []
    assert result["coverage"]["chunks_failed"] == 3 and result["coverage"]["failed"] == 1
    assert result["coverage"]["chunks_processed"] == 0 and not result["coverage"]["complete"]
    assert result["job"]["last_error_code"] == "extraction_chunks_failed"
    assert calls["write"] == 0 and len(diagnostics(echo)) == 3 * CHUNK_ATTEMPTS


def test_diagnostic_output_is_bounded_and_hashed(echo, monkeypatch):
    _, day = setup(echo, monkeypatch)
    raw = "x" * (DIAGNOSTIC_CHARACTERS + 10)
    run(echo, day, provider_for(lambda t, n, m: raw, Counter()))
    record = diagnostics(echo)[0]
    assert len(record["raw_output"]) == DIAGNOSTIC_CHARACTERS and record["output_truncated"]
    assert (
        record["output_characters"] == len(raw)
        and record["output_sha256"] == hashlib.sha256(raw.encode()).hexdigest()
    )


@pytest.mark.parametrize("failure", [LeaseLost, asyncio.CancelledError])
def test_lease_loss_and_cancellation_are_never_swallowed(echo, monkeypatch, failure):
    _, day = setup(echo, monkeypatch)
    echo.queue("a", day, {"request_id": "fence"})
    worker = Worker(echo, provider_for(lambda t, n, m: good(t), Counter()))
    job = worker.claim()

    async def failing(*args, **kwargs):
        raise failure()

    monkeypatch.setattr(worker.pipeline, "call", failing)
    with pytest.raises(failure):
        asyncio.run(worker.pipeline.run(job))
    assert diagnostics(echo) == []
    with echo.store.connect() as db:
        assert db.execute("SELECT count(*) FROM echo_revisions").fetchone()[0] == 0


def test_concurrent_source_failures_do_not_overwrite_each_others_diagnostics(echo, monkeypatch):
    _, day = setup(echo, monkeypatch)
    for index in range(2):
        doc(echo, text=f"其他{index}项目范围已确认。\n后续{index}计划仍待准备。")
    calls = Counter()

    async def provider(settings, kind, source, *, messages):
        await asyncio.sleep(0)
        async for part in provider_for(lambda t, n, m: "{bad" if "待准备" in t else good(t), calls)(
            settings, kind, source, messages=messages
        ):
            yield part

    result = run(echo, day, provider)
    assert result["coverage"]["included"] == 3 and result["coverage"]["partially_included"] == 3
    records = diagnostics(echo)
    assert len(records) == 3 * CHUNK_ATTEMPTS and len({r["source_id"] for r in records}) == 3


def test_provider_stream_failure_keeps_partial_output_in_private_diagnostics(echo, monkeypatch):
    _, day = setup(echo, monkeypatch)

    async def interrupted(*args, **kwargs):
        yield '{"facts":['
        raise Problem("LLM_INCOMPLETE", "private-provider-error", 502)

    result = run(echo, day, interrupted)
    assert result["state"] == "failed"
    record = diagnostics(echo)[0]
    assert record["raw_output"] == '{"facts":[' and record["error_code"] == "LLM_INCOMPLETE"
    assert record["error_type"] == "Problem" and "private-provider-error" not in json.dumps(record)


def test_stale_lease_cannot_write_failure_diagnostics(echo, monkeypatch):
    _, day = setup(echo, monkeypatch)

    async def stale(*args, **kwargs):
        with echo.store.connect() as db:
            db.execute("UPDATE echo_jobs SET lease_until=?", (time.time() - 1,))
        yield "{invalid"

    echo.queue("a", day, {"request_id": "stale"})
    worker = Worker(echo, stale)
    job = worker.claim()
    with pytest.raises(LeaseLost):
        asyncio.run(worker.pipeline.run(job))
    assert diagnostics(echo) == []
