import json
from dataclasses import replace

import httpx
import pytest

from glean.core.config import Settings
from glean.core.domain import Problem
from glean.core.llm import llm_deltas


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "finish,expected", [("stop", None), ("length", "LLM_INCOMPLETE"), (None, "LLM_INCOMPLETE")]
)
async def test_llm_sse_requires_clean_completion(monkeypatch, finish, expected):
    def transport(request):
        assert str(request.url) == "https://synthetic.invalid/v1/chat/completions"
        body = json.loads(request.content)
        assert body["stream"] is True and body["messages"][-1]["content"] == "synthetic source"
        chunks = [dict(choices=[dict(delta=dict(content="synthetic output"), finish_reason=None)])]
        if finish:
            chunks.append(dict(choices=[dict(delta={}, finish_reason=finish)]))
        stream = "".join("data: " + json.dumps(c) + "\n\n" for c in chunks) + "data: [DONE]\n\n"
        return httpx.Response(200, text=stream, headers={"content-type": "text/event-stream"})

    original = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: original(transport=httpx.MockTransport(transport), **kwargs),
    )
    settings = replace(
        Settings(),
        llm_provider="openai",
        llm_url="https://synthetic.invalid/v1",
        llm_model="fixture",
        llm_key="synthetic-test-key-not-a-credential",
    )
    if expected:
        with pytest.raises(Problem) as e:
            [delta async for delta in llm_deltas(settings, "proofread", "synthetic source")]
        assert e.value.code == expected
    else:
        assert (
            "".join(
                [delta async for delta in llm_deltas(settings, "proofread", "synthetic source")]
            )
            == "synthetic output"
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("cap", [None, 4096])
async def test_request_omits_optional_token_limit_and_preserves_clean_stream(monkeypatch, cap):
    def transport(request):
        body = json.loads(request.content)
        if cap is None:
            assert not ({"max_tokens", "max_completion_tokens", "max_output_tokens"} & body.keys())
        else:
            assert body["max_tokens"] == cap
        return httpx.Response(
            200,
            text="data: "
            + json.dumps({"choices": [{"delta": {"content": "完整正文"}, "finish_reason": "stop"}]})
            + "\n\ndata: [DONE]\n\n",
            headers={"content-type": "text/event-stream"},
        )

    original = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: original(transport=httpx.MockTransport(transport), **kwargs),
    )
    settings = replace(
        Settings(),
        mode="test",
        asr_provider="mock",
        llm_provider="openai",
        llm_url="https://synthetic.invalid/v1",
        llm_model="fixture",
        llm_key="synthetic",
        llm_max_tokens=cap,
    )
    settings.validate()
    assert (
        "".join([part async for part in llm_deltas(settings, "minutes", "合成正文")]) == "完整正文"
    )
