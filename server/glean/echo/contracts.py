"""Canonical hashes, civil-date windows and opaque owner-bound cursors."""

import base64
import hashlib
import json
from datetime import date, datetime, time, timedelta

from fastapi import HTTPException

from ..library_time import LEGACY_ZONE as ZONE

POLICY = "ingestion-v1"


def dump(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(value):
    return hashlib.sha256(dump(value).encode()).hexdigest()


def local_day(timestamp, zone=ZONE):
    return datetime.fromtimestamp(timestamp, zone).date().isoformat()


def day(value):
    try:
        parsed = date.fromisoformat(value)
        if parsed.isoformat() != value:
            raise ValueError()
        return parsed
    except (ValueError, TypeError):
        raise HTTPException(422, "invalid_date")


def window(value, zone=ZONE):
    d = day(value)
    if d == date.max:
        fail("invalid_date", 422)
    start = datetime.combine(d, time(), zone).timestamp()
    end = datetime.combine(d + timedelta(days=1), time(), zone).timestamp()
    if end <= start:
        fail("invalid_date", 422)
    return start, end


def cursor(owner, value):
    return (
        base64.urlsafe_b64encode(dump({"owner": owner, "value": value}).encode())
        .decode()
        .rstrip("=")
    )


def uncursor(owner, value):
    if not value:
        return None
    try:
        obj = json.loads(base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)))
        if obj["owner"] != owner:
            raise ValueError()
        return obj["value"]
    except Exception:
        raise HTTPException(400, "invalid_cursor")


def fail(code, status=409):
    raise HTTPException(status, code)


__all__ = [
    "ZONE",
    "POLICY",
    "dump",
    "digest",
    "local_day",
    "day",
    "window",
    "cursor",
    "uncursor",
    "fail",
    "datetime",
]
