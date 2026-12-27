import hashlib

import pytest

from glean.audio_spool import AudioSpool
from glean.core.domain import Problem


@pytest.mark.asyncio
async def test_457_seconds_disk_fifo_exact_order_tail_and_explicit_finish():
    spool = AudioSpool()
    expected = hashlib.sha256()
    actual = hashlib.sha256()
    try:
        for i in range(3048):
            pcm = (i % 32767).to_bytes(2, "little") * 2400
            expected.update(pcm)
            await spool.put(pcm)
        await spool.put(b"\x03\x00\x04\x00")
        expected.update(b"\x03\x00\x04\x00")
        await spool.put(None)
        assert spool.qsize() == 3049
        count = 0
        while (pcm := await spool.get()) is not None:
            actual.update(pcm)
            count += 1
        assert count == 3049 and spool.qsize() == 0 and actual.digest() == expected.digest()
    finally:
        spool.close()
    assert spool.file.closed


@pytest.mark.asyncio
async def test_spool_disk_full_is_local_buffer_failure_and_closes_owned_file(monkeypatch):
    import glean.audio_spool as module

    spool = AudioSpool()

    def full(*args):
        raise OSError("private-disk-details")

    monkeypatch.setattr(module.os, "pwrite", full)
    try:
        with pytest.raises(Problem) as error:
            await spool.put(bytes(4800))
        assert error.value.code == "audio_spool_unavailable"
        assert error.value.details["local_stage"] == "buffer"
        assert "private-disk" not in str(error.value.details)
    finally:
        spool.close()
    assert spool.file.closed
