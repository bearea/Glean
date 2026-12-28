"""One owner per installation. Clients can replace provider keys, never retrieve them."""

import asyncio
import json
import os
import tempfile
from dataclasses import replace
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from .core.config import Settings

SLOTS = {
    "text": ("openai",),
    "vision": ("openai",),
    "file": ("openai", "doubao"),
    "live": ("doubao",),
    "voiceprint": ("doubao",),
}


class OutputLanguage(BaseModel):
    language: Literal["en", "zh"]


def with_language(settings, store):
    with store.connect() as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS display_preferences(id INTEGER PRIMARY KEY CHECK(id=1),language TEXT NOT NULL)"
        )
        row = db.execute("SELECT language FROM display_preferences WHERE id=1").fetchone()
    return replace(settings, output_language=row[0]) if row else settings


class Update(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    provider: Literal["openai", "doubao"]
    base_url: str = Field(default="", max_length=512)
    model: str = Field(default="", max_length=200)
    report_model: str = Field(default="", max_length=200)
    api_key: SecretStr | None = Field(default=None, max_length=4096)
    resource: Literal["volc.seedasr.sauc.duration", "volc.seedasr.sauc.concurrent"] = (
        "volc.seedasr.sauc.duration"
    )


def endpoint(raw):
    """A provider URL is a base path, never a credential-bearing request URL."""
    try:
        parsed = urlsplit(raw)
        port = parsed.port
        ok = (
            parsed.scheme == "https"
            and parsed.hostname
            and parsed.username is None
            and parsed.password is None
            and not parsed.fragment
            and not parsed.query
            and not any(c.isspace() or c in "\\?#" or ord(c) < 32 for c in raw)
            and port != 0
        )
    except ValueError:
        ok = False
    if not ok:
        raise ValueError("invalid_provider_url")
    return raw.rstrip("/")


def normalize(slot, change, current):
    if change.provider not in SLOTS[slot]:
        raise ValueError("unsupported_provider")
    entry = {"provider": change.provider}
    if change.provider == "openai":
        entry["base_url"] = endpoint(change.base_url)
        if not change.model or not change.model.isprintable():
            raise ValueError("model_required")
        entry["model"] = change.model
        if slot == "text" and change.report_model:
            if not change.report_model.isprintable():
                raise ValueError("invalid_model")
            entry["report_model"] = change.report_model
    if slot == "live":
        entry["resource"] = change.resource
    # Never forward an existing secret to a changed URL, even on the same host.
    key = change.api_key.get_secret_value().strip() if change.api_key else ""
    if (
        not key
        and current
        and all(entry.get(k) == current.get(k) for k in ("provider", "base_url"))
    ):
        key = current["api_key"]
    if not key or not key.isascii() or not key.isprintable() or any(c.isspace() for c in key):
        raise ValueError("new_key_required")
    entry["api_key"] = key
    return entry


def apply_providers(base, entries):
    options = {}
    for slot, entry in entries.items():
        key = entry["api_key"]
        if slot == "text":
            options.update(
                llm_provider="openai",
                llm_key=key,
                llm_url=entry["base_url"],
                llm_model=entry["model"],
                llm_report_model=entry.get("report_model"),
                llm_report_preferred_model=None,
                echo_enabled=base.echo_allowed,
            )
        if slot == "vision":
            options.update(
                vision_url=entry["base_url"], vision_key=key, vision_model=entry["model"]
            )
        if slot == "file":
            options.update(
                file_asr_provider=entry["provider"],
                file_asr_key=key,
                file_asr_model=entry.get("model"),
                file_asr_url=entry.get("base_url"),
            )
        if slot == "live":
            options.update(
                asr_provider="doubao_cloud",
                doubao_asr_api_key=key,
                doubao_asr_resource_id=entry["resource"],
            )
        if slot == "voiceprint":
            options["voiceprint_key"] = key
    value = replace(base, **options)
    if value.llm_provider != "openai" or not value.echo_allowed:
        value = replace(value, echo_enabled=False)
    value.validate()
    return value


def capabilities(settings: Settings):
    return {
        "ai": settings.llm_provider == "openai",
        "vision": bool(settings.vision_key and settings.vision_model),
        "file_asr": settings.file_ready,
        "live_asr": settings.asr_provider == "doubao_cloud" and bool(settings.doubao_asr_api_key),
        "voiceprint": bool(settings.voiceprint_key and settings.public_origin),
        # Generation availability is separate from authenticated history reads.
        "echo": settings.echo_enabled,
        "echo_paused": not settings.echo_allowed,
    }


class ProviderStore:
    """Encrypted state lives outside SQLite and outside the served static tree."""

    def __init__(self, root: Path, base: Settings):
        self.base = base
        self.path = root / "providers.enc"
        self.keyfile = root / "providers.key"
        self.lock = asyncio.Lock()
        self.entries = {}
        self.locked = {
            name
            for name, configured in {
                "text": base.llm_provider == "openai",
                "vision": bool(base.vision_key),
                "file": base.file_asr_provider != "disabled",
                "live": base.asr_provider == "doubao_cloud",
                "voiceprint": bool(base.voiceprint_key),
            }.items()
            if configured
        }
        if self.path.is_symlink() or self.keyfile.is_symlink():
            raise RuntimeError("Provider data must use regular files")
        if self.path.exists():
            try:
                raw = self.cipher().decrypt(self.path.read_bytes())
                self.entries = json.loads(raw)
            except (OSError, InvalidToken, ValueError) as exc:
                raise RuntimeError(
                    "Cannot read providers.enc. Restore its matching provider key."
                ) from exc
        self.current = self.resolve(self.entries)

    def cipher(self):
        if key := os.environ.get("GLEAN_MASTER_KEY"):
            return Fernet(key.encode("ascii"))
        if not self.keyfile.exists() and not self.path.exists():
            with os.fdopen(
                os.open(self.keyfile, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb"
            ) as handle:
                handle.write(Fernet.generate_key())
                handle.flush()
                os.fsync(handle.fileno())
        if self.keyfile.is_symlink() or self.keyfile.stat().st_mode & 0o077:
            raise ValueError("Provider key must be private")
        return Fernet(self.keyfile.read_bytes().strip())

    def resolve(self, entries):
        return apply_providers(
            self.base, {k: v for k, v in entries.items() if k not in self.locked}
        )

    def save(self, entries, settings):
        encoded = self.cipher().encrypt(json.dumps(entries).encode())
        fd, name = tempfile.mkstemp(dir=self.path.parent, prefix=".providers-")
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(encoded)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(name, self.path)
        finally:
            Path(name).unlink(missing_ok=True)
        self.entries = entries
        self.current = settings

    def view(self):
        fields = ("provider", "model", "report_model", "base_url", "resource")
        slots = {}
        for name, options in SLOTS.items():
            locked = name in self.locked
            entry = {} if locked else self.entries.get(name, {})
            # Environment settings may include internal gateway names, do not echo them.
            slots[name] = {k: entry[k] for k in fields if k in entry}
            slots[name].update(choices=options, configured=bool(entry) or locked, locked=locked)
        return {
            "slots": slots,
            "output_language": self.current.output_language,
            "public_origin": bool(self.base.public_origin),
            "capabilities": capabilities(self.current),
        }


def install_providers(app, store, owner, vault, apply, blocked):
    def require_owner(request):
        with store.connect() as db:
            first = db.execute("SELECT id FROM users ORDER BY rowid LIMIT 1").fetchone()
        if not first or first[0] != owner(request) or request.state.account.get("api_key_id"):
            raise HTTPException(403, "owner_required")

    @app.put("/api/settings/language")
    async def output_language(request: Request, body: OutputLanguage):
        require_owner(request)
        async with vault.lock:
            if blocked():
                raise HTTPException(409, "provider_in_use")
            with store.connect() as db:
                db.execute(
                    "INSERT OR REPLACE INTO display_preferences VALUES (1,?)", (body.language,)
                )
            vault.base = replace(vault.base, output_language=body.language)
            vault.current = replace(vault.current, output_language=body.language)
            apply(vault.current)
            return vault.view()

    @app.get("/api/settings/providers")
    async def providers(request: Request):
        require_owner(request)
        return vault.view()

    async def update(slot, request, body):
        require_owner(request)
        if slot not in SLOTS:
            raise HTTPException(404, "unknown_capability")
        if slot in vault.locked:
            raise HTTPException(409, "environment_managed")
        async with vault.lock:
            if blocked():
                raise HTTPException(409, "provider_in_use")
            entries = dict(vault.entries)
            if body is None:
                entries.pop(slot, None)
            else:
                try:
                    entries[slot] = normalize(slot, body, entries.get(slot))
                except ValueError as exc:
                    raise HTTPException(422, str(exc)) from None
            try:
                settings = vault.resolve(entries)
            except ValueError:
                raise HTTPException(422, "invalid_provider") from None
            try:
                vault.save(entries, settings)
            except (OSError, ValueError):
                raise HTTPException(500, "provider_storage_failed") from None
            apply(settings)
            return vault.view()

    @app.put("/api/settings/providers/{slot}")
    async def save(slot: str, body: Update, request: Request):
        return await update(slot, request, body)

    @app.delete("/api/settings/providers/{slot}")
    async def clear(slot: str, request: Request):
        return await update(slot, request, None)
