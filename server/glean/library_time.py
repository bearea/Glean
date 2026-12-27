"""An installation owns one civil calendar, chosen with its first account."""

from functools import cache
from zoneinfo import ZoneInfo, available_timezones

# v0.1.0 recorded all import days and report windows using this zone.
LEGACY_ZONE = ZoneInfo("Asia/Shanghai")


@cache
def supported_zones():
    # The browser offers IANA regions and UTC. Avoid machine-specific zone files.
    return frozenset(
        name
        for name in available_timezones()
        if "/" in name and not name.startswith(("posix/", "right/", "SystemV/"))
    ) | {"UTC"}


def install_clock(db):
    db.execute(
        "CREATE TABLE IF NOT EXISTS library_clock(id INTEGER PRIMARY KEY CHECK(id=1), timezone TEXT NOT NULL)"
    )
    return read_clock(db)


def read_clock(db):
    # Offline recovery may open an unmodified 0.1.0 database in read-only mode.
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='library_clock'"
    ).fetchone():
        return LEGACY_ZONE
    row = db.execute("SELECT timezone FROM library_clock WHERE id=1").fetchone()
    return ZoneInfo(row[0]) if row else LEGACY_ZONE
