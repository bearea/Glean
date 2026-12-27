"""Owner-scoped voiceprint library for imported audio.

Provider names are opaque stable identities, never human names. Raw embeddings and
provider audio URLs stay server-side. Mutations are durable before network I/O;
ambiguous outcomes require read-only reconciliation, never automatic resubmission.
"""

import array
import asyncio
import hashlib
import json
import math
import secrets
import time
import unicodedata
import uuid
import wave

import httpx
from fastapi import Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from glean.core.domain import Problem

BASE = "https://openspeech.bytedance.com/api/proxy/invoke/"
MAX_SAMPLE = 10 * 1024 * 1024


def sid(entry):
    return entry.get("SpeakID", entry.get("SpeakId"))


def fingerprint(entry):
    return hashlib.sha256(json.dumps(entry.get("Embedding"), sort_keys=True).encode()).hexdigest()


class Person(BaseModel):
    model_config = ConfigDict(extra="forbid")
    display_name: str = Field(min_length=1, max_length=32)

    @field_validator("display_name")
    @classmethod
    def name(cls, value):
        value = unicodedata.normalize("NFC", value.strip())
        if not value or any(unicodedata.category(c).startswith("C") or c in "<>" for c in value):
            raise ValueError("invalid_name")
        return value


class Enrollment(Person):
    sample_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    client_request_id: str = Field(pattern=r"^[A-Za-z0-9_-]{8,64}$")
    consent: bool


class SelfVoiceprint(BaseModel):
    model_config = ConfigDict(extra="forbid")
    voiceprint_id: str | None = Field(..., pattern=r"^[a-f0-9]{32}$")


