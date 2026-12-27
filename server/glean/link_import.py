"""Link downloads feed the existing immutable file upload and file-ASR handlers."""

import asyncio
import ipaddress
import json
import os
import re
import socket
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit, urlunsplit

import httpx
from fastapi import HTTPException, Request
from pydantic import BaseModel, Field

from .file_asr import MAX_FILE, TYPES

HEADERS = {"User-Agent": "Mozilla/5.0", "Accept-Encoding": "identity"}


class LinkBody(BaseModel):
    url: str = Field(min_length=1, max_length=4096)
    client_import_id: str = Field(min_length=1, max_length=128)
    title: str = Field(default="", max_length=256)
    folder_id: str | None = Field(default=None, max_length=128)


class LinkError(Exception):
    def __init__(self, code, message):
        self.code = code
        self.message = message
        super().__init__(message)


def clean_url(value):
    try:
        p = urlsplit(value.strip())
        port = p.port
        if (
            p.scheme not in {"http", "https"}
            or not p.hostname
            or p.username is not None
            or p.password is not None
            or port not in {None, 80, 443}
        ):
            raise ValueError()
        if any(ord(c) < 33 for c in value.strip()) or "\\" in value:
            raise ValueError()
        host = p.hostname.encode("idna").decode("ascii").lower()
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            address = None
        if address is not None and not address.is_global:
            raise ValueError()
        if host in {"localhost", "localhost.localdomain"}:
            raise ValueError()
        netloc = ("[" + host + "]" if ":" in host else host) + ((":" + str(port)) if port else "")
        return urlunsplit((p.scheme, netloc, p.path or "/", p.query, ""))
    except (ValueError, UnicodeError):
        raise LinkError("invalid_link", "请输入有效的公开音频或视频链接")


async def public_address(host, port):
    try:
        answers = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        raise LinkError("link_dns_failed", "链接地址无法解析，请检查后重试")
    ips = list(dict.fromkeys(item[4][0] for item in answers))
    if not ips or any(not ipaddress.ip_address(ip).is_global for ip in ips):
        raise LinkError("unsafe_link", "不支持访问此链接地址")
    return ips[0]


