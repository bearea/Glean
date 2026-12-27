"""Serve the API and the built web app on one origin."""

import argparse
import os
from pathlib import Path
from urllib.parse import urlsplit

import uvicorn
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .account_auth import AccountAuth
from .core.config import Settings
from .providers import ProviderStore, with_language
from .simple_asr import create_app
from .simple_asr_store import RecordingStore
from .websocket_protocol import BoundedWebSocketProtocol


def build(settings: Settings, root: Path, web: Path):
    settings.validate()
    if not (web / "index.html").is_file():
        raise SystemExit("Build the web app first: cd web && npm ci && npm run build")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    store = RecordingStore(root / "recordings.sqlite3")
    accounts = AccountAuth(store)
    if settings.public_origin and accounts.empty():
        raise SystemExit("Finish local setup before configuring GLEAN_PUBLIC_ORIGIN.")
    vault = ProviderStore(root, with_language(settings, store))
    app = create_app(
        vault.current,
        store,
        auth_manager=accounts,
        secure_cookies=bool(settings.public_origin),
        vault=vault,
    )
    hosts = ["127.0.0.1", "localhost"]
    if settings.public_origin:
        hosts.append(urlsplit(settings.public_origin).hostname)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=hosts, www_redirect=False)

    @app.get("/s/{token}")
    def shared(token: str):
        return FileResponse(web / "index.html", headers={"X-Robots-Tag": "noindex, nofollow"})

    app.mount("/", StaticFiles(directory=web, html=True), name="web")
    return app


def main():
    parser = argparse.ArgumentParser(description="Glean · 拾臻")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument(
        "--container",
        action="store_true",
        help="Listen inside a container with a loopback-only published port",
    )
    parser.add_argument(
        "--web", type=Path, default=Path(__file__).resolve().parents[2] / "web" / "dist"
    )
    parser.add_argument(
        "--data", type=Path, help="Directory for SQLite, source files and recordings"
    )
    args = parser.parse_args()
    os.umask(0o077)
    settings = Settings.from_env()
    data = args.data or Path(os.getenv("GLEAN_DATA_DIR", ".data"))
    application = build(settings, data, args.web)
    uvicorn.run(
        application,
        host="0.0.0.0" if args.container else "127.0.0.1",
        port=args.port,
        access_log=False,
        proxy_headers=False,
        ws_max_size=65536,
        ws_max_queue=8,
        ws_ping_timeout=None,
        ws=BoundedWebSocketProtocol,
    )


if __name__ == "__main__":
    main()
