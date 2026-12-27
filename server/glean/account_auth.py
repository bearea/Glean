"""Single-service accounts and revocable sessions; only password/token hashes persist."""

import hashlib
import hmac
import re
import secrets
import time
from zoneinfo import ZoneInfo

from .library_time import LEGACY_ZONE, supported_zones

COOKIE = "glean_session"


def valid_new_password(password):
    return bool(
        8 <= len(password) <= 64
        and re.fullmatch(r"[!-~]+", password)
        and re.search(r"[A-Za-z]", password)
        and re.search(r"[0-9]", password)
    )


def password_hash(password):
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode(), salt=salt, n=16384, r=8, p=1, dklen=32, maxmem=64 * 1024 * 1024
    )
    return "scrypt$16384$8$1$" + salt.hex() + "$" + digest.hex()


def password_matches(password, encoded):
    try:
        kind, n, r, p, salt, digest = encoded.split("$")
        if (kind, n, r, p) != ("scrypt", "16384", "8", "1"):
            return False
        got = hashlib.scrypt(
            password.encode(),
            salt=bytes.fromhex(salt),
            n=16384,
            r=8,
            p=1,
            dklen=32,
            maxmem=64 * 1024 * 1024,
        )
        return hmac.compare_digest(got, bytes.fromhex(digest))
    except (ValueError, TypeError):
        return False


