"""Versioned read-only library contract, independent from Chat conversations."""

import base64
import hashlib
import json
import secrets
import time

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.openapi.utils import get_openapi
from fastapi.responses import FileResponse, JSONResponse
from fastapi.routing import APIRoute
from fastapi.security import HTTPBearer
from pydantic import BaseModel, ConfigDict, Field

from glean.core.domain import Problem

from .knowledge import Scope, ScopeInput
from .material import is_text
from .research import expand
from .transcript_evidence import signature

PREFIX = "/api/knowledge/v1"


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class OpenScope(Model):
    scope: ScopeInput = Field(default_factory=lambda: Scope(type="global"))


class Search(Model):
    scope_id: str = Field(min_length=1, max_length=80)
    query: str = Field(min_length=1, max_length=500)
    max_bytes: int = Field(default=16000, ge=2048, le=32000)


class Read(Model):
    evidence_ids: list[str] = Field(min_length=1, max_length=8)
    before: int = Field(default=0, ge=0, le=2)
    after: int = Field(default=0, ge=0, le=2)
    max_bytes: int = Field(default=16000, ge=2048, le=32000)


class Scan(Model):
    scope_id: str = Field(min_length=1, max_length=80)
    cursor: str | None = Field(default=None, max_length=200)
    limit: int = Field(default=12, ge=1, le=30)
    max_bytes: int = Field(default=16000, ge=2048, le=32000)


class Evidence(BaseModel):
    model_config = ConfigDict(extra="allow")
    evidence_id: str
    scope_id: str
    source_id: str
    recording_id: str
    source_kind: str
    excerpt: str
    speaker_ids: list[str] = Field(default_factory=list)
    speaker_mapping: dict[str, str] = Field(default_factory=dict)
    start_ms: float | None = None
    end_ms: float | None = None
    edited: bool = False
    view_url: str


class ScopeResult(Model):
    scope_id: str
    expires_at: float
    item_count: int
    coverage: dict
    api_version: str


class SearchResult(BaseModel):
    model_config = ConfigDict(extra="allow")
    items: list[Evidence]
    coverage: dict


class ReadResult(Model):
    items: list[Evidence]
    truncated: bool


class ScanResult(Model):
    items: list[Evidence]
    next_cursor: str | None
    scanned_segments: int
    total_segments: int
    scan_complete: bool


class DomainRoute(APIRoute):
    def get_route_handler(self):
        original = super().get_route_handler()

        async def handler(request):
            try:
                return await original(request)
            except Problem as exc:
                return JSONResponse(
                    {"error": {"code": exc.code, "message": exc.message}}, exc.status
                )

        return handler


