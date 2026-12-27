"""Recording-local user aliases. Raw diarization, transcript and timestamps are immutable."""

import asyncio
import hashlib
import json
import re
import unicodedata
import uuid
from typing import Literal

from fastapi import Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


def mapping(row):
    value = row.get("speaker_mapping", "{}") if row else "{}"
    return json.loads(value) if isinstance(value, str) else value


def transcript(row):
    value = row.get("latest_result") or {}
    return json.loads(value) if isinstance(value, str) else value


def speaker_id(utterance):
    value = utterance.get("speaker_id")
    extra = utterance.get("additions") or {}
    if isinstance(extra, str):
        try:
            extra = json.loads(extra)
        except ValueError:
            extra = {}
    if value is None and isinstance(extra, dict):
        value = extra.get("speaker_id", extra.get("speaker"))
    return str(value) if type(value) in {str, int} else None


def utterances(row):
    source = transcript(row)
    return source.get("utterances") or (source.get("raw_result") or {}).get("utterances") or []


def extra(row, key):
    value = row.get(key)
    if value is None or value == "":
        return {}
    return json.loads(value) if isinstance(value, str) else value


def identity_ids(row):
    return list(
        dict.fromkeys(
            [sid for u in utterances(row) if (sid := speaker_id(u)) is not None]
            + list(extra(row, "local_speakers"))
        )
    )


def display(row, sid, participant=False):
    if sid is None:
        return "说话人未提供"
    return mapping(row).get(
        sid,
        extra(row, "local_speakers")
        .get(sid, {})
        .get("default_name", sid if participant else "说话人" + sid),
    )


def projected_utterances(row):
    source = transcript(row)
    overrides = extra(row, "utterance_assignments")
    out = []
    row = {
        **row,
        "latest_result": source,
        "speaker_mapping": mapping(row),
        "local_speakers": extra(row, "local_speakers"),
    }
    for i, u in enumerate(utterances(row)):
        key = (
            "utt_"
            + hashlib.sha256(
                json.dumps(
                    [row["id"], source.get("version", row.get("version", 0)), i, u.get("id")],
                    ensure_ascii=False,
                ).encode()
            ).hexdigest()[:32]
        )
        vendor = speaker_id(u)
        effective = overrides.get(key, vendor)
        out.append(
            {
                "utterance_id": key,
                "utterance_index": i,
                "vendor_speaker_id": vendor,
                "vendor_display_name": display(row, vendor) if vendor is not None else None,
                "can_restore_original": vendor is not None,
                "speaker_id": effective,
                "display_name": display(row, effective),
                "start_ms": u.get("start_ms", u.get("start_time")),
                "end_ms": u.get("end_ms", u.get("end_time")),
                "text": u.get("text", ""),
            }
        )
    return out


def active_ids(row):
    return list(
        dict.fromkeys(
            u["speaker_id"]
            for u in projected_utterances(row)
            if u["text"].strip() and u["speaker_id"] is not None
        )
    )


def active_mapping(row):
    aliases = mapping(row)
    local = extra(row, "local_speakers")
    if not aliases and not local:
        return {}
    return {sid: display(row, sid) for sid in active_ids(row) if sid in aliases or sid in local}


def participants(row):
    from .material import is_text

    if is_text(row):
        return []
    return [{"speaker_id": sid, "display_name": display(row, sid, True)} for sid in active_ids(row)]


def render_summary(row, blocks, attribution_stale=False):
    return [
        dict(
            block,
            speakers=[]
            if attribution_stale
            else [
                {"speaker_id": sid, "display_name": display(row, sid, True)}
                for sid in block["speaker_ids"]
            ],
            **({"attribution_stale": True} if attribution_stale else {}),
        )
        for block in blocks
    ]


