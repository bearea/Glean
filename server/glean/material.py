"""Source identity and display capabilities, independent of ASR provenance."""

import json

TEXT_SOURCES = {"text_paste", "document_import"}
SOURCE_TYPES = TEXT_SOURCES | {"live_recording", "audio_import"}


def result(row):
    value = row.get("latest_result") or {}
    return json.loads(value) if isinstance(value, str) else value


def source_type(row):
    explicit = row.get("source_type")
    if explicit in SOURCE_TYPES:
        return explicit
    if row.get("recorded_at") is not None:
        return "live_recording"
    if result(row).get("final_source") == "file" or row.get("status") in {
        "file_uploaded",
        "file_processing",
        "file_uploading",
    }:
        return "audio_import"
    return "unknown"


def is_text(row):
    return source_type(row) in TEXT_SOURCES


def source_ready(row):
    value = result(row)
    return bool(value.get("is_final")) and (
        not is_text(row)
        or row.get("status") == "completed"
        and row.get("version", 0) > 0
        and value.get("input_kind") == "text"
    )


def document_time(row):
    meeting = row.get("meeting_at")
    recorded = row.get("recorded_at")
    kind = source_type(row)
    imported = kind in {"audio_import", *TEXT_SOURCES}
    stamp = (
        meeting
        if meeting is not None
        else recorded
        if recorded is not None
        else row.get("created_at")
        if imported
        else None
    )
    source = (
        "user_confirmed"
        if meeting is not None
        else "recorded"
        if recorded is not None
        else "imported"
        if imported
        else "unknown"
    )
    return {
        "display_at": stamp,
        "time_source": source,
        "is_event_time": source in {"user_confirmed", "recorded"},
        "timezone": row.get("meeting_timezone") or "Asia/Shanghai",
    }


def fields(row):
    text = is_text(row)
    snapshot = result(row)
    body = (
        row.get("edited_text") if row.get("edited_text") is not None else snapshot.get("text", "")
    )
    return {
        "source_type": source_type(row),
        "text_length": len(body),
        "original_filename": row.get("original_filename"),
        "input_kind": "text" if text else "audio",
        "input_state": "ready" if source_ready(row) else "pending",
        "asr_status": "not_applicable"
        if text
        else "final"
        if snapshot.get("is_final")
        else "pending",
        "document_time": document_time(row),
        "capabilities": {
            "audio_source": not text,
            "audio_playback": not text and bool(row.get("audio_size")),
            "speaker_attribution": not text,
            "timed_transcript": not text
            and any(u.get("start_ms") is not None for u in snapshot.get("utterances", [])),
        },
    }
