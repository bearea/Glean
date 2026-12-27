import pytest

from glean.captions import MAX_BYTES, parse_captions
from glean.extractive import quotations, terms
from glean.transcription import parse_transcript


@pytest.mark.parametrize(
    "header,timing",
    [
        ("\ufeffWEBVTT\n\nNOTE a comment\n\nfirst\n", "00:01.600 --> 00:02.740 align:start"),
        ("1\n", "00:00:01,600 --> 00:00:02,740"),
    ],
)
def test_cues_preserve_order_language_and_timing(header, timing):
    data = (header + timing + "\nA line\n原文\n\n2\n00:04.000 --> 00:05.015\nEnd").replace(
        "\n", "\r\n"
    )
    first, last = parse_captions(data.encode(), 5000)
    assert first["text"] == "A line\n原文"
    assert first["start_ms"] == 1600 and first["end_ms"] == 2740
    assert first["speaker_id"] is None and first["words"] == []
    assert last["end_ms"] == 5000 and last["id"] == "2"


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"\xff",
        b"WEBVTT\n\n",
        b"no cues",
        b"00:01 --> 00:04\nNo fractions",
        b"00:01.000 --> 00:00.100\nReversed",
        b"00:00.100 --> 00:07.000\nToo long",
        b"00:00.100 --> 00:00.500\nHidden\x00Text",
        b"00:00.100 --> 00:00.500\nNo separator\n00:00.500 --> 00:00.900\nNext",
        b"00:02.000 --> 00:02.500\nA\n\n00:01.000 --> 00:01.500\nB",
    ],
)
def test_invalid_captions_are_never_silently_attached(data):
    with pytest.raises(ValueError):
        parse_captions(data, 5000)


def test_size_limit_before_decoding():
    with pytest.raises(ValueError, match="too_large"):
        parse_captions(b"a" * (MAX_BYTES + 1), 1000)


def test_transcription_without_segments_has_no_invented_seek_point():
    assert parse_transcript({"text": "Hello"}, 5000)["utterances"] == [
        {"text": "Hello", "definite": True}
    ]


def test_search_normalizes_without_changing_quotes():
    assert "offline" in terms("ＯＦＦＬＩＮＥ") and "断网" in terms("火车上断网")
    answer = quotations([{"excerpt": "[S7] is **data**", "source_id": "S1"}])
    assert "[S7]" not in answer and "[S1]" in answer
    assert r"\*\*data\*\*" in answer
