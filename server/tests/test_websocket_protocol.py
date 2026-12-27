import asyncio
import socket

import pytest
import uvicorn
import websockets
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed
from websockets.frames import OP_PING

from glean.websocket_protocol import BoundedWebSocketProtocol


@pytest.mark.asyncio
@pytest.mark.parametrize("pong_delay", [None, 0.05, 0])
async def test_real_uvicorn_tcp_late_missing_or_normal_pong_keeps_audio_and_peer_close(pong_delay):
    protocols = []
    pings = []
    disconnected = asyncio.Event()

    class ObservedProtocol(BoundedWebSocketProtocol):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            protocols.append(self)

    class ControlledPong(ClientConnection):
        def __init__(self, protocol, **kwargs):
            receive = protocol.recv_frame

            async def respond(data):
                try:
                    await self.pong(data)
                except ConnectionClosed:
                    pass

            def recv_frame(frame):
                if frame.opcode is OP_PING:
                    pings.append(frame.data)
                    if pong_delay is not None:
                        asyncio.get_running_loop().call_later(
                            pong_delay, lambda: asyncio.create_task(respond(frame.data))
                        )
                    return
                receive(frame)

            protocol.recv_frame = recv_frame
            super().__init__(protocol, **kwargs)

    async def app(scope, receive, send):
        await receive()
        await send({"type": "websocket.accept"})
        while True:
            message = await receive()
            if message["type"] == "websocket.disconnect":
                disconnected.set()
                return
            await send({"type": "websocket.send", "bytes": message["bytes"]})

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=port,
        ws=ObservedProtocol,
        ws_ping_interval=0.01,
        ws_ping_timeout=None,
        lifespan="off",
        log_level="error",
    )
    server = uvicorn.Server(config)
    serving = asyncio.create_task(server.serve(sockets=[sock]))
    try:
        for _ in range(100):
            if server.started:
                break
            await asyncio.sleep(0.01)
        assert server.started
        async with connect(
            f"ws://127.0.0.1:{port}/", create_connection=ControlledPong, ping_interval=None
        ) as ws:
            for i in range(12):
                pcm = i.to_bytes(2, "little") * 2400
                await ws.send(pcm)
                assert await ws.recv() == pcm
                await asyncio.sleep(0.01)
            assert not disconnected.is_set() and len(protocols) == 1
            assert len(protocols[0].pings) <= 1
            assert len(pings) >= (1 if pong_delay is None else 2)
            await ws.close(1000)
        await asyncio.wait_for(disconnected.wait(), 1)
        assert protocols[0].close_rcvd.code == 1000
    finally:
        server.should_exit = True
        await asyncio.wait_for(serving, 3)
        sock.close()


def test_transport_dependency_versions_are_the_reviewed_pair():
    assert uvicorn.__version__ == "0.54.0" and websockets.__version__ == "16.1.1"
