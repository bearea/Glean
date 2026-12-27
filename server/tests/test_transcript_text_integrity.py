"""Synthetic contract checks: raw provider text and identity stay immutable."""

from copy import deepcopy

import pytest

from glean.result_view import NORMALIZED_V1, stream_result
from glean.simple_asr import normalized


@pytest.mark.parametrize(
    "raw",
    [
        {
            "text": "前文后文",
            "utterances": [
                {"text": "前文", "speaker_id": 0},
                {"text": "", "start_time": 8512, "words": []},
                {"text": "后文"},
            ],
        },
        {"text": "只有全文"},
        {"text": "甲 乙", "utterances": [{"text": "甲"}, {"text": "乙", "speaker_id": 0}]},
        {"text": "哈，哈，哈。", "utterances": [{"text": "哈"}, {"text": "哈"}, {"text": "哈。"}]},
        {
            "text": "词尾",
            "utterances": [
                {"start_time": 8512, "words": [{"text": "词"}, {"start_time": 4}, {"text": "尾"}]}
            ],
        },
        {
            "text": "修订新句",
            "utterances": [{"text": "修订新句", "speaker_id": 0, "definite": True}],
        },
    ],
)
def test_normalization_and_public_projection_preserve_fulltext_and_raw(raw):
    before = deepcopy(raw)
    result = normalized(raw)
    payload = {"type": "result", **result, "version": 2, "is_final": True, "raw_result": raw}
    public = stream_result(payload, NORMALIZED_V1)
    assert raw == before
    assert result["text"] == raw["text"] == public["text"]
    assert payload["raw_result"] == before
    assert "raw_result" not in public
    assert public["utterances"] == result["utterances"]
    for source, row in zip(raw.get("utterances", []), result["utterances"]):
        assert row["speaker_id"] == (
            str(source["speaker_id"]) if source.get("speaker_id") is not None else None
        )
        assert row["text"] == source.get("text", "")
