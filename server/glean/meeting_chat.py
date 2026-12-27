"""Shared recording/global conversations with server-owned evidence and true SSE."""

import asyncio
import hashlib
import json
import logging
import re
import sqlite3
import time
import uuid

import anyio
from fastapi import Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from glean.core.domain import Problem
from glean.core.llm import provider_stream

from .chat_titles import ChatTitles, fallback
from .knowledge import INDEX_VERSION, SYSTEM, CitationGuard, ScopeInput
from .meeting_intelligence import minutes_usable
from .recording_chat import RecordingChats
from .recording_context import background, runtime_context

HEARTBEAT_SECONDS = 2.0


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(default="新对话", min_length=1, max_length=100)


class GlobalBody(Body):
    scope: ScopeInput


class UpdateConversation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str | None = Field(default=None, min_length=1, max_length=100)
    scope: ScopeInput | None = None
    expected_scope_revision: int | None = Field(default=None, ge=1)


class ImageContext(BaseModel):
    model_config = ConfigDict(extra="forbid")
    recording_id: str = Field(min_length=1, max_length=128)
    occurrence_id: str = Field(min_length=1, max_length=128)


class Message(BaseModel):
    image_context: ImageContext | None = None
    model_config = ConfigDict(extra="forbid")
    message: str = Field(min_length=1, max_length=10000)
    client_message_id: str = Field(min_length=1, max_length=128)
    expected_context_revision: int | None = Field(default=None, ge=0)