def fields(row, outputs=None):
    aliases = mapping(row)
    known = identity_ids(row)
    revision = row.get("mapping_revision", 0)
    actual = projected_utterances(row)
    context_stale = bool(
        outputs
        and outputs.get("minutes")
        and outputs.get("summary_context_metadata_revision", 0)
        != row.get("context_metadata_revision", 0)
    )
    stale = (
        bool(
            outputs
            and outputs.get("minutes")
            and outputs.get("summary_speaker_mapping_revision", 0) != revision
        )
        or context_stale
    )
    quality = bool(outputs and outputs.get("summary_quality_issue"))
    canonical = (outputs or {}).get("ai_products", {}).get("minutes_map")
    if canonical and canonical["has_published"]:
        stale = bool(canonical["stale_reasons"])
        context_stale = "context_metadata_revision_changed" in canonical["stale_reasons"]
    draft_stale = bool(canonical and "edited_text_revision_changed" in canonical["stale_reasons"])
    return {
        "speaker_mapping": aliases,
        "mapping_revision": revision,
        "assignment_revision": row.get("assignment_revision", 0),
        "speakers": [
            {
                "speaker_id": sid,
                "display_name": display(row, sid),
                "custom_name": aliases.get(sid),
                "default_display_name": None
                if sid in extra(row, "local_speakers")
                else "说话人" + sid,
                "can_restore_original": sid not in extra(row, "local_speakers"),
                "vendor_speaker_id": None if sid in extra(row, "local_speakers") else sid,
                "utterance_count": sum(
                    u["speaker_id"] == sid and bool(u["text"].strip()) for u in actual
                ),
            }
            for sid in known
        ],
        "participants": [
            {"speaker_id": sid, "display_name": display(row, sid, True)}
            for sid in dict.fromkeys(
                u["speaker_id"] for u in actual if u["text"].strip() and u["speaker_id"] is not None
            )
        ],
        "minutes_regeneration_required_for_body": stale,
        "minutes_update_required": stale or quality,
        "minutes_update_reason": "transcript_edited"
        if draft_stale
        else "recording_context_changed"
        if context_stale
        else "speaker_information_changed"
        if stale
        else "minutes_quality_issue"
        if quality
        else None,
    }


def generation_source(row, *, compact=False):
    from .recording_context import background

    source = transcript(row)
    items = [
        {k: v for k, v in u.items() if k not in {"vendor_display_name", "can_restore_original"}}
        for u in projected_utterances(row)
        if u["text"].strip()
    ]
    preferred = row.get("edited_text")
    if source.get("rich_document"):
        from .rich_imports import generation_text

        source = dict(source, text=generation_text(source["rich_document"]))
    if compact:
        result = {
            "report_source_version": "compact-v1",
            "recording_context": background(row),
            "speaker_mapping": active_mapping(row),
        }
        if preferred is not None:
            # Edited text is authoritative; stale ASR facts must not compete with it.
            result["edited_text"] = preferred
        else:
            original = source.get("text", "")
            cursor = 0
            segments = []
            for item in items:
                position = original.find(item["text"], cursor)
                if position < 0:
                    continue  # Never guess attribution for nonmatching text.
                if position > cursor:
                    segments.append({"speaker_id": None, "text": original[cursor:position]})
                segments.append({"speaker_id": item["speaker_id"], "text": item["text"]})
                cursor = position + len(item["text"])
            if cursor < len(original):
                segments.append({"speaker_id": None, "text": original[cursor:]})
            if segments:
                result["utterances"] = segments
            else:
                result["original_text"] = original
        return json.dumps(result, ensure_ascii=False, separators=(",", ":"))
    result = {
        "recording_context": background(row),
        "original_text": source.get("text", ""),
        "speaker_mapping_revision": row.get("mapping_revision", 0),
        "assignment_revision": row.get("assignment_revision", 0),
        "speaker_mapping": active_mapping(row),
        "utterances": items,
    }
    if preferred is not None:
        result["edited_text"] = preferred
    return json.dumps(result, ensure_ascii=False)


class SpeakerName(BaseModel):
    model_config = ConfigDict(extra="forbid")
    display_name: str | None = Field(max_length=32)
    expected_mapping_revision: int | None = Field(default=None, ge=0)

    @field_validator("display_name", mode="before")
    @classmethod
    def name(cls, value):
        if value is None or not isinstance(value, str):
            return value
        value = unicodedata.normalize("NFC", value.strip())
        if any(unicodedata.category(ch).startswith("C") or ch in "<>" for ch in value):
            raise ValueError("invalid_speaker_name")
        return value or None


class UtteranceAssignment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    speaker_id: str | None = Field(default=None, max_length=64)
    new_display_name: str | None = Field(default=None, max_length=32)
    client_change_id: str | None = Field(default=None, max_length=128)
    expected_mapping_revision: int = Field(ge=0)

    @field_validator("new_display_name", mode="before")
    @classmethod
    def normalize_name(cls, value):
        return SpeakerName(display_name=value).display_name

    @model_validator(mode="after")
    def target(self):
        if self.new_display_name is not None:
            self.new_display_name = SpeakerName(display_name=self.new_display_name).display_name
            if (
                not self.new_display_name
                or "speaker_id" in self.model_fields_set
                or not self.client_change_id
                or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", self.client_change_id)
            ):
                raise ValueError("invalid_new_identity")
        elif "speaker_id" not in self.model_fields_set:
            raise ValueError("missing_assignment_target")
        return self


