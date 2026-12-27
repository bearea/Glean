import pytest

from glean.core.domain import Problem
from glean.core.doubao_cloud import CloudSession
from tests.test_doubao_cloud import response


def row(text, *, start=8512, end=14542, speaker=None, identity=None):
    return {
        "text": text,
        "start_time": start,
        "end_time": end,
        "speaker_id": speaker,
        "id": identity,
        "definite": not bool(text),
    }


@pytest.mark.asyncio
async def test_missing_metadata_is_not_empty_snapshot_but_explicit_empty_is_authoritative():
    frames = [
        response({"result": {"text": "shown", "utterances": [row("shown")]}}, 1),
        response({"result": {"utterances": [row("")]}}, 2),
        response({"result": {"text": "", "utterances": []}}, 3),
        response({"result": {"text": "new", "utterances": []}}, 4),
        response({"result": {"text": "final", "utterances": []}}, 5, last=True),
    ]

    class WS:
        async def recv(self):
            return frames.pop(0)

    session = CloudSession(WS(), "request", "log", None)
    session.finish_requested = True
    outputs = [item async for item in session.messages()]
    assert [item["text"] for item in outputs] == ["shown", "", "new", "final"]
    assert outputs[-1]["type"] == "final"


@pytest.mark.asyncio
async def test_final_missing_text_stays_incomplete():
    frames = [response({"result": {"text": "draft"}}, 1), response({"result": {}}, 2, last=True)]

    class WS:
        async def recv(self):
            return frames.pop(0)

    session = CloudSession(WS(), "request", "log", None)
    session.finish_requested = True
    outputs = []
    with pytest.raises(Problem, match="ASR_CLOUD_INCOMPLETE"):
        async for item in session.messages():
            outputs.append(item)
    assert [item["text"] for item in outputs] == ["draft"]
    assert not session.completed