def install_chat(app, engine, owner, authorized):
    store = engine.store
    knowledge = engine.knowledge
    with store.connect() as db:
        db.execute(
            """CREATE TABLE IF NOT EXISTS conversations(id TEXT PRIMARY KEY,owner_id TEXT,recording_id TEXT,title TEXT,minutes_version INTEGER,context TEXT,created_at REAL,updated_at REAL)"""
        )
        for name, definition in [
            ("scope_type", "TEXT NOT NULL DEFAULT 'recording'"),
            ("scope_filter", "TEXT NOT NULL DEFAULT '{}'"),
            ("scope_revision", "INTEGER NOT NULL DEFAULT 1"),
            ("deleted_at", "REAL"),
        ]:
            if name not in {r[1] for r in db.execute("PRAGMA table_info(conversations)")}:
                db.execute("ALTER TABLE conversations ADD COLUMN " + name + " " + definition)
        if "finished_at" not in {r[1] for r in db.execute("PRAGMA table_info(chat_messages)")}:
            db.execute("ALTER TABLE chat_messages ADD COLUMN finished_at REAL")
        for name, definition in [
            ("scope_revision", "INTEGER NOT NULL DEFAULT 1"),
            ("scope_snapshot", "TEXT"),
            ("error_code", "TEXT"),
            ("error_stage", "TEXT"),
            ("request_id", "TEXT"),
            ("activity_summary", "TEXT NOT NULL DEFAULT '[]'"),
        ]:
            if name not in {r[1] for r in db.execute("PRAGMA table_info(chat_messages)")}:
                db.execute("ALTER TABLE chat_messages ADD COLUMN " + name + " " + definition)
        db.execute(
            "UPDATE chat_messages SET scope_snapshot=(SELECT scope_filter FROM conversations c WHERE c.id=chat_messages.scope AND c.owner_id=chat_messages.owner_id AND c.scope_type='global') WHERE scope_snapshot IS NULL AND EXISTS (SELECT 1 FROM conversations c WHERE c.id=chat_messages.scope AND c.owner_id=chat_messages.owner_id AND c.scope_type='global')"
        )
        db.execute(
            "UPDATE chat_messages SET scope_snapshot=(SELECT json_object('type','recording','recording_id',c.recording_id,'minutes_version',c.minutes_version) FROM conversations c WHERE c.id=chat_messages.scope AND c.owner_id=chat_messages.owner_id AND c.scope_type='recording') WHERE scope_snapshot IS NULL AND EXISTS (SELECT 1 FROM conversations c WHERE c.id=chat_messages.scope AND c.owner_id=chat_messages.owner_id AND c.scope_type='recording')"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS chat_scope_changes(conversation_id TEXT,owner_id TEXT,scope_revision INTEGER,scope_snapshot TEXT,created_at REAL,PRIMARY KEY(conversation_id,scope_revision))"
        )
    from .scope_candidates import install_scope_candidates

    install_scope_candidates(app, knowledge, owner)
    titles = ChatTitles(store, engine)
    cancellations = {}
    engine.chat_cancellations = cancellations
    recording_chats = RecordingChats(store, engine, titles, cancellations)

    def trace_context(request, body, cid=None, rid=None):
        if not getattr(request.state, "chat_request_id", None):
            request.state.chat_request_id = uuid.uuid4().hex
        return {
            "request_id": request.state.chat_request_id,
            "owner_id": owner(request),
            "conversation_id": cid,
            "recording_id": rid,
            "client_message_id": body.client_message_id
            if re.fullmatch(r"[A-Za-z0-9_-]{1,128}", body.client_message_id)
            else "sha256:" + hashlib.sha256(body.client_message_id.encode()).hexdigest()[:16],
        }

    def error(code, status, message=None, context=None):
        defaults = {
            "minutes_not_ready": "会议纪要尚未就绪，请等待整理完成后再提问",
            "minutes_quality_issue": "当前纪要需更新，请先重新生成纪要和导图后再提问",
            "context_changed_retry": "上下文已更新，请刷新当前对话后再提问",
            "legacy_conversation_read_only": "该旧会话仅供查看，请使用当前会议问答",
            "chat_in_progress": "当前回答仍在生成，请先停止或等待完成",
            "message_already_exists": "这条消息已经提交，请读取当前对话，勿重复发送",
            "not_found": "对话或录音不存在，或当前账号无权访问",
        }
        payload = {
            "code": code,
            "message": message or defaults.get(code, "请求未完成，请稍后重试"),
            "stage": "preflight",
        }
        if context:
            payload["request_id"] = context["request_id"]
            logging.getLogger("glean.chat").warning(
                "chat_request_error %s",
                json.dumps(
                    dict(context, status=status, code=code, stage="preflight"), ensure_ascii=False
                ),
            )
        return JSONResponse({"error": payload}, status)

    def get(cid, uid):
        with store.connect() as db:
            r = db.execute(
                "SELECT * FROM conversations WHERE id=? AND owner_id=? AND deleted_at IS NULL",
                (cid, uid),
            ).fetchone()
        row = dict(r) if r else None
        if row and row["scope_type"] == "recording" and not store.get(row["recording_id"], uid):
            return None
        return row

    def public(row):
        if row["scope_type"] == "global":
            scope = json.loads(row["scope_filter"])
            stale = False
        else:
            scope = {
                "type": "recording",
                "recording_id": row["recording_id"],
                "minutes_version": row["minutes_version"],
            }
            stale = engine.fields(row["recording_id"])["minutes_version"] != row[
                "minutes_version"
            ] or json.loads(row["context"] or "{}").get("recording_context") != background(
                store.get(row["recording_id"], row["owner_id"])
            )
        return {
            k: row[k] for k in ["id", "title", "minutes_version", "created_at", "updated_at"]
        } | {
            "recording_id": row["recording_id"] or None,
            "stale": stale,
            "scope_type": row["scope_type"],
            "scope": scope,
            "scope_revision": row["scope_revision"],
            "context_revision": row["context_revision"],
            "legacy_read_only": not recording_chats.canonical(row),
            **titles.fields(row["id"]),
        }

    @app.get("/api/asr/recordings/{rid}/chat")
    async def recording_chat(rid: str, request: Request):
        uid = owner(request)
        try:
            row = recording_chats.resolve(uid, rid)
        except Problem as exc:
            return error(exc.code, exc.status)
        record = store.get(rid, uid)
        fields = engine.fields(rid)
        ready = minutes_usable(record, fields) or bool(
            (record.get("latest_result") or {}).get("rich_document")
        )
        return {
            "conversation": public(row) if row else None,
            "chat_ready": ready,
            "chat_unavailable_reason": None
            if ready
            else "minutes_quality_issue"
            if fields.get("summary_quality_issue")
            else "minutes_not_ready",
            "legacy_count": recording_chats.legacy_count(uid, rid),
        }

    @app.post("/api/asr/recordings/{rid}/chat/messages")
    async def recording_message(rid: str, body: Message, request: Request):
        context = trace_context(request, body, rid=rid)
        try:
            row = recording_chats.resolve(owner(request), rid, True)
        except Problem as exc:
            return error(exc.code, exc.status, exc.message, context)
        return await message(row["id"], body, request)

    @app.post("/api/asr/recordings/{rid}/chat/clear")
    async def clear_recording_chat(rid: str, request: Request):
        uid = owner(request)
        try:
            row, count = recording_chats.clear(uid, rid)
        except Problem as exc:
            return error(exc.code, exc.status)
        return {
            "conversation": public(row) if row else None,
            "cleared_messages": count,
            "legacy_count": recording_chats.legacy_count(uid, rid),
        }

    @app.get("/api/asr/recordings/{rid}/conversations")
    async def conversations(rid: str, request: Request):
        try:
            row = recording_chats.resolve(owner(request), rid)
        except Problem as exc:
            return error(exc.code, exc.status)
        return {
            "items": [public(row)] if row else [],
            "legacy_count": recording_chats.legacy_count(owner(request), rid),
        }

    @app.post("/api/asr/recordings/{rid}/conversations", status_code=201)
    async def create(rid: str, body: Body, request: Request):
        try:
            row = recording_chats.resolve(owner(request), rid, True)
        except Problem as exc:
            return error(exc.code, exc.status)
        return public(row)

    @app.get("/api/chat/conversations")
    async def global_list(request: Request):
        with store.connect() as db:
            rows = db.execute(
                "SELECT * FROM conversations WHERE owner_id=? AND scope_type='global' AND deleted_at IS NULL ORDER BY updated_at DESC,id DESC",
                (owner(request),),
            ).fetchall()
        return {"items": [public(dict(x)) for x in rows]}

    @app.post("/api/chat/conversations", status_code=201)
    async def global_create(body: GlobalBody, request: Request):
        uid = owner(request)
        cid = uuid.uuid4().hex
        reused = False
        try:
            with store.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                scope = knowledge.validate_scope(uid, body.scope.model_dump(mode="json"), db)
                knowledge.require_savable_scope(db, uid, scope)
                latest = db.execute(
                    "SELECT id FROM conversations WHERE owner_id=? AND scope_type='global' AND deleted_at IS NULL ORDER BY created_at DESC,id DESC LIMIT 1",
                    (uid,),
                ).fetchone()
                if (
                    latest
                    and not db.execute(
                        "SELECT 1 FROM chat_messages WHERE owner_id=? AND scope=? LIMIT 1",
                        (uid, latest["id"]),
                    ).fetchone()
                ):
                    cid = latest["id"]
                    reused = True
                now = time.time()
                if not reused:
                    db.execute(
                        "INSERT INTO conversations(id,owner_id,recording_id,title,minutes_version,context,created_at,updated_at,scope_type,scope_filter) VALUES (?,?,?,?,?,?,?,?,?,?)",
                        (
                            cid,
                            uid,
                            "",
                            body.title,
                            None,
                            "{}",
                            now,
                            now,
                            "global",
                            json.dumps(scope),
                        ),
                    )
        except Problem as exc:
            return error(exc.code, exc.status)
        if not reused and body.title != "新对话":
            with store.connect() as db:
                db.execute(
                    "UPDATE conversations SET title_source='manual' WHERE id=? AND owner_id=?",
                    (cid, uid),
                )
        return public(get(cid, uid))

    @app.patch("/api/chat/conversations/{cid}")
    async def rename(cid: str, body: UpdateConversation, request: Request):
        uid = owner(request)
        conversation = get(cid, uid)
        if not conversation:
            return error("not_found", 404)
        if conversation["scope_type"] == "recording" and body.title is not None:
            return error("recording_chat_title_fixed", 409)
        if not body.model_fields_set.intersection({"title", "scope"}):
            return error("empty_update", 422)
        if "title" in body.model_fields_set and (body.title is None or not body.title.strip()):
            return error("invalid_title", 422)
        if "scope" in body.model_fields_set and body.scope is None:
            return error("invalid_scope", 422)
        changed = False
        try:
            with store.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                current = db.execute(
                    "SELECT * FROM conversations WHERE id=? AND owner_id=? AND deleted_at IS NULL",
                    (cid, uid),
                ).fetchone()
                if not current:
                    return error("not_found", 404)
                if body.scope is not None:
                    if current["scope_type"] != "global":
                        return error("scope_not_editable", 409)
                    if db.execute(
                        "SELECT 1 FROM chat_messages WHERE owner_id=? AND scope=? AND status='generating'",
                        (uid, cid),
                    ).fetchone():
                        return error("chat_in_progress_stop_before_scope_change", 409)
                    scope = knowledge.validate_scope(uid, body.scope.model_dump(mode="json"), db)
                    stored_scope = json.loads(current["scope_filter"])
                    if (
                        stored_scope.get("selector_version") == 2
                        and scope.get("selector_version") != 2
                    ):
                        return error("scope_version_upgrade_required", 409)
                    if scope.get("selector_version") == 2 and body.expected_scope_revision is None:
                        return error("scope_revision_required", 422)
                    knowledge.require_savable_scope(db, uid, scope)
                    if (
                        scope.get("selector_version") == 2
                        and body.expected_scope_revision != current["scope_revision"]
                    ):
                        return JSONResponse(
                            {
                                "error": {
                                    "code": "scope_revision_conflict",
                                    "current_scope_revision": current["scope_revision"],
                                }
                            },
                            409,
                        )
                    if scope != json.loads(current["scope_filter"]):
                        if (
                            body.expected_scope_revision is not None
                            and body.expected_scope_revision != current["scope_revision"]
                        ):
                            return JSONResponse(
                                {
                                    "error": {
                                        "code": "scope_revision_conflict",
                                        "current_scope_revision": current["scope_revision"],
                                    }
                                },
                                409,
                            )
                        revision = current["scope_revision"] + 1
                        encoded = json.dumps(scope)
                        now = time.time()
                        db.execute(
                            "UPDATE conversations SET scope_filter=?,scope_revision=?,updated_at=? WHERE id=? AND owner_id=?",
                            (encoded, revision, now, cid, uid),
                        )
                        db.execute(
                            "INSERT INTO chat_scope_changes VALUES (?,?,?,?,?)",
                            (cid, uid, revision, encoded, now),
                        )
                        changed = True
                if body.title is not None:
                    db.execute(
                        "UPDATE conversations SET title=?,updated_at=?,title_source='manual' WHERE id=? AND owner_id=?",
                        (body.title.strip(), time.time(), cid, uid),
                    )
        except Problem as exc:
            return error(exc.code, exc.status, exc.message)
        if body.title is not None:
            titles.cancel(cid)
        return public(get(cid, uid)) | {"scope_changed": changed}

    @app.delete("/api/chat/conversations/{cid}", status_code=204)
    async def delete(cid: str, request: Request):
        uid = owner(request)
        conversation = get(cid, uid)
        if not conversation:
            return error("not_found", 404)
        if conversation["scope_type"] == "recording":
            return error("recording_chat_use_clear", 409)
        with store.connect() as db:
            db.execute(
                "UPDATE conversations SET deleted_at=? WHERE id=? AND owner_id=?",
                (time.time(), cid, uid),
            )
        recording_chats.cancel(cid)
        return Response(status_code=204)

    @app.post("/api/chat/conversations/{cid}/restore")
    async def restore_conversation(cid: str, request: Request):
        uid = owner(request)
        with store.connect() as db:
            row = db.execute(
                "SELECT * FROM conversations WHERE id=? AND owner_id=?", (cid, uid)
            ).fetchone()
            if not row:
                return error("not_found", 404)
            if row["scope_type"] != "global":
                return error("recording_chat_use_restore_recording", 409)
            db.execute(
                "UPDATE conversations SET deleted_at=NULL WHERE id=? AND owner_id=?", (cid, uid)
            )
        return public(get(cid, uid))

    @app.get("/api/chat/conversations/{cid}/messages")
    async def history(cid: str, request: Request, before: str | None = None, limit: int = 50):
        uid = owner(request)
        conversation = get(cid, uid)
        if not conversation:
            return error("not_found", 404)
        if not 1 <= limit <= 100:
            return error("invalid_limit", 422)
        with store.connect() as db:
            params = [uid, cid]
            clause = " AND NOT EXISTS (SELECT 1 FROM recording_hidden_messages h JOIN recordings r ON r.id=h.recording_id AND r.owner_id=h.owner_id WHERE h.message_id=chat_messages.id AND h.owner_id=chat_messages.owner_id AND r.deleted_at IS NOT NULL)"
            if before:
                prior = db.execute(
                    "SELECT created_at,id FROM chat_messages WHERE id=? AND owner_id=? AND scope=?",
                    (before, uid, cid),
                ).fetchone()
                if not prior:
                    return error("not_found", 404)
                clause += " AND (created_at<? OR (created_at=? AND id<?))"
                params.extend([prior["created_at"], prior["created_at"], prior["id"]])
            rows = db.execute(
                "SELECT id,role,content,status,created_at,finished_at,scope_revision,scope_snapshot,error_code,error_stage,request_id,activity_summary FROM chat_messages WHERE owner_id=? AND scope=?"
                + clause
                + " ORDER BY created_at DESC,id DESC LIMIT ?",
                (*params, limit + 1),
            ).fetchall()
        with store.connect() as db:
            changes = db.execute(
                "SELECT scope_revision,scope_snapshot,created_at FROM chat_scope_changes WHERE conversation_id=? AND owner_id=? ORDER BY scope_revision",
                (cid, uid),
            ).fetchall()
        return {
            "context_revision": conversation["context_revision"],
            "items": [
                dict(x)
                | {
                    "scope_snapshot": json.loads(x["scope_snapshot"])
                    if x["scope_snapshot"]
                    else None,
                    "activity": json.loads(x["activity_summary"] or "[]"),
                }
                | (knowledge.answer(uid, conversation, x["id"]) if x["role"] == "assistant" else {})
                for x in reversed(rows[:limit])
            ],
            "next_cursor": rows[limit - 1]["id"] if len(rows) > limit else None,
            "scope_changes": [
                dict(x) | {"scope_snapshot": json.loads(x["scope_snapshot"])} for x in changes
            ],
        }

    @app.get("/api/chat/conversations/{cid}/messages/{mid}/sources/{sid}")
    async def source(cid: str, mid: str, sid: str, request: Request):
        uid = owner(request)
        conversation = get(cid, uid)
        if not conversation:
            return error("not_found", 404)
        value = knowledge.source(uid, conversation, mid, sid)
        return value if value else error("source_unavailable", 404)

    @app.post("/api/chat/index/rebuild")
    async def rebuild(request: Request):
        uid = owner(request)

        def work():
            with store.connect() as db:
                docs = db.execute(
                    "SELECT * FROM knowledge_documents WHERE owner_id=?", (uid,)
                ).fetchall()
                for doc in docs:
                    db.execute(
                        "UPDATE knowledge_documents SET tokenizer_version='rebuild' WHERE id=?",
                        (doc["id"],),
                    )
                    knowledge.index(
                        db,
                        uid,
                        doc["recording_id"],
                        doc["minutes_version"],
                        json.loads(doc["content_json"]),
                        doc["title"],
                        doc["recorded_at"],
                        bool(doc["is_current"]),
                        (
                            json.loads(doc["speaker_mapping"]),
                            doc["mapping_revision"],
                            json.loads(doc["speaker_provenance"]),
                        ),
                        json.loads(doc["recording_context"]),
                    )
            return {"index_version": INDEX_VERSION, "rebuilt_documents": len(docs)}

        return await asyncio.to_thread(work)

    @app.post("/api/chat/conversations/{cid}/messages")
    async def message(cid: str, body: Message, request: Request):
        uid = owner(request)
        conversation = get(cid, uid)
        context = trace_context(
            request, body, cid, conversation["recording_id"] if conversation else None
        )

        async def still_authorized():
            return not await request.is_disconnected() and bool(
                await asyncio.to_thread(authorized, request)
            )

        return await respond(cid, body, uid, conversation, context, still_authorized)

    async def respond(cid, body, uid, conversation, context, still_authorized):
        def fail(code, status, message=None):
            return error(code, status, message, context)

        if not conversation:
            return fail("not_found", 404)
        if (
            body.expected_context_revision is not None
            and body.expected_context_revision != conversation["context_revision"]
        ):
            return fail("context_changed_retry", 409)
        if conversation["scope_type"] == "recording" and not recording_chats.canonical(
            conversation
        ):
            return fail("legacy_conversation_read_only", 409)
        if conversation["scope_type"] == "recording" and conversation["minutes_version"] is None:
            try:
                conversation = recording_chats.resolve(uid, conversation["recording_id"], True)
            except Problem as exc:
                return fail(exc.code, exc.status)
        if conversation["scope_type"] == "recording":
            fields = engine.fields(conversation["recording_id"])
            if not (
                minutes_usable(store.get(conversation["recording_id"], uid), fields)
                or (store.get(conversation["recording_id"], uid).get("latest_result") or {}).get(
                    "rich_document"
                )
            ):
                return fail(
                    "minutes_quality_issue"
                    if fields.get("summary_quality_issue")
                    else "minutes_not_ready",
                    409,
                )
        if engine.settings.llm_provider not in {"extractive", "openai"}:
            return fail("llm_not_configured", 503)
        if conversation["scope_type"] == "global":
            try:
                knowledge.validate_scope(uid, json.loads(conversation["scope_filter"]))
            except Problem as exc:
                return fail(exc.code, exc.status, exc.message)
        with store.connect() as db:
            if db.execute(
                "SELECT 1 FROM chat_messages WHERE owner_id=? AND scope=? AND status='generating'",
                (uid, cid),
            ).fetchone():
                return fail("chat_in_progress", 409)
            if db.execute(
                "SELECT 1 FROM chat_messages WHERE owner_id=? AND scope=? AND client_id=?",
                (uid, cid, body.client_message_id),
            ).fetchone():
                return fail("message_already_exists", 409)
            previous = db.execute(
                "SELECT coverage FROM knowledge_answers WHERE owner_id=? AND conversation_id=? ORDER BY rowid DESC LIMIT 1",
                (uid, cid),
            ).fetchone()
            previous_materials = (
                json.loads(previous["coverage"]).get("materials_version") if previous else None
            )
            pairs = db.execute(
                "SELECT id,client_id FROM chat_messages WHERE owner_id=? AND scope=? AND role='assistant' AND status='completed' ORDER BY created_at,id",
                (uid, cid),
            ).fetchall()
        past = []
        for pair in pairs:
            if not knowledge.allowed_history(uid, conversation, pair["id"]):
                continue
            with store.connect() as db:
                rows = db.execute(
                    "SELECT role,content FROM chat_messages WHERE owner_id=? AND scope=? AND client_id=? AND status='completed' ORDER BY created_at,id",
                    (uid, cid, pair["client_id"]),
                ).fetchall()
            past.extend(
                {"role": r["role"], "content": re.sub(r"\[S\d+\]", "", r["content"])} for r in rows
            )
        request_system = SYSTEM + " " + runtime_context(timezone=store.zone.key)
        baseline = [
            {"role": "system", "content": request_system},
            *past,
            {"role": "user", "content": body.message},
        ]
        total_budget = min(48000, engine.settings.llm_max_input_characters)
        base_bytes = sum(len(m["content"].encode()) for m in baseline)
        budget = min(24000, total_budget - base_bytes - 1024)
        if budget < 1024:
            return fail("chat_context_limit_start_new_conversation", 413)
        now = time.time()
        mid = uuid.uuid4().hex
        try:
            with store.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                current = db.execute(
                    "SELECT scope_revision,context_revision FROM conversations WHERE id=? AND owner_id=?",
                    (cid, uid),
                ).fetchone()
                if not current:
                    return fail("not_found", 404)
                if current["context_revision"] != conversation["context_revision"]:
                    return fail("context_changed_retry", 409)
                if current["scope_revision"] != conversation["scope_revision"]:
                    return fail("scope_changed_retry", 409)
                if db.execute(
                    "SELECT 1 FROM chat_messages WHERE owner_id=? AND scope=? AND status='generating'",
                    (uid, cid),
                ).fetchone():
                    return fail("chat_in_progress", 409)
                db.execute(
                    "INSERT INTO chat_messages(id,owner_id,scope,client_id,role,content,status,created_at,finished_at) VALUES (?,?,?,?,?,?,?,?,?)",
                    (
                        uuid.uuid4().hex,
                        uid,
                        cid,
                        body.client_message_id,
                        "user",
                        body.message,
                        "completed",
                        now,
                        now,
                    ),
                )
                db.execute(
                    "INSERT INTO chat_messages(id,owner_id,scope,client_id,role,content,status,created_at) VALUES (?,?,?,?,?,?,?,?)",
                    (
                        mid,
                        uid,
                        cid,
                        body.client_message_id,
                        "assistant",
                        "",
                        "generating",
                        now + 0.00001,
                    ),
                )
                db.execute(
                    "UPDATE chat_messages SET request_id=? WHERE id=? AND owner_id=?",
                    (context["request_id"], mid, uid),
                )
                snapshot = (
                    conversation["scope_filter"]
                    if conversation["scope_type"] == "global"
                    else json.dumps(
                        {
                            "type": "recording",
                            "recording_id": conversation["recording_id"],
                            "minutes_version": conversation["minutes_version"],
                        }
                    )
                )
                db.execute(
                    "UPDATE chat_messages SET scope_revision=?,scope_snapshot=? WHERE owner_id=? AND scope=? AND client_id=?",
                    (conversation["scope_revision"], snapshot, uid, cid, body.client_message_id),
                )
                if (
                    conversation["scope_type"] == "global"
                    and conversation["title_source"] == "default"
                ):
                    db.execute(
                        "UPDATE conversations SET title=?,title_source='rule',updated_at=? WHERE id=? AND owner_id=? AND title_source='default'",
                        (fallback(body.message), now, cid, uid),
                    )
                else:
                    db.execute(
                        "UPDATE conversations SET updated_at=? WHERE id=? AND owner_id=?",
                        (now, cid, uid),
                    )
        except sqlite3.IntegrityError:
            return fail("message_already_exists", 409)

        def event(name, data):
            return "event: " + name + "\ndata: " + json.dumps(data, ensure_ascii=False) + "\n\n"

        def message_alive():
            with store.connect() as db:
                return bool(
                    db.execute(
                        "SELECT 1 FROM chat_messages m JOIN conversations c ON c.id=m.scope AND c.owner_id=m.owner_id WHERE m.id=? AND m.owner_id=? AND c.context_revision=? AND c.deleted_at IS NULL",
                        (mid, uid, conversation["context_revision"]),
                    ).fetchone()
                )

        async def events():
            cancelled = asyncio.Event()
            cancellations[(cid, mid)] = cancelled
            cancel_wait = asyncio.create_task(cancelled.wait())
            content = ""
            status = "interrupted"
            iterator = None
            pending = None
            prepared = None
            guard = None
            error_code = None
            error_stage = None
            phase = "retrieval"
            steps = []
            activity_queue = asyncio.Queue()
            research_task = None
            last_checkpoint = 0
            last_heartbeat = time.monotonic()

            def persist_steps():
                with store.connect() as db:
                    db.execute(
                        "UPDATE chat_messages SET activity_summary=? WHERE id=? AND owner_id=?",
                        (json.dumps(steps, ensure_ascii=False), mid, uid),
                    )

            async def activity(stage, state, label, step_id=None, counts=None):
                now = time.time()
                entry = next((x for x in steps if x["id"] == step_id), None)
                if entry is None:
                    if len(steps) >= 16:
                        return None
                    entry = {
                        "id": "step" + str(len(steps) + 1),
                        "stage": stage,
                        "status": state,
                        "label": label,
                        "started_at": now,
                    }
                    steps.append(entry)
                else:
                    entry.update(status=state, label=label)
                if counts:
                    entry["counts"] = counts
                if state != "running":
                    entry.update(
                        finished_at=now, duration_ms=round((now - entry["started_at"]) * 1000)
                    )
                await asyncio.to_thread(persist_steps)
                activity_queue.put_nowait({"message_id": mid, "step": dict(entry)})
                return entry["id"]

            try:
                yield event(
                    "meta",
                    {
                        "message_id": mid,
                        "conversation_id": cid,
                        "minutes_version": conversation["minutes_version"],
                        "scope_type": conversation["scope_type"],
                        "created_at": now + 0.00001,
                        "request_id": context["request_id"],
                        "scope_revision": conversation["scope_revision"],
                        "scope_snapshot": json.loads(snapshot),
                        "context_revision": conversation["context_revision"],
                    },
                )
                await activity("scope", "completed", "已确定当前资料范围")
                yield event("activity", await activity_queue.get())
                search_step = await activity("search", "running", "正在搜索纪要与文本稿")
                yield event("activity", await activity_queue.get())
                yield event("retrieval", {"phase": "searching", "index_version": INDEX_VERSION})
                prepared = await asyncio.to_thread(
                    knowledge.prepare,
                    uid,
                    conversation,
                    body.message,
                    budget,
                    cid,
                    mid,
                    body.image_context.model_dump() if body.image_context else None,
                )
                await activity(
                    "search",
                    "completed",
                    "纪要与文本稿检索完成",
                    search_step,
                    {"segments": len(prepared["sources"])},
                )
                yield event("activity", await activity_queue.get())
                from .research import explore

                if engine.settings.llm_provider == "extractive":
                    from .extractive import search as explore
                research_task = asyncio.create_task(
                    explore(
                        engine,
                        knowledge,
                        uid,
                        conversation,
                        body.message,
                        prepared,
                        budget,
                        cid,
                        mid,
                        activity,
                    )
                )
                while not research_task.done():
                    notification = asyncio.create_task(activity_queue.get())
                    done, _ = await asyncio.wait(
                        {research_task, notification, cancel_wait},
                        return_when=asyncio.FIRST_COMPLETED,
                        timeout=HEARTBEAT_SECONDS,
                    )
                    if not done:
                        notification.cancel()
                        await asyncio.gather(notification, return_exceptions=True)
                        yield ": keep-alive\n\n"
                        continue
                    if notification in done:
                        yield event("activity", notification.result())
                    else:
                        notification.cancel()
                        await asyncio.gather(notification, return_exceptions=True)
                    if cancel_wait in done:
                        raise asyncio.CancelledError()
                prepared = research_task.result()
                while not activity_queue.empty():
                    yield event("activity", activity_queue.get_nowait())
                if not message_alive():
                    raise asyncio.CancelledError()
                public_sources = knowledge.public_sources(uid, conversation, prepared["sources"])
                knowledge.save_answer(
                    uid,
                    cid,
                    mid,
                    prepared,
                    origin="coverage_notice"
                    if prepared["notice"]
                    else "excerpts"
                    if engine.settings.llm_provider == "extractive"
                    else "model",
                )
                yield event(
                    "retrieval",
                    {
                        "phase": "ready",
                        "coverage": prepared["coverage"],
                        "index_version": prepared["index_version"],
                        "retrieval_backend": prepared["retrieval_backend"],
                        "materials_changed": previous_materials is not None
                        and previous_materials != prepared["coverage"].get("materials_version"),
                    },
                )
                yield event("sources", {"message_id": mid, "items": public_sources})
                answer_step = await activity("answer", "running", "正在整理回答")
                yield event("activity", await activity_queue.get())
                guard = CitationGuard(s["source_id"] for s in prepared["sources"])
                if engine.settings.llm_provider == "extractive" and not prepared["notice"]:
                    from .extractive import quotations

                    content = (
                        guard.feed(quotations(prepared["sources"], engine.settings.output_language))
                        + guard.finish()
                    )
                    yield event("delta", {"text": content, "message_id": mid})
                elif prepared["notice"]:
                    content = prepared["notice"]
                    yield event("delta", {"text": content, "message_id": mid})
                else:
                    if conversation["scope_type"] == "recording" and not (
                        minutes_usable(
                            store.get(conversation["recording_id"], uid),
                            engine.fields(conversation["recording_id"]),
                        )
                        or (
                            store.get(conversation["recording_id"], uid).get("latest_result") or {}
                        ).get("rich_document")
                    ):
                        raise Problem("minutes_not_ready", "会议纪要尚未就绪", 409)
                    if not knowledge.sources_valid(uid, conversation, prepared["sources"]):
                        raise Problem("sources_changed", "资料已变化，请重新提问", 409)
                    messages = [
                        {"role": "system", "content": request_system},
                        *past,
                        {
                            "role": "user",
                            "content": prepared["context"]
                            + "\n本轮覆盖统计："
                            + json.dumps(prepared["coverage"], ensure_ascii=False)
                            + "\n本轮问题："
                            + body.message,
                        },
                    ]
                    image_sources = [
                        s
                        for s in prepared["sources"]
                        if s.get("image", {}) and s["image"].get("asset")
                    ]
                    provider_settings = engine.settings
                    if (
                        image_sources
                        and engine.settings.vision_key
                        and hasattr(engine, "rich_imports")
                    ):
                        from .image_understanding import reread_tiles

                        image_parts = [{"type": "text", "text": messages[-1]["content"]}]
                        for source in image_sources[:4]:
                            _, path = engine.rich_imports.readable_asset(
                                uid, source["image"]["asset"]["id"]
                            )
                            image_parts.append(
                                {
                                    "type": "text",
                                    "text": "以下原图对应 ["
                                    + source["source_id"]
                                    + "]；以可辨认内容为准，不能编造精确数字。",
                                }
                            )
                            # Detailed OCR was already performed on all tiles. Direct re-reading is bounded.
                            for tile in reread_tiles(path):
                                image_parts.append(
                                    {
                                        "type": "text",
                                        "text": ("整图缩略概览" if tile["overview"] else "高清局部")
                                        + "，原图坐标 "
                                        + json.dumps(tile["bbox"]),
                                    }
                                )
                                image_parts.append(
                                    {
                                        "type": "image_url",
                                        "image_url": {"url": tile["data_url"], "detail": "high"},
                                    }
                                )
                        image_parts.append(
                            {
                                "type": "text",
                                "text": "本轮直接核对至多4张相关图片的整图概览及分布在图内的至多3个高清局部；概览可能看不清细字，未直接核对的区域应参考完整图片识别结果，并说明不确定项。",
                            }
                        )
                        messages[-1]["content"] = image_parts
                        provider_settings = engine.settings.vision_settings()
                    phase = "provider"
                    iterator = provider_stream(
                        engine.provider,
                        provider_settings,
                        "minutes",
                        body.message,
                        messages=messages,
                    ).__aiter__()
                    while True:
                        if cancelled.is_set() or not message_alive():
                            raise asyncio.CancelledError()
                        pending = asyncio.create_task(iterator.__anext__())
                        while not pending.done():
                            await asyncio.wait(
                                {pending, cancel_wait},
                                timeout=min(1, HEARTBEAT_SECONDS),
                                return_when=asyncio.FIRST_COMPLETED,
                            )
                            if cancelled.is_set():
                                raise asyncio.CancelledError()
                            if (
                                not pending.done()
                                and time.monotonic() - last_heartbeat >= HEARTBEAT_SECONDS
                            ):
                                last_heartbeat = time.monotonic()
                                yield ": keep-alive\n\n"
                            if (
                                not await still_authorized()
                                or not get(cid, uid)
                                or not await asyncio.to_thread(
                                    knowledge.sources_valid, uid, conversation, prepared["sources"]
                                )
                            ):
                                raise asyncio.CancelledError()
                        if cancelled.is_set() or not message_alive():
                            raise asyncio.CancelledError()
                        try:
                            raw = pending.result()
                        except StopAsyncIteration:
                            break
                        delta = guard.feed(raw)
                        if delta:
                            content += delta
                            if time.monotonic() - last_checkpoint >= 0.75:
                                with store.connect() as db:
                                    db.execute(
                                        "UPDATE chat_messages SET content=? WHERE id=? AND owner_id=?",
                                        (content, mid, uid),
                                    )
                                last_checkpoint = time.monotonic()
                            yield event("delta", {"text": delta, "message_id": mid})
                    tail = guard.finish()
                    if tail:
                        content += tail
                        yield event("delta", {"text": tail, "message_id": mid})
                if cancelled.is_set() or not message_alive():
                    raise asyncio.CancelledError()
                status = "completed"
                citations = guard.citations
                origin = (
                    "coverage_notice"
                    if prepared["notice"]
                    else "excerpts"
                    if engine.settings.llm_provider == "extractive"
                    else "model"
                )
                knowledge.save_answer(uid, cid, mid, prepared, citations, origin)
                finished_at = time.time()
                with store.connect() as db:
                    db.execute(
                        "UPDATE chat_messages SET content=?,status=?,finished_at=? WHERE id=? AND owner_id=?",
                        (content, status, finished_at, mid, uid),
                    )
                if origin == "model" and conversation["scope_type"] == "global":
                    titles.schedule(uid, cid, mid, body.message, content)
                await activity("answer", "completed", "回答已完成", answer_step)
                yield event("activity", await activity_queue.get())
                yield event(
                    "done",
                    {
                        "activity": steps,
                        "message_id": mid,
                        "coverage": prepared["coverage"],
                        "citations": citations,
                        "sources_version": prepared["sources_version"],
                        "response_origin": origin,
                        "invalid_citations_removed": guard.invalid,
                        "finished_at": finished_at,
                        "title_status": titles.fields(cid)["title_status"],
                        "scope_revision": conversation["scope_revision"],
                        "scope_snapshot": json.loads(snapshot),
                        "context_revision": conversation["context_revision"],
                    },
                )
            except (asyncio.CancelledError, GeneratorExit):
                status = "cancelled"
                error_code = "stream_cancelled"
                error_stage = phase
                raise
            except Exception as exc:
                status = "failed"
                error_code = getattr(exc, "code", "chat_failed")
                error_stage = phase
                logging.getLogger("glean.chat").warning(
                    "chat_stream_error %s",
                    json.dumps(
                        dict(
                            context,
                            http_status=200,
                            provider_status=getattr(exc, "status", None),
                            error_type=type(exc).__name__,
                            code=error_code,
                            stage=error_stage,
                        ),
                        ensure_ascii=False,
                    ),
                )
                yield event(
                    "error",
                    {
                        "message_id": mid,
                        "code": error_code,
                        "stage": error_stage,
                        "request_id": context["request_id"],
                        "message": "问答未完整完成，已有内容已保留",
                    },
                )
            finally:
                with anyio.CancelScope(shield=True):
                    if research_task and not research_task.done():
                        research_task.cancel()
                        await asyncio.gather(research_task, return_exceptions=True)
                    for step in steps:
                        if step["status"] == "running":
                            step.update(
                                status="cancelled" if status == "cancelled" else "failed",
                                label="已停止" if status == "cancelled" else "执行未完成",
                                finished_at=time.time(),
                            )
                    await asyncio.to_thread(persist_steps)
                    logging.getLogger("glean.chat").info(
                        "chat_stream_terminal %s",
                        json.dumps(
                            dict(
                                context,
                                status=status,
                                stage=phase,
                                code=error_code,
                                output_chars=len(content),
                            )
                        ),
                    )
                    cancellations.pop((cid, mid), None)
                    cancel_wait.cancel()
                    await asyncio.gather(cancel_wait, return_exceptions=True)
                    if pending and not pending.done():
                        pending.cancel()
                        await asyncio.gather(pending, return_exceptions=True)
                    try:
                        if iterator:
                            await iterator.aclose()
                    finally:
                        if prepared:
                            knowledge.save_answer(
                                uid,
                                cid,
                                mid,
                                prepared,
                                guard.citations if guard else (),
                                "coverage_notice"
                                if prepared["notice"]
                                else "excerpts"
                                if engine.settings.llm_provider == "extractive"
                                else "model",
                            )
                        with store.connect() as db:
                            db.execute(
                                "UPDATE chat_messages SET content=?,status=?,finished_at=COALESCE(finished_at,?),error_code=?,error_stage=? WHERE id=? AND owner_id=?",
                                (content, status, time.time(), error_code, error_stage, mid, uid),
                            )
                            db.execute(
                                "UPDATE conversations SET updated_at=? WHERE id=? AND owner_id=?",
                                (time.time(), cid, uid),
                            )

        return StreamingResponse(
            events(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-store",
                "X-Accel-Buffering": "no",
                "X-Request-ID": context["request_id"],
            },
        )
