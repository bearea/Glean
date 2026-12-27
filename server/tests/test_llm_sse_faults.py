import asyncio
import json
from dataclasses import replace

import httpx
import pytest

from glean.core.config import Settings
from glean.core.domain import Problem
from glean.core.llm import llm_deltas


class Chunks(httpx.AsyncByteStream):
    def __init__(self, parts):
        self.parts = parts
        self.closed = False

    async def __aiter__(self):
        for part in self.parts:
            if isinstance(part, float):
                await asyncio.sleep(part)
            elif isinstance(part, Exception):
                raise part
            else:
                yield part

    async def aclose(self):
        self.closed = True


def data(delta=None, finish=None):
    return (
        "data: "
        + json.dumps(
            dict(choices=[dict(index=0, delta=delta or {}, finish_reason=finish)]),
            ensure_ascii=False,
        )
        + "\n\n"
    ).encode()


DONE = b"data: [DONE]\n\n"


def setup(monkeypatch, parts, **limits):
    stream = Chunks(parts)
    original = httpx.AsyncClient

    def handler(request):
        assert request.url == "https://synthetic.invalid/v1/chat/completions"
        return httpx.Response(200, stream=stream, headers={"Content-Type": "text/event-stream"})

    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kw: original(transport=httpx.MockTransport(handler), **kw)
    )
    settings = replace(
        Settings(),
        llm_provider="openai",
        llm_url="https://synthetic.invalid/v1",
        llm_key="synthetic-test-key",
        llm_model="grok-4.7-build-fast",
        **limits,
    )
    return settings, stream


@pytest.mark.asyncio
async def test_utf8_chunks_comments_reasoning_usage_and_clean_stop(monkeypatch):
    chinese = data(dict(content="校对正文"))
    settings, stream = setup(
        monkeypatch,
        [
            b": heartbeat\r\n\r\n",
            data(
                dict(
                    reasoning_content="never-visible-reasoning",
                    reasoning="never-visible-2",
                    content=None,
                )
            ),
            chinese[:10],
            chinese[10:12],
            chinese[12:],
            data(finish="stop"),
            b'data: {"choices":[],"usage":{"total_tokens":32}}\n\n',
            DONE,
        ],
    )
    assert (
        "".join([c async for c in llm_deltas(settings, "proofread", "synthetic source")])
        == "校对正文"
    )
    assert stream.closed


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "parts,code",
    [
        ([data(dict(content="partial"))], "LLM_INCOMPLETE"),
        (
            [data(dict(content="partial")), httpx.ReadError("synthetic-private-error")],
            "LLM_TRANSPORT_ERROR",
        ),
        ([data(dict(content="partial")), data(finish="length"), DONE], "LLM_INCOMPLETE"),
        ([data(dict(content="partial")), DONE], "LLM_INCOMPLETE"),
        ([data(dict(content="partial")), data(finish="stop")], "LLM_INCOMPLETE"),
        ([b"data: bad json\n\n"], "LLM_PROTOCOL_ERROR"),
        ([b'data: {"error":{"message":"private-provider-body"}}\n\n'], "LLM_PROTOCOL_ERROR"),
        ([data(dict(content="partial")), data(finish="tool_calls"), DONE], "LLM_INCOMPLETE"),
        (
            [data(dict(reasoning_content="hidden-only")), data(finish="stop"), DONE],
            "LLM_INCOMPLETE",
        ),
    ],
)
async def test_incomplete_and_provider_failures_do_not_succeed_or_echo(monkeypatch, parts, code):
    settings, stream = setup(monkeypatch, parts)
    with pytest.raises(Problem) as error:
        [c async for c in llm_deltas(settings, "proofread", "synthetic source")]
    assert error.value.code == code
    assert "private" not in error.value.message and "hidden-only" not in error.value.message
    assert stream.closed


@pytest.mark.asyncio
async def test_role_only_does_not_satisfy_first_effective_deadline(monkeypatch):
    settings, stream = setup(
        monkeypatch,
        [
            data(dict(role="assistant")),
            0.04,
            data(dict(content="too-late")),
            data(finish="stop"),
            DONE,
        ],
        llm_first_response_seconds=0.01,
    )
    with pytest.raises(Problem) as error:
        [c async for c in llm_deltas(settings, "proofread", "synthetic source")]
    assert error.value.code == "LLM_FIRST_RESPONSE_TIMEOUT" and stream.closed


