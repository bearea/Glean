"""Official ASR relay with account sessions and owner-isolated recordings."""

import asyncio
import copy
import json
import logging
import math
import secrets
import time
import uuid
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import date
from typing import Literal

import anyio
from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field, field_validator

from glean.core.domain import Problem
from glean.core.doubao_cloud import cloud_session

from .account_auth import AccountAuth
from .asr_stream_metrics import StreamMetrics, persist_periodically
from .asr_stream_metrics import initialize as initialize_stream_metrics
from .asr_stream_metrics import save as save_stream_metrics
from .audio_spool import AudioSpool
from .audio_storage import install_audio
from .browser_sessions import (
    EMBEDDED_COOKIE,
    clear_embedded_cookie,
    clear_session_cookies,
    cookie_name,
    set_session_cookie,
)
from .dictation import install_dictation
from .file_asr import FileASR, install_file_asr
from .folders import FolderService, install_folders
from .hotwords import Hotwords, install_hotwords
from .knowledge import Knowledge
from .material import fields as material_fields
from .meeting_intelligence import Intelligence, install_intelligence
from .providers import capabilities as provider_capabilities
from .providers import install_providers
from .recording_context import background, install_context
from .recording_share import install_recording_share, is_public_share_read
from .result_view import LIVE_V2, NORMALIZED_V1, stream_result
from .speakers import install_speakers
from .stream_audio import PROTOCOL, StreamAudio, audio_status, decode_packet
from .temporary_dictation import install_temporary_dictation
from .voiceprints import Voiceprints, install_voiceprints

CONTRACT = "glean-asr-simple-v1"


class BatchDeleteRecordings(BaseModel):
    recording_ids: list[str] = Field(min_length=1, max_length=100)
    clear_related_chat: bool = False

    @field_validator("recording_ids")
    @classmethod
    def ids(cls, values):
        if any(not value or len(value) > 128 for value in values):
            raise ValueError("invalid_recording_ids")
        return list(dict.fromkeys(values))


class RenameRecording(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=256)
    edited_text: str | None = Field(default=None, max_length=1000000)


class CreateRecording(BaseModel):
    record_only: bool = False
    source_type: Literal["live_recording", "audio_import"] = "live_recording"
    client_recording_id: str = Field(min_length=1, max_length=128)
    title: str = Field(default="", max_length=256)
    folder_id: str | None = Field(default=None, max_length=128)
    hotwords: list[str] | None = None

    @field_validator("hotwords")
    @classmethod
    def validate_hotwords(cls, value):
        return Hotwords(items=value).items if value is not None else None


@asynccontextmanager
async def owned_provider(factory, settings, metadata, ownership):
    entered = False
    body_error = None
    try:
        async with factory(settings, metadata) as upstream:
            entered = True
            try:
                yield upstream
            except BaseException as exc:
                body_error = exc
                raise
    except BaseException as exc:
        if entered and exc is not body_error:
            ownership["cleanup_failed"] = True
        raise


def combine_segment(base, current, segment_id, offset_ms):
    result = copy.deepcopy(current)
    for utterance in result.get("utterances", []):
        for item in [utterance, *utterance.get("words", [])]:
            for key in ["start_ms", "end_ms"]:
                if isinstance(item.get(key), (int, float)):
                    item[key] += offset_ms
    result["final_source"] = "segmented_stream"
    result["segment_id"] = segment_id
    result["offset_ms"] = offset_ms
    if base:
        result["text"] = "\n".join(
            text for text in [(base.get("text") or ""), (result.get("text") or "")] if text
        )
        result["utterances"] = copy.deepcopy(base.get("utterances", [])) + result.get(
            "utterances", []
        )
        history = copy.deepcopy(base.get("previous_segments", []))
        history.append(
            {
                "segment_id": base.get("segment_id"),
                "provider_final": bool(base.get("is_final")),
                "sealed": True,
            }
        )
        result["previous_segments"] = history
    return result


def normalized(result):
    def number(value):
        return (
            value if type(value) in {int, float} and math.isfinite(value) and value >= 0 else None
        )

    items = []
    for u in result.get("utterances", []):
        additions = u.get("additions") or {}
        if isinstance(additions, str):
            try:
                additions = json.loads(additions)
            except ValueError:
                additions = {}
        speaker = u.get("speaker_id")
        if speaker is None and isinstance(additions, dict):
            speaker = additions.get("speaker_id", additions.get("speaker"))
        speaker = str(speaker) if type(speaker) in {str, int} else None
        if speaker is not None and (not speaker.strip() or speaker.lower() == "unknown"):
            speaker = None
        items.append(
            {
                "id": str(u["id"]) if type(u.get("id")) in {str, int} else None,
                "text": u.get("text", ""),
                "start_ms": number(u.get("start_time")),
                "end_ms": number(u.get("end_time")),
                "definite": u.get("definite") is True,
                "speaker_id": speaker,
                "words": [
                    {
                        "text": w.get("text", ""),
                        "start_ms": number(w.get("start_time")),
                        "end_ms": number(w.get("end_time")),
                    }
                    for w in u.get("words", [])
                    if isinstance(w, dict)
                ],
            }
        )
    return {"text": result.get("text", ""), "utterances": items}


def normalized_progress(result, previous):
    """Provider bookkeeping is retained, but only recognition content renews finishing."""
    value = normalized(result)
    progress = {
        "text": value["text"],
        "utterances": [
            {key: item for key, item in row.items() if key != "id"} for row in value["utterances"]
        ],
    }
    return value, progress, progress != previous


class Login(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=1024)
    client: str = Field(default="web", pattern="^(web|web_embedded|ios)$")


class Registration(BaseModel):
    timezone: str = Field(default="UTC", max_length=64)
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=1024)
    password_confirmation: str = Field(min_length=1, max_length=1024)


class PasswordChange(BaseModel):
    old_password: str = Field(min_length=1, max_length=1024)
    password: str = Field(min_length=1, max_length=1024)
    password_confirmation: str = Field(min_length=1, max_length=1024)