class Downloader:
    @asynccontextmanager
    async def response(self, url, *, headers=None):
        # Pin validated DNS to the connection; retain original Host and TLS SNI.
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(30, connect=15), trust_env=False, follow_redirects=False
        ) as client:
            for hop in range(6):
                url = clean_url(url)
                p = urlsplit(url)
                ip = await public_address(
                    p.hostname, p.port or (443 if p.scheme == "https" else 80)
                )
                target = httpx.URL(url).copy_with(host=ip)
                request = client.build_request(
                    "GET",
                    target,
                    headers={**HEADERS, **(headers or {}), "Host": p.netloc},
                    extensions={"sni_hostname": p.hostname},
                )
                response = await client.send(request, stream=True)
                if response.status_code in {301, 302, 303, 307, 308}:
                    location = response.headers.get("location")
                    await response.aclose()
                    if not location:
                        raise LinkError("link_redirect_failed", "链接跳转无效")
                    url = urljoin(url, location)
                    continue
                try:
                    if response.status_code != 200:
                        raise LinkError(
                            "link_download_failed",
                            "下载失败，链接可能已失效、需要登录或暂时无法访问",
                        )
                    yield response, url
                finally:
                    await response.aclose()
                return
            raise LinkError("link_redirect_failed", "链接跳转次数过多")

    async def json(self, url):
        async with self.response(url, headers={"Referer": "https://www.bilibili.com/"}) as (
            response,
            _,
        ):
            data = bytearray()
            async for chunk in response.aiter_bytes():
                data.extend(chunk)
                if len(data) > 2 * 1024 * 1024:
                    raise LinkError("link_response_large", "链接解析响应过大")
            try:
                value = json.loads(data)
            except ValueError:
                raise LinkError("link_parse_failed", "无法解析视频链接")
            if value.get("code") != 0:
                raise LinkError("video_unavailable", "视频暂时无法获取，可能需要登录或没有访问权限")
            return value["data"]

    async def resolve(self, url):
        p = urlsplit(url)
        host = p.hostname
        if host == "b23.tv":
            async with self.response(url) as (response, final):
                if urlsplit(final).hostname not in {
                    "www.bilibili.com",
                    "bilibili.com",
                    "m.bilibili.com",
                }:
                    raise LinkError("unsupported_link", "暂不支持此视频链接")
                url = final
                p = urlsplit(url)
                host = p.hostname
        if host in {"www.bilibili.com", "bilibili.com", "m.bilibili.com"}:
            match = re.search(r"/video/(BV[a-zA-Z0-9]{10})(?:/|$)", p.path)
            if not match:
                raise LinkError("unsupported_link", "暂不支持此视频链接")
            bv = match[1]
            page = parse_qs(p.query).get("p", ["1"])[0]
            if not page.isdigit() or not 1 <= int(page) <= 10000:
                raise LinkError("invalid_link", "视频分集参数无效")
            pages = await self.json(
                "https://api.bilibili.com/x/player/pagelist?" + urlencode({"bvid": bv})
            )
            if not isinstance(pages, list) or int(page) > len(pages):
                raise LinkError("video_unavailable", "视频分集不存在")
            part = pages[int(page) - 1]
            if part.get("duration", 0) > 18000:
                raise LinkError("invalid_audio_or_duration", "请选择 5 小时以内的音频")
            data = await self.json(
                "https://api.bilibili.com/x/player/playurl?"
                + urlencode({"bvid": bv, "cid": part["cid"], "fnval": 4048, "fnver": 0, "fourk": 0})
            )
            tracks = (data.get("dash") or {}).get("audio") or []
            if not tracks:
                raise LinkError(
                    "video_audio_unavailable", "无法获取视频音频，可能需要登录或没有独立音轨"
                )
            track = min(tracks, key=lambda t: t.get("bandwidth", 0))
            return (
                track.get("baseUrl") or track.get("base_url"),
                part.get("part") or bv,
                "audio/mp4",
                {"Referer": "https://www.bilibili.com/"},
                "https://www.bilibili.com/video/" + bv + "/?p=" + page,
            )
        return url, "链接导入", None, {}, url

    async def download(self, url, path, progress):
        source, title, mime, headers, canonical = await self.resolve(url)
        async with self.response(source, headers=headers) as (response, final):
            mime = mime or response.headers.get("content-type", "").split(";")[0].lower()
            if mime not in TYPES:
                suffix = Path(urlsplit(final).path).suffix.lower()
                mime = {
                    ".wav": "audio/wav",
                    ".mp3": "audio/mpeg",
                    ".m4a": "audio/mp4",
                    ".ogg": "audio/ogg",
                }.get(suffix)
            if mime not in TYPES:
                raise LinkError("unsupported_audio_format", "链接没有返回支持的音频文件")
            try:
                total = int(response.headers.get("content-length", "0"))
            except ValueError:
                total = 0
            if total > MAX_FILE:
                raise LinkError("file_too_large", "请选择 512MB 以内的音频")
            size = 0
            last = 0
            with open(path, "wb") as file:
                async for chunk in response.aiter_bytes(chunk_size=256 * 1024):
                    size += len(chunk)
                    if size > MAX_FILE:
                        raise LinkError("file_too_large", "音频超过 512MB 上限")
                    file.write(chunk)
                    if time.monotonic() - last > 0.5:
                        progress(size, total)
                        last = time.monotonic()
                file.flush()
                os.fsync(file.fileno())
            if not size:
                raise LinkError("empty_audio", "下载的音频为空")
            progress(size, total)
        return title, mime, canonical