class GroupAssignment(SpeakerName):
    display_name: str | None = Field(default=None, max_length=32)
    speaker_id: str | None = Field(default=None, max_length=64)
    restore: Literal[True] | None = None
    expected_mapping_revision: int = Field(ge=0)

    @model_validator(mode="after")
    def required_target(self):
        if len(self.model_fields_set.intersection({"display_name", "speaker_id", "restore"})) != 1:
            raise ValueError("one_speaker_target_required")
        if not self.display_name and not self.speaker_id and self.restore is not True:
            raise ValueError("speaker_target_required")
        return self


def matching_names(row, name):
    return [
        sid
        for sid in identity_ids(row)
        if unicodedata.normalize("NFC", display(row, sid).strip()) == name
    ]


def install_speakers(app, store, owner, engine):
    def public(row):
        current = {}
        snapshot = engine.fields(row["id"], record_snapshot=current)
        if not current:
            return JSONResponse({"error": {"code": "not_found"}}, 404)
        row = current
        return {
            "recording_id": row["id"],
            **fields(row, snapshot),
            "ai_state_revision": snapshot.get("ai_state_revision", 0),
            "ai_products": snapshot.get("ai_products", {}),
            "ai_update": snapshot.get("ai_update"),
            "utterances": projected_utterances(row),
        }

    def error(code, status, **extra):
        return JSONResponse({"error": {"code": code, **extra}}, status)

    @app.get("/api/asr/recordings/{rid}/speakers")
    async def get(rid: str, request: Request):
        row = store.get(rid, owner(request))
        return await asyncio.to_thread(public, row) if row else error("not_found", 404)

    @app.patch("/api/asr/recordings/{rid}/speakers/{sid}")
    async def patch(rid: str, sid: str, body: SpeakerName, request: Request):
        uid = owner(request)
        with store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            found = db.execute(
                "SELECT * FROM recordings WHERE id=? AND owner_id=? AND deleted_at IS NULL",
                (rid, uid),
            ).fetchone()
            if not found:
                return error("not_found", 404)
            row = dict(found)
            if sid not in identity_ids(row):
                return error("speaker_not_found", 404)
            aliases = mapping(row)
            if aliases.get(sid) != body.display_name:
                if (
                    body.expected_mapping_revision is not None
                    and body.expected_mapping_revision != row["mapping_revision"]
                ):
                    return error(
                        "speaker_mapping_conflict",
                        409,
                        current_mapping_revision=row["mapping_revision"],
                    )
                if body.display_name is None:
                    aliases.pop(sid, None)
                else:
                    aliases[sid] = body.display_name
                db.execute(
                    "UPDATE recordings SET speaker_mapping=?,mapping_revision=mapping_revision+1 WHERE id=? AND owner_id=?",
                    (json.dumps(aliases, ensure_ascii=False), rid, uid),
                )
        return await asyncio.to_thread(public, store.get(rid, uid))

    @app.patch("/api/asr/recordings/{rid}/speakers/{sid}/assignment")
    async def assign_group(rid: str, sid: str, body: GroupAssignment, request: Request):
        uid = owner(request)
        with store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            found = db.execute(
                "SELECT * FROM recordings WHERE id=? AND owner_id=? AND deleted_at IS NULL",
                (rid, uid),
            ).fetchone()
            if not found:
                return error("not_found", 404)
            row = dict(found)
            if sid not in identity_ids(row):
                return error("speaker_not_found", 404)
            if row["status"] != "completed" or not transcript(row).get("is_final"):
                return error("final_required", 409)
            if body.restore is True:
                if sid in extra(row, "local_speakers"):
                    return error("original_speaker_unavailable", 409)
                aliases = mapping(row)
                if sid not in aliases:
                    return public(row)
                if body.expected_mapping_revision != row["mapping_revision"]:
                    return error(
                        "speaker_mapping_conflict",
                        409,
                        current_mapping_revision=row["mapping_revision"],
                    )
                aliases.pop(sid)
                db.execute(
                    "UPDATE recordings SET speaker_mapping=?,mapping_revision=mapping_revision+1 WHERE id=? AND owner_id=?",
                    (json.dumps(aliases, ensure_ascii=False), rid, uid),
                )
            else:
                if body.speaker_id is not None:
                    if body.speaker_id not in identity_ids(row):
                        return error("speaker_not_found", 404)
                    target = body.speaker_id
                else:
                    matches = matching_names(row, body.display_name)
                    if len(matches) > 1:
                        return error("speaker_name_ambiguous", 409)
                    target = matches[0] if matches else None
                turns = [u for u in projected_utterances(row) if u["speaker_id"] == sid]
                if target == sid or target is not None and not turns:
                    return public(row)
                if body.expected_mapping_revision != row["mapping_revision"]:
                    return error(
                        "speaker_mapping_conflict",
                        409,
                        current_mapping_revision=row["mapping_revision"],
                    )
                if target is None:
                    aliases = mapping(row)
                    aliases[sid] = body.display_name
                    db.execute(
                        "UPDATE recordings SET speaker_mapping=?,mapping_revision=mapping_revision+1 WHERE id=? AND owner_id=?",
                        (json.dumps(aliases, ensure_ascii=False), rid, uid),
                    )
                else:
                    overrides = extra(row, "utterance_assignments")
                    for turn in turns:
                        overrides[turn["utterance_id"]] = target
                    db.execute(
                        "UPDATE recordings SET utterance_assignments=?,mapping_revision=mapping_revision+1,assignment_revision=assignment_revision+1 WHERE id=? AND owner_id=?",
                        (json.dumps(overrides), rid, uid),
                    )
        return await asyncio.to_thread(public, store.get(rid, uid))

    @app.patch("/api/asr/recordings/{rid}/utterances/{utterance_id}/speaker")
    async def assign(rid: str, utterance_id: str, body: UtteranceAssignment, request: Request):
        uid = owner(request)
        with store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            found = db.execute(
                "SELECT * FROM recordings WHERE id=? AND owner_id=? AND deleted_at IS NULL",
                (rid, uid),
            ).fetchone()
            if not found:
                return error("not_found", 404)
            row = dict(found)
            if row["status"] != "completed" or not transcript(row).get("is_final"):
                return error("final_required", 409)
            utterance = next(
                (u for u in projected_utterances(row) if u["utterance_id"] == utterance_id), None
            )
            if not utterance:
                return error("utterance_not_found", 404)
            if (
                body.new_display_name is None
                and body.speaker_id is None
                and utterance["vendor_speaker_id"] is None
            ):
                return error("original_speaker_unavailable", 409)
            overrides = extra(row, "utterance_assignments")
            local = extra(row, "local_speakers")
            aliases = mapping(row)
            target = body.speaker_id
            if body.new_display_name:
                prior = next(
                    (
                        sid
                        for sid, item in local.items()
                        if item.get("client_change_id") == body.client_change_id
                    ),
                    None,
                )
                if prior:
                    if (
                        local[prior].get("creation_utterance_id") != utterance_id
                        or local[prior].get("creation_name") != body.new_display_name
                    ):
                        return error("assignment_request_conflict", 409)
                    target = prior
                else:
                    matches = matching_names(row, body.new_display_name)
                    if len(matches) > 1:
                        return error("speaker_name_ambiguous", 409)
                    if matches:
                        target = matches[0]
            elif target is not None and target not in identity_ids(row):
                return error("speaker_not_found", 404)
            desired = target if target is not None else utterance["vendor_speaker_id"]
            no_new = not body.new_display_name or target is not None
            if no_new and utterance["speaker_id"] == desired:
                return public(row)
            if body.expected_mapping_revision != row["mapping_revision"]:
                return error(
                    "speaker_mapping_conflict",
                    409,
                    current_mapping_revision=row["mapping_revision"],
                )
            if body.new_display_name and target is None:
                target = "local_" + uuid.uuid4().hex
                number = (
                    max([int(sid) for sid in identity_ids(row) if sid.isdigit()] + [-1])
                    + 1
                    + len(local)
                )
                local[target] = {
                    "default_name": "说话人" + str(number),
                    "client_change_id": body.client_change_id,
                    "creation_utterance_id": utterance_id,
                    "creation_name": body.new_display_name,
                }
                aliases[target] = body.new_display_name
            if target is None:
                overrides.pop(utterance_id, None)
            else:
                overrides[utterance_id] = target
            db.execute(
                "UPDATE recordings SET local_speakers=?,speaker_mapping=?,utterance_assignments=?,mapping_revision=mapping_revision+1,assignment_revision=assignment_revision+1 WHERE id=? AND owner_id=?",
                (
                    json.dumps(local, ensure_ascii=False),
                    json.dumps(aliases, ensure_ascii=False),
                    json.dumps(overrides),
                    rid,
                    uid,
                ),
            )
        return await asyncio.to_thread(public, store.get(rid, uid))