class AccountAuth:
    def __init__(self, store, *, session_seconds=7 * 86400):
        self.store = store
        self.session_seconds = session_seconds
        self.dummy = password_hash(secrets.token_urlsafe(32))
        with store.connect() as db:
            db.executescript("""CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY,username TEXT NOT NULL UNIQUE,password_hash TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS account_sessions(token_hash TEXT PRIMARY KEY,user_id TEXT NOT NULL,expires_at INTEGER NOT NULL,revoked INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS login_failures(key TEXT PRIMARY KEY,count INTEGER NOT NULL,started REAL NOT NULL,blocked_until REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS registration_attempts(source_hash TEXT PRIMARY KEY,count INTEGER NOT NULL,started REAL NOT NULL);""")

    def bootstrap(self, username, encoded):
        # Initial hash only. Existing account is never silently reset on restart.
        if not username or not encoded.startswith("scrypt$16384$8$1$"):
            raise ValueError("explicit account username and standard scrypt hash required")
        with self.store.connect() as db:
            db.execute(
                "INSERT OR IGNORE INTO users VALUES (?,?,?)",
                (secrets.token_hex(16), username, encoded),
            )

    def empty(self):
        with self.store.connect() as db:
            return db.execute("SELECT 1 FROM users LIMIT 1").fetchone() is None

    def register(
        self,
        username,
        password,
        confirmation,
        source,
        *,
        first_only=False,
        timezone=LEGACY_ZONE.key,
    ):
        # This policy applies only to new accounts; bootstrap/login never reset legacy users.
        now = time.time()
        key = hashlib.sha256(("register\0" + source).encode()).hexdigest()
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute(
                "SELECT * FROM registration_attempts WHERE source_hash=?", (key,)
            ).fetchone()
            count = old["count"] if old and now - old["started"] < 3600 else 0
            if count >= 10:
                return {"error": "registration_rate_limited", "status": 429}
            started = old["started"] if count else now
            db.execute(
                "INSERT OR REPLACE INTO registration_attempts VALUES (?,?,?)",
                (key, count + 1, started),
            )
            db.execute("DELETE FROM registration_attempts WHERE started<?", (now - 86400,))
        username = username.strip()
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{2,23}", username):
            return {"error": "invalid_registration_username", "status": 422}
        if not valid_new_password(password):
            return {"error": "weak_registration_password", "status": 422}
        if password != confirmation:
            return {"error": "password_confirmation_mismatch", "status": 422}
        username = username.lower()
        with self.store.connect() as db:
            if db.execute("SELECT 1 FROM users WHERE lower(username)=?", (username,)).fetchone():
                return {"error": "username_taken", "status": 409}
        if timezone not in supported_zones():
            return {"error": "invalid_timezone", "status": 422}
        zone = ZoneInfo(timezone)
        encoded = password_hash(password)
        uid = secrets.token_hex(16)
        token = secrets.token_urlsafe(32)
        expires = int(now) + self.session_seconds
        with self.store.connect() as db:
            # Serialize duplicate checks and both inserts: no half-created account or duplicate UID.
            db.execute("BEGIN IMMEDIATE")
            if first_only and db.execute("SELECT 1 FROM users LIMIT 1").fetchone():
                return {"error": "registration_disabled", "status": 403}
            if db.execute("SELECT 1 FROM users WHERE lower(username)=?", (username,)).fetchone():
                return {"error": "username_taken", "status": 409}
            if first_only:
                db.execute("INSERT INTO library_clock(id,timezone) VALUES (1,?)", (zone.key,))
            db.execute("INSERT INTO users VALUES (?,?,?)", (uid, username, encoded))
            db.execute(
                "INSERT INTO account_sessions VALUES (?,?,?,0)",
                (hashlib.sha256(token.encode()).hexdigest(), uid, expires),
            )
        if first_only:
            self.store.zone = zone
        return {
            "access_token": token,
            "expires_at": expires,
            "user": {"id": uid, "username": username},
        }

    def login(self, username, password, source):
        now = time.time()
        key = hashlib.sha256((username.lower() + "\0" + source).encode()).hexdigest()
        with self.store.connect() as db:
            limited = db.execute("SELECT * FROM login_failures WHERE key=?", (key,)).fetchone()
            if limited and limited["blocked_until"] > now:
                return {"error": "login_rate_limited", "status": 429}
            user = db.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
            if not user:
                user = db.execute(
                    "SELECT * FROM users WHERE username=?", (username.lower(),)
                ).fetchone()
        valid = password_matches(password, user["password_hash"] if user else self.dummy)
        if not user or not valid:
            with self.store.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                old = db.execute("SELECT * FROM login_failures WHERE key=?", (key,)).fetchone()
                count = old["count"] + 1 if old and now - old["started"] < 900 else 1
                started = old["started"] if old and now - old["started"] < 900 else now
                db.execute(
                    "INSERT OR REPLACE INTO login_failures VALUES (?,?,?,?)",
                    (key, count, started, now + 300 if count >= 5 else 0),
                )
            return {"error": "invalid_credentials", "status": 401}
        token = secrets.token_urlsafe(32)
        expires = int(now) + self.session_seconds
        with self.store.connect() as db:
            db.execute("DELETE FROM login_failures WHERE key=?", (key,))
            db.execute(
                "INSERT INTO account_sessions VALUES (?,?,?,0)",
                (hashlib.sha256(token.encode()).hexdigest(), user["id"], expires),
            )
        return {
            "access_token": token,
            "expires_at": expires,
            "user": {"id": user["id"], "username": user["username"]},
        }

    def change_password(self, uid, old_password, password, confirmation, source):
        if not valid_new_password(password):
            return {"error": "weak_registration_password", "status": 422}
        if password != confirmation:
            return {"error": "password_confirmation_mismatch", "status": 422}
        now = time.time()
        key = hashlib.sha256(("password-change\0" + uid + "\0" + source).encode()).hexdigest()
        with self.store.connect() as db:
            limited = db.execute("SELECT * FROM login_failures WHERE key=?", (key,)).fetchone()
            if limited and limited["blocked_until"] > now:
                return {"error": "password_change_rate_limited", "status": 429}
            user = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        if not user or not password_matches(
            old_password, user["password_hash"] if user else self.dummy
        ):
            with self.store.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                old = db.execute("SELECT * FROM login_failures WHERE key=?", (key,)).fetchone()
                count = old["count"] + 1 if old and now - old["started"] < 900 else 1
                started = old["started"] if old and now - old["started"] < 900 else now
                db.execute(
                    "INSERT OR REPLACE INTO login_failures VALUES (?,?,?,?)",
                    (key, count, started, now + 300 if count >= 5 else 0),
                )
            return {"error": "invalid_old_password", "status": 400}
        encoded = password_hash(password)
        token = secrets.token_urlsafe(32)
        expires = int(now) + self.session_seconds
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            changed = db.execute(
                "UPDATE users SET password_hash=? WHERE id=? AND password_hash=?",
                (encoded, uid, user["password_hash"]),
            ).rowcount
            if changed != 1:
                return {"error": "password_changed_concurrently", "status": 409}
            db.execute("UPDATE account_sessions SET revoked=1 WHERE user_id=?", (uid,))
            db.execute(
                "INSERT INTO account_sessions VALUES (?,?,?,0)",
                (hashlib.sha256(token.encode()).hexdigest(), uid, expires),
            )
            db.execute("DELETE FROM login_failures WHERE key=?", (key,))
        return {
            "access_token": token,
            "expires_at": expires,
            "user": {"id": uid, "username": user["username"]},
        }

    def resolve(self, token):
        if not token:
            return None
        now = time.time()
        digest = hashlib.sha256(token.encode()).hexdigest()
        query = "SELECT u.id,u.username,s.expires_at FROM account_sessions s JOIN users u ON u.id=s.user_id WHERE token_hash=? AND revoked=0 AND expires_at>?"
        with self.store.connect() as db:
            row = db.execute(query, (digest, now)).fetchone()
            # Avoid a write transaction on every HTTP request and socket check.
            if row and row["expires_at"] < now + self.session_seconds / 2:
                db.execute(
                    "UPDATE account_sessions SET expires_at=? WHERE token_hash=? AND revoked=0 AND expires_at>? AND expires_at<?",
                    (int(now) + self.session_seconds, digest, now, now + self.session_seconds / 2),
                )
                row = db.execute(query, (digest, now)).fetchone()
        return (
            {
                "user": {"id": row["id"], "username": row["username"]},
                "expires_at": row["expires_at"],
            }
            if row
            else None
        )

    def logout(self, token):
        if token:
            with self.store.connect() as db:
                db.execute(
                    "UPDATE account_sessions SET revoked=1 WHERE token_hash=?",
                    (hashlib.sha256(token.encode()).hexdigest(),),
                )
