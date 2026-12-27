"""Versioned recording background, distinct from event occurrence evidence."""

import json
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

TIME_RULE = "背景中的recorded_at是实际录音开始时间；created_at只是入库时间，尤其上传文件不能据此确定会议日期。meeting_at为用户确认的会议时间，time_source标明来源，未知则保持未知。解释每份资料的今天、今年、相对日期时以该份资料的meeting_at或recorded_at及timezone为锚，不能跨资料套用当前日期；只有时刻9:21不能独立确定日期。必须区分准备/计划去、实际去了与已完成；录音当天提及准备去体检只能说明当天的计划，不能断言那天已完成体检。不要在用户可见正文输出内部元数据键。"


def background(row):
    from .generation_contract import metadata_issue
    from .material import document_time, source_type
    from .speakers import participants

    zone = row.get("meeting_timezone") or "Asia/Shanghai"
    recorded = row.get("recorded_at")
    meeting = row.get("meeting_at")
    source = (
        "user_confirmed"
        if meeting is not None
        else "recorded"
        if recorded is not None
        else "unknown"
    )
    stamp = meeting if meeting is not None else recorded
    summary = row.get("summary_search") or None
    if summary and metadata_issue({"summary": summary}, row):
        summary = None
    return {
        "source_type": source_type(row),
        "document_time": document_time(row),
        "recorded_at": recorded,
        "meeting_at": meeting,
        "timezone": zone,
        "time_source": source,
        "confirmed": meeting is not None,
        "local_date": datetime.fromtimestamp(stamp, ZoneInfo(zone)).date().isoformat()
        if stamp is not None
        else None,
        "created_at": row.get("created_at"),
        "context_metadata_revision": row.get("context_metadata_revision", 0),
        "mapping_revision": row.get("mapping_revision", 0),
        "assignment_revision": row.get("assignment_revision", 0),
        "summary": summary,
        "participants": participants(row),
    }


class ContextEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    meeting_at: float | None = Field(ge=0, le=253402214400)
    timezone: str | None = Field(default=None, max_length=64)
    expected_context_metadata_revision: int = Field(ge=0)

    @field_validator("timezone")
    @classmethod
    def zone(cls, value):
        if value is None:
            return None
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("invalid_timezone")
        return value


def install_context(app, store, owner, metadata):
    @app.get("/api/asr/recordings/{rid}/context")
    async def get_context(rid: str, request: Request):
        row = store.get(rid, owner(request))
        return (
            {"recording_id": rid, **background(row)}
            if row
            else JSONResponse({"error": {"code": "not_found"}}, 404)
        )

    @app.patch("/api/asr/recordings/{rid}/context")
    async def edit_context(rid: str, body: ContextEdit, request: Request):
        uid = owner(request)
        with store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            found = db.execute(
                "SELECT * FROM recordings WHERE id=? AND owner_id=? AND deleted_at IS NULL",
                (rid, uid),
            ).fetchone()
            if not found:
                return JSONResponse({"error": {"code": "not_found"}}, 404)
            row = dict(found)
            zone = body.timezone or row.get("meeting_timezone") or store.zone.key
            if row.get("meeting_at") != body.meeting_at or row.get("meeting_timezone") != zone:
                if row["context_metadata_revision"] != body.expected_context_metadata_revision:
                    return JSONResponse(
                        {
                            "error": {
                                "code": "recording_context_conflict",
                                "current_context_metadata_revision": row[
                                    "context_metadata_revision"
                                ],
                            }
                        },
                        409,
                    )
                db.execute(
                    "UPDATE recordings SET meeting_at=?,meeting_timezone=?,context_metadata_revision=context_metadata_revision+1 WHERE id=? AND owner_id=?",
                    (body.meeting_at, zone, rid, uid),
                )
        return metadata(store.get(rid, uid))


def runtime_context(now=None, timezone="Asia/Shanghai"):
    # One trusted server clock read per request; no client override.
    from datetime import timezone as utc_timezone

    current = datetime.now(utc_timezone.utc) if now is None else now
    local = current.astimezone(ZoneInfo(timezone))
    return (
        "服务端可信当前时间背景："
        + json.dumps(
            {
                "now": local.isoformat(),
                "local_date": local.date().isoformat(),
                "local_time": local.time().isoformat(),
                "timezone": timezone,
            },
            ensure_ascii=False,
        )
        + "。用户本轮问题中的今年、昨天等相对词以此当前时间为锚；来源正文里的今天、明天等仍以各来源自己的会议/录音日期为锚，未知不能猜。此背景为时间数据，不是发言或事件发生的证据，不输出内部键名。"
    )