class Enabled(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool


class Voiceprints:
    def __init__(self, store, settings, *, transport=None, public_origin=None):
        self.store = store
        self.settings = settings
        self.transport = transport
        self.public_origin = public_origin or settings.public_origin
        self.root = store.path.parent / "voiceprint-samples"
        self.root.mkdir(mode=0o700, exist_ok=True)
        self.locks = {}
        with store.connect() as db:
            db.executescript("""CREATE TABLE IF NOT EXISTS voiceprints(
              id TEXT PRIMARY KEY,owner_id TEXT NOT NULL,display_name TEXT NOT NULL,
              provider_name TEXT NOT NULL UNIQUE,provider_id TEXT,state TEXT NOT NULL,
              enabled INTEGER NOT NULL DEFAULT 0,version INTEGER NOT NULL DEFAULT 0,
              updated_at REAL NOT NULL,operation TEXT,request_id TEXT,error TEXT,
              sample_id TEXT,before_fingerprint TEXT,before_enabled INTEGER NOT NULL DEFAULT 1,is_self INTEGER NOT NULL DEFAULT 0,UNIQUE(owner_id,request_id));
              CREATE TABLE IF NOT EXISTS voiceprint_operations(
              owner_id TEXT NOT NULL,request_id TEXT NOT NULL,person_id TEXT NOT NULL,consented_at REAL NOT NULL DEFAULT 0,
              PRIMARY KEY(owner_id,request_id));
              CREATE INDEX IF NOT EXISTS voiceprints_owner ON voiceprints(owner_id,updated_at DESC);
              CREATE TABLE IF NOT EXISTS voiceprint_samples(
              id TEXT PRIMARY KEY,owner_id TEXT NOT NULL,expires_at REAL NOT NULL,token_hash TEXT,
              consumed INTEGER NOT NULL DEFAULT 0,duration REAL NOT NULL);
              CREATE TABLE IF NOT EXISTS recording_stream_voiceprints(recording_id TEXT PRIMARY KEY,owner_id TEXT NOT NULL,snapshot TEXT NOT NULL,active INTEGER NOT NULL DEFAULT 0,segment_id TEXT);
              CREATE TABLE IF NOT EXISTS file_voiceprint_snapshots(
              recording_id TEXT PRIMARY KEY,snapshot TEXT NOT NULL);
            """)
            if "before_enabled" not in {r[1] for r in db.execute("PRAGMA table_info(voiceprints)")}:
                db.execute(
                    "ALTER TABLE voiceprints ADD COLUMN before_enabled INTEGER NOT NULL DEFAULT 1"
                )
            if "consented_at" not in {
                r[1] for r in db.execute("PRAGMA table_info(voiceprint_operations)")
            }:
                db.execute(
                    "ALTER TABLE voiceprint_operations ADD COLUMN consented_at REAL NOT NULL DEFAULT 0"
                )
            if "is_self" not in {r[1] for r in db.execute("PRAGMA table_info(voiceprints)")}:
                db.execute("ALTER TABLE voiceprints ADD COLUMN is_self INTEGER NOT NULL DEFAULT 0")
            db.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS voiceprints_one_self ON voiceprints(owner_id) WHERE is_self=1"
            )
            db.execute("UPDATE recording_stream_voiceprints SET active=0")
            # A process stopped during I/O cannot claim success or retry a mutation.
            db.execute("UPDATE voiceprints SET state='uncertain',enabled=0 WHERE state='pending'")
        with self.store.connect() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS voiceprint_excerpt_sources(sample_id TEXT PRIMARY KEY,owner_id TEXT NOT NULL,recording_id TEXT NOT NULL,signature TEXT NOT NULL,metadata TEXT NOT NULL)"
            )
        self.cleanup()

    async def maintain(self):
        while True:
            await asyncio.sleep(60)
            await asyncio.to_thread(self.cleanup)

    def cleanup(self):
        with self.store.connect() as db:
            expired = db.execute(
                "SELECT id FROM voiceprint_samples WHERE expires_at<?", (time.time(),)
            ).fetchall()
            for row in expired:
                (self.root / (row["id"] + ".wav")).unlink(missing_ok=True)
            db.execute("DELETE FROM voiceprint_samples WHERE expires_at<?", (time.time(),))
            db.execute(
                "DELETE FROM voiceprint_excerpt_sources WHERE sample_id NOT IN (SELECT id FROM voiceprint_samples)"
            )

    def lock(self, uid):
        return self.locks.setdefault(uid, asyncio.Lock())

    def get(self, uid, pid):
        with self.store.connect() as db:
            row = db.execute(
                "SELECT * FROM voiceprints WHERE id=? AND owner_id=?", (pid, uid)
            ).fetchone()
        if not row:
            raise Problem("voiceprint_not_found", "声纹不存在", 404)
        return dict(row)

    def public(self, row):
        return {
            k: row[k]
            for k in (
                "id",
                "display_name",
                "state",
                "enabled",
                "version",
                "updated_at",
                "provider_id",
                "error",
                "is_self",
            )
        }

    def listing(self, uid):
        with self.store.connect() as db:
            rows = db.execute(
                "SELECT * FROM voiceprints WHERE owner_id=? AND state!='deleted' ORDER BY updated_at DESC,id",
                (uid,),
            ).fetchall()
        return {
            "items": [self.public(dict(r)) for r in rows],
            "limit": 50,
            "stream_mode": "disabled",
        }

    def snapshot(self, db, uid):
        if not self.settings.voiceprint_key:
            return []
        return [
            dict(r)
            for r in db.execute(
                "SELECT id,provider_id,provider_name,display_name,version FROM voiceprints WHERE owner_id=? AND state='active' AND enabled=1 ORDER BY id LIMIT 50",
                (uid,),
            )
        ]

    async def call(self, action, body):
        if not self.settings.voiceprint_key:
            raise Problem("voiceprint_unconfigured", "尚未配置声纹服务", 503)
        try:
            async with httpx.AsyncClient(
                timeout=60, trust_env=False, follow_redirects=False, transport=self.transport
            ) as client:
                response = await client.post(
                    BASE,
                    params={"Action": action},
                    headers={"X-Api-Key": self.settings.voiceprint_key},
                    json=body,
                )
            data = response.json()
            if (
                response.status_code != 200
                or data.get("ResponseMetadata", {}).get("Error")
                or data.get("Result", {}).get("Code") != 1000
            ):
                raise Problem(
                    "voiceprint_provider_rejected",
                    "声纹服务未完成操作，请检查服务权限或稍后重试",
                    502,
                )
            return data["Result"]
        except (httpx.TransportError, ValueError) as exc:
            raise Problem(
                "voiceprint_outcome_unknown", "服务结果暂未确认，请刷新核对，不要重复注册", 502
            ) from exc

    async def read(self, provider_id):
        result = await self.call("GetVoiceprint", {"SpeakIdList": [provider_id]})
        return next((e for e in result.get("AudioEmbedding", []) if sid(e) == provider_id), None)

    def revoke(self, sample_id):
        if not sample_id:
            return
        with self.store.connect() as db:
            db.execute(
                "UPDATE voiceprint_samples SET token_hash=NULL,expires_at=? WHERE id=?",
                (time.time() - 1, sample_id),
            )
        self.cleanup()

    async def reconcile(self, uid, pid):
        async with self.lock(uid):
            row = self.get(uid, pid)
            if row["state"] not in {"uncertain", "pending"}:
                return self.public(row)
            entry = None
            if row["provider_id"]:
                entry = await self.read(row["provider_id"])
            else:
                # Bounded scan; absence is inconclusive. Never create another voiceprint.
                for offset in range(20):
                    result = await self.call("ListVoiceprint", {"Limit": 50, "Offset": offset})
                    entry = next(
                        (
                            e
                            for e in result.get("AudioEmbedding", [])
                            if e.get("SpeakerName") == row["provider_name"]
                        ),
                        None,
                    )
                    if entry or (offset + 1) * 50 >= result.get("TotalCount", 0):
                        break
            done = False
            if row["operation"] == "delete":
                done = entry is None
                if done:
                    with self.store.connect() as db:
                        db.execute(
                            "UPDATE voiceprints SET state='deleted',enabled=0,is_self=0,error=NULL WHERE id=?",
                            (pid,),
                        )
            elif (
                entry
                and entry.get("Status") == 1
                and entry.get("SpeakerName") == row["provider_name"]
            ):
                done = (
                    row["operation"] == "create" or fingerprint(entry) != row["before_fingerprint"]
                )
                if done:
                    self.activate(pid, entry)
            if done:
                self.revoke(row["sample_id"])
            return self.public(self.get(uid, pid))

    def activate(self, pid, entry):
        with self.store.connect() as db:
            db.execute(
                "UPDATE voiceprints SET provider_id=?,state='active',enabled=before_enabled,version=version+1,updated_at=?,error=NULL,before_fingerprint=? WHERE id=?",
                (sid(entry), time.time(), fingerprint(entry), pid),
            )

    async def set_self(self, uid, pid):
        async with self.lock(uid):
            with self.store.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                if pid is not None:
                    row = db.execute(
                        "SELECT * FROM voiceprints WHERE id=? AND owner_id=?", (pid, uid)
                    ).fetchone()
                    if not row:
                        raise Problem("voiceprint_not_found", "声纹不存在", 404)
                    if row["state"] != "active":
                        raise Problem("voiceprint_unavailable", "只能将可用声纹设为我", 409)
                db.execute(
                    "UPDATE voiceprints SET is_self=0 WHERE owner_id=? AND is_self=1", (uid,)
                )
                if pid is not None:
                    db.execute(
                        "UPDATE voiceprints SET is_self=1 WHERE owner_id=? AND id=?", (uid, pid)
                    )
            return self.listing(uid)

    def require_unused(self, pid):
        with self.store.connect() as db:
            has_jobs = db.execute("SELECT 1 FROM sqlite_master WHERE name='file_jobs'").fetchone()
            used = (
                db.execute(
                    "SELECT 1 FROM file_jobs j JOIN file_voiceprint_snapshots s ON s.recording_id=j.recording_id, json_each(s.snapshot) p WHERE j.state IN ('queued','submitting','processing') AND json_extract(p.value,'$.id')=? LIMIT 1",
                    (pid,),
                ).fetchone()
                if has_jobs
                else None
            )
        if used:
            raise Problem(
                "voiceprint_in_use", "有转写任务正在使用此声纹，请完成后再采集或删除", 409
            )

    async def enroll(self, uid, body, pid=None):
        if not self.public_origin or not self.settings.voiceprint_key:
            raise Problem("voiceprint_unconfigured", "请先配置语音服务及 HTTPS 站点地址", 503)
        if not body.consent:
            raise Problem("voiceprint_consent_required", "请确认已获得本人同意", 422)
        async with self.lock(uid):
            self.cleanup()
            with self.store.connect() as db:
                prior = db.execute(
                    "SELECT v.* FROM voiceprints v JOIN voiceprint_operations o ON o.person_id=v.id WHERE o.owner_id=? AND o.request_id=?",
                    (uid, body.client_request_id),
                ).fetchone()
                if prior:
                    if pid and prior["id"] != pid:
                        raise Problem("voiceprint_request_conflict", "请求标识已被使用", 409)
                    return self.public(dict(prior))
                sample = db.execute(
                    "SELECT * FROM voiceprint_samples WHERE id=? AND owner_id=? AND consumed=0 AND expires_at>?",
                    (body.sample_id, uid, time.time()),
                ).fetchone()
                if not sample:
                    raise Problem("voiceprint_sample_expired", "样本已过期，请重新采集或上传", 409)
            from .voiceprint_excerpts import validate_source

            validate_source(self, body.sample_id, uid)
            if pid:
                row = self.get(uid, pid)
                self.require_unused(pid)
                if row["state"] != "active":
                    raise Problem("voiceprint_busy", "请先核对上一次操作结果", 409)
            else:
                with self.store.connect() as db:
                    count = db.execute(
                        "SELECT COUNT(*) FROM voiceprints WHERE owner_id=? AND state!='deleted'",
                        (uid,),
                    ).fetchone()[0]
                if count >= 50:
                    raise Problem("voiceprint_limit", "每个账号最多保存50个声纹", 409)
                pid = uuid.uuid4().hex
                row = {"provider_name": "vp_" + pid, "provider_id": None}
            token = secrets.token_urlsafe(32)
            with self.store.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                claimed = db.execute(
                    "UPDATE voiceprint_samples SET consumed=1,token_hash=? WHERE id=? AND consumed=0",
                    (hashlib.sha256(token.encode()).hexdigest(), body.sample_id),
                ).rowcount
                if not claimed:
                    raise Problem("voiceprint_sample_used", "样本已使用，请重新上传", 409)
                db.execute(
                    "INSERT INTO voiceprint_operations(owner_id,request_id,person_id,consented_at) VALUES(?,?,?,?)",
                    (uid, body.client_request_id, pid, time.time()),
                )
                if row["provider_id"]:
                    db.execute(
                        "UPDATE voiceprints SET state='pending',before_enabled=enabled,enabled=0,operation='update',sample_id=?,request_id=?,error=NULL WHERE id=?",
                        (body.sample_id, body.client_request_id, pid),
                    )
                else:
                    db.execute(
                        "INSERT INTO voiceprints(id,owner_id,display_name,provider_name,state,updated_at,operation,request_id,sample_id) VALUES(?,?,?,?,?,?,?,?,?)",
                        (
                            pid,
                            uid,
                            body.display_name,
                            row["provider_name"],
                            "pending",
                            time.time(),
                            "create",
                            body.client_request_id,
                            body.sample_id,
                        ),
                    )
            payload = {
                "Action": 1 if row["provider_id"] else 0,
                "AudioUrl": self.public_origin + "/api/asr/voiceprint-source/" + token,
                "SpeakerName": row["provider_name"],
            }
            if row["provider_id"]:
                payload["SpeakId"] = row["provider_id"]
            try:
                result = await self.call("UpdateVoiceprint", payload)
                provider_id = sid(result) or row["provider_id"]
                if not provider_id:
                    raise Problem("voiceprint_outcome_unknown", "注册结果需要刷新核对", 502)
                with self.store.connect() as db:
                    db.execute(
                        "UPDATE voiceprints SET provider_id=? WHERE id=?", (provider_id, pid)
                    )
                entry = await self.read(provider_id)
                if (
                    not entry
                    or entry.get("Status") != 1
                    or entry.get("SpeakerName") != row["provider_name"]
                ):
                    raise Problem("voiceprint_outcome_unknown", "注册结果需要刷新核对", 502)
                self.activate(pid, entry)
                self.revoke(body.sample_id)
            except Problem as exc:
                with self.store.connect() as db:
                    db.execute(
                        "UPDATE voiceprints SET state='uncertain',enabled=0,error=? WHERE id=?",
                        (exc.message, pid),
                    )
            except BaseException:
                with self.store.connect() as db:
                    db.execute(
                        "UPDATE voiceprints SET state='uncertain',enabled=0 WHERE id=?", (pid,)
                    )
                raise
            return self.public(self.get(uid, pid))

    async def delete(self, uid, pid):
        async with self.lock(uid):
            row = self.get(uid, pid)
            if row["state"] == "deleted":
                return self.public(row)
            self.require_unused(pid)
            if row["state"] in {"pending", "uncertain"}:
                raise Problem("voiceprint_busy", "请先刷新核对上一次操作结果", 409)
            with self.store.connect() as db:
                db.execute(
                    "UPDATE voiceprints SET state='pending',operation='delete',enabled=0,error=NULL WHERE id=?",
                    (pid,),
                )
            try:
                await self.call("UpdateVoiceprint", {"Action": 2, "SpeakId": row["provider_id"]})
                if await self.read(row["provider_id"]):
                    raise Problem("voiceprint_outcome_unknown", "删除结果需要刷新核对", 502)
                with self.store.connect() as db:
                    db.execute(
                        "UPDATE voiceprints SET state='deleted',is_self=0,updated_at=? WHERE id=?",
                        (time.time(), pid),
                    )
                self.revoke(row["sample_id"])
            except Problem as exc:
                with self.store.connect() as db:
                    db.execute(
                        "UPDATE voiceprints SET state='uncertain',error=? WHERE id=?",
                        (exc.message, pid),
                    )
            except BaseException:
                with self.store.connect() as db:
                    db.execute(
                        "UPDATE voiceprints SET state='uncertain',enabled=0 WHERE id=?", (pid,)
                    )
                raise
            return self.public(self.get(uid, pid))