@pytest.mark.asyncio
async def test_hidden_reasoning_is_effective_activity_but_never_returned(monkeypatch):
    settings, stream = setup(
        monkeypatch,
        [
            data(dict(reasoning="hidden-first")),
            0.025,
            data(dict(reasoning_content="hidden-more")),
            0.025,
            data(dict(content="visible-only")),
            data(finish="stop"),
            DONE,
        ],
        llm_first_response_seconds=0.01,
        llm_idle_seconds=0.1,
    )
    assert (
        "".join([c async for c in llm_deltas(settings, "proofread", "synthetic source")])
        == "visible-only"
    )
    assert settings.llm_total_seconds is None and stream.closed


@pytest.mark.asyncio
async def test_timing_metadata_separates_headers_reasoning_visible_and_terminal(monkeypatch):
    from glean.core.llm_metrics import ReportMetrics

    settings, stream = setup(
        monkeypatch,
        [
            data(dict(reasoning="private-reasoning")),
            0.005,
            data(dict(content="private-visible")),
            data(finish="stop"),
            DONE,
        ],
    )
    trace = ReportMetrics("fixture-op", "summary")
    with trace.call("private-source"):
        assert (
            "".join([c async for c in llm_deltas(settings, "minutes", "private-source")])
            == "private-visible"
        )
    call = trace.snapshot("ready", None)["calls"][0]
    assert (
        call["headers_ms"]
        <= call["first_effective_ms"]
        <= call["first_visible_ms"]
        <= call["done_ms"]
    )
    assert call["first_reasoning_ms"] <= call["first_visible_ms"]
    assert call["http_status"] == 200 and call["outcome"] == "completed"
    assert "private-" not in json.dumps(call)


@pytest.mark.asyncio
async def test_first_body_timeout_records_headers_but_no_effective_response(monkeypatch):
    from glean.core.llm_metrics import ReportMetrics

    settings, stream = setup(
        monkeypatch, [data(dict(role="assistant")), 0.04], llm_first_response_seconds=0.01
    )
    trace = ReportMetrics("fixture-op", "summary")
    with pytest.raises(Problem):
        with trace.call("private-source"):
            [c async for c in llm_deltas(settings, "minutes", "private-source")]
    call = trace.calls[0]
    assert "headers_ms" in call and "first_effective_ms" not in call
    assert call["error_code"] == "LLM_FIRST_RESPONSE_TIMEOUT" and call["outcome"] == "failed"


@pytest.mark.asyncio
async def test_comments_do_not_extend_idle_after_effective_response(monkeypatch):
    settings, stream = setup(
        monkeypatch,
        [
            data(dict(content="first")),
            b": heartbeat\n\n",
            0.04,
            data(dict(content="late")),
            data(finish="stop"),
            DONE,
        ],
        llm_idle_seconds=0.01,
    )
    visible = []
    with pytest.raises(Problem) as error:
        async for c in llm_deltas(settings, "proofread", "synthetic source"):
            visible.append(c)
    assert visible == ["first"] and error.value.code == "LLM_IDLE_TIMEOUT" and stream.closed


@pytest.mark.asyncio
async def test_first_http_response_deadline(monkeypatch):
    original = httpx.AsyncClient

    async def handler(request):
        await asyncio.sleep(0.04)
        return httpx.Response(
            200,
            stream=Chunks([data(dict(content="late")), data(finish="stop"), DONE]),
            headers={"content-type": "text/event-stream"},
        )

    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kw: original(transport=httpx.MockTransport(handler), **kw)
    )
    settings = replace(
        Settings(),
        llm_provider="openai",
        llm_url="https://synthetic.invalid/v1",
        llm_key="synthetic-test",
        llm_model="fixture",
        llm_first_response_seconds=0.01,
    )
    with pytest.raises(Problem) as error:
        [c async for c in llm_deltas(settings, "proofread", "synthetic source")]
    assert error.value.code == "LLM_FIRST_RESPONSE_TIMEOUT"