class Library:
    def __init__(self, knowledge):
        self.k = knowledge
        self.store = knowledge.store
        with self.store.connect() as db:
            db.executescript(
                "CREATE TABLE IF NOT EXISTS knowledge_api_scopes(id TEXT PRIMARY KEY,owner_id TEXT NOT NULL,payload TEXT NOT NULL,created_at REAL NOT NULL,expires_at REAL NOT NULL);CREATE TABLE IF NOT EXISTS knowledge_api_evidence(id TEXT PRIMARY KEY,owner_id TEXT NOT NULL,scope_id TEXT NOT NULL,source TEXT NOT NULL,created_at REAL NOT NULL)"
            )

    def stamp(self, row):
        return hashlib.sha256(
            json.dumps(
                [
                    signature(dict(row)),
                    row["mapping_revision"],
                    row["context_metadata_revision"],
                    row["minutes_revision"],
                ],
                sort_keys=True,
            ).encode()
        ).hexdigest()

    def rows(self, db, uid, scope, ids=None):
        clause, params = self.k.where(uid, scope)
        if ids is not None:
            if not ids:
                return []
            clause += " AND r.id IN (" + ",".join("?" for _ in ids) + ")"
            params.extend(ids)
        return db.execute(
            'SELECT r.*,COALESCE(m.revision,0) minutes_revision FROM recordings r LEFT JOIN meeting_outputs m ON m.recording_id=r.id AND m.owner_id=r.owner_id AND m.kind="summary" WHERE '
            + clause
            + " ORDER BY r.created_at DESC,r.id DESC LIMIT 2001",
            params,
        ).fetchall()

    def open(self, uid, scope):
        scope = self.k.validate_scope(uid, scope)
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            rows = self.rows(db, uid, scope)
            if len(rows) > 2000:
                raise HTTPException(413, "scope_too_large")
            documents, coverage = self.k.sync(db, uid, scope)
            payload = {
                "filter": scope,
                "ids": [r["id"] for r in rows],
                "stamps": {r["id"]: self.stamp(r) for r in rows},
                "documents": documents,
                "coverage": coverage,
            }
            now = time.time()
            sid = "scope_" + secrets.token_hex(16)
            db.execute(
                "INSERT INTO knowledge_api_scopes VALUES (?,?,?,?,?)",
                (sid, uid, json.dumps(payload, ensure_ascii=False), now, now + 86400),
            )
        return {
            "scope_id": sid,
            "expires_at": now + 86400,
            "item_count": len(rows),
            "coverage": coverage,
            "api_version": "1",
        }

    def scope(self, db, uid, sid):
        row = db.execute(
            "SELECT * FROM knowledge_api_scopes WHERE id=? AND owner_id=?", (sid, uid)
        ).fetchone()
        if not row:
            raise HTTPException(404, "scope_not_found")
        if row["expires_at"] < time.time():
            raise HTTPException(409, "scope_expired")
        payload = json.loads(row["payload"])
        rows = self.rows(db, uid, payload["filter"], payload["ids"])
        if {r["id"]: self.stamp(r) for r in rows} != payload["stamps"]:
            raise HTTPException(409, "scope_changed_open_new_scope")
        return payload, rows

    def conversation(self, payload):
        # Frozen explicit membership, never enlarge from a search keyword.
        return {
            "scope_type": "global",
            "scope_filter": json.dumps(
                {
                    "type": "global",
                    "selector_version": 2,
                    "mode": "manual",
                    "recording_ids": payload["ids"],
                    "folder_ids": [],
                    "exclude_recording_ids": [],
                }
            ),
        }

    def remember(self, db, uid, sid, card):
        eid = (
            "ev_"
            + hashlib.sha256(
                (uid + sid + card["document_id"] + card["chunk_id"]).encode()
            ).hexdigest()[:40]
        )
        db.execute(
            "INSERT OR IGNORE INTO knowledge_api_evidence VALUES (?,?,?,?,?)",
            (eid, uid, sid, json.dumps(card, ensure_ascii=False), time.time()),
        )
        return {k: v for k, v in card.items() if k != "document_id"} | {
            "evidence_id": eid,
            "scope_id": sid,
            "view_url": PREFIX + "/evidence/" + eid,
        }

    def items(self, uid, sid, cursor, limit):
        with self.store.connect() as db:
            payload, rows = self.scope(db, uid, sid)
            start = self.offset(sid, cursor)
            selected = rows[start : start + limit]
            return {
                "items": [
                    {
                        "item_id": r["id"],
                        "recording_id": r["id"],
                        "title": r["title"],
                        "kind": "text" if is_text(dict(r)) else "audio",
                        "image_coverage": json.loads(r["latest_result"] or "{}")
                        .get("rich_document", {})
                        .get("coverage"),
                        "status": r["status"],
                        "created_at": r["created_at"],
                        "duration_ms": r["duration_ms"],
                    }
                    for r in selected
                ],
                "next_cursor": self.cursor(sid, start + len(selected))
                if start + len(selected) < len(rows)
                else None,
                "total": len(rows),
            }

    def outline(self, uid, sid, rid):
        with self.store.connect() as db:
            payload, _ = self.scope(db, uid, sid)
            if rid not in payload["ids"]:
                raise HTTPException(404, "item_not_found")
            docs = []
            for did in payload["documents"]:
                row = db.execute(
                    "SELECT * FROM knowledge_documents WHERE id=? AND owner_id=? AND recording_id=?",
                    (did, uid, rid),
                ).fetchone()
                if not row:
                    continue
                data = json.loads(row["content_json"])
                docs.append(
                    {
                        "source_kind": data.get("_source_kind", "minutes"),
                        "minutes_version": row["minutes_version"],
                        "sections": [
                            {
                                "heading": s.get("heading"),
                                "section_index": i,
                                "characters": len(s["content"]),
                                "start_ms": s.get("start_ms"),
                                "end_ms": s.get("end_ms"),
                            }
                            for i, s in enumerate(data.get("sections", []))
                        ],
                    }
                )
            return {"item_id": rid, "documents": docs}

    def search(self, uid, body):
        with self.store.connect() as db:
            payload, _ = self.scope(db, uid, body.scope_id)
        if not payload["ids"]:
            return {
                "items": [],
                "coverage": dict(payload["coverage"], read_chunks=0, total_chunks=0, complete=True),
            }
        result = self.k.prepare(
            uid, self.conversation(payload), body.query, body.max_bytes - 512, "api", body.scope_id
        )
        with self.store.connect() as db:
            self.scope(db, uid, body.scope_id)
            items = [self.remember(db, uid, body.scope_id, s) for s in result["sources"]]
        return {
            "items": items,
            "coverage": result["coverage"],
            "retrieval_backend": result["retrieval_backend"],
            "notice": result["notice"],
            "api_version": "1",
        }

    def read(self, uid, body):
        sources = []
        scopes = {}
        with self.store.connect() as db:
            for eid in body.evidence_ids:
                entry = db.execute(
                    "SELECT * FROM knowledge_api_evidence WHERE id=? AND owner_id=?", (eid, uid)
                ).fetchone()
                if not entry:
                    raise HTTPException(404, "evidence_not_found")
                payload, _ = self.scope(db, uid, entry["scope_id"])
                scopes[entry["scope_id"]] = payload
                source = json.loads(entry["source"])
                source["source_id"] = eid
                group = expand(
                    self.k,
                    uid,
                    self.conversation(payload),
                    [source],
                    [eid],
                    body.before,
                    body.after,
                )
                sources.extend((entry["scope_id"], s) for s in group)
        chosen = []
        seen = set()
        used = 0
        for sid, s in sources:
            key = (s["document_id"], s["chunk_id"])
            if key in seen:
                continue
            cost = len(json.dumps(s, ensure_ascii=False).encode()) + 150
            if used + cost > body.max_bytes - 256:
                continue
            chosen.append((sid, s))
            seen.add(key)
            used += cost
        if sources and not chosen:
            raise HTTPException(413, "evidence_exceeds_budget")
        with self.store.connect() as db:
            for sid in scopes:
                self.scope(db, uid, sid)
            items = [self.remember(db, uid, sid, s) for sid, s in chosen]
        return {
            "items": items,
            "truncated": len(chosen) < len({(s["document_id"], s["chunk_id"]) for _, s in sources}),
        }

    def scan(self, uid, body):
        with self.store.connect() as db:
            payload, _ = self.scope(db, uid, body.scope_id)
            offset = self.offset(body.scope_id, body.cursor)
            docs = payload["documents"]
            if not docs:
                return {
                    "items": [],
                    "next_cursor": None,
                    "scanned_segments": 0,
                    "total_segments": 0,
                    "scan_complete": True,
                }
            base = (
                " FROM knowledge_chunks c JOIN knowledge_documents d ON d.id=c.document_id WHERE d.owner_id=? AND d.id IN ("
                + ",".join("?" for _ in docs)
                + ")"
            )
            params = [uid, *docs]
            total = db.execute("SELECT count(*)" + base, params).fetchone()[0]
            rows = db.execute(
                "SELECT c.*,d.recording_id,d.minutes_version,d.title,d.recorded_at,d.speaker_mapping,d.mapping_revision,d.content_json,d.speaker_provenance,d.recording_context"
                + base
                + " ORDER BY d.recording_id,d.id,c.ordinal LIMIT ? OFFSET ?",
                params + [body.limit, offset],
            ).fetchall()
            items = []
            used = 0
            for row in rows:
                card = self.k.card(row, "S" + str(offset + len(items) + 1), "api", body.scope_id)
                cost = len(json.dumps(card, ensure_ascii=False).encode()) + 150
                if used + cost > body.max_bytes - 256:
                    break
                items.append(self.remember(db, uid, body.scope_id, card))
                used += cost
            if rows and not items:
                raise HTTPException(413, "segment_exceeds_budget")
            end = offset + len(items)
            return {
                "items": items,
                "next_cursor": self.cursor(body.scope_id, end) if end < total else None,
                "scanned_segments": end,
                "total_segments": total,
                "scan_complete": end >= total,
            }

    def cursor(self, sid, offset):
        return base64.urlsafe_b64encode(json.dumps([sid, offset]).encode()).decode().rstrip("=")

    def offset(self, sid, cursor):
        if not cursor:
            return 0
        try:
            scope, offset = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
            if scope != sid or type(offset) is not int or offset < 0:
                raise ValueError()
            return offset
        except (ValueError, TypeError, UnicodeError):
            raise HTTPException(422, "invalid_cursor")


