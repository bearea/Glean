"""Dependency-free Glean client for knowledge, echo and explicitly authorized imports."""

import json
import os
import pathlib
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


class ClientError(Exception):
    def __init__(self, code, status=None):
        super().__init__(code)
        self.code = code
        self.status = status


def library_zone(metadata):
    # Servers from before 0.1.1 used a fixed zone and did not advertise it.
    try:
        return ZoneInfo(metadata.get("timezone", "Asia/Shanghai"))
    except (ValueError, TypeError, ZoneInfoNotFoundError):
        raise ClientError("library_timezone_unavailable") from None


def config_path():
    return pathlib.Path(
        os.environ.get(
            "GLEAN_CLI_CONFIG", str(pathlib.Path.home() / ".config/glean-cli/credentials.json")
        )
    )


def load_config():
    path = config_path()
    if not path.exists():
        return {}
    if path.is_symlink() or path.stat().st_mode & 0o077:
        raise ClientError("credentials_permissions_require_0600")
    try:
        return json.loads(path.read_text())
    except (ValueError, OSError):
        raise ClientError("credentials_unreadable")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class Client:
    def __init__(self, api_key=None, base_url=None):
        conf = {} if api_key or os.environ.get("GLEAN_CLI_KEY") else load_config()
        self.key = api_key or os.environ.get("GLEAN_CLI_KEY") or conf.get("api_key")
        self.base = (
            base_url
            or os.environ.get("GLEAN_CLI_URL")
            or conf.get("base_url")
            or "http://127.0.0.1:8787"
        ).rstrip("/")
        parsed = urllib.parse.urlparse(self.base)
        if (
            parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
            or parsed.scheme not in {"https", "http"}
            or parsed.scheme == "http"
            and parsed.hostname not in {"127.0.0.1", "localhost", "::1"}
        ):
            raise ClientError("https_required")
        if not self.key or not self.key.startswith("gln_"):
            raise ClientError("configure_api_key_first")
        self.opener = urllib.request.build_opener(NoRedirect())

    def request(self, path, body=None, *, retries=0):
        if path.startswith("/api/knowledge/v1/echo/") and body is not None:
            raise ClientError("echo_get_only")
        for attempt in range(retries + 1):
            try:
                return self._request(path, body)
            except ClientError as error:
                temporary = error.code == "connection_failed" or error.status in {
                    429,
                    500,
                    502,
                    503,
                    504,
                }
                delay = getattr(error, "retry_after", None)
                if attempt == retries or not temporary or delay is not None and delay > 2:
                    raise
                time.sleep(delay if delay is not None else 0.25 * 2**attempt)

    def _request(self, path, body=None):
        if not path.startswith("/api/knowledge/v1/"):
            raise ClientError("read_only_api_path_required")
        data = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
        req = urllib.request.Request(
            self.base + path,
            data=data,
            headers={
                "Authorization": "Bearer " + self.key,
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            method="POST" if body is not None else "GET",
        )
        try:
            with self.opener.open(req, timeout=45) as response:
                raw = response.read(2 * 1024 * 1024 + 1)
                if len(raw) > 2 * 1024 * 1024:
                    raise ClientError("response_too_large")
                return json.loads(raw)
        except urllib.error.HTTPError as exc:
            try:
                value = json.loads(exc.read(4096))
                code = value.get("error", {}).get("code") or value.get("detail") or "request_failed"
                if not isinstance(code, str) or not code.replace("_", "").isalnum():
                    code = "request_failed"
            except (ValueError, AttributeError):
                code = "request_failed"
            error = ClientError(code, exc.code)
            try:
                error.retry_after = max(0, float(exc.headers.get("Retry-After")))
            except (ValueError, TypeError):
                error.retry_after = None
            raise error from None
        except (ValueError, UnicodeError):
            raise ClientError("invalid_json_response") from None
        except (urllib.error.URLError, TimeoutError):
            raise ClientError("connection_failed") from None

    def capabilities(self):
        return self.request("/api/knowledge/v1/capabilities")

    def open_scope(self, **scope):
        return self.request("/api/knowledge/v1/scopes", {"scope": {"type": "global", **scope}})

    def items(self, scope_id, cursor=None, limit=20):
        return self.request(
            "/api/knowledge/v1/items?"
            + urllib.parse.urlencode(
                {
                    k: v
                    for k, v in {"scope_id": scope_id, "cursor": cursor, "limit": limit}.items()
                    if v is not None
                }
            )
        )

    def outline(self, scope_id, item_id):
        return self.request(
            "/api/knowledge/v1/items/"
            + urllib.parse.quote(item_id, safe="")
            + "/outline?"
            + urllib.parse.urlencode({"scope_id": scope_id})
        )

    def search(self, scope_id, query, max_bytes=16000):
        return self.request(
            "/api/knowledge/v1/search",
            {"scope_id": scope_id, "query": query, "max_bytes": max_bytes},
        )

    def read(self, evidence_ids, before=0, after=0, max_bytes=16000):
        return self.request(
            "/api/knowledge/v1/read",
            {
                "evidence_ids": evidence_ids,
                "before": before,
                "after": after,
                "max_bytes": max_bytes,
            },
        )

    def scan(self, scope_id, cursor=None, limit=12, max_bytes=16000):
        return self.request(
            "/api/knowledge/v1/scan",
            {"scope_id": scope_id, "cursor": cursor, "limit": limit, "max_bytes": max_bytes},
        )

    def iter_scan(self, scope_id, limit=12, max_bytes=16000):
        cursor = None
        seen = set()
        while True:
            batch = self.scan(scope_id, cursor, limit, max_bytes)
            yield batch
            cursor = batch.get("next_cursor")
            if not cursor:
                return
            if cursor in seen:
                raise ClientError("pagination_not_advancing")
            seen.add(cursor)

    def echo_capabilities(self):
        if not hasattr(self, "_echo_identity"):
            identity = self.capabilities()
            if not ({"knowledge:read", "echo:read"} & set(identity.get("permissions", []))):
                raise ClientError("echo_capability_required", 403)
            if (
                str(identity.get("api_version", "")) != "1"
                or str(identity.get("echo", {}).get("version", "")) != "1"
            ):
                raise ClientError("echo_api_version_unsupported")
            self._echo_identity = identity
        return self._echo_identity

    @staticmethod
    def echo_date(value):
        try:
            if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
                raise ValueError()
        except (ValueError, TypeError):
            raise ClientError("invalid_echo_date") from None
        return value

    def _echo(self, path):
        self.echo_capabilities()
        return self.request("/api/knowledge/v1/echo/" + path, retries=2)

    def echo_get(self, local_date):
        return self._echo("days?" + urllib.parse.urlencode({"date": self.echo_date(local_date)}))

    def echo_yesterday(self, now=None):
        if now is not None and now.tzinfo is None:
            raise ClientError("timezone_required")
        zone = library_zone(self.echo_capabilities())
        now = now or datetime.now(zone)
        return self.echo_get((now.astimezone(zone).date() - timedelta(days=1)).isoformat())

    def echo_changes(self, cursor=None, limit=20):
        if not isinstance(limit, int) or not 1 <= limit <= 50:
            raise ClientError("invalid_echo_limit")
        return self._echo(
            "changes?"
            + urllib.parse.urlencode(
                {k: v for k, v in {"cursor": cursor, "limit": limit}.items() if v is not None}
            )
        )

    def echo_source(self, local_date, ref_id, revision=None):
        self.echo_date(local_date)
        if not isinstance(ref_id, str) or not ref_id or len(ref_id) > 200:
            raise ClientError("invalid_echo_reference")
        if revision is not None and (not isinstance(revision, int) or revision < 1):
            raise ClientError("invalid_echo_revision")
        path = "days/" + local_date + "/sources/" + urllib.parse.quote(ref_id, safe="")
        return self._echo(
            path
            + ("?" + urllib.parse.urlencode({"revision": revision}) if revision is not None else "")
        )

    def import_capabilities(self):
        identity = self.capabilities()
        if "imports:write" not in identity.get("permissions", []):
            raise ClientError("imports_capability_required", 403)
        if str(identity.get("imports", {}).get("version", "")) != "1":
            raise ClientError("imports_api_version_unsupported")
        info = self.import_request("/capabilities")
        self._import_zone = library_zone(info.get("import_date", {}))
        return info

    def import_request(
        self,
        path,
        body=None,
        *,
        method=None,
        data=None,
        content_type="application/json",
        length=None,
    ):
        # Never retry writes or follow redirects: an uncertain response is recovered by ID.
        if not path.startswith("/") or path.startswith("//") or ".." in path:
            raise ClientError("invalid_import_path")
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode()
        headers = {
            "Authorization": "Bearer " + self.key,
            "Content-Type": content_type,
            "Accept": "application/json",
        }
        if length is not None:
            headers["Content-Length"] = str(length)
        req = urllib.request.Request(
            self.base + "/api/import/v1" + path,
            data=data,
            headers=headers,
            method=method or ("POST" if data is not None else "GET"),
        )
        try:
            with self.opener.open(req, timeout=120) as response:
                raw = response.read(2 * 1024 * 1024 + 1)
                if len(raw) > 2 * 1024 * 1024:
                    raise ClientError("response_too_large")
                return json.loads(raw)
        except urllib.error.HTTPError as exc:
            try:
                value = json.loads(exc.read(4096))
                code = (
                    value.get("error", {}).get("code")
                    or value.get("detail")
                    or "import_request_failed"
                )
                if not isinstance(code, str) or not code.replace("_", "").isalnum():
                    code = "import_request_failed"
            except (ValueError, AttributeError):
                code = "import_request_failed"
            raise ClientError(code, exc.code) from None
        except (ValueError, UnicodeError):
            raise ClientError("invalid_json_response") from None
        except (urllib.error.URLError, TimeoutError):
            raise ClientError("import_response_unknown_check_status") from None

    def import_date_body(self, value):
        if value is None:
            return {}
        try:
            parsed = date.fromisoformat(value)
            if (
                parsed.isoformat() != value
                or parsed < date(1970, 1, 1)
                or parsed > datetime.now(self._import_zone).date()
            ):
                raise ValueError()
        except (ValueError, TypeError):
            raise ClientError("invalid_import_date") from None
        return {"import_date": value}

    def import_set_date(self, recording_id, import_date, expected_created_at):
        self.import_capabilities()
        return self.import_request(
            "/recordings/" + urllib.parse.quote(recording_id, safe="") + "/date",
            {**self.import_date_body(import_date), "expected_created_at": expected_created_at},
            method="PATCH",
        )

    def import_folders(self):
        return self.import_request("/folders")

    def import_text(self, text, client_import_id, title="", folder_id=None, import_date=None):
        self.import_capabilities()
        return self.import_request(
            "/text",
            {
                "text": text,
                "client_import_id": client_import_id,
                "title": title,
                "folder_id": folder_id,
                **self.import_date_body(import_date),
            },
        )

    def import_update_text(
        self, recording_id, text, request_id, expected_text_sha256, regenerate=False, title=None
    ):
        self.import_capabilities()
        return self.import_request(
            "/recordings/" + urllib.parse.quote(recording_id, safe="") + "/text",
            {
                "text": text,
                "request_id": request_id,
                "expected_text_sha256": expected_text_sha256,
                "regenerate": regenerate,
                **({"title": title} if title is not None else {}),
            },
            method="PATCH",
        )

    def import_document(self, path, client_import_id, title="", folder_id=None, import_date=None):
        self.import_capabilities()
        path = pathlib.Path(path)
        if path.suffix.lower() not in {".txt", ".md", ".markdown"}:
            raise ClientError("unsupported_document_type")
        if path.stat().st_size > 5 * 1024 * 1024:
            raise ClientError("file_too_large")
        raw = path.read_bytes()
        try:
            prior = self.import_text_status(client_import_id)
        except ClientError as error:
            if error.status != 404:
                raise
        else:
            current = self.import_status(prior["recording_id"])
            source = current.get("import_source") or {}
            import hashlib

            if (
                source.get("sha256") != hashlib.sha256(raw).hexdigest()
                or source.get("filename") != path.name
            ):
                raise ClientError("import_conflict", 409)
            return self.import_request(
                "/text",
                {
                    "preview_id": source["preview_id"],
                    "client_import_id": client_import_id,
                    "title": title,
                    "folder_id": folder_id,
                    **self.import_date_body(import_date),
                },
            )
        preview = self.import_request(
            "/documents/preview?"
            + urllib.parse.urlencode(
                {"filename": path.name, "client_preview_id": client_import_id}
            ),
            method="POST",
            data=raw,
            content_type="application/octet-stream",
        )
        return self.import_request(
            "/text",
            {
                "preview_id": preview["preview_id"],
                "client_import_id": client_import_id,
                "title": title,
                "folder_id": folder_id,
                **self.import_date_body(import_date),
            },
        )

    def import_illustrated(
        self, path, client_import_id, title="", folder_id=None, import_date=None
    ):
        limits = self.import_capabilities().get("illustrated", {})
        if not limits.get("enabled"):
            raise ClientError("illustrated_import_unavailable")
        path = pathlib.Path(path)
        if path.suffix.lower() != ".zip":
            raise ClientError("unsupported_document_type")
        query = {
            "filename": path.name,
            "client_import_id": client_import_id,
            "title": title,
            **self.import_date_body(import_date),
        }
        if folder_id is not None:
            query["folder_id"] = folder_id
        with path.open("rb") as stream:
            import os

            size = os.fstat(stream.fileno()).st_size
            if not 0 < size <= limits["max_file_bytes"]:
                raise ClientError("invalid_illustrated_file_size")
            return self.import_request(
                "/illustrated-documents?" + urllib.parse.urlencode(query),
                data=stream,
                content_type="application/zip",
                length=size,
            )

    def import_illustrated_status(self, client_import_id):
        return self.import_request(
            "/illustrated-documents/status/" + urllib.parse.quote(client_import_id, safe="")
        )

    def import_audio(self, path, client_import_id, title="", folder_id=None, import_date=None):
        self.import_capabilities()
        path = pathlib.Path(path)
        mime = {
            ".wav": "audio/wav",
            ".mp3": "audio/mpeg",
            ".ogg": "audio/ogg",
            ".m4a": "audio/mp4",
        }.get(path.suffix.lower())
        if not mime:
            raise ClientError("unsupported_audio_format")
        size = path.stat().st_size
        if not 0 < size <= 512 * 1024 * 1024:
            raise ClientError("invalid_audio_size")
        item = self.import_request(
            "/audio",
            {
                "client_import_id": client_import_id,
                "filename": path.name,
                "title": title,
                "folder_id": folder_id,
                **self.import_date_body(import_date),
            },
        )
        rid = item["recording_id"]
        current = self.import_status(rid)
        if current["status"] == "created":
            with path.open("rb") as stream:
                self.import_request(
                    "/audio/" + urllib.parse.quote(rid, safe="") + "/file",
                    method="PUT",
                    data=stream,
                    content_type=mime,
                    length=size,
                )
        # A previously uploaded original must match the local file before resuming.
        else:
            import hashlib

            with path.open("rb") as stream:
                sha = hashlib.file_digest(stream, "sha256").hexdigest()
            if current.get("audio_sha256") != sha:
                raise ClientError("import_conflict", 409)
        self.import_request(
            "/audio/" + urllib.parse.quote(rid, safe="") + "/transcription", method="POST"
        )
        return self.import_status(rid)

    def import_status(self, recording_id):
        return self.import_request("/recordings/" + urllib.parse.quote(recording_id, safe=""))

    def import_text_status(self, client_import_id):
        return self.import_request("/text/status/" + urllib.parse.quote(client_import_id, safe=""))

    def import_wait(self, recording_id, timeout=180, interval=2):
        if not 0 < timeout <= 3600 or not 0 < interval <= 60:
            raise ClientError("invalid_wait_budget")
        deadline = time.monotonic() + timeout
        while True:
            value = self.import_status(recording_id)
            if value.get("import_complete"):
                return value
            if (
                value.get("status") in {"failed", "cancelled"}
                or value.get("summary_status") in {"failed", "cancelled"}
                or value.get("title_status") in {"failed", "cancelled"}
                or value.get("summary_quality_issue")
                or value.get("title_quality_issue")
                or value.get("rich_document_state") == "partial"
            ):
                return dict(value, wait_result="failed")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return dict(value, wait_result="timeout")
            time.sleep(min(interval, remaining))


def configure(key, base=None):
    client = Client(key, base)
    identity = client.capabilities()
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.is_symlink():
        raise ClientError("credentials_symlink_refused")
    os.chmod(path.parent, 0o700)
    fd, temp = tempfile.mkstemp(prefix=".credentials-", dir=path.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump({"base_url": client.base, "api_key": key}, f)
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)
    return {
        "configured": True,
        "username": identity.get("user", {}).get("username"),
        "config_path": str(path),
        "permissions": identity.get("permissions"),
    }
