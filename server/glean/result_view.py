"""Socket projections; persisted provider evidence stays untouched."""

NORMALIZED_V1 = "normalized_v1"
LIVE_V2 = "live_v2"


def stream_result(payload, view):
    if view not in {NORMALIZED_V1, LIVE_V2}:
        return payload
    result = {key: value for key, value in payload.items() if key != "raw_result"}
    if view == LIVE_V2 and not payload.get("is_final"):
        result["utterances"] = [
            {key: value for key, value in row.items() if key != "words"}
            for row in payload.get("utterances", [])
        ]
    return result
