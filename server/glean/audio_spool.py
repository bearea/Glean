"""Disk-backed FIFO: bounded resident audio, independent cancel/control reading.

This is transport buffering, never an ASR replay. Each byte range is read once;
no provider session reconnect or resend is performed.
"""

import asyncio
import os
import struct
import tempfile

from glean.core.domain import Problem


class AudioSpool:
    def __init__(self):
        self.file = None
        self.write_offset = 0
        self.read_offset = 0
        self.ready = asyncio.Event()
        self.finished = False
        self.written_records = 0
        self.read_records = 0

    async def put(self, pcm):
        if pcm is None:
            self.finished = True
            self.ready.set()
            return
        payload = struct.pack(">I", len(pcm)) + pcm
        offset = self.write_offset

        # One owned writer; publish only after the complete record was written.
        def write():
            if self.file is None:
                self.file = tempfile.TemporaryFile(prefix="glean-asr-")
            done = 0
            while done < len(payload):
                count = os.pwrite(self.file.fileno(), payload[done:], offset + done)
                if count <= 0:
                    raise OSError("audio spool write incomplete")
                done += count

        await self.io(write)
        self.written_records += 1
        self.write_offset += len(payload)
        self.ready.set()

    async def get(self):
        while self.read_offset == self.write_offset:
            if self.finished:
                return None
            self.ready.clear()
            await self.ready.wait()
        offset = self.read_offset

        def read():
            header = os.pread(self.file.fileno(), 4, offset)
            if len(header) != 4:
                raise OSError("audio spool header incomplete")
            size = struct.unpack(">I", header)[0]
            payload = os.pread(self.file.fileno(), size, offset + 4)
            if len(payload) != size:
                raise OSError("audio spool payload incomplete")
            return payload

        payload = await self.io(read)
        self.read_records += 1
        self.read_offset += 4 + len(payload)
        return payload

    def qsize(self):
        return self.written_records - self.read_records

    async def io(self, action):
        task = asyncio.create_task(asyncio.to_thread(action))
        try:
            return await asyncio.shield(task)
        except OSError as exc:
            raise Problem(
                "audio_spool_unavailable",
                "服务器音频缓冲保存失败，请保留本地原音",
                503,
                {"local_stage": "buffer", "exception_type": type(exc).__name__},
            ) from exc
        except asyncio.CancelledError:
            # Do not close/reuse the descriptor under a still-running disk IO.
            await task
            raise

    def close(self):
        if self.file is not None:
            self.file.close()