def install_knowledge_api(app, knowledge, owner):
    library = Library(knowledge)
    router = APIRouter(
        prefix=PREFIX,
        tags=["Knowledge v1"],
        route_class=DomainRoute,
        dependencies=[
            Depends(
                HTTPBearer(
                    auto_error=False, description="账户与设置中新建的只读 API Key，格式 gln_…"
                )
            )
        ],
    )

    @router.get("/capabilities")
    def capabilities(request: Request):
        return {
            "api_version": "1",
            "timezone": library.store.zone.key,
            "permissions": request.state.account.get(
                "permissions", ["knowledge:read", "echo:read"]
            ),
            "available_permissions": ["knowledge:read", "imports:write"],
            "imports": {
                "version": "1",
                "grant_required": "imports:write",
                "prefix": "/api/import/v1",
                "kinds": ["audio", "text", "document", "illustrated"],
            },
            "echo": {
                "version": "1",
                "grant_required": "knowledge:read",
                "accepted_permissions": ["knowledge:read", "echo:read"],
                "read_only": True,
            },
            "source_kinds": ["minutes", "transcript"],
            "image_evidence": True,
            "image_url_template": PREFIX + "/images/{asset_id}",
            "max_output_bytes": 32000,
            "user": request.state.account["user"],
        }

    @router.get("/images/{asset_id}")
    def image(asset_id: str, request: Request, preview: bool = False):
        service = app.state.rich_imports
        row, path = service.readable_asset(owner(request), asset_id)
        if preview:
            path = service.assets.preview(path)
        return FileResponse(
            path,
            media_type="image/webp" if preview else row["mime"],
            headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
        )

    @router.post("/scopes", status_code=201, response_model=ScopeResult)
    def open_scope(body: OpenScope, request: Request):
        return library.open(owner(request), body.scope.model_dump(mode="json"))

    @router.get("/items")
    def items(scope_id: str, request: Request, cursor: str | None = None, limit: int = 20):
        if not 1 <= limit <= 100:
            raise HTTPException(422, "invalid_limit")
        return library.items(owner(request), scope_id, cursor, limit)

    @router.get("/items/{item_id}/outline")
    def outline(item_id: str, scope_id: str, request: Request):
        return library.outline(owner(request), scope_id, item_id)

    @router.post("/search", response_model=SearchResult)
    def search(body: Search, request: Request):
        return library.search(owner(request), body)

    @router.post("/read", response_model=ReadResult)
    def read(body: Read, request: Request):
        return library.read(owner(request), body)

    @router.post("/scan", response_model=ScanResult)
    def scan(body: Scan, request: Request):
        return library.scan(owner(request), body)

    @router.get("/evidence/{evidence_id}", response_model=ReadResult)
    def evidence(evidence_id: str, request: Request):
        return library.read(owner(request), Read(evidence_ids=[evidence_id]))

    app.router.routes.extend(router.routes)

    @app.get(PREFIX + "/openapi.json", include_in_schema=False)
    def schema():
        return get_openapi(
            title="拾臻资料读取 API",
            version="1.0.0",
            routes=[
                r
                for r in app.routes
                if getattr(r, "path", "").startswith(PREFIX)
                and getattr(r, "include_in_schema", False)
            ],
            description="只读、账号隔离的纪要和文本稿检索。先创建范围，再搜索/读取或分页扫描。Key 不授予上传、修改、删除和密钥管理权限。",
        )

    app.state.library = library