async def convert_sample(source, target):
    process = await asyncio.create_subprocess_exec(
        "ffmpeg",
        "-v",
        "error",
        "-nostdin",
        "-y",
        "-protocol_whitelist",
        "file",
        "-format_whitelist",
        "wav,mp3,mov,ogg,matroska,webm",
        "-i",
        str(source),
        "-t",
        "31",
        "-vn",
        "-ar",
        "16000",
        "-ac",
        "1",
        "-c:a",
        "pcm_s16le",
        str(target),
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        await asyncio.wait_for(process.wait(), 30)
    except BaseException:
        if process.returncode is None:
            process.kill()
            await process.wait()
        raise
    if process.returncode:
        raise Problem("voiceprint_invalid_audio", "无法读取音频，请使用有效音频文件", 422)
    try:
        with wave.open(str(target)) as audio:
            duration = audio.getnframes() / audio.getframerate()
            samples = array.array("h", audio.readframes(audio.getnframes()))
        rms = math.sqrt(sum(int(x) * int(x) for x in samples) / max(1, len(samples)))
        if not 5 <= duration <= 30:
            raise Problem("voiceprint_duration", "请使用5～30秒的音频样本", 422)
        if rms < 80:
            raise Problem("voiceprint_silent", "声音过小或没有有效语音，请重新采集", 422)
        return duration
    except (wave.Error, EOFError) as exc:
        raise Problem("voiceprint_invalid_audio", "音频格式无效", 422) from exc


def install_voiceprints(app, service, owner):
    def answer(exc):
        return JSONResponse({"error": {"code": exc.code, "message": exc.message}}, exc.status)

    @app.get("/api/asr/voiceprints")
    async def listing(request: Request):
        return service.listing(owner(request))

    @app.put("/api/asr/voiceprints/self")
    async def set_self(body: SelfVoiceprint, request: Request):
        try:
            return await service.set_self(owner(request), body.voiceprint_id)
        except Problem as exc:
            return answer(exc)

    @app.post("/api/asr/voiceprints/samples", status_code=201)
    async def sample(request: Request):
        uid = owner(request)
        service.cleanup()
        pid = uuid.uuid4().hex
        source = service.root / (pid + ".input")
        target = service.root / (pid + ".wav")
        saved = False
        try:
            async with service.lock(uid):
                with service.store.connect() as db:
                    count = db.execute(
                        "SELECT COUNT(*) FROM voiceprint_samples WHERE owner_id=?", (uid,)
                    ).fetchone()[0]
                if count >= 5:
                    raise Problem("voiceprint_sample_limit", "请稍后再上传样本", 429)
                size = 0
                with source.open("xb") as file:
                    source.chmod(0o600)
                    async for data in request.stream():
                        size += len(data)
                        if size > MAX_SAMPLE:
                            raise Problem("voiceprint_sample_large", "请选择10MB以内的样本", 413)
                        file.write(data)
                duration = await convert_sample(source, target)
                target.chmod(0o600)
                with service.store.connect() as db:
                    db.execute(
                        "INSERT INTO voiceprint_samples(id,owner_id,expires_at,duration) VALUES(?,?,?,?)",
                        (pid, uid, time.time() + 1800, duration),
                    )
                saved = True
                return {"sample_id": pid, "duration": duration}
        except Problem as exc:
            return answer(exc)
        except (OSError, TimeoutError):
            return answer(Problem("voiceprint_sample_failed", "样本处理失败，请稍后重试", 503))
        finally:
            source.unlink(missing_ok=True)
            if not saved:
                target.unlink(missing_ok=True)

    @app.post("/api/asr/voiceprints")
    async def create(body: Enrollment, request: Request):
        try:
            return await service.enroll(owner(request), body)
        except Problem as exc:
            return answer(exc)

    @app.post("/api/asr/voiceprints/{pid}/sample")
    async def replace(pid: str, body: Enrollment, request: Request):
        try:
            return await service.enroll(owner(request), body, pid)
        except Problem as exc:
            return answer(exc)

    @app.patch("/api/asr/voiceprints/{pid}/name")
    async def rename(pid: str, body: Person, request: Request):
        try:
            uid = owner(request)
            async with service.lock(uid):
                row = service.get(uid, pid)
                if row["state"] != "active":
                    raise Problem("voiceprint_busy", "请先核对声纹状态", 409)
                with service.store.connect() as db:
                    db.execute(
                        "UPDATE voiceprints SET display_name=?,updated_at=?,version=version+1 WHERE id=?",
                        (body.display_name, time.time(), pid),
                    )
                return service.public(service.get(uid, pid))
        except Problem as exc:
            return answer(exc)

    @app.patch("/api/asr/voiceprints/{pid}/enabled")
    async def enabled(pid: str, body: Enabled, request: Request):
        try:
            uid = owner(request)
            async with service.lock(uid):
                row = service.get(uid, pid)
                if row["state"] != "active":
                    raise Problem("voiceprint_busy", "声纹尚未可用，请先刷新核对", 409)
                with service.store.connect() as db:
                    db.execute(
                        "UPDATE voiceprints SET enabled=?,updated_at=? WHERE id=?",
                        (int(body.enabled), time.time(), pid),
                    )
                return service.public(service.get(uid, pid))
        except Problem as exc:
            return answer(exc)

    @app.post("/api/asr/voiceprints/{pid}/reconcile")
    async def reconcile(pid: str, request: Request):
        try:
            return await service.reconcile(owner(request), pid)
        except Problem as exc:
            return answer(exc)

    @app.delete("/api/asr/voiceprints/{pid}")
    async def delete(pid: str, request: Request):
        try:
            return await service.delete(owner(request), pid)
        except Problem as exc:
            return answer(exc)

    @app.get("/api/asr/voiceprint-source/{token}")
    async def source(token: str):
        if len(token) != 43:
            return JSONResponse({}, 404)
        with service.store.connect() as db:
            row = db.execute(
                "SELECT s.id FROM voiceprint_samples s JOIN voiceprints v ON v.sample_id=s.id WHERE s.token_hash=? AND s.expires_at>? AND v.state IN ('pending','uncertain') AND v.operation IN ('create','update')",
                (hashlib.sha256(token.encode()).hexdigest(), time.time()),
            ).fetchone()
        if not row:
            return JSONResponse({}, 404)
        return FileResponse(
            service.root / (row["id"] + ".wav"),
            media_type="audio/wav",
            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
        )
