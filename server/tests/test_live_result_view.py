import copy
import json

from glean.result_view import LIVE_V2, NORMALIZED_V1, stream_result


def test_light_live_preserves_text_speakers_and_final_words():
    row = {
        "text": "历史修订也保留",
        "speaker_id": "0",
        "start_ms": 0,
        "end_ms": 900,
        "definite": True,
        "words": [{"text": "历史", "start_ms": 0, "end_ms": 200}] * 20,
    }
    source = {
        "type": "result",
        "text": row["text"] * 740,
        "is_final": False,
        "utterances": [row] * 740,
        "raw_result": {"private": "provider"},
    }
    before = copy.deepcopy(source)
    live = stream_result(source, LIVE_V2)
    assert source == before and live["text"] == source["text"]
    assert all(u["speaker_id"] == "0" and "words" not in u for u in live["utterances"])
    assert len(json.dumps(live)) < len(json.dumps(stream_result(source, NORMALIZED_V1))) * 0.2
    source["is_final"] = True
    assert stream_result(source, LIVE_V2) == stream_result(source, NORMALIZED_V1)
    assert stream_result(source, None) is source
