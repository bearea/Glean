"""Opt-in original audio archive. Failure never stops the recognition feed."""

import asyncio
import hashlib
import os
import struct
import tempfile
import wave
from pathlib import Path

from .audio_storage import exceeds_audio_quota

PROTOCOL = "pcm-seq-v1"
MAX_STREAM_AUDIO = 1024 * 1024 * 1024


def decode_packet(data):
    if len(data) < 14 or data[:4] != b"SPCM":
        raise ValueError("invalid_audio_frame")
    sequence, start = struct.unpack(">II", data[4:12])
    pcm = data[12:]
    if not pcm or len(pcm) % 2 or len(pcm) > 6400:
        raise ValueError("invalid_audio_frame")
    return sequence, start, pcm


async def disk(action):
    task = asyncio.create_task(asyncio.to_thread(action))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        await task
        raise


class StreamAudio:
    def __init__(self, store, uid, rid, exempt_owner_ids=frozenset()):
        self.exempt_owner_ids = exempt_owner_ids
        self.store = store
        self.uid = uid
        self.rid = rid
        self.sequence = 0
        self.samples = 0
        self.file = None
        self.path = None
        self.failed = None
        self.pcm_hash = hashlib.sha256()
        self.queue = asyncio.Queue(maxsize=128)
        self.worker = None

    def enqueue(self, sequence, start, pcm):
        if self.failed:
            return
        if self.worker is None:
            self.worker = asyncio.create_task(self.consume())
        try:
            self.queue.put_nowait((sequence, start, pcm))
        except asyncio.QueueFull:
            self.failed = "audio_archive_backlog"

    async def consume(self):
        while True:
            item = await self.queue.get()
            if item is None:
                return
            if not self.failed:
                await disk(lambda: self.append(*item))

    async def shutdown(self):
        if self.worker and not self.worker.done():
            self.worker.cancel()
        if self.worker:
            await asyncio.gather(self.worker, return_exceptions=True)
        await disk(self.close)

    def append(self, sequence, start, pcm):
        if self.failed:
            return
        try:
            if sequence != self.sequence + 1 or start != self.samples:
                raise ValueError("audio_sequence_mismatch")
            if 44 + self.samples * 2 + len(pcm) > MAX_STREAM_AUDIO:
                raise ValueError("audio_too_large")
            if self.file is None:
                root = self.store.path.parent / "audio" / self.uid
                root.mkdir(mode=0o700, parents=True, exist_ok=True)
                fd, self.path = tempfile.mkstemp(prefix=".stream-", dir=root)
                self.file = os.fdopen(fd, "w+b", buffering=0)
                self.file.write(bytes(44))
            if self.file.write(pcm) != len(pcm):
                raise OSError("short_audio_write")
            self.pcm_hash.update(pcm)
            self.sequence = sequence
            self.samples += len(pcm) // 2
        except Exception as exc:
            self.failed = str(exc) if isinstance(exc, ValueError) else "audio_storage_unavailable"

    async def finish(self, packets, samples):
        if self.worker:
            await self.queue.put(None)
            await self.worker
        lock = self.store.audio_locks.setdefault(self.uid, asyncio.Lock())
        async with lock:
            return await disk(lambda: self.commit(packets, samples))

    def commit(self, packets, samples):
        if self.failed:
            raise ValueError(self.failed)
        if (
            type(packets) is not int
            or type(samples) is not int
            or packets != self.sequence
            or samples != self.samples
        ):
            raise ValueError("audio_manifest_mismatch")
        if not self.file or not samples:
            raise ValueError("empty_audio")
        size = 44 + samples * 2
        header = struct.pack(
            "<4sI4s4sIHHIIHH4sI",
            b"RIFF",
            size - 8,
            b"WAVE",
            b"fmt ",
            16,
            1,
            1,
            16000,
            32000,
            2,
            16,
            b"data",
            samples * 2,
        )
        self.file.seek(0)
        if self.file.write(header) != len(header):
            raise OSError("short_header_write")
        self.file.flush()
        os.fsync(self.file.fileno())
        self.file.seek(0)
        digest = hashlib.sha256()
        while chunk := self.file.read(1024 * 1024):
            digest.update(chunk)
        manifest = {
            "protocol": PROTOCOL,
            "packets": packets,
            "samples": samples,
            "pcm_sha256": self.pcm_hash.hexdigest(),
            "sha256": digest.hexdigest(),
            "bytes": size,
        }
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT audio_size FROM recordings WHERE id=? AND owner_id=? AND deleted_at IS NULL",
                (self.rid, self.uid),
            ).fetchone()
            if not row:
                raise ValueError("recording_unavailable")
            if row["audio_size"]:
                raise ValueError("audio_already_stored")
            if exceeds_audio_quota(db, self.uid, self.rid, size, self.exempt_owner_ids):
                raise ValueError("audio_quota_exceeded")
            directory = self.store.path.parent / "audio" / self.uid
            os.replace(self.path, directory / (self.rid + ".wav"))
            self.path = None
            directory_fd = os.open(directory, os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
            db.execute(
                "UPDATE recordings SET audio_size=?,audio_sha256=?,duration_ms=? WHERE id=? AND owner_id=?",
                (size, manifest["sha256"], samples / 16, self.rid, self.uid),
            )
            # Receipt is committed with audio metadata and can be recovered by GET.
            import json

            db.execute(
                "INSERT OR REPLACE INTO stream_audio_receipts(recording_id,owner_id,payload) VALUES (?,?,?)",
                (self.rid, self.uid, json.dumps(manifest)),
            )
        return manifest

    def close(self):
        if self.file:
            self.file.close()
            self.file = None
        if self.path:
            Path(self.path).unlink(missing_ok=True)
            self.path = None


def audio_status(store, uid, rid):
    import json

    with store.connect() as db:
        row = db.execute(
            "SELECT audio_size,audio_sha256,audio_format FROM recordings WHERE id=? AND owner_id=? AND deleted_at IS NULL",
            (rid, uid),
        ).fetchone()
        if not row:
            return None
        receipt = db.execute(
            "SELECT payload FROM stream_audio_receipts WHERE recording_id=? AND owner_id=?",
            (rid, uid),
        ).fetchone()
    if not row["audio_size"]:
        return {"stored": False}
    path = store.path.parent / "audio" / uid / (rid + "." + (row["audio_format"] or "wav"))
    try:
        if path.stat().st_size != row["audio_size"]:
            return {"stored": False}
        with wave.open(str(path), "rb") as source:
            if (source.getnchannels(), source.getsampwidth(), source.getframerate()) != (
                1,
                2,
                16000,
            ):
                return {"stored": True, "comparable": False}
            samples = source.getnframes()
            if samples * 2 + 44 != row["audio_size"]:
                return {"stored": False}
        digest = hashlib.sha256()
        with path.open("rb") as audio:
            while chunk := audio.read(1024 * 1024):
                digest.update(chunk)
        if digest.hexdigest() != row["audio_sha256"]:
            return {"stored": False}
        manifest = json.loads(receipt["payload"]) if receipt else None
        # A legacy replacement invalidates the old stream receipt.
        if manifest and manifest.get("sha256") != row["audio_sha256"]:
            manifest = None
        return {
            "stored": True,
            "samples": samples,
            "bytes": row["audio_size"],
            "sha256": row["audio_sha256"],
            "manifest": manifest,
        }
    except (OSError, wave.Error, EOFError):
        return {"stored": False}
