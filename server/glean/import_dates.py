"""Explicit import day (Shanghai 23:00), with immutable receipt-time provenance."""

import re
import time
from datetime import date, datetime
from datetime import time as daytime
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field, field_validator

ZONE = ZoneInfo("Asia/Shanghai")


class ImportDate(BaseModel):
    import_date: str | None = Field(
        default=None,
        description="YYYY-MM-DD in Asia/Shanghai; created_at is set to 23:00 on this day. Omit to retain receipt time.",
    )

    @field_validator("import_date")
    @classmethod
    def valid_day(cls, value):
        if value is None:
            return value
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            raise ValueError("invalid_import_date")
        day = date.fromisoformat(value)
        if day > datetime.now(ZONE).date() or day < date(1970, 1, 1):
            raise ValueError("invalid_import_date")
        return value


def created_at(import_date, received_at):
    if import_date is None:
        return received_at
    return datetime.combine(date.fromisoformat(import_date), daytime(23), ZONE).timestamp()


def install(store):
    with store.connect() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS import_dates(
            recording_id TEXT PRIMARY KEY, owner_id TEXT NOT NULL,
            received_at REAL NOT NULL, import_date TEXT, updated_at REAL NOT NULL)""")


def remember(db, owner, rid, received_at, import_date):
    db.execute(
        """INSERT INTO import_dates VALUES (?,?,?,?,?)
        ON CONFLICT(recording_id) DO UPDATE SET import_date=excluded.import_date,updated_at=excluded.updated_at
        WHERE import_dates.owner_id=excluded.owner_id""",
        (rid, owner, received_at, import_date, time.time()),
    )


def fields(db, owner, rid):
    row = db.execute(
        "SELECT received_at,import_date FROM import_dates WHERE recording_id=? AND owner_id=?",
        (rid, owner),
    ).fetchone()
    return (
        {"import_received_at": row["received_at"], "import_date": row["import_date"]}
        if row
        else {"import_received_at": None, "import_date": None}
    )
