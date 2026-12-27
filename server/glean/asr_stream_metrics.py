"""Bounded PCM transport counters. No audio, transcript, secrets or error text."""

import asyncio
import json
import time
from collections import deque


async def persist_periodically(persist, stop, interval=5):
    """Stop by signalling and joining, so a worker write cannot outlive final save."""
    while not stop.is_set():
        await persist()
        try:
            await asyncio.wait_for(stop.wait(), interval)
        except asyncio.TimeoutError:
            pass


class StreamMetrics:
    def __init__(self, clock=time.monotonic, wall=time.time):
        self.clock = clock
        self.started = clock()
        self.wall_started = wall()
        self.events = deque(maxlen=32)
        self.counts = {
            "received_packets": 0,
            "received_bytes": 0,
            "sent_packets": 0,
            "sent_bytes": 0,
            "queued_bytes": 0,
            "max_queued_bytes": 0,
            "max_queue_depth": 0,
            "result_count": 0,
        }
        self.times = {}
        self.maxima = {}
        self.provider = {}
        self.error = {}
        self.outcome = "streaming"
        self.client = {}
        self.send_inflight = None

    def elapsed(self):
        return round((self.clock() - self.started) * 1000, 3)

    def mark(self, name, **fields):
        stamp = self.elapsed()
        self.times[name] = stamp
        self.events.append({"event": name, "ms": stamp, **fields})
        return stamp

    def received(self, pcm):
        now = self.elapsed()
        previous = self.times.get("last_pcm_received_ms")
        if previous is not None:
            self.maximum("receive_gap_ms", now - previous)
        self.times["last_pcm_received_ms"] = now
        self.counts["received_packets"] += 1
        self.counts["received_bytes"] += len(pcm)

    def maximum(self, name, value):
        self.maxima[name] = max(self.maxima.get(name, 0), round(value, 3))

    def enqueued(self, size, depth, wait_ms):
        self.counts["queued_bytes"] += size
        self.counts["max_queued_bytes"] = max(
            self.counts["max_queued_bytes"], self.counts["queued_bytes"]
        )
        self.counts["max_queue_depth"] = max(self.counts["max_queue_depth"], depth)
        self.maximum("enqueue_wait_ms", wait_ms)

    def dequeued(self, size):
        self.counts["queued_bytes"] = max(0, self.counts["queued_bytes"] - size)

    def sending(self, sequence, size):
        self.send_inflight = {
            "sequence": sequence,
            "bytes": size,
            "started_ms": self.mark("vendor_send_started_ms"),
        }

    def send_failed(self, exception_type):
        if self.send_inflight:
            self.send_inflight = {
                **self.send_inflight,
                "failed_ms": self.elapsed(),
                "exception_type": exception_type,
            }
            self.maximum("vendor_send_failed_ms", self.elapsed() - self.send_inflight["started_ms"])
        self.mark("vendor_send_failed_ms")

    def sent(self, size, duration):
        previous = self.times.get("last_pcm_sent_ms")
        if previous is not None:
            self.maximum("vendor_send_gap_ms", self.elapsed() - previous)
        self.counts["sent_packets"] += 1
        self.counts["sent_bytes"] += size
        self.counts["sent_samples"] = self.counts["sent_bytes"] // 2
        self.maximum("vendor_send_ms", duration)
        self.mark("last_pcm_sent_ms", bytes=size, send_ms=round(duration, 3))
        self.send_inflight = None

    def failure(self, code, stage, details):
        self.error = {
            "code": code,
            "stage": stage,
            **{
                key: details[key]
                for key in [
                    "status_code",
                    "exception_type",
                    "sent_samples",
                    "cloud_request_id",
                    "cloud_logid",
                    "error_sha256",
                    "upstream_received_close_code",
                ]
                if key in details
            },
        }
        self.mark("error_handled_ms")

    def snapshot(self):
        now = self.elapsed()
        last_received = self.times.get("last_pcm_received_ms")
        last_sent = self.times.get("last_pcm_sent_ms")
        return {
            "schema": "glean-asr-stream-diagnostics-v1",
            "started_at": self.wall_started,
            "elapsed_ms": now,
            "outcome": self.outcome,
            "counts": dict(self.counts),
            "times_ms": dict(self.times),
            "maxima_ms": dict(self.maxima),
            "last_receive_age_ms": None if last_received is None else round(now - last_received, 3),
            "last_send_age_ms": None if last_sent is None else round(now - last_sent, 3),
            "send_inflight": dict(self.send_inflight) if self.send_inflight else None,
            "provider": dict(self.provider),
            "error": dict(self.error),
            "client": dict(self.client),
            "recent_events": list(self.events),
        }


def initialize(store):
    with store.connect() as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS asr_stream_diagnostics(recording_id TEXT PRIMARY KEY,owner_id TEXT NOT NULL,updated_at REAL NOT NULL,payload TEXT NOT NULL)"
        )


def save(store, rid, uid, value):
    with store.connect() as db:
        db.execute(
            "INSERT OR REPLACE INTO asr_stream_diagnostics VALUES (?,?,?,?)",
            (rid, uid, time.time(), json.dumps(value, separators=(",", ":"))),
        )
