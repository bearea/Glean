"""Pinned Uvicorn/websockets transport: bounded, non-fatal Pong waiting.

Compatibility is tested with uvicorn 0.54.0 and websockets 16.1.1. Re-run the
real TCP tests before changing either dependency or replacing this protocol.
"""

import asyncio

from uvicorn.protocols.websockets.websockets_impl import WebSocketProtocol
from websockets.exceptions import ConnectionClosed


class BoundedWebSocketProtocol(WebSocketProtocol):
    async def keepalive_ping(self):
        if self.ping_interval is None:
            return
        try:
            while True:
                await asyncio.sleep(self.ping_interval)
                pong = await self.ping()
                # Exactly one outstanding Ping. Slow / absent Pong doesn't
                # terminate otherwise working audio or create unbounded waiters.
                await pong
        except ConnectionClosed:
            return
        except Exception:
            self.logger.warning("WebSocket keepalive unavailable; actual IO remains authoritative")
