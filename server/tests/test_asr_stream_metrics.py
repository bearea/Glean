import json

import pytest

from glean.asr_stream_metrics import StreamMetrics


def test_transport_gaps_and_successful_sample_counts():
    now = [0.0]
    metrics = StreamMetrics(clock=lambda: now[0], wall=lambda: 123)
    metrics.received(b"\x00" * 4800)
    metrics.sent(4800, 2)
    now[0] = 8.5
    metrics.received(b"\x00" * 4800)
    metrics.sent(4800, 3)
    snapshot = metrics.snapshot()
    assert snapshot["counts"]["sent_samples"] == 4800
    assert snapshot["counts"]["received_packets"] == 2
    assert snapshot["maxima_ms"]["receive_gap_ms"] == 8500
    assert snapshot["maxima_ms"]["vendor_send_gap_ms"] == 8500
    assert snapshot["maxima_ms"]["vendor_send_ms"] == 3


def test_events_are_bounded_and_errors_exclude_arbitrary_private_fields():
    metrics = StreamMetrics()
    for _ in range(100):
        metrics.sent(4800, 1)
    metrics.failure(
        "ASR_CLOUD_ERROR",
        "receive",
        {
            "status_code": 45000081,
            "cloud_logid": "trace-id",
            "token": "private-token",
            "raw_result": "private-transcript",
        },
    )
    snapshot = metrics.snapshot()
    assert len(snapshot["recent_events"]) == 32
    assert snapshot["error"]["status_code"] == 45000081
    assert snapshot["error"]["cloud_logid"] == "trace-id"
    assert "private-" not in json.dumps(snapshot)


def test_inflight_and_failed_send_do_not_count_as_success():
    now = [0.0]
    metrics = StreamMetrics(clock=lambda: now[0])
    metrics.sending(1, 4800)
    now[0] = 10
    metrics.send_failed("TimeoutError")
    snapshot = metrics.snapshot()
    assert snapshot["counts"]["sent_packets"] == 0
    assert snapshot["send_inflight"]["sequence"] == 1
    assert snapshot["send_inflight"]["failed_ms"] == 10000
    assert snapshot["maxima_ms"]["vendor_send_failed_ms"] == 10000
    metrics.sending(2, 4800)
    metrics.sent(4800, 1)
    assert metrics.snapshot()["send_inflight"] is None


def test_upstream_close_evidence_distinguishes_received_from_requested():
    from types import SimpleNamespace

    from glean.core.doubao_cloud import received_close_details

    assert received_close_details(SimpleNamespace(sent=SimpleNamespace(code=1000))) == {
        "upstream_received_close_code": None
    }
    exc = SimpleNamespace(rcvd=SimpleNamespace(code=1011, reason="private-token"))
    assert received_close_details(exc) == {"upstream_received_close_code": 1011}


@pytest.mark.asyncio
async def test_stop_joins_blocked_worker_before_terminal_write():
    import asyncio
    import threading

    from glean.asr_stream_metrics import persist_periodically

    entered = threading.Event()
    release = threading.Event()
    writes = []

    def blocking_write():
        entered.set()
        assert release.wait(2)
        writes.append("streaming")

    async def persist():
        await asyncio.to_thread(blocking_write)

    stop = asyncio.Event()
    task = asyncio.create_task(persist_periodically(persist, stop))
    try:
        assert await asyncio.to_thread(entered.wait, 1)
        stop.set()
        await asyncio.sleep(0)
        assert not task.done()
    finally:
        release.set()
        await task
    writes.append("terminal")
    assert writes == ["streaming", "terminal"]


def test_diagnostics_require_record_owner_and_do_not_invent_legacy_data(tmp_path):
    from fastapi.testclient import TestClient

    from glean.account_auth import AccountAuth, password_hash
    from glean.asr_stream_metrics import save
    from glean.core.config import Settings
    from glean.simple_asr import create_app
    from glean.simple_asr_store import RecordingStore

    store = RecordingStore(tmp_path / "recordings.sqlite3")
    auth = AccountAuth(store)
    auth.bootstrap("fixture", password_hash("fixture-password"))
    app = create_app(Settings(mode="test"), store, auth_manager=auth, secure_cookies=False)
    with TestClient(app) as client:
        assert (
            client.post(
                "/api/auth/login", json={"username": "fixture", "password": "fixture-password"}
            ).status_code
            == 200
        )
        item = client.post(
            "/api/asr/recordings", json={"client_recording_id": "diagnostics-fixture"}
        ).json()
        rid = item["recording_id"]
        url = f"/api/asr/recordings/{rid}/diagnostics"
        assert client.get(url).json()["available"] is False
        with store.connect() as db:
            uid = db.execute("SELECT owner_id FROM recordings WHERE id=?", (rid,)).fetchone()[0]
        save(store, rid, "different-owner", {"sent_samples": 99})
        assert client.get(url).json()["available"] is False
        save(store, rid, uid, {"sent_samples": 2400})
        assert client.get(url).json()["diagnostics"] == {"sent_samples": 2400}
        assert client.get("/api/asr/recordings/missing/diagnostics").status_code == 404
