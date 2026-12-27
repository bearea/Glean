"""Drive the persistent Echo queue inside a single-server installation."""

import asyncio
import logging
import time

from .echo.scheduler import Scheduler
from .echo.tracking_jobs import TrackingWorker
from .echo.worker import Worker


async def run_echo_workers(service):
    scheduler = Scheduler(service)
    workers = (Worker(service), TrackingWorker(service))
    due = 0.0
    while True:
        try:
            if not service.config.echo_enabled:
                await asyncio.sleep(3)
                continue
            if time.monotonic() >= due:
                await asyncio.to_thread(scheduler.scan)
                due = time.monotonic() + 60
            worked = False
            for worker in workers:
                worked = await worker.once() or worked
            await asyncio.sleep(0 if worked else 3)
        except Exception as exc:
            # Do not expose user text or remote responses in logs.
            logging.getLogger("glean.echo").warning("Queue unavailable (%s)", type(exc).__name__)
            await asyncio.sleep(10)
