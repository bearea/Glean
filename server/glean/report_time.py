"""Display-only report time; never a source/event date or model input."""

import json
import math
from datetime import datetime
from zoneinfo import ZoneInfo


def timestamp(value):
    return (
        value
        if type(value) in {int, float} and math.isfinite(value) and 0 <= value <= 253402214400
        else None
    )


def published_time(db, rid, uid, revision):
    if not revision:
        return None
    row = db.execute(
        "SELECT r.created_at,s.source_info FROM meeting_revisions r LEFT JOIN meeting_revision_sources s ON s.recording_id=r.recording_id AND s.owner_id=r.owner_id AND s.revision=r.revision WHERE r.recording_id=? AND r.owner_id=? AND r.revision=?",
        (rid, uid, revision),
    ).fetchone()
    if not row:
        return None
    info = json.loads(row["source_info"]) if row["source_info"] else {}
    explicit = timestamp(info.get("published_at"))
    if explicit is not None:
        return explicit
    # Full source context only existed on real publication paths. Legacy startup
    # backfill and hand-seeded fixtures lack it: do not label migration as generation.
    captured = info.get("recording_context") or {}
    if "created_at" in captured and captured["created_at"] is not None:
        return timestamp(row["created_at"])
    return None


def display_time(context, generated_at=None, revision=None):
    meeting = timestamp(context.get("meeting_at"))
    recorded = timestamp(context.get("recorded_at"))
    generated = timestamp(generated_at)
    zone = context.get("timezone") or "Asia/Shanghai"
    value = meeting if meeting is not None else recorded if recorded is not None else generated
    source = (
        "user_confirmed"
        if meeting is not None
        else "recorded"
        if recorded is not None
        else "report_generated_fallback"
        if generated is not None
        else "unknown"
    )
    return {
        "display_at": value,
        "time_source": source,
        "timezone": zone,
        "confirmed": meeting is not None,
        "is_reference": source == "report_generated_fallback",
        "local_date": datetime.fromtimestamp(value, ZoneInfo(zone)).date().isoformat()
        if value is not None
        else None,
        "report_generated_at": generated,
        "report_revision": revision,
    }