@pytest.mark.asyncio
async def test_total_deadline_and_cancel_close_transport(monkeypatch):
    settings, stream = setup(
        monkeypatch,
        [data(dict(content="first")), 0.04, data(dict(content="late")), DONE],
        llm_total_seconds=0.01,
    )
    with pytest.raises(Problem) as error:
        [c async for c in llm_deltas(settings, "proofread", "synthetic source")]
    assert error.value.code == "LLM_TOTAL_TIMEOUT" and stream.closed


@pytest.mark.asyncio
async def test_large_line_is_bounded(monkeypatch):
    settings, stream = setup(monkeypatch, [b"data: " + b"x" * 200], llm_max_event_bytes=100)
    with pytest.raises(Problem) as error:
        [c async for c in llm_deltas(settings, "proofread", "synthetic source")]
    assert error.value.code == "LLM_EVENT_LIMIT" and stream.closed


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [302, 401, 429, 503])
async def test_http_failure_is_redacted_and_redirect_never_followed(monkeypatch, status):
    seen = []
    original = httpx.AsyncClient

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(
            status,
            text="private-provider-error",
            headers={"location": "https://not-followed.invalid/token"},
        )

    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kw: original(transport=httpx.MockTransport(handler), **kw)
    )
    settings = replace(
        Settings(),
        llm_provider="openai",
        llm_url="https://synthetic.invalid/v1",
        llm_model="fixture",
        llm_key="synthetic-key",
    )
    with pytest.raises(Problem) as error:
        [c async for c in llm_deltas(settings, "proofread", "synthetic source")]
    assert (
        len(seen) == 1
        and error.value.code == "LLM_UNAVAILABLE"
        and "private" not in error.value.message
    )


@pytest.mark.asyncio
async def test_cancelling_consumer_closes_transport(monkeypatch):
    settings, stream = setup(monkeypatch, [data(dict(content="first")), 10.0, DONE])
    received = asyncio.Event()

    async def consume():
        async for delta in llm_deltas(settings, "proofread", "synthetic source"):
            received.set()

    task = asyncio.create_task(consume())
    await asyncio.wait_for(received.wait(), 1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert stream.closed


def test_default_total_deadline_disabled_and_empty_zero_disabled_env(monkeypatch):
    from glean.core.config import Settings

    monkeypatch.setattr("glean.core.environment.load_project_env", lambda: None)
    assert Settings().llm_total_seconds is None
    for value in ["", "0", "disabled", "none"]:
        monkeypatch.setenv("GLEAN_LLM_TOTAL_SECONDS", value)
        assert Settings.from_env().llm_total_seconds is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reason,expected",
    [
        ("stop", "stop"),
        ("length", "length"),
        ("content_filter", "content_filter"),
        ("private-provider-reason", "other"),
        ({"private": "reason"}, "other"),
    ],
)
async def test_terminal_diagnostics_are_bounded_and_redacted(monkeypatch, reason, expected):
    from glean.core.llm_metrics import ReportMetrics

    settings, stream = setup(
        monkeypatch, [data(dict(content="私有正文")), data(finish=reason), DONE]
    )
    trace = ReportMetrics("fixture-terminal", "summary")
    try:
        with trace.call("private-source"):
            [c async for c in llm_deltas(settings, "minutes", "private-source")]
    except Problem:
        assert reason != "stop"
    call = trace.calls[0]
    assert call["finish_reason"] == expected
    assert call["visible_characters"] == 4 and call["visible_bytes"] == 12
    assert call["outcome"] == ("completed" if reason == "stop" else "failed")
    assert "private" not in json.dumps(call) and "私有正文" not in json.dumps(call)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "ending,detail",
    [
        ([], "eof_without_done"),
        ([DONE], "done_without_stop_or_content"),
        ([b"data: {"], "unclosed_sse_frame"),
    ],
)
async def test_incomplete_stage_diagnostics(monkeypatch, ending, detail):
    from glean.core.llm_metrics import ReportMetrics

    settings, stream = setup(monkeypatch, [data(dict(content="partial")), *ending])
    trace = ReportMetrics("fixture-incomplete", "summary")
    with pytest.raises(Problem):
        with trace.call("private-source"):
            [c async for c in llm_deltas(settings, "minutes", "private-source")]
    assert trace.calls[0]["terminal_detail"] == detail
    assert trace.calls[0]["visible_characters"] == 7