class LinkImports:
    def __init__(self, app, store, files, owner, metadata, hotwords):
        self.store = store
        self.files = files
        self.owner = owner
        self.metadata = metadata
        self.hotwords = hotwords
        self.tasks = {}
        self.downloader = Downloader()
        self.download_slots = asyncio.Semaphore(4)
        self.endpoints = {r.path: r.endpoint for r in app.routes if hasattr(r, "endpoint")}
        self.root = store.path.parent / "link-downloads"
        self.root.mkdir(mode=0o700, exist_ok=True)
        with store.connect() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS link_imports(id TEXT PRIMARY KEY,owner_id TEXT NOT NULL,client_id TEXT NOT NULL,url TEXT NOT NULL,payload TEXT NOT NULL,state TEXT NOT NULL,recording_id TEXT,error TEXT,downloaded INTEGER NOT NULL DEFAULT 0,total INTEGER NOT NULL DEFAULT 0,created_at REAL NOT NULL,UNIQUE(owner_id,client_id))"
            )
            for name in ["source_url", "source_title"]:
                if name not in {r[1] for r in db.execute("PRAGMA table_info(recordings)")}:
                    db.execute("ALTER TABLE recordings ADD COLUMN " + name + " TEXT")
        app.state.link_imports = self

    def row(self, jid, uid):
        with self.store.connect() as db:
            r = db.execute(
                "SELECT * FROM link_imports WHERE id=? AND owner_id=?", (jid, uid)
            ).fetchone()
        if not r:
            raise HTTPException(404, "link_import_not_found")
        return dict(r)

    def update(self, jid, **fields):
        with self.store.connect() as db:
            db.execute(
                "UPDATE link_imports SET " + ",".join(k + "=?" for k in fields) + " WHERE id=?",
                (*fields.values(), jid),
            )

    def status(self, jid, uid):
        r = self.row(jid, uid)
        record = None
        if r["recording_id"]:
            row = self.store.get(r["recording_id"], uid)
            if row:
                record = self.metadata(row, include_result=True)
            else:
                raise HTTPException(410, "recording_deleted")
        return {
            "id": jid,
            "state": r["state"],
            "downloaded": r["downloaded"],
            "total": r["total"],
            "error": json.loads(r["error"]) if r["error"] else None,
            "recording": record,
        }

    def start(self, jid):
        if jid in self.tasks:
            return
        task = asyncio.create_task(self.run(jid))
        self.tasks[jid] = task
        task.add_done_callback(lambda t: self.tasks.pop(jid, None))

    async def recover(self):
        # Never silently redownload/re-submit after an ambiguous interruption.
        with self.store.connect() as db:
            rows = db.execute(
                "SELECT id,owner_id,recording_id FROM link_imports WHERE state IN ('queued','downloading','saving','submitting')"
            ).fetchall()
        for row in rows:
            submitted = bool(
                row["recording_id"] and self.files.status(row["recording_id"], row["owner_id"])
            )
            self.update(
                row["id"],
                state="dispatched" if submitted else "failed",
                error=None
                if submitted
                else json.dumps(
                    {"code": "download_interrupted", "message": "导入已中断，请手动重试"}
                ),
            )
        for path in self.root.glob("*.part"):
            path.unlink(missing_ok=True)

    async def close(self):
        tasks = list(self.tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def run(self, jid):
        with self.store.connect() as db:
            r = dict(db.execute("SELECT * FROM link_imports WHERE id=?", (jid,)).fetchone())
        payload = json.loads(r["payload"])
        uid = r["owner_id"]
        path = self.root / (jid + ".part")
        rid = r["recording_id"]
        try:
            async with asyncio.timeout(360):
                if rid and (self.store.get(rid, uid) or {}).get("audio_size"):
                    self.update(jid, state="submitting")
                else:
                    self.update(jid, state="downloading")
                    async with self.download_slots:
                        title, mime, canonical = await self.downloader.download(
                            r["url"],
                            path,
                            lambda size, total: self.update(jid, downloaded=size, total=total),
                        )
                    if not rid:
                        record = self.store.create(
                            "link:" + jid,
                            payload["title"].strip() or title,
                            uid,
                            payload.get("folder_id"),
                            "audio_import",
                        )
                        rid = record["id"]
                        self.update(jid, recording_id=rid)
                        with self.store.connect() as db:
                            db.execute(
                                "UPDATE recordings SET hotwords=?,source_url=?,source_title=?,title_user_set=? WHERE id=? AND owner_id=?",
                                (
                                    json.dumps(self.hotwords(uid), ensure_ascii=False),
                                    canonical,
                                    title,
                                    int(bool(payload["title"].strip())),
                                    rid,
                                    uid,
                                ),
                            )
                    self.update(jid, state="saving")
                    with self.store.connect() as db:
                        db.execute(
                            "UPDATE recordings SET status='created',error=NULL WHERE id=? AND owner_id=? AND audio_size=0 AND status='failed'",
                            (rid, uid),
                        )

                    async def receive():
                        chunk = file.read(256 * 1024)
                        return {"type": "http.request", "body": chunk, "more_body": bool(chunk)}

                    scope = {
                        "type": "http",
                        "method": "PUT",
                        "path": "/",
                        "headers": [(b"content-type", mime.encode())],
                        "state": {"account": {"user": {"id": uid}}},
                    }
                    with path.open("rb") as file:
                        response = await self.endpoints["/api/asr/recordings/{rid}/file"](
                            rid, Request(scope, receive)
                        )
                    if hasattr(response, "status_code") and response.status_code >= 400:
                        code = (
                            json.loads(response.body)
                            .get("error", {})
                            .get("code", "audio_save_failed")
                        )
                        raise LinkError(code, "音频校验或保存失败（" + code + "）")
                self.update(jid, state="submitting")
                request = Request(
                    {
                        "type": "http",
                        "method": "POST",
                        "path": "/",
                        "headers": [],
                        "state": {"account": {"user": {"id": uid}}},
                    }
                )
                response = await self.endpoints["/api/asr/recordings/{rid}/file-transcription"](
                    rid, request
                )
                if response.status_code >= 400:
                    raise LinkError("file_submit_failed", "音频已保存，提交识别失败，请手动重试")
                self.update(jid, state="dispatched", error=None)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            error = (
                {"code": exc.code, "message": exc.message}
                if isinstance(exc, LinkError)
                else {
                    "code": "link_timeout"
                    if isinstance(exc, TimeoutError)
                    else "link_download_failed",
                    "message": "导入失败，请检查链接或网络后手动重试",
                }
            )
            self.update(jid, state="failed", error=json.dumps(error, ensure_ascii=False))
            if rid:
                with self.store.connect() as db:
                    db.execute(
                        "UPDATE recordings SET status='failed',error=? WHERE id=? AND owner_id=? AND audio_size=0",
                        (json.dumps(error, ensure_ascii=False), rid, uid),
                    )
        finally:
            path.unlink(missing_ok=True)


def install_link_imports(app, store, files, owner, metadata, hotwords):
    service = LinkImports(app, store, files, owner, metadata, hotwords)

    @app.post("/api/asr/link-imports", status_code=202)
    async def create(body: LinkBody, request: Request):
        uid = owner(request)
        try:
            url = clean_url(body.url)
        except LinkError as exc:
            raise HTTPException(422, exc.message)
        payload = body.model_dump()
        payload["url"] = url
        encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False)
        with store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute(
                "SELECT * FROM link_imports WHERE owner_id=? AND client_id=?",
                (uid, body.client_import_id),
            ).fetchone()
            if old:
                if old["payload"] != encoded:
                    raise HTTPException(409, "link_import_conflict")
                jid = old["id"]
                # Retry is explicit and must never repeat a dispatched ASR task.
                if old["state"] == "failed":
                    db.execute(
                        "UPDATE link_imports SET state='queued',error=NULL WHERE id=?", (jid,)
                    )
            else:
                if (
                    db.execute(
                        "SELECT COUNT(*) FROM link_imports WHERE owner_id=? AND state IN ('queued','downloading','saving','submitting')",
                        (uid,),
                    ).fetchone()[0]
                    >= 2
                ):
                    raise HTTPException(429, "已有链接导入正在处理，请稍后重试")
                if (
                    body.folder_id
                    and not db.execute(
                        "SELECT 1 FROM folders WHERE owner_id=? AND id=? AND deleted_at IS NULL",
                        (uid, body.folder_id),
                    ).fetchone()
                ):
                    raise HTTPException(404, "folder_not_found")
                jid = uuid.uuid4().hex
                db.execute(
                    "INSERT INTO link_imports(id,owner_id,client_id,url,payload,state,created_at) VALUES(?,?,?,?,?,'queued',?)",
                    (jid, uid, body.client_import_id, url, encoded, time.time()),
                )
        if service.row(jid, uid)["state"] == "queued":
            service.start(jid)
        return service.status(jid, uid)

    @app.get("/api/asr/link-imports/{jid}")
    def status(jid: str, request: Request):
        return service.status(jid, owner(request))

    return service
