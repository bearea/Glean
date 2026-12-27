"""Exercise a disposable loopback installation. No provider or real microphone required."""

import argparse
import json
import secrets
from http.cookiejar import CookieJar
from time import monotonic, sleep
from urllib.parse import urlsplit
from urllib.request import (
    HTTPCookieProcessor,
    HTTPRedirectHandler,
    ProxyHandler,
    Request,
    build_opener,
)


class LocalOnly(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise RuntimeError("No redirects during setup")


def smoke(url):
    address = urlsplit(url)
    if (
        address.scheme != "http"
        or address.hostname != "127.0.0.1"
        or address.path
        or address.username
        or address.password
        or address.query
        or address.fragment
    ):
        raise SystemExit("Use the origin of a disposable installation on 127.0.0.1")
    client = build_opener(ProxyHandler({}), LocalOnly(), HTTPCookieProcessor(CookieJar()))

    def call(path, body=None, mime=None, method=None, response="json"):
        if not path.startswith("/") or path.startswith("//"):
            raise AssertionError("Unexpected path")
        if body is not None and mime is None:
            body = json.dumps(body).encode()
            mime = "application/json"
        headers = {"Content-Type": mime} if mime else {}
        with client.open(
            Request(url + path, data=body, headers=headers, method=method), timeout=15
        ) as stream:
            data = stream.read()
            if response == "bytes":
                return data
            if response == "events":
                return [
                    json.loads(line[5:])
                    for line in data.decode().splitlines()
                    if line.startswith("data:")
                ]
            return json.loads(data)

    if call("/api/health")["ok"] is not True or b"Glean" not in call("/", response="bytes"):
        raise AssertionError("Health or web bundle unavailable")
    status = call("/api/setup")
    if not status.pop("first_run") or any(status.values()):
        raise SystemExit("Refusing to change a configured installation")
    password = secrets.token_urlsafe(24) + "A9"
    call(
        "/api/auth/register",
        dict(
            username="smoke",
            password=password,
            password_confirmation=password,
            timezone="Europe/Berlin",
        ),
    )
    assert not call("/api/setup")["first_run"]
    assert call("/api/auth/me")["library_timezone"] == "Europe/Berlin"
    assert all(
        not entry["configured"] for entry in call("/api/settings/providers")["slots"].values()
    )
    audio = call("/examples/release.mp3", response="bytes")
    captions = call("/examples/release.vtt", response="bytes")
    response = call(
        "/api/asr/recordings",
        dict(
            title="Release update",
            source_type="audio_import",
            client_recording_id=secrets.token_hex(12),
        ),
    )
    root = "/api/asr/recordings/" + response["recording_id"]
    call(root + "/file", audio, "audio/mpeg", "PUT")
    call(root + "/captions", captions, "text/vtt", "PUT")
    deadline = monotonic() + 30
    while not call(root)["chat_ready"]:
        if monotonic() > deadline:
            raise TimeoutError("Local transcript indexing")
        sleep(0.15)
    events = call(
        root + "/chat/messages",
        dict(message="offline", client_message_id=secrets.token_hex(12)),
        response="events",
    )
    card = next(event["items"][0] for event in events if event.get("items"))
    source = call(card["view_url"])["source"]
    assert source["start_ms"] == 6360 and "train" in source["excerpt"]
    assert call(root + "/audio", response="bytes") == audio
    print("OK · setup → audio + captions → local search → original source at 00:06.360 → audio")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--disposable-origin", required=True, help="Empty local test instance that may be populated"
    )
    smoke(parser.parse_args().disposable_origin)