def create_app(
    settings,
    store,
    *,
    vault=None,
    session_factory=cloud_session,
    auth_manager=None,
    secure_cookies=True,
    send_timeout=10,
    audio_idle_timeout=300,
    final_wait_timeout=300,
    snapshot_interval=0.2,
):
    settings = replace(settings, doubao_asr_speaker_info=True)
    engine = Intelligence(store, settings)
    files = FileASR(store, settings, engine, normalized)
    voiceprints = Voiceprints(store, settings)
    files.voiceprints = voiceprints
    files.ensure_voiceprint_snapshot_table()
    folders = FolderService(store, engine)
    knowledge = Knowledge(store, engine)

    @asynccontextmanager
    async def lifespan(app):
        await files.recover()
        await link_imports.recover()
        voiceprint_reaper = asyncio.create_task(voiceprints.maintain())
        await rich_imports.start()
        text_imports.recover()
        temporary_dictation.start()
        from .background import run_echo_workers

        echo_task = (
            asyncio.create_task(run_echo_workers(app.state.echo)) if settings.run_echo else None
        )
        try:
            yield
        finally:
            if echo_task:
                echo_task.cancel()
                await asyncio.gather(echo_task, return_exceptions=True)
        voiceprint_reaper.cancel()
        await asyncio.gather(voiceprint_reaper, return_exceptions=True)
        await link_imports.close()
        await files.close()
        await rich_imports.close()
        await engine.close()
        await folders.close()
        await temporary_dictation.close()

    initialize_stream_metrics(store)
    app = FastAPI(
        title="Glean ASR",
        version="2",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.state.runtime = settings
    accounts = auth_manager or AccountAuth(store)
    from .library_keys import LibraryKeys, install_keys

    library_keys = LibraryKeys(store)

    def token(scope):
        header = scope.headers.get("authorization", "")
        return header[7:] if header.startswith("Bearer ") else scope.cookies.get(cookie_name(scope))

    def authorized(scope):
        return accounts.resolve(token(scope))

    def owner(request):
        return request.state.account["user"]["id"]

    def metadata(row, include_result=False):
        rid = row["id"]
        current = {}
        fields = engine.fields(rid, record_snapshot=current)
        if not current:
            raise HTTPException(status_code=404, detail="not_found")
        row = current
        has_audio = bool(row["audio_size"])
        ready = fields["chat_ready"]
        result = {
            "recording_id": rid,
            "title": row["title"],
            "source_url": row.get("source_url"),
            "created_at": row["created_at"],
            "status": row["status"],
            "has_audio": has_audio,
            "result_url": f"/api/asr/recordings/{rid}/result",
            "audio_url": f"/api/asr/recordings/{rid}/audio" if has_audio else None,
            "duration_ms": row["duration_ms"],
            "edited_text": row.get("edited_text"),
            "recording_context": background(row),
            **fields,
            **material_fields(row),
            **folders.fields(row),
            "chat_ready": ready,
            "chat_unavailable_reason": None
            if ready
            else "minutes_quality_issue"
            if fields.get("summary_quality_issue")
            else "minutes_not_ready",
        }
        source = row.get("latest_result") or {}
        source = json.loads(source) if isinstance(source, str) else source
        if source.get("rich_document"):
            result["rich_document_state"] = source["rich_document"]["state"]
            result["image_coverage"] = source["rich_document"]["coverage"]
            result["chat_ready"] = True
            result["chat_unavailable_reason"] = None
        if include_result:
            result.update(latest_result=row["latest_result"], error=row["error"])
        return result

    async def send(ws, payload):
        try:
            await asyncio.wait_for(ws.send_json(payload), send_timeout)
        except TimeoutError as exc:
            raise Problem(
                "client_slow", "客户端接收超时，现有结果已保存", 503, {"local_stage": "client_send"}
            ) from exc

    def same_origin(scope):
        origin = scope.headers.get("origin")
        host = scope.headers.get("host", "")
        return not origin or origin in {"http://" + host, "https://" + host}

    @app.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        trace = secrets.token_hex(16)
        route = getattr(request.scope.get("route"), "path", "unknown")
        logging.getLogger("glean.chat").warning(
            "request_validation_error %s",
            json.dumps(
                {
                    "request_id": trace,
                    "status": 422,
                    "code": "invalid_request",
                    "stage": "validation",
                    "route": route,
                }
            ),
        )
        return JSONResponse(
            {
                "error": {
                    "code": "invalid_request",
                    "message": "请求参数不正确，请刷新后重试",
                    "stage": "validation",
                    "request_id": trace,
                }
            },
            422,
            headers={"X-Request-ID": trace},
        )

    @app.middleware("http")
    async def auth(request, call_next):
        if not same_origin(request):
            return JSONResponse({"error": {"code": "foreign_origin"}}, 403)
        if request.method in {"GET", "HEAD"} and not request.url.path.startswith(
            ("/api/", "/health")
        ):
            response = await call_next(request)
            response.headers["Referrer-Policy"] = "no-referrer"
            response.headers["X-Content-Type-Options"] = "nosniff"
            return response
        public_share = is_public_share_read(request)
        if (
            not public_share
            and request.url.path
            not in {
                "/health",
                "/api/health",
                "/api/setup",
                "/",
                "/api/auth/login",
                "/api/auth/register",
            }
            and not (
                request.method == "GET"
                and request.url.path.startswith(
                    (
                        "/api/asr/file-source/",
                        "/api/asr/dictation-source/",
                        "/api/asr/voiceprint-source/",
                    )
                )
            )
        ):
            bearer = request.headers.get("authorization", "")
            if bearer.startswith("Bearer gln_"):
                allowed = (
                    request.url.path.startswith("/api/import/v1/")
                    or request.url.path.startswith("/api/knowledge/v1/")
                    and (
                        request.method == "GET"
                        or request.method == "POST"
                        and request.url.path.rsplit("/", 1)[-1]
                        in {"scopes", "search", "read", "scan"}
                    )
                )
                if not allowed:
                    return JSONResponse({"error": {"code": "api_key_read_only"}}, 403)
                try:
                    request.state.account = await asyncio.to_thread(
                        library_keys.resolve, bearer[7:]
                    )
                except HTTPException as exc:
                    return JSONResponse({"error": {"code": "key_rate_limit"}}, exc.status_code)
            else:
                request.state.account = await asyncio.to_thread(authorized, request)
            if (
                request.state.account
                and request.state.account.get("api_key_id")
                and request.url.path.startswith("/api/import/v1/")
                and "imports:write" not in request.state.account.get("permissions", [])
            ):
                return JSONResponse({"error": {"code": "imports_capability_required"}}, 403)
            if not request.state.account:
                return JSONResponse({"error": {"code": "unauthenticated"}}, 401)
            if (
                request.state.account.get("api_key_id")
                and request.url.path.startswith("/api/knowledge/v1/")
                and not request.url.path.startswith("/api/knowledge/v1/echo/")
                and request.url.path
                not in {"/api/knowledge/v1/capabilities", "/api/knowledge/v1/openapi.json"}
                and "knowledge:read" not in request.state.account.get("permissions", [])
            ):
                return JSONResponse({"error": {"code": "knowledge_capability_required"}}, 403)
        response = await call_next(request)
        account = getattr(request.state, "account", None)
        # Keep the browser cookie aligned with the server's sliding expiration.
        name = cookie_name(request)
        if (
            account
            and not request.headers.get("authorization")
            and request.cookies.get(name)
            and request.url.path not in {"/api/auth/logout", "/api/auth/password"}
        ):
            set_session_cookie(
                response,
                request.cookies[name],
                max(1, int(account["expires_at"] - time.time())),
                secure=secure_cookies,
                embedded=name == EMBEDDED_COOKIE,
            )
        if public_share:
            response.headers["Referrer-Policy"] = "no-referrer"
            response.headers["X-Robots-Tag"] = "noindex, nofollow"
        response.headers.setdefault("Cache-Control", "no-store")
        return response

    @app.get("/health")
    @app.get("/api/health")
    def health():
        return {"ok": True, "service": "glean-web-api"}

    @app.post("/api/auth/login")
    async def login(body: Login, request: Request):
        result = await asyncio.to_thread(
            accounts.login,
            body.username,
            body.password,
            request.client.host if request.client else "unknown",
        )
        if "error" in result:
            return JSONResponse({"error": {"code": result["error"]}}, result["status"])
        raw = result["access_token"]
        response = JSONResponse({**result, "access_token": raw if body.client == "ios" else None})
        if body.client != "ios":
            set_session_cookie(
                response,
                raw,
                accounts.session_seconds,
                secure=secure_cookies,
                embedded=body.client == "web_embedded",
            )
        # Same-site iframes share a partition with their ordinary top-level page.
        # A successful ordinary login must replace a stale embedded cookie too.
        if body.client == "web" and EMBEDDED_COOKIE in request.cookies:
            clear_embedded_cookie(response)
        return response

    registration_slots = asyncio.Semaphore(2)

    @app.post("/api/auth/register")
    async def register(request: Request):
        if not settings.allow_setup or not await asyncio.to_thread(accounts.empty):
            return JSONResponse(
                {"error": {"code": "registration_disabled", "message": "暂不支持注册"}}, 403
            )
        try:
            body = Registration.model_validate_json(await request.body())
        except ValueError:
            return JSONResponse({"error": {"code": "invalid_registration"}}, 422)
        async with registration_slots:
            result = await asyncio.to_thread(
                accounts.register,
                body.username,
                body.password,
                body.password_confirmation,
                request.client.host if request.client else "unknown",
                first_only=True,
                timezone=body.timezone,
            )
        if "error" in result:
            return JSONResponse({"error": {"code": result["error"]}}, result["status"])
        response = JSONResponse(
            {
                "user": result["user"],
                "expires_at": result["expires_at"],
                "library_timezone": store.zone.key,
            }
        )
        set_session_cookie(
            response, result["access_token"], accounts.session_seconds, secure=secure_cookies
        )
        return response

    @app.get("/api/setup")
    def setup():
        return {
            "first_run": settings.allow_setup and accounts.empty(),
            **provider_capabilities(settings),
        }

    @app.post("/api/auth/password")
    async def change_password(body: PasswordChange, request: Request):
        async with registration_slots:
            result = await asyncio.to_thread(
                accounts.change_password,
                owner(request),
                body.old_password,
                body.password,
                body.password_confirmation,
                request.client.host if request.client else "unknown",
            )
        if "error" in result:
            messages = {
                "weak_registration_password": "新密码需为8–64位，至少包含英文字母和数字，可使用英文符号，不含空格",
                "password_confirmation_mismatch": "两次输入的新密码不一致",
                "invalid_old_password": "旧密码不正确",
                "password_change_rate_limited": "旧密码尝试过于频繁，请稍后再试",
                "password_changed_concurrently": "密码已发生变化，请重新登录后再试",
            }
            return JSONResponse(
                {"error": {"code": result["error"], "message": messages[result["error"]]}},
                result["status"],
            )
        response = JSONResponse({"user": result["user"], "expires_at": result["expires_at"]})
        set_session_cookie(
            response,
            result["access_token"],
            accounts.session_seconds,
            secure=secure_cookies,
            embedded=cookie_name(request) == EMBEDDED_COOKIE,
        )
        return response

    @app.get("/api/auth/me")
    def me(request: Request):
        return {**request.state.account, "library_timezone": store.zone.key}

    @app.post("/api/auth/logout")
    async def logout(request: Request):
        await asyncio.to_thread(accounts.logout, token(request))
        response = JSONResponse({"ok": True})
        clear_session_cookies(response, secure=secure_cookies)
        return response

    @app.get("/api/asr/identity")
    def retired():
        return JSONResponse({"error": {"code": "device_auth_retired"}}, 410)

    @app.get("/api/asr/capabilities")
    def capabilities():
        return {
            "scope_selector_versions": [1, 2],
            "contract": CONTRACT,
            "stream_result_views": [NORMALIZED_V1, LIVE_V2],
            "format": "pcm_s16le",
            "sample_rate": 16000,
            "channels": 1,
            "packet_ms": 150,
            "packet_samples": 2400,
            "packet_bytes": 4800,
            "max_packet_bytes": 6400,
            "speaker_info": True,
            "snapshot": "full",
            "audio_stored": True,
            "stream_audio_protocols": [PROTOCOL],
            "speaker_group_assignment_url": "/api/asr/recordings/{recording_id}/speakers/{speaker_id}/assignment",
            "update_all_url": "/api/asr/recordings/{recording_id}/update-all",
            "ai_generation_state": "products-v1",
            "recording_context": True,
            "utterance_speaker_assignment": True,
            "link_import": {"enabled": settings.file_ready},
            "rich_documents": {
                "enabled": settings.rich_documents_enabled,
                "formats": ["txt", "md", "markdown", "html", "htm", "docx", "zip"],
                "max_image_bytes": 10 * 1024 * 1024,
                "max_file_bytes": 100 * 1024 * 1024,
                "max_images": 100,
                "schema_version": 1,
            },
            "text_import": {
                "enabled": True,
                "formats": ["txt", "md", "markdown"],
                "max_file_bytes": 5 * 1024 * 1024,
                "max_text_bytes": 1024 * 1024 - 16384,
            },
            "chat_runtime_timezone": store.zone.key,
            "recording_delete_mode": "soft",
            "trash_url": "/api/asr/recordings/{recording_id}/trash",
            "restore_url": "/api/asr/recordings/{recording_id}/restore",
        }

    current_hotwords = install_hotwords(app, store, owner)
    install_speakers(app, store, owner, engine)
    install_voiceprints(app, voiceprints, owner)
    from .voiceprint_excerpts import install_excerpts

    install_excerpts(app, voiceprints, owner)
    app.state.voiceprints = voiceprints
    install_context(app, store, owner, metadata)
    active_audio = set()
    recording_handlers = {}
    recording_claim_locks = {}
    install_dictation(
        app,
        settings,
        session_factory=session_factory,
        authorized=authorized,
        same_origin=same_origin,
        send=send,
        active_audio=active_audio,
        hotwords=current_hotwords,
    )
    temporary_dictation = install_temporary_dictation(
        app, settings, owner, authorized, active_audio
    )

    @app.post("/api/asr/recordings", status_code=201)
    async def create(body: CreateRecording, request: Request):
        words = body.hotwords if body.hotwords is not None else current_hotwords(owner(request))
        try:
            row = await asyncio.to_thread(
                store.create,
                body.client_recording_id,
                body.title,
                owner(request),
                body.folder_id,
                body.source_type,
            )
        except ValueError:
            return JSONResponse({"error": {"code": "folder_not_found"}}, 404)
        rid = row["id"]
        if row.get("deleted_at") is not None:
            return JSONResponse({"error": {"code": "recording_deleted"}}, 409)
        with store.connect() as db:
            db.execute(
                "UPDATE recordings SET hotwords=? WHERE id=? AND owner_id=? AND status='created'",
                (json.dumps(words, ensure_ascii=False), rid, owner(request)),
            )
            if body.record_only:
                db.execute(
                    """UPDATE recordings SET status='capture_only',recorded_at=created_at
                    WHERE id=? AND owner_id=? AND source_type='live_recording' AND status='created'""",
                    (rid, owner(request)),
                )
        return {
            "recording_id": rid,
            "stream_url": f"/api/asr/recordings/{rid}/stream",
            "result_url": f"/api/asr/recordings/{rid}/result",
            "folder_id": row.get("folder_id"),
            "folder_source": row.get("folder_source", "none"),
        }

    @app.get("/api/asr/recordings")
    async def listing(
        request: Request,
        limit: int = 20,
        cursor: str | None = None,
        folder: str = "all",
        q: str = "",
        date_from: str | None = None,
        date_to: str | None = None,
        folder_ids: list[str] | None = Query(default=None, max_length=100),
    ):
        if not 1 <= limit <= 100:
            return JSONResponse({"error": {"code": "invalid_limit"}}, 422)
        if len(q) > 200 or cursor and len(cursor) > 512:
            return JSONResponse({"error": {"code": "invalid_query"}}, 422)
        try:
            dates = []
            for value in (date_from, date_to):
                parsed = date.fromisoformat(value) if value is not None else None
                if parsed and parsed.isoformat() != value:
                    raise ValueError("invalid_date")
                dates.append(parsed)
            start, end = dates
            if start and end and start > end or end == date.max:
                raise ValueError("invalid_date_range")
        except ValueError:
            return JSONResponse({"error": {"code": "invalid_date_range"}}, 422)
        if folder_ids is not None:
            if any(not fid or len(fid) > 128 or fid == "all" for fid in folder_ids):
                return JSONResponse({"error": {"code": "invalid_folder_filter"}}, 422)
            folder_ids = sorted(set(folder_ids))
            with store.connect() as db:
                for fid in folder_ids:
                    if (
                        fid != "unfiled"
                        and not db.execute(
                            "SELECT 1 FROM folders WHERE deleted_at IS NULL AND id=? AND owner_id=?",
                            (fid, owner(request)),
                        ).fetchone()
                    ):
                        return JSONResponse({"error": {"code": "not_found"}}, 404)
        if folder not in {"all", "unfiled"}:
            with store.connect() as db:
                found = db.execute(
                    "SELECT 1 FROM folders WHERE deleted_at IS NULL AND id=? AND owner_id=?",
                    (folder, owner(request)),
                ).fetchone()
            if not found:
                return JSONResponse({"error": {"code": "not_found"}}, 404)
        try:
            rows, next_cursor = await asyncio.to_thread(
                store.listing,
                owner(request),
                limit,
                cursor,
                folder,
                q.strip(),
                start,
                end,
                folder_ids,
            )
        except ValueError:
            return JSONResponse({"error": {"code": "invalid_cursor"}}, 422)
        return {
            "items": [
                {
                    k: v
                    for k, v in metadata(row).items()
                    if k not in {"minutes", "mindmap", "edited_text"}
                }
                for row in rows
            ],
            "next_cursor": next_cursor,
            "has_more": next_cursor is not None,
        }

    @app.delete("/api/asr/recordings/{rid}", status_code=204)
    async def delete_recording(rid: str, request: Request, clear_related_chat: bool = False):
        uid = owner(request)
        if not store.get(rid, uid):
            with store.connect() as db:
                prior = db.execute(
                    "SELECT is_soft_deleted FROM recordings WHERE id=? AND owner_id=? AND deleted_at IS NOT NULL",
                    (rid, uid),
                ).fetchone()
            return (
                Response(status_code=204)
                if prior and prior["is_soft_deleted"]
                else JSONResponse({"error": {"code": "not_found"}}, 404)
            )
        lock = store.audio_locks.setdefault(uid, asyncio.Lock())
        if lock.locked():
            return JSONResponse({"error": {"code": "recording_audio_busy"}}, 409)
        async with lock:
            try:
                row = knowledge.delete_recording(uid, rid, clear_related_chat)
            except Problem as exc:
                return JSONResponse(
                    {"error": {"code": exc.code, "message": exc.message}}, exc.status
                )
            if not row:
                return JSONResponse({"error": {"code": "not_found"}}, 404)
            engine.cancel_recording(rid)
            if rid in files.tasks:
                files.tasks[rid].cancel()
        return Response(status_code=204)

    @app.post("/api/asr/recordings/{rid}/trash")
    async def trash_recording(rid: str, request: Request, clear_related_chat: bool = False):
        result = await delete_recording(rid, request, clear_related_chat)
        if result.status_code != 204:
            return result
        with store.connect() as db:
            row = db.execute(
                "SELECT deleted_at,is_soft_deleted FROM recordings WHERE id=? AND owner_id=?",
                (rid, owner(request)),
            ).fetchone()
        return {
            "recording_id": rid,
            "deleted_at": row["deleted_at"],
            "delete_mode": "soft",
            "restorable": bool(row["is_soft_deleted"]),
        }

    @app.post("/api/asr/recordings/{rid}/restore")
    async def restore_recording(rid: str, request: Request):
        uid = owner(request)
        with store.connect() as db:
            owned = db.execute(
                "SELECT 1 FROM recordings WHERE id=? AND owner_id=?", (rid, uid)
            ).fetchone()
        if not owned:
            return JSONResponse({"error": {"code": "not_found"}}, 404)
        lock = store.audio_locks.setdefault(uid, asyncio.Lock())
        if lock.locked():
            return JSONResponse({"error": {"code": "recording_audio_busy"}}, 409)
        async with lock:
            try:
                row = knowledge.restore_recording(uid, rid)
            except Problem as exc:
                return JSONResponse(
                    {"error": {"code": exc.code, "message": exc.message}}, exc.status
                )
        return metadata(row)

    @app.post("/api/asr/recordings/trash")
    @app.post("/api/asr/recordings/batch-delete")
    async def batch_delete_recordings(body: BatchDeleteRecordings, request: Request):
        uid = owner(request)
        deleted = []
        already_deleted = []
        failed = []
        for rid in body.recording_ids:
            with store.connect() as db:
                prior = db.execute(
                    "SELECT deleted_at FROM recordings WHERE id=? AND owner_id=?", (rid, uid)
                ).fetchone()
            if prior and prior["deleted_at"] is not None:
                already_deleted.append(rid)
                continue
            try:
                response = await delete_recording(rid, request, body.clear_related_chat)
            except Exception:
                failed.append({"recording_id": rid, "status": 500, "code": "delete_failed"})
                continue
            if response.status_code == 204:
                deleted.append(rid)
            else:
                payload = json.loads(response.body)
                failed.append(
                    {
                        "recording_id": rid,
                        "status": response.status_code,
                        "code": payload["error"]["code"],
                    }
                )
        return {
            "delete_mode": "soft",
            "deleted": deleted,
            "already_deleted": already_deleted,
            "failed": failed,
        }

    @app.patch("/api/asr/recordings/{rid}")
    async def rename(rid: str, body: RenameRecording, request: Request):
        if not store.get(rid, owner(request)):
            return JSONResponse({"error": {"code": "not_found"}}, 404)
        record = store.get(rid, owner(request))
        raw = record.get("latest_result") or {}
        raw = json.loads(raw) if isinstance(raw, str) else raw
        if "edited_text" in body.model_fields_set and raw.get("rich_document"):
            return JSONResponse(
                {
                    "error": {
                        "code": "rich_document_edit_required",
                        "message": "图文文稿请使用图文编辑，避免丢失图片",
                    }
                },
                409,
            )
        if not body.model_fields_set:
            return JSONResponse({"error": {"code": "empty_update"}}, 422)
        if "title" in body.model_fields_set and (
            body.title is None or not body.title.strip() or any(ord(c) < 32 for c in body.title)
        ):
            return JSONResponse({"error": {"code": "invalid_title"}}, 422)
        with store.connect() as db:
            if body.title is not None:
                db.execute(
                    "UPDATE recordings SET title=?,title_user_set=1 WHERE id=? AND owner_id=?",
                    (body.title.strip(), rid, owner(request)),
                )
            if "edited_text" in body.model_fields_set:
                db.execute(
                    "UPDATE recordings SET edited_text=? WHERE id=? AND owner_id=?",
                    (body.edited_text, rid, owner(request)),
                )
        return metadata(store.get(rid, owner(request)))

    @app.get("/api/asr/recordings/{rid}")
    @app.get("/api/asr/recordings/{rid}/result")
    async def get(rid: str, request: Request):
        row = await asyncio.to_thread(store.get, rid, owner(request))
        if not row:
            return JSONResponse({"error": {"code": "not_found"}}, 404)
        return await asyncio.to_thread(metadata, row, include_result=True)

    from .echo import install_echo

    install_echo(app, store, settings, owner)
    install_keys(app, library_keys, owner)
    from .knowledge_api import install_knowledge_api

    install_knowledge_api(app, knowledge, owner)
    install_audio(app, store, owner, settings.audio_quota_exempt_owner_ids)
    install_intelligence(app, engine, owner, authorized)
    install_file_asr(app, files, owner)
    from .captions import install_captions

    install_captions(app, store, engine, owner, metadata)
    install_folders(app, folders, owner, metadata)
    from .text_import import TextImports, install_text_imports

    text_imports = TextImports(store, engine, settings)
    install_text_imports(app, text_imports, owner, metadata)
    from .rich_imports import RichImports, install_rich_imports

    rich_imports = RichImports(store, engine, settings, metadata)
    engine.rich_imports = rich_imports
    if getattr(app.state, "echo", None):
        app.state.echo.rich_imports = rich_imports
        rich_imports.echo = app.state.echo
    install_rich_imports(app, rich_imports, owner, metadata)
    install_recording_share(app, store, rich_imports.assets, owner)
    from .import_api import install_import_api

    install_import_api(app, text_imports, files, owner, metadata, current_hotwords)
    from .link_import import install_link_imports

    link_imports = install_link_imports(app, store, files, owner, metadata, current_hotwords)
    if vault is not None:

        def apply(value):
            nonlocal settings
            settings = replace(value, doubao_asr_speaker_info=True)
            app.state.runtime = settings
            app.state.echo.config = settings
            for client in (
                engine,
                files,
                voiceprints,
                temporary_dictation,
                text_imports,
                rich_imports,
            ):
                client.settings = settings

        def busy():
            if (
                active_audio
                or files.tasks
                or engine.tasks
                or engine.chat_cancellations
                or rich_imports.active
                or link_imports.tasks
                or any(lock.locked() for lock in voiceprints.locks.values())
            ):
                return True
            with store.connect() as db:
                return any(
                    db.execute(f"SELECT 1 FROM {table} WHERE state='leased' LIMIT 1").fetchone()
                    for table in ("echo_jobs", "echo_tracking_jobs")
                )

        install_providers(app, store, owner, vault, apply, busy)

    @app.get("/api/asr/recordings/{rid}/recovery-status")
    async def recovery_status(rid: str, request: Request):
        def read():
            with store.connect() as db:
                return db.execute(
                    "SELECT deleted_at FROM recordings WHERE id=? AND owner_id=?",
                    (rid, owner(request)),
                ).fetchone()

        row = await asyncio.to_thread(read)
        return (
            {"dismissed": row["deleted_at"] is not None}
            if row
            else JSONResponse({"error": {"code": "not_found"}}, 404)
        )

    @app.get("/api/asr/recordings/{rid}/audio-status")
    async def stored_audio_status(rid: str, request: Request):
        result = await asyncio.to_thread(audio_status, store, owner(request), rid)
        return result if result is not None else JSONResponse({"error": {"code": "not_found"}}, 404)

    @app.get("/api/asr/recordings/{rid}/diagnostics")
    async def stream_diagnostics(rid: str, request: Request):
        uid = owner(request)
        if not store.get(rid, uid):
            return JSONResponse({"error": {"code": "not_found"}}, 404)
        with store.connect() as db:
            row = db.execute(
                "SELECT updated_at,payload FROM asr_stream_diagnostics WHERE recording_id=? AND owner_id=?",
                (rid, uid),
            ).fetchone()
        return {
            "recording_id": rid,
            "available": bool(row),
            "updated_at": row["updated_at"] if row else None,
            "diagnostics": json.loads(row["payload"]) if row else None,
        }

    @app.websocket("/api/asr/recordings/{rid}/stream")
    async def stream(ws: WebSocket, rid: str):
        if settings.asr_provider == "disabled":
            await ws.close(4403)
            return
        if not same_origin(ws):
            await ws.close(4403)
            return
        account = await asyncio.to_thread(authorized, ws)
        if not account:
            await ws.close(4401)
            return
        uid = account["user"]["id"]
        if not await asyncio.to_thread(store.get, rid, uid):
            await ws.close(4404)
            return
        offered = ws.headers.get("sec-websocket-protocol", "")
        await ws.accept(
            subprotocol=CONTRACT if CONTRACT in [p.strip() for p in offered.split(",")] else None
        )
        views = ws.query_params.getlist("result_view")
        if views and (len(views) != 1 or views[0] not in {NORMALIZED_V1, LIVE_V2}):
            await send(
                ws,
                {
                    "type": "error",
                    "code": "invalid_result_view",
                    "stage": "open",
                    "message": "不支持的结果投影",
                },
            )
            await ws.close(4400)
            return
        result_view = views[0] if views else None
        resume = ws.query_params.get("resume") == "1"
        archive_protocol = ws.query_params.get("audio_protocol")
        if archive_protocol and (archive_protocol != PROTOCOL or resume):
            await send(
                ws,
                {
                    "type": "error",
                    "code": "invalid_audio_protocol",
                    "message": "不支持的原音保存协议",
                },
            )
            await ws.close(4400)
            return
        segment_id = ws.query_params.get("segment_id") if resume else str(uuid.uuid4())
        try:
            offset_ms = float(ws.query_params.get("offset_ms", "0")) if resume else 0
            if resume and (
                str(uuid.UUID(segment_id)) != segment_id.lower()
                or not math.isfinite(offset_ms)
                or offset_ms < 0
            ):
                raise ValueError()
        except (ValueError, TypeError, AttributeError):
            await send(
                ws,
                {
                    "type": "error",
                    "code": "invalid_segment",
                    "stage": "open",
                    "message": "恢复录音参数无效",
                },
            )
            await ws.close(4400)
            return
        claim_lock = recording_claim_locks.setdefault(uid, asyncio.Lock())
        handler_done = asyncio.Event()
        base = None
        async with claim_lock:
            if resume and await asyncio.to_thread(store.segment_exists, rid, segment_id):
                await send(
                    ws,
                    {
                        "type": "error",
                        "code": "segment_already_claimed",
                        "stage": "open",
                        "message": "本次恢复已接管，请勿重复提交",
                    },
                )
                await ws.close(4409)
                return
            previous = recording_handlers.get(uid)
            if uid in active_audio and (not resume or not previous or previous["rid"] != rid):
                await send(
                    ws,
                    {
                        "type": "error",
                        "code": "microphone_in_use",
                        "message": "已有其他实时录音或听写，请先停止",
                    },
                )
                await ws.close(4409)
                return
            if previous:
                previous["handoff"] = True
                previous["task"].cancel()
                await previous["done"].wait()
            active_audio.add(uid)
            try:
                began = True if resume else await asyncio.to_thread(store.begin, rid, uid)
                claimed = (
                    await asyncio.to_thread(
                        store.claim_segment, rid, uid, segment_id, offset_ms, resume
                    )
                    if began
                    else None
                )
            except Problem as exc:
                active_audio.discard(uid)
                await send(
                    ws, {"type": "error", "code": exc.code, "stage": "open", "message": exc.message}
                )
                await ws.close(4409)
                return
            except BaseException:
                active_audio.discard(uid)
                raise
            if claimed is None:
                active_audio.discard(uid)
                await send(
                    ws,
                    {
                        "type": "error",
                        "code": "stream_not_available",
                        "stage": "open",
                        "message": "录音已结束或暂不支持恢复",
                    },
                )
                await ws.close(4409)
                return
            base = claimed["base"]
            recording_handlers[uid] = {
                "rid": rid,
                "task": asyncio.current_task(),
                "done": handler_done,
                "handoff": False,
            }
        try:
            await send(
                ws,
                {
                    "type": "open",
                    "recording_id": rid,
                    **({"audio_protocol": PROTOCOL} if archive_protocol else {}),
                    **({"segment_id": segment_id, "offset_ms": offset_ms} if resume else {}),
                    **({"result_view": result_view} if result_view else {}),
                },
            )
        except BaseException:
            try:
                await asyncio.to_thread(store.stop, rid, "disconnected", None, segment_id)
            finally:
                entry = recording_handlers.get(uid, {})
                if not entry.get("handoff"):
                    active_audio.discard(uid)
                recording_handlers.pop(uid, None)
                handler_done.set()
            return
        archive = (
            StreamAudio(store, uid, rid, settings.audio_quota_exempt_owner_ids)
            if archive_protocol
            else None
        )
        archive_task = None

        async def finalize_archive(command):
            try:
                receipt = await archive.finish(command.get("packets"), command.get("samples"))
                await send(ws, {"type": "audio_saved", "recording_id": rid, **receipt})
            except Exception as exc:
                code = (
                    "audio_quota_exceeded"
                    if isinstance(exc, ValueError) and str(exc) == "audio_quota_exceeded"
                    else "audio_storage_unavailable"
                )
                try:
                    await send(
                        ws,
                        {
                            "type": "audio_pending",
                            "recording_id": rid,
                            "code": code,
                            "message": "云端原音尚未确认完整，请保留本机副本",
                        },
                    )
                except Exception:
                    pass

        queue = AudioSpool()
        final_saved = False
        cancelled = asyncio.Event()
        tasks = []
        outcome = "disconnected"
        audit_task = None
        metrics = StreamMetrics()
        metrics.client = {
            "protocol": CONTRACT if CONTRACT in [p.strip() for p in offered.split(",")] else None,
            "bundle_version": None,
        }
        audit_stop = asyncio.Event()

        async def persist_metrics():
            try:
                await asyncio.to_thread(save_stream_metrics, store, rid, uid, metrics.snapshot())
            except Exception:
                logging.getLogger("glean.asr").warning(
                    "stream_diagnostics_write_failed recording_id=%s", rid
                )

        finish_requested = False
        last_audio_at = time.monotonic()
        finish_received_at = None
        last_result_at = None
        last_result_progress = None

        async def read():
            nonlocal finish_requested, last_audio_at, finish_received_at, archive_task
            finish_seen = False
            while True:
                msg = await ws.receive()
                if msg["type"] == "websocket.disconnect":
                    metrics.mark("browser_received_close_ms", close_code=msg.get("code"))
                    raise WebSocketDisconnect(code=msg.get("code", 1005))
                if msg.get("bytes") is not None:
                    if finish_seen:
                        raise Problem("audio_after_finish", "finish后不再接受音频", 422)
                    pcm = msg["bytes"]
                    if archive:
                        try:
                            sequence, start, pcm = decode_packet(pcm)
                        except ValueError as exc:
                            raise Problem("invalid_audio", "音频分块格式无效", 422) from exc
                        archive.enqueue(sequence, start, pcm)
                    if not pcm or len(pcm) % 2 or len(pcm) > 6400:
                        raise Problem(
                            "invalid_audio",
                            "需要16k单声道PCM16LE，推荐150ms/4800字节，单包最多6400字节",
                            422,
                        )
                    last_audio_at = time.monotonic()
                    metrics.received(pcm)
                    queued_at = time.monotonic()
                    await queue.put(pcm)
                    metrics.enqueued(len(pcm), queue.qsize(), (time.monotonic() - queued_at) * 1000)
                else:
                    try:
                        command = json.loads(msg.get("text", ""))
                    except ValueError:
                        raise Problem("invalid_control", "控制消息必须是JSON", 422)
                    if not isinstance(command, dict):
                        raise Problem("invalid_control", "控制消息必须是JSON对象", 422)
                    if command.get("type") == "cancel":
                        cancelled.set()
                        return
                    if command.get("type") != "finish":
                        raise Problem("invalid_control", "仅支持finish或cancel", 422)
                    if not finish_seen:
                        finish_seen = True
                        finish_requested = True
                        finish_received_at = time.monotonic()
                        metrics.mark("finish_received_ms")
                        await queue.put(None)
                        if archive:
                            archive_task = asyncio.create_task(finalize_archive(command))
                    # Continue reading cancel/disconnect while upstream drains.

        async def relay():
            async with owned_provider(
                session_factory,
                settings,
                {
                    "audio_session_id": segment_id if resume else rid,
                    "segment_id": segment_id,
                    "hotwords": json.loads(store.get(rid, uid)["hotwords"]),
                },
                recording_handlers[uid],
            ) as upstream:
                if resume:
                    await send(
                        ws,
                        {
                            "type": "ready",
                            "recording_id": rid,
                            "segment_id": segment_id,
                            "offset_ms": offset_ms,
                        },
                    )
                metrics.provider = {
                    key: getattr(upstream, key, None) for key in ["request_id", "logid"]
                }
                metrics.mark("upstream_ready_ms")

                async def feed():
                    sequence = samples = 0
                    while True:
                        pcm = await queue.get()
                        if pcm is None:
                            await upstream.end(sequence, samples)
                            metrics.mark("finish_sent_ms")
                            return
                        metrics.dequeued(len(pcm))
                        sequence += 1
                        send_started = time.monotonic()
                        metrics.sending(sequence, len(pcm))
                        try:
                            await upstream.send_audio(sequence, samples, pcm)
                        except BaseException as exc:
                            metrics.send_failed(type(exc).__name__)
                            raise
                        metrics.sent(len(pcm), (time.monotonic() - send_started) * 1000)
                        samples += len(pcm) // 2

                pending_output = None
                output_ready = asyncio.Event()
                final_delivered = asyncio.Event()

                def offer_output(payload):
                    nonlocal pending_output
                    # Every result is a complete persisted snapshot. Replace only
                    # unsent intermediate snapshots; final is never synthesized.
                    pending_output = payload
                    output_ready.set()

                async def deliver():
                    nonlocal pending_output
                    while True:
                        await output_ready.wait()
                        payload = pending_output
                        pending_output = None
                        output_ready.clear()
                        client_send_started = time.monotonic()
                        wire = await asyncio.to_thread(
                            json.dumps, payload, ensure_ascii=False, separators=(",", ":")
                        )
                        metrics.maximum(
                            "client_result_encode_ms",
                            (time.monotonic() - client_send_started) * 1000,
                        )
                        await ws.send_text(wire)
                        metrics.counts["client_result_count"] = (
                            metrics.counts.get("client_result_count", 0) + 1
                        )
                        metrics.counts["client_result_bytes"] = metrics.counts.get(
                            "client_result_bytes", 0
                        ) + len(wire.encode())
                        metrics.maximum(
                            "client_result_send_ms", (time.monotonic() - client_send_started) * 1000
                        )
                        if payload.get("is_final"):
                            metrics.mark("client_final_send_completed_ms")
                            final_delivered.set()
                            return

                pending_result = None
                result_ready = asyncio.Event()
                final_received = asyncio.Event()
                result_final_saved = asyncio.Event()
                persistence_idle = asyncio.Event()
                persistence_idle.set()

                async def results():
                    nonlocal pending_result, last_result_at, last_result_progress
                    try:
                        async for msg in upstream.messages():
                            if msg["type"] == "waiting":
                                offer_output(
                                    {
                                        "type": "waiting",
                                        "stage": msg["stage"],
                                        "message": "识别仍在等待，可继续等待或结束等待",
                                    }
                                )
                                continue
                            metrics.counts["result_count"] += 1
                            if "first_provider_result_ms" not in metrics.times:
                                metrics.mark("first_provider_result_ms")
                            metrics.mark("last_provider_result_ms")
                            raw = msg["raw_result"]
                            normalize_started = time.monotonic()
                            normalized_result, progress, changed = await asyncio.to_thread(
                                normalized_progress, raw, last_result_progress
                            )
                            if changed:
                                last_result_at = time.monotonic()
                                last_result_progress = progress
                                metrics.mark("last_valid_result_ms")
                            metrics.maximum(
                                "result_prepare_ms", (time.monotonic() - normalize_started) * 1000
                            )
                            if pending_result is not None:
                                metrics.counts["result_snapshots_coalesced"] = (
                                    metrics.counts.get("result_snapshots_coalesced", 0) + 1
                                )
                            pending_result = {
                                "type": "result",
                                **normalized_result,
                                "raw_result": raw,
                                "is_final": msg["type"] == "final" and finish_requested,
                                "request_id": msg["request_id"],
                                "logid": msg["logid"],
                            }
                            persistence_idle.clear()
                            result_ready.set()
                            if pending_result["is_final"]:
                                final_received.set()
                            if msg["type"] == "final" and not finish_requested:
                                raise Problem(
                                    "segment_ended_early",
                                    "识别会话提前结束，文字已保留，可手动继续",
                                    409,
                                )
                    except Exception:
                        waiter = asyncio.create_task(persistence_idle.wait())
                        try:
                            await asyncio.wait({waiter}, timeout=3.5)
                        finally:
                            if not waiter.done():
                                waiter.cancel()
                            await asyncio.gather(waiter, return_exceptions=True)
                        raise
                    await result_final_saved.wait()

                async def persist_results():
                    nonlocal final_saved, pending_result
                    last_saved = 0.0
                    while True:
                        await result_ready.wait()
                        delay = last_saved + snapshot_interval - time.monotonic()
                        if delay > 0 and not final_received.is_set():
                            try:
                                await asyncio.wait_for(final_received.wait(), delay)
                            except asyncio.TimeoutError:
                                pass
                        result = pending_result
                        pending_result = None
                        result_ready.clear()
                        delay = 0.1
                        while True:
                            try:
                                if "first_result_save_ms" not in metrics.times:
                                    metrics.mark("first_result_save_ms")
                                save_started = time.monotonic()
                                combined = (
                                    combine_segment(base, result, segment_id, offset_ms)
                                    if resume
                                    else result
                                )
                                saved = await asyncio.to_thread(
                                    store.save, rid, combined, segment_id
                                )
                                metrics.maximum(
                                    "result_save_ms", (time.monotonic() - save_started) * 1000
                                )
                                break
                            except Exception:
                                # A local persistence fault is not a provider fault.
                                # Keep receiving full upstream snapshots into one
                                # latest pending slot; retry only this DB write.
                                metrics.counts["result_save_failures"] = (
                                    metrics.counts.get("result_save_failures", 0) + 1
                                )
                                offer_output(
                                    {
                                        "type": "warning",
                                        "code": "result_save_pending",
                                        "stage": "save",
                                        "message": "文字本地保存暂不可用，识别仍继续，请保留原音",
                                    }
                                )
                                await asyncio.sleep(delay)
                                delay = min(2, delay * 2)
                                if pending_result is not None:
                                    result = pending_result
                                    pending_result = None
                                    result_ready.clear()
                        last_saved = time.monotonic()
                        if not saved:
                            raise Problem(
                                "result_save_failed",
                                "录音状态已结束，未覆盖已保存结果",
                                409,
                                {"local_stage": "save"},
                            )
                        final_saved = saved["is_final"]
                        if final_saved:
                            metrics.mark("native_final_saved_ms")
                        offer_output(stream_result(saved, result_view))
                        if pending_result is None:
                            persistence_idle.set()
                        if final_saved:
                            result_final_saved.set()
                            # Text final must not be revoked by optional post-ASR
                            # title/summary scheduling or a transient metadata read.
                            try:
                                row = await asyncio.to_thread(store.get, rid, uid)
                                for kind in ["title", "summary"]:
                                    engine.schedule(row, kind)
                            except Exception:
                                logging.getLogger("glean.asr").warning(
                                    "post_asr_schedule_deferred recording_id=%s", rid
                                )
                            await final_delivered.wait()
                            return

                persistence_task = asyncio.create_task(persist_results())
                delivery_task = asyncio.create_task(deliver())
                feed_task = asyncio.create_task(feed())
                result_task = asyncio.create_task(results())
                try:
                    done, pending = await asyncio.wait(
                        [feed_task, result_task, delivery_task, persistence_task],
                        return_when=asyncio.FIRST_EXCEPTION,
                    )
                    for task in done:
                        task.result()
                    if pending:
                        await asyncio.gather(*pending)
                finally:
                    for task in [feed_task, result_task, delivery_task, persistence_task]:
                        if not task.done():
                            task.cancel()
                    await asyncio.gather(
                        feed_task,
                        result_task,
                        delivery_task,
                        persistence_task,
                        return_exceptions=True,
                    )

        async def input_watch():
            # Recording uses PCM activity. After finish, only a changed provider
            # result renews the idle deadline; heartbeats and controls do not.
            while True:
                finishing = finish_received_at is not None
                started = (
                    max(finish_received_at, last_result_at or finish_received_at)
                    if finishing
                    else last_audio_at
                )
                limit = final_wait_timeout if finishing else audio_idle_timeout
                remaining = started + limit - time.monotonic()
                if remaining <= 0:
                    code = "asr_final_timeout" if finishing else "asr_audio_idle_timeout"
                    message = (
                        "连续未收到有效识别结果，已有原音和文字保留"
                        if finishing
                        else "长时间未收到音频，实时连接已关闭，已有原音和文字保留，可继续录音"
                    )
                    raise Problem(
                        code,
                        message,
                        408,
                        {
                            "local_stage": "finish" if finishing else "input",
                            "timeout_seconds": limit,
                        },
                    )
                await asyncio.sleep(min(1, remaining))

        async def session_watch():
            while True:
                await asyncio.sleep(1)
                try:
                    account_now = await asyncio.to_thread(authorized, ws)
                    record_now = await asyncio.to_thread(store.get, rid, uid)
                except Exception:
                    metrics.counts["authorization_check_pending"] = (
                        metrics.counts.get("authorization_check_pending", 0) + 1
                    )
                    continue
                if not account_now or not record_now:
                    raise Problem("session_expired", "登录已失效，请重新登录", 401)

        def cancel_stream_tasks():
            for task in tasks:
                if not task.done() and not task.cancelling():
                    task.cancel()

        try:
            audit_task = asyncio.create_task(persist_periodically(persist_metrics, audit_stop))
            watcher = asyncio.create_task(session_watch())
            input_watcher = asyncio.create_task(input_watch())
            reader = asyncio.create_task(read())
            worker = asyncio.create_task(relay())
            cancel_wait = asyncio.create_task(cancelled.wait())
            tasks = [reader, worker, cancel_wait, watcher, input_watcher]
            while True:
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                if input_watcher in done:
                    input_watcher.result()
                if watcher in done:
                    watcher.result()
                if reader in done:
                    reader.result()
                    tasks.remove(reader)  # finish is FIFO behind every binary
                if cancel_wait in done:
                    outcome = "cancelled"
                    await send(ws, {"type": "cancelled", "recording_id": rid})
                    break
                if worker in done:
                    worker.result()
                    outcome = "completed" if final_saved else "failed"
                    if archive_task:
                        await archive_task
                    break
        except asyncio.CancelledError:
            if outcome not in {"completed", "cancelled"}:
                outcome = "disconnected"
        except WebSocketDisconnect as exc:
            outcome = "disconnected"
            if "browser_received_close_ms" not in metrics.times:
                metrics.mark("browser_received_close_ms", close_code=exc.code)
        except Exception as exc:
            details = getattr(exc, "details", None) or {}
            code = getattr(exc, "code", "asr_connection_failed")
            stage = details.get("local_stage", "provider")
            metrics.failure(code, stage, details)
            error = {
                "type": "error",
                "code": code,
                "stage": stage,
                "message": getattr(exc, "message", "识别连接中断，已保存现有文字"),
                "details": details,
            }
            outcome = "failed"
            # Stop the relay before yielding to SQLite. A late provider final must
            # not be saved or delivered while the timeout write is pending.
            cancel_stream_tasks()
            try:
                await asyncio.to_thread(store.stop, rid, "failed", error, segment_id)
            except Exception:
                pass
            try:
                await send(ws, error)
            except Exception:
                pass
        finally:
            # ASGI cancellation must not strand an owned upstream or skip close.
            try:
                with anyio.CancelScope(shield=True):
                    if audit_task:
                        audit_stop.set()
                        await asyncio.gather(audit_task, return_exceptions=True)
                    cancel_stream_tasks()
                    await asyncio.gather(*tasks, return_exceptions=True)
                    if recording_handlers.get(uid, {}).get("cleanup_failed"):
                        metrics.mark("upstream_close_unconfirmed_ms")
                        logging.getLogger("glean.asr").warning(
                            "upstream_close_unconfirmed recording_id=%s", rid
                        )
                    if archive_task:
                        if not archive_task.done():
                            archive_task.cancel()
                        await asyncio.gather(archive_task, return_exceptions=True)
                    if archive:
                        await archive.shutdown()
                    queue.close()
                    metrics.outcome = outcome
                    metrics.mark("terminal_ms")
                    await persist_metrics()
                    try:
                        await asyncio.to_thread(store.stop, rid, outcome, None, segment_id)
                    except Exception:
                        pass
                    close_code = 1000 if outcome in {"completed", "cancelled"} else 1011
                    metrics.mark("server_requested_close_ms", close_code=close_code)
                    try:
                        await asyncio.wait_for(ws.close(close_code), 5)
                        metrics.mark("server_close_call_completed_ms")
                    except Exception as exc:
                        metrics.mark(
                            "server_close_call_failed_ms", exception_type=type(exc).__name__
                        )
                    await persist_metrics()
            finally:
                entry = recording_handlers.get(uid, {})
                if entry.get("done") is handler_done:
                    if not entry.get("handoff"):
                        active_audio.discard(uid)
                    recording_handlers.pop(uid, None)
                handler_done.set()

    return app
