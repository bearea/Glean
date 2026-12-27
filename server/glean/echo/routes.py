"""Authenticated account APIs and explicitly authorized read-only Knowledge APIs."""

import json
import time
from datetime import datetime, timedelta

from fastapi import Request
from fastapi.responses import JSONResponse, Response

from ..documents import DocumentService
from .contracts import cursor as encode_cursor
from .contracts import day, digest, dump, fail, uncursor
from .editorial import reference_text
from .policy import allows, normalize_scope
from .service import EchoService


def install_echo(app, recordings, settings, owner):
    from fastapi.exception_handlers import http_exception_handler
    from starlette.exceptions import HTTPException as StarletteHTTPException

    @app.exception_handler(StarletteHTTPException)
    async def echo_error(request, exc):
        if request.url.path.startswith(("/api/echo/", "/api/documents", "/api/knowledge/v1/echo/")):
            code = exc.detail if isinstance(exc.detail, str) else "invalid_request"
            return JSONResponse(
                {
                    "error": {
                        "code": code,
                        "message": code,
                        "retryable": exc.status_code in {429, 503},
                        "request_id": request.headers.get("x-request-id"),
                    }
                },
                exc.status_code,
            )
        return await http_exception_handler(request, exc)

    service = EchoService(recordings, settings)
    documents = DocumentService(service)
    app.state.echo = service

    def uid(request):
        return owner(request)

    def body_response(request, d):
        if request.headers.get("if-none-match") == d.get("etag") and d.get("body") is not None:
            return Response(
                status_code=304, headers={"ETag": d["etag"], "Cache-Control": "private, no-store"}
            )
        return JSONResponse(
            d, headers={"ETag": d.get("etag", ""), "Cache-Control": "private, no-store"}
        )

    @app.get("/api/echo/settings")
    def get_settings(request: Request):
        return service.settings(uid(request))

    @app.patch("/api/echo/settings")
    def settings_update(body: dict, request: Request):
        return service.patch_settings(uid(request), body)

    @app.get("/api/echo/days")
    def list_days(
        request: Request,
        cursor: str | None = None,
        limit: int = 20,
        on_or_before: str | None = None,
        read_state: str = "all",
        order: str = "date",
    ):
        return service.list_days(uid(request), cursor, limit, on_or_before, read_state, order)

    @app.get("/api/echo/unread")
    def unread(request: Request):
        with service.store.connect() as db:
            return {
                "count": db.execute(
                    "SELECT count(*) FROM echo_days WHERE owner_id=? AND deleted_at IS NULL AND (current_revision>read_revision OR change_seq>read_change_seq) AND state!='empty'",
                    (uid(request),),
                ).fetchone()[0]
            }

    from fastapi import Query

    @app.get("/api/echo/calendar-index")
    def calendar_index(request: Request):
        result = service.calendar_index(uid(request))
        etag = '"' + result.pop("etag") + '"'
        headers = {"ETag": etag, "Cache-Control": "private, no-cache"}
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers=headers)
        return JSONResponse(result, headers=headers)

    @app.get("/api/echo/calendar")
    def calendar(request: Request, from_: str = Query(alias="from"), to: str = Query()):
        start = day(from_)
        end = day(to)
        if not 0 <= (end - start).days < 31:
            fail("date_range_limit", 422)
        with service.store.connect() as db:
            deleted = {
                r[0]
                for r in db.execute(
                    "SELECT id FROM echo_days WHERE owner_id=? AND deleted_at IS NOT NULL",
                    (uid(request),),
                )
            }
        return {
            "items": [
                service.detail(uid(request), (start + timedelta(days=i)).isoformat())
                for i in range((end - start).days + 1)
                if (start + timedelta(days=i)).isoformat() not in deleted
            ]
        }

    @app.get("/api/echo/days/{eid}")
    def detail(eid: str, request: Request):
        return body_response(request, service.detail(uid(request), eid))

    @app.post("/api/echo/days/{eid}/refresh", status_code=202)
    def refresh(eid: str, body: dict, request: Request):
        return service.queue(uid(request), eid, body)

    @app.post("/api/echo/yesterday", status_code=202)
    def yesterday(body: dict, request: Request):
        return service.queue(
            uid(request),
            (datetime.now(recordings.zone).date() - timedelta(days=1)).isoformat(),
            body,
        )

    @app.post("/api/echo/days/{eid}/read")
    def read(eid: str, body: dict, request: Request):
        with service.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            d = service.detail(uid(request), eid, db)
            rev = body.get("revision")
            if not isinstance(rev, int) or rev < 1 or not d["body"] or rev > d["current_revision"]:
                fail("invalid_read_revision", 409)
            seq = body.get("change_seq", d["change_seq"])
            if type(seq) is not int or not 0 <= seq <= d["change_seq"]:
                fail("invalid_read_change_seq", 409)
            db.execute(
                "UPDATE echo_days SET read_revision=max(read_revision,?),read_change_seq=max(read_change_seq,?) WHERE owner_id=? AND id=?",
                (rev, seq, uid(request), eid),
            )
            return {
                "read_revision": max(rev, d["read_revision"]),
                "read_change_seq": max(seq, d["read_change_seq"]),
            }

    @app.post("/api/echo/days/{eid}/unread")
    def mark_unread(eid: str, body: dict, request: Request):
        return service.mark_unread(uid(request), eid, body)

    @app.patch("/api/echo/tracking/{tid}")
    def tracking_adjust(tid: str, body: dict, request: Request):
        from .tracking import adjust

        return adjust(service, uid(request), tid, body)

    @app.post("/api/echo/read-all")
    def read_all(body: dict, request: Request):
        return service.history_action(uid(request), body)

    @app.post("/api/echo/batch/trash")
    def batch_trash(body: dict, request: Request):
        return service.history_action(uid(request), body, True)

    @app.post("/api/echo/days/{eid}/feedback")
    def feedback(eid: str, body: dict, request: Request):
        return service.feedback(uid(request), eid, body)

    @app.get("/api/echo/days/{eid}/sources")
    def source_list(
        eid: str,
        request: Request,
        revision: int | None = None,
        cursor: str | None = None,
        limit: int = 20,
    ):
        user = uid(request)
        d = service.detail(user, eid)
        rev = revision or d["current_revision"]
        after = uncursor(user, cursor)
        limit = max(1, min(limit, 50))
        with service.store.connect() as db:
            version = db.execute(
                "SELECT visibility FROM echo_revisions WHERE owner_id=? AND echo_id=? AND revision=?",
                (user, eid, rev),
            ).fetchone()
            if version and (
                version["visibility"] != "visible" or not service.sources.safe(db, user, eid, rev)
            ):
                fail("source_revoked", 410)
            rows = db.execute(
                "SELECT * FROM echo_revision_sources WHERE owner_id=? AND echo_id=? AND revision=? AND (source_kind || char(58) || source_id)>? ORDER BY source_kind,source_id LIMIT ?",
                (user, eid, rev, after or "", limit + 1),
            ).fetchall()
            items = []
            scope = normalize_scope(service.settings(user, db)["scope"])
            page = rows[:limit]
            for row in page:
                current = service.sources.bind(db, user, row["source_kind"], row["source_id"])
                if (
                    not current
                    or current["deleted"]
                    or current["excluded"]
                    or not allows(scope, row["source_kind"], row["source_id"], current["binding"])
                ):
                    continue
                r = dict(row)
                key = r["source_kind"] + ":" + r["source_id"]
                if after and key <= after:
                    continue
                binding = json.loads(r.pop("binding_json"))
                r.update(binding=binding, title=binding.get("title"))
                items.append(r)
            return {
                "items": items[:limit],
                "next_cursor": encode_cursor(
                    user, page[-1]["source_kind"] + ":" + page[-1]["source_id"]
                )
                if len(rows) > limit
                else None,
            }

    @app.get("/api/echo/days/{eid}/sources/{ref_id}")
    def source_read(eid: str, ref_id: str, request: Request, revision: int | None = None):
        return evidence(uid(request), eid, ref_id, revision)

    def evidence(user, eid, ref_id, revision=None):
        with service.store.connect() as db:
            d = service.detail(user, eid, db)
            r = db.execute(
                "SELECT * FROM echo_revisions WHERE owner_id=? AND echo_id=? AND revision=?",
                (user, eid, revision or d["current_revision"]),
            ).fetchone()
            if not r:
                fail("source_not_found", 404)
            refs = json.loads(r["binding_json"])
            ref = refs.get(ref_id)
            if not ref:
                fail("source_not_found", 404)
            if r["visibility"] != "visible" or not service.sources.safe(
                db, user, eid, r["revision"]
            ):
                fail("source_revoked", 410)
            current = service.sources.bind(db, user, ref["source_kind"], ref["source_id"])
            if (
                not current
                or reference_text(current, ref)[ref["offset_start"] : ref["offset_end"]]
                != ref["excerpt"]
            ):
                fail("source_revoked", 410)
            return ref | {
                "binding": current["binding"],
                "availability": "available",
                "title": current["title"],
                "view_url": "/api/documents/" + ref["source_id"]
                if ref["source_kind"] == "document"
                else "/api/asr/recordings/" + ref["source_id"] + "/result",
            }

    @app.get("/api/echo/scope")
    def scope(request: Request, cursor: str | None = None, limit: int = 20):
        user = uid(request)
        after = uncursor(user, cursor)
        limit = max(1, min(limit, 50))
        with service.store.connect() as db:
            rows = db.execute(
                "SELECT * FROM (SELECT 'recording' kind,id FROM recordings WHERE owner_id=? AND deleted_at IS NULL AND is_soft_deleted=0 UNION ALL SELECT 'document' kind,id FROM imported_documents WHERE owner_id=? AND deleted_at IS NULL) WHERE (kind || char(58) || id)>? ORDER BY kind,id LIMIT ?",
                (user, user, after or "", limit + 1),
            ).fetchall()
        items = []
        for row in rows[:limit]:
            with service.store.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                service.sources.sync_one(db, user, row["kind"], row["id"])
                r = dict(
                    db.execute(
                        "SELECT * FROM echo_source_registry WHERE owner_id=? AND source_kind=? AND source_id=?",
                        (user, row["kind"], row["id"]),
                    ).fetchone()
                )
                r["title"] = json.loads(r.pop("current_binding_json")).get("title")
                items.append(r)
        return {
            "items": items,
            "next_cursor": encode_cursor(
                user, rows[limit - 1]["kind"] + ":" + rows[limit - 1]["id"]
            )
            if len(rows) > limit
            else None,
        }

    @app.patch("/api/echo/sources/{kind}/{sid}")
    def source_update(kind: str, sid: str, body: dict, request: Request):
        user = uid(request)
        if kind not in {"recording", "document"}:
            fail("source_not_found", 404)
        with service.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")

            def operation():
                service.sources.sync_one(db, user, kind, sid)
                r = db.execute(
                    "SELECT * FROM echo_source_registry WHERE owner_id=? AND source_kind=? AND source_id=?",
                    (user, kind, sid),
                ).fetchone()
                if not r:
                    fail("source_not_found", 404)
                if body.get("expected_registry_version") != r["registry_version"]:
                    fail("registry_version_conflict")
                service.store.revoke(db, user, kind, sid)
                binding = json.loads(r["current_binding_json"])
                if "ingestion_day" in body:
                    day(body["ingestion_day"])
                    if not isinstance(body.get("reason"), str) or not body["reason"].strip():
                        fail("reason_required", 422)
                    binding["day_override"] = True
                    binding["ingestion_day"] = body["ingestion_day"]
                    binding["day_override_reason"] = body["reason"][:500]
                if "excluded" in body and not isinstance(body["excluded"], bool):
                    fail("invalid_excluded", 422)
                db.execute(
                    "UPDATE echo_source_registry SET excluded=?,ingestion_day=?,current_binding_json=?,registry_version=registry_version+1,updated_at=? WHERE owner_id=? AND source_kind=? AND source_id=?",
                    (
                        int(body.get("excluded", bool(r["excluded"]))),
                        body.get("ingestion_day", r["ingestion_day"]),
                        dump(binding),
                        time.time(),
                        user,
                        kind,
                        sid,
                    ),
                )
                service.sources.sync_one(db, user, kind, sid)
                return dict(
                    db.execute(
                        "SELECT * FROM echo_source_registry WHERE owner_id=? AND source_kind=? AND source_id=?",
                        (user, kind, sid),
                    ).fetchone()
                )

            return service.store.command(
                db, user, body.get("request_id"), "source:" + kind + ":" + sid, body, operation
            )

    @app.get("/api/echo/backfill/estimate")
    def estimate(request: Request, from_: str = Query(alias="from"), to: str = Query()):
        user = uid(request)
        start = day(from_)
        end = day(to)
        if not 0 <= (end - start).days < 31:
            fail("date_range_limit", 422)
        service.sources.sync_owner(user, from_, to)
        with service.store.connect() as db:
            sources = [
                tuple(r)
                for r in db.execute(
                    "SELECT source_kind,source_id,source_stamp,registry_version FROM echo_source_registry WHERE owner_id=? AND ingestion_day BETWEEN ? AND ? ORDER BY source_kind,source_id",
                    (user, from_, to),
                )
            ]
            token = digest(
                [user, from_, to, sources, service.settings(user, db)["settings_version"]]
            )
            return {"from": from_, "to": to, "source_count": len(sources), "estimate_token": token}

    @app.post("/api/echo/backfill", status_code=202)
    def backfill(body: dict, request: Request):
        user = uid(request)
        e = estimate(request, body.get("from"), body.get("to"))
        if (
            body.get("estimate_token") != e["estimate_token"]
            or body.get("confirm_source_count") != e["source_count"]
        ):
            fail("estimate_changed")
        with service.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")

            def operation():
                return {
                    "items": [
                        service.enqueue(
                            db, user, (day(e["from"]) + timedelta(days=i)).isoformat(), manual=True
                        )
                        for i in range((day(e["to"]) - day(e["from"])).days + 1)
                    ]
                }

            return service.store.command(
                db, user, body.get("request_id"), "backfill", body, operation
            )

    @app.post("/api/documents", status_code=201)
    def document_create(body: dict, request: Request):
        return documents.write(uid(request), body)

    @app.get("/api/documents")
    def document_list(request: Request, cursor: str | None = None, limit: int = 20):
        user = uid(request)
        after = uncursor(user, cursor)
        limit = max(1, min(limit, 50))
        with service.store.connect() as db:
            rows = db.execute(
                "SELECT * FROM imported_documents WHERE owner_id=? AND deleted_at IS NULL "
                + ("AND (ingested_at<? OR (ingested_at=? AND id<?)) " if after else "")
                + "ORDER BY ingested_at DESC,id DESC LIMIT ?",
                (user, after[0], after[0], after[1], limit + 1) if after else (user, limit + 1),
            ).fetchall()
            return {
                "items": [
                    dict(r) | {"source_kind": "document", "revision": r["current_revision"]}
                    for r in rows[:limit]
                ],
                "next_cursor": encode_cursor(
                    user, [rows[limit - 1]["ingested_at"], rows[limit - 1]["id"]]
                )
                if len(rows) > limit
                else None,
            }

    @app.get("/api/documents/{sid}")
    def document_get(sid: str, request: Request, revision: int | None = None):
        return documents.get(uid(request), sid, revision)

    @app.patch("/api/documents/{sid}")
    def document_edit(sid: str, body: dict, request: Request):
        return documents.write(uid(request), body, sid)

    @app.post("/api/documents/{sid}/trash")
    def document_trash(sid: str, body: dict, request: Request):
        return documents.trash(uid(request), sid, body)

    @app.post("/api/documents/{sid}/restore")
    def document_restore(sid: str, body: dict, request: Request):
        return documents.trash(uid(request), sid, body, True)

    def read_owner(request):
        account = request.state.account
        if account.get("api_key_id") and not (
            {"knowledge:read", "echo:read"} & set(account.get("permissions", []))
        ):
            fail("echo_capability_required", 403)
        # Existing keys are explicitly full-library only; future restricted grants fail closed.
        if account.get("api_key_id") and account.get("scope", {"type": "global"}) != {
            "type": "global"
        }:
            fail("restricted", 403)
        return uid(request)

    @app.get("/api/knowledge/v1/echo/days")
    def knowledge_days(
        request: Request, date: str | None = None, cursor: str | None = None, limit: int = 20
    ):
        user = read_owner(request)
        if date:
            return public(service.detail(user, date), user)
        result = service.list_days(user, cursor, limit)
        return {
            "items": [public(d, user) for d in result["items"]],
            "next_cursor": result["next_cursor"],
        }

    def public(d, user):
        d = d.copy()
        if d["state"] == "not_generated" and not service.settings(user)["enabled"]:
            d["state"] = "disabled"
        d["state"] = {
            "empty": "no_material",
            "waiting_sources": "waiting",
            "queued": "running",
            "invalidated": "revoked",
        }.get(d["state"], d["state"])
        return d

    # Public reads never mark a revision as read or trigger generation.
    @app.get("/api/knowledge/v1/echo/days/{eid}")
    def knowledge_detail(eid: str, request: Request):
        user = read_owner(request)
        d = service.detail(user, eid)
        d["state"] = {
            "empty": "no_material",
            "waiting_sources": "waiting",
            "queued": "running",
            "invalidated": "revoked",
        }.get(d["state"], d["state"])
        return d

    @app.get("/api/knowledge/v1/echo/days/{eid}/sources/{ref_id}")
    def knowledge_source(eid: str, ref_id: str, request: Request, revision: int | None = None):
        return evidence(read_owner(request), eid, ref_id, revision)

    @app.get("/api/knowledge/v1/echo/changes")
    def knowledge_changes(request: Request, cursor: str | None = None, limit: int = 20):
        user = read_owner(request)
        after = uncursor(user, cursor) or 0
        if not isinstance(after, int) or after < 0:
            fail("invalid_cursor", 400)
        limit = max(1, min(limit, 50))
        with service.store.connect() as db:
            rows = db.execute(
                "SELECT * FROM echo_changes WHERE owner_id=? AND seq>? ORDER BY seq LIMIT ?",
                (user, after, limit + 1),
            ).fetchall()
            items = []
            for r in rows[:limit]:
                tombstone = db.execute(
                    "SELECT deleted_at FROM echo_days WHERE owner_id=? AND id=?",
                    (user, r["echo_id"]),
                ).fetchone()
                value = (
                    {"id": r["echo_id"], "state": "deleted"}
                    if tombstone and tombstone[0] is not None
                    else public(service.detail(user, r["echo_id"], db), user)
                )
                items.append(dict(r) | {"echo": value})
            return {
                "items": items,
                "next_cursor": encode_cursor(
                    user, rows[min(len(rows), limit) - 1]["seq"] if rows else after
                ),
                "has_more": len(rows) > limit,
                "retention": "all",
            }

    return service
