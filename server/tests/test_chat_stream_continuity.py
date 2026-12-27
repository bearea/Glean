import asyncio
import json
import socket
import threading
import time
from dataclasses import replace

import httpx
import uvicorn
from fastapi.testclient import TestClient
from test_knowledge_chat import conv, login, seed, setup


def test_silent_research_and_answer_emit_heartbeats_real_tcp(tmp_path, monkeypatch):
    store, auth, app, _ = setup(tmp_path, monkeypatch)
    monkeypatch.setattr("glean.meeting_chat.HEARTBEAT_SECONDS", 0.04)
    engine = app.state.library.k.engine
    engine.settings = replace(engine.settings, chat_progressive_enabled=True)

    async def provider(settings, kind, source, *, messages):
        if kind == "title":
            yield '{"title":"合成查证"}'
            return
        await asyncio.sleep(0.22)
        yield '{"action":"answer"}' if kind == "research_plan" else "依据资料[S1]。"

    engine.provider = provider
    with TestClient(app) as c:
        h, uid = login(c)
        seed(store, uid, "合成体检资料")
        cid = conv(c, h)["id"]
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, log_level="critical"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    deadline = time.time() + 10
    while not server.started and thread.is_alive() and time.time() < deadline:
        time.sleep(0.01)
    assert server.started
    try:
        comments = []
        events = []
        arrivals = []
        kind = ""
        request_id = None
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=10) as c:
            with c.stream(
                "POST",
                f"/api/chat/conversations/{cid}/messages",
                headers=h,
                json={"message": "合成体检", "client_message_id": "heartbeat"},
            ) as response:
                assert response.status_code == 200
                request_id = response.headers["x-request-id"]
                for line in response.iter_lines():
                    if line:
                        arrivals.append(time.monotonic())
                    if line.startswith(": keep-alive"):
                        comments.append(time.monotonic())
                    if line.startswith("event: "):
                        kind = line[7:]
                    if line.startswith("data: "):
                        events.append((kind, json.loads(line[6:])))
        assert len(comments) >= 6
        assert max(b - a for a, b in zip(arrivals, arrivals[1:])) < 0.18
        assert next(v["request_id"] for k, v in events if k == "meta") == request_id
        assert any(k == "done" for k, v in events) and any(k == "delta" for k, v in events)
        with store.connect() as db:
            row = db.execute(
                "SELECT status,request_id,activity_summary FROM chat_messages WHERE role='assistant' AND client_id='heartbeat'"
            ).fetchone()
            assert row["status"] == "completed" and row["request_id"] == request_id
            assert all(s["status"] == "completed" for s in json.loads(row["activity_summary"]))
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        sock.close()
