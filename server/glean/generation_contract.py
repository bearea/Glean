"""Validate generated presentation text separately from internal speaker references."""

import re

from .speakers import mapping, transcript, utterances

FIELDS = re.compile(
    r"\b(?:speaker_ids?|speaker_mapping_revision|speaker_mapping|source_version|vendor_speaker_id|local_speaker_id|utterance_id|mapping_revision|assignment_revision|context_metadata_revision|meeting_at|recorded_at|time_source|local_date|recording_context|display_name|original_text|start_ms|end_ms)\b",
    re.I,
)
INTERNAL_IDS = re.compile(r"\b(?:local_[0-9a-f]{32}|utt_[0-9a-f]{32})\b")
MARKERS = re.compile(r"\[\s*speaker_id\s*=\s*[^\]]+\]", re.I)


def human_strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for child in value:
            yield from human_strings(child)
    elif isinstance(value, dict):
        for key, child in value.items():
            if key not in {"speaker_ids", "participants"}:
                yield from human_strings(child)


def metadata_issue(value, row):
    # Literal technical strings genuinely spoken (or explicitly chosen as an alias)
    # remain valid evidence; never remove/replace arbitrary private text.
    spoken = None
    for text in human_strings(value):
        for pattern in (MARKERS, FIELDS, INTERNAL_IDS):
            for match in pattern.finditer(text):
                if spoken is None:
                    parsed = {**row, "latest_result": transcript(row)}
                    spoken = "\n".join(
                        [
                            parsed["latest_result"].get("text", ""),
                            row.get("edited_text") or "",
                            *(u.get("text", "") for u in utterances(parsed)),
                            *mapping(row).values(),
                        ]
                    )
                if match.group() not in spoken:
                    return "internal_metadata_in_output"
    return None


def validate_refs(value, allowed):
    if isinstance(value, list):
        for child in value:
            validate_refs(child, allowed)
    elif isinstance(value, dict):
        if "speaker_ids" in value and any(sid not in allowed for sid in value["speaker_ids"]):
            raise ValueError("invalid_speaker_reference")
        for child in value.values():
            validate_refs(child, allowed)


def omit_empty_refs(value):
    if isinstance(value, list):
        return [omit_empty_refs(v) for v in value]
    if isinstance(value, dict):
        return {k: omit_empty_refs(v) for k, v in value.items() if k != "speaker_ids" or v}
    return value
