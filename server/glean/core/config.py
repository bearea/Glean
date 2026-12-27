"""Settings for the account-isolated SQLite and official cloud ASR service."""

import os
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    mode: str = "development"
    asr_provider: str = "mock"
    public_origin: str | None = None
    allow_setup: bool = False
    run_echo: bool = False
    echo_allowed: bool = True
    output_language: str = "zh"
    file_asr_provider: str = "disabled"
    file_asr_key: str | None = field(default=None, repr=False)
    file_asr_model: str | None = None
    file_asr_url: str | None = None
    voiceprint_key: str | None = field(default=None, repr=False)
    vision_url: str | None = None
    vision_key: str | None = field(default=None, repr=False)

    @property
    def file_ready(self):
        return bool(
            self.file_asr_key
            and (
                self.file_asr_provider == "openai"
                or (self.file_asr_provider == "doubao" and self.public_origin)
            )
        )

    def vision_settings(self):
        from dataclasses import replace

        if not self.vision_model or not self.vision_key or not self.vision_url:
            raise ValueError("vision_not_configured")
        return replace(
            self,
            llm_provider="openai",
            llm_model=self.vision_model,
            llm_key=self.vision_key,
            llm_url=self.vision_url,
            llm_max_tokens=None,
        )

    doubao_asr_api_key: str | None = field(default=None, repr=False)
    doubao_asr_url: str = "wss://openspeech.bytedance.com/api/v3/sauc/bigmodel_async"
    doubao_asr_resource_id: str = "volc.seedasr.sauc.duration"
    doubao_asr_speaker_info: bool = False
    doubao_asr_response_max_bytes: int = 32 * 1024 * 1024
    chat_progressive_enabled: bool = False
    llm_provider: str = "mock"
    llm_url: str | None = None
    llm_model: str | None = None
    llm_report_preferred_model: str | None = None
    llm_report_model: str | None = None
    vision_model: str | None = None
    rich_documents_enabled: bool = True
    llm_key: str | None = field(default=None, repr=False)
    llm_first_response_seconds: float = 15
    llm_idle_seconds: float = 60
    llm_total_seconds: float | None = None
    llm_max_tokens: int | None = 4096
    llm_max_input_characters: int = 50000
    llm_max_event_bytes: int = 65536
    llm_max_stream_bytes: int = 8 * 1024 * 1024
    upload_dir: Path = Path(".data")
    audio_quota_exempt_owner_ids: frozenset[str] = frozenset()
    echo_enabled: bool = True

    @classmethod
    def from_env(cls):
        from .environment import load_project_env

        load_project_env()

        def env(key, default=None):
            return os.environ.get("GLEAN_" + key, default)

        total = env("LLM_TOTAL_SECONDS", "").strip().lower()
        total = None if total in {"", "0", "none", "disabled"} else float(total)
        origin = env("PUBLIC_ORIGIN", "").strip().rstrip("/") or None
        asr = env("ASR_PROVIDER", "disabled")
        llm = env("LLM_PROVIDER", "extractive")
        return cls(
            public_origin=origin,
            allow_setup=not origin,
            run_echo=env("ECHO_ENABLED", "1") == "1",
            echo_allowed=env("ECHO_ENABLED", "1") == "1",
            file_asr_provider=env("FILE_PROVIDER", "disabled"),
            file_asr_key=env("FILE_KEY") or None,
            file_asr_model=env("FILE_MODEL") or None,
            file_asr_url=env("FILE_URL") or None,
            voiceprint_key=env("VOICEPRINT_KEY") or None,
            vision_url=env("VISION_URL") or None,
            vision_key=env("VISION_KEY") or None,
            output_language=env("OUTPUT_LANGUAGE", "en"),
            echo_enabled=llm == "openai" and env("ECHO_ENABLED", "1") == "1",
            mode=env("MODE", "private"),
            asr_provider=asr,
            doubao_asr_api_key=os.environ.get("GLEAN_LIVE_KEY") if asr == "doubao_cloud" else None,
            doubao_asr_url=os.environ.get("GLEAN_LIVE_URL", cls.doubao_asr_url),
            doubao_asr_resource_id=os.environ.get(
                "GLEAN_LIVE_RESOURCE", cls.doubao_asr_resource_id
            ),
            doubao_asr_speaker_info=os.environ.get("GLEAN_LIVE_SPEAKER_INFO", "0") == "1",
            doubao_asr_response_max_bytes=int(
                os.environ.get(
                    "GLEAN_LIVE_RESPONSE_MAX_BYTES", str(cls.doubao_asr_response_max_bytes)
                )
            ),
            llm_provider=llm,
            llm_report_preferred_model=env("LLM_REPORT_PREFERRED_MODEL", "").strip() or None,
            llm_report_model=env("LLM_REPORT_MODEL", "").strip() or None,
            vision_model=env("VISION_MODEL", "").strip() or None,
            rich_documents_enabled=env("RICH_DOCUMENTS_ENABLED", "1") == "1",
            chat_progressive_enabled=env("CHAT_PROGRESSIVE_ENABLED", "0") == "1",
            llm_url=env("LLM_URL"),
            llm_model=env("LLM_MODEL"),
            llm_key=env("LLM_KEY"),
            llm_first_response_seconds=float(env("LLM_FIRST_RESPONSE_SECONDS", "15")),
            llm_idle_seconds=float(env("LLM_IDLE_SECONDS", "60")),
            llm_total_seconds=total,
            llm_max_tokens=int(env("LLM_MAX_TOKENS", "4096")),
            llm_max_input_characters=int(env("LLM_MAX_INPUT_CHARACTERS", "50000")),
            upload_dir=Path(env("UPLOAD_DIR", str(cls.upload_dir))),
            audio_quota_exempt_owner_ids=frozenset(env("AUDIO_QUOTA_EXEMPT_OWNER_IDS", "").split()),
        )

    def validate(self):
        from urllib.parse import urlsplit

        if any(
            n <= 0
            for n in (
                self.llm_first_response_seconds,
                self.llm_idle_seconds,
                self.llm_max_input_characters,
                self.llm_max_event_bytes,
                self.llm_max_stream_bytes,
            )
        ):
            raise ValueError("LLM time/resource limits must be positive")
        if self.llm_max_tokens is not None and self.llm_max_tokens <= 0:
            raise ValueError("Optional LLM token limit must be positive or omitted")
        if self.llm_total_seconds is not None and self.llm_total_seconds <= 0:
            raise ValueError("Optional LLM deadline must be positive or disabled")
        if self.file_asr_provider not in {"disabled", "openai", "doubao"}:
            raise ValueError("Unsupported file transcription provider")
        if self.file_asr_provider != "disabled" and not self.file_asr_key:
            raise ValueError("GLEAN_FILE_KEY is required for file transcription")
        if self.file_asr_provider == "openai" and not (self.file_asr_model and self.file_asr_url):
            raise ValueError("File transcription needs its own URL, model and key")
        if self.vision_key and not (self.vision_model and self.vision_url):
            raise ValueError("Vision needs its own URL, model and key")
        for raw in (self.file_asr_url, self.vision_url):
            if raw:
                from ..providers import endpoint

                endpoint(raw)
        if self.output_language not in {"zh", "en"}:
            raise ValueError("Expected en or zh")
        if self.public_origin:
            url = urlsplit(self.public_origin)
            if (
                url.scheme != "https"
                or not url.hostname
                or url.username is not None
                or url.password is not None
                or url.path
                or url.query
                or url.fragment
                or url.netloc != url.hostname
                and url.netloc != f"{url.hostname}:{url.port}"
            ):
                raise ValueError(
                    "GLEAN_PUBLIC_ORIGIN must be an HTTPS origin, without path or credentials"
                )
        if self.llm_url:
            url = urlsplit(self.llm_url)
            if (
                url.scheme != "https"
                or not url.hostname
                or url.username
                or url.password
                or url.query
                or url.fragment
            ):
                raise ValueError("LLM base URL must use HTTPS without embedded credentials/query")
        if self.mode not in {"development", "test", "private"}:
            raise ValueError(
                "Only development/test or explicitly configured single-user private mode is supported"
            )
        if self.asr_provider not in {
            "disabled",
            "mock",
            "doubao_cloud",
        } or self.llm_provider not in {"extractive", "mock", "openai"}:
            raise ValueError("Unsupported provider")
        if self.asr_provider == "doubao_cloud":
            if not 1024 <= self.doubao_asr_response_max_bytes <= 128 * 1024 * 1024:
                raise ValueError("GLEAN_LIVE_RESPONSE_MAX_BYTES must be between 1024 and 134217728")
            url = urlsplit(self.doubao_asr_url)
            testing = (
                self.mode == "test"
                and url.scheme == "ws"
                and url.hostname in {"127.0.0.1", "localhost", "::1"}
            )
            if not testing and (
                url.scheme != "wss"
                or url.hostname != "openspeech.bytedance.com"
                or url.path != "/api/v3/sauc/bigmodel_async"
                or url.port not in {None, 443}
            ):
                raise ValueError("Doubao cloud requires official bigmodel_async WSS endpoint")
            if url.username or url.password or url.query or url.fragment:
                raise ValueError("Cloud endpoint cannot contain credentials/query")
            if self.doubao_asr_resource_id not in {
                "volc.seedasr.sauc.duration",
                "volc.seedasr.sauc.concurrent",
            }:
                raise ValueError("Doubao cloud requires ASR2.0 streaming resource")
            if not self.doubao_asr_api_key:
                raise ValueError("GLEAN_LIVE_KEY is required for Doubao live speech")
        if self.llm_provider == "openai" and not all((self.llm_url, self.llm_model, self.llm_key)):
            raise ValueError("Set GLEAN_LLM_URL, GLEAN_LLM_MODEL and GLEAN_LLM_KEY")
