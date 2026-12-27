"""Account-bound revocable read-only keys. Plaintext is returned once, never stored."""

import hashlib
import json
import secrets
import threading
import time

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field


class NewKey(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=64)
    permissions: list[str] = Field(default_factory=lambda: ["knowledge:read"], max_length=3)
    expires_in_days: int | None = Field(default=None, ge=1, le=90)


class LibraryKeys:
    def __init__(self, store):
        self.store = store
        self.windows = {}
        self.lock = threading.Lock()
        with store.connect() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS library_api_keys(id TEXT PRIMARY KEY,owner_id TEXT NOT NULL,name TEXT NOT NULL,token_hash TEXT NOT NULL UNIQUE,prefix TEXT NOT NULL,created_at REAL NOT NULL,expires_at REAL,last_used_at REAL,revoked_at REAL)"
            )
        with store.connect() as db:
            if any(
                r["name"] == "expires_at" and r["notnull"]
                for r in db.execute("PRAGMA table_info(library_api_keys)")
            ):
                db.execute("BEGIN IMMEDIATE")
                db.execute(
                    "ALTER TABLE library_api_keys RENAME TO library_api_keys_expiry_migration"
                )
                db.execute(
                    "CREATE TABLE library_api_keys(id TEXT PRIMARY KEY,owner_id TEXT NOT NULL,name TEXT NOT NULL,token_hash TEXT NOT NULL UNIQUE,prefix TEXT NOT NULL,created_at REAL NOT NULL,expires_at REAL,last_used_at REAL,revoked_at REAL)"
                )
                db.execute(
                    "INSERT INTO library_api_keys SELECT * FROM library_api_keys_expiry_migration"
                )
                db.execute("DROP TABLE library_api_keys_expiry_migration")
        with store.connect() as db:
            if "permissions_json" not in {
                r[1] for r in db.execute("PRAGMA table_info(library_api_keys)")
            }:
                db.execute(
                    "ALTER TABLE library_api_keys ADD COLUMN permissions_json TEXT NOT NULL DEFAULT '[\"knowledge:read\"]'"
                )

    def create(self, uid, name, days=None, permissions=None):
        permissions = ["knowledge:read"] if permissions is None else sorted(set(permissions))
        if not permissions or set(permissions) - {"knowledge:read", "echo:read", "imports:write"}:
            raise HTTPException(422, "invalid_permissions")
        if not name.strip():
            raise HTTPException(422, "invalid_key_name")
        token = "gln_" + secrets.token_urlsafe(32)
        now = time.time()
        key_id = secrets.token_hex(16)
        expires_at = None if days is None else now + days * 86400
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if (
                db.execute(
                    "SELECT count(*) FROM library_api_keys WHERE owner_id=? AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at>?)",
                    (uid, now),
                ).fetchone()[0]
                >= 20
            ):
                raise HTTPException(409, "active_key_limit")
            db.execute(
                "INSERT INTO library_api_keys(id,owner_id,name,token_hash,prefix,created_at,expires_at,last_used_at,revoked_at,permissions_json) VALUES (?,?,?,?,?,?,?,?,NULL,?)",
                (
                    key_id,
                    uid,
                    name.strip(),
                    hashlib.sha256(token.encode()).hexdigest(),
                    token[:12],
                    now,
                    expires_at,
                    None,
                    json.dumps(permissions),
                ),
            )
        return {
            "id": key_id,
            "name": name.strip(),
            "key": token,
            "prefix": token[:12],
            "created_at": now,
            "expires_at": expires_at,
            "permissions": permissions,
            "last_used_at": None,
            "revoked_at": None,
        }

    def resolve(self, token):
        if not isinstance(token, str) or not token.startswith("gln_") or len(token) > 128:
            return None
        digest = hashlib.sha256(token.encode()).hexdigest()
        now = time.time()
        with self.store.connect() as db:
            row = db.execute(
                "SELECT k.*,u.username FROM library_api_keys k JOIN users u ON u.id=k.owner_id WHERE k.token_hash=? AND k.revoked_at IS NULL AND (k.expires_at IS NULL OR k.expires_at>?)",
                (digest, now),
            ).fetchone()
            if not row:
                return None
            with self.lock:
                start, count = self.windows.get(row["id"], (now, 0))
                if now - start >= 60:
                    start, count = now, 0
                if count >= 120:
                    raise HTTPException(429, "key_rate_limit")
                self.windows[row["id"]] = (start, count + 1)
                if len(self.windows) > 1000:
                    self.windows = {k: v for k, v in self.windows.items() if now - v[0] < 60}
            if not row["last_used_at"] or now - row["last_used_at"] > 30:
                db.execute(
                    "UPDATE library_api_keys SET last_used_at=? WHERE id=?", (now, row["id"])
                )
        return {
            "user": {"id": row["owner_id"], "username": row["username"]},
            "expires_at": row["expires_at"],
            "api_key_id": row["id"],
            "permissions": json.loads(row["permissions_json"]),
            "scope": {"type": "global"},
        }

    def listing(self, uid):
        with self.store.connect() as db:
            return [
                {k: v for k, v in dict(r).items() if k != "permissions_json"}
                | {"permissions": json.loads(r["permissions_json"])}
                for r in db.execute(
                    "SELECT id,name,prefix,created_at,expires_at,last_used_at,revoked_at,permissions_json FROM library_api_keys WHERE owner_id=? ORDER BY created_at DESC LIMIT 100",
                    (uid,),
                )
            ]

    def revoke(self, uid, key_id):
        with self.store.connect() as db:
            return (
                db.execute(
                    "UPDATE library_api_keys SET revoked_at=COALESCE(revoked_at,?) WHERE id=? AND owner_id=?",
                    (time.time(), key_id, uid),
                ).rowcount
                > 0
            )


def install_keys(app, keys, owner):
    @app.get("/api/account/api-keys", tags=["Account API keys"])
    def list_keys(request: Request):
        return {"items": keys.listing(owner(request))}

    @app.post("/api/account/api-keys", status_code=201, tags=["Account API keys"])
    def new_key(body: NewKey, request: Request):
        return keys.create(owner(request), body.name, body.expires_in_days, body.permissions)

    @app.delete("/api/account/api-keys/{key_id}", tags=["Account API keys"])
    def revoke_key(key_id: str, request: Request):
        if not keys.revoke(owner(request), key_id):
            raise HTTPException(404, "key_not_found")
        return {"revoked": True}
