"""In-process ASR protocol fixture. No network credentials."""

import gzip
import hashlib
import json
import struct
from pathlib import Path


class FakeOfficial:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.runs = []

    async def handler(self, ws):
        run = {"fixture": True, "bytes": 0, "packets": 0, "finished": False, "closed": False}
        self.runs.append(run)
        sha = hashlib.sha256()

        async def send(body, last=False):
            data = gzip.compress(json.dumps(body, ensure_ascii=False).encode())
            await ws.send(
                bytes([0x11, 0x93 if last else 0x91, 0x11, 0])
                + struct.pack(">iI", -1 if last else 1, len(data))
                + data
            )

        def unpack(data):
            flags = data[1] & 15
            pos = (data[0] & 15) * 4
            if flags & 1:
                pos += 4
            size = struct.unpack_from(">I", data, pos)[0]
            pos += 4
            assert size == len(data) - pos
            return flags, gzip.decompress(data[pos:])

        try:
            flags, raw = unpack(await ws.recv())
            config = json.loads(raw)
            assert (
                config["request"]["enable_speaker_info"] is True
                and config["request"]["ssd_version"] == "200"
            )
            assert config["request"]["enable_nonstream"] and not config["request"]["enable_ddc"]
            await send({})
            async for data in ws:
                flags, pcm = unpack(data)
                run["bytes"] += len(pcm)
                run["packets"] += 1
                sha.update(pcm)
                duration = run["bytes"] / 32
                first = {
                    "text": "离线测试一。",
                    "start_time": 0,
                    "end_time": min(400, duration),
                    "definite": run["packets"] > 1,
                    "speaker_id": "1",
                    "words": [
                        {"text": "离线", "start_time": 0, "end_time": min(200, duration)},
                        {
                            "text": "测试一",
                            "start_time": min(200, duration),
                            "end_time": min(400, duration),
                        },
                    ],
                }
                utterances = [first]
                if run["packets"] > 1:
                    utterances.append(
                        {
                            "text": "离线测试二。",
                            "start_time": min(400, duration),
                            "end_time": duration,
                            "definite": bool(flags & 2),
                            "additions": {"speaker": "2"},
                            "words": [
                                {
                                    "text": "离线测试二",
                                    "start_time": min(400, duration),
                                    "end_time": duration,
                                }
                            ],
                        }
                    )
                result = {"text": "".join(u["text"] for u in utterances), "utterances": utterances}
                if flags & 2:
                    run["finished"] = True
                await send({"result": result}, bool(flags & 2))
                if flags & 2:
                    return
        finally:
            run.update(closed=True, sha256=sha.hexdigest())
            (self.directory / "upstream-numeric.json").write_text(json.dumps(self.runs, indent=2))
