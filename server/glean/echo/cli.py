"""Independent restartable scanner/worker. Never constructs Intelligence."""

import argparse
import asyncio
import os
import signal
from pathlib import Path

from glean.core.config import Settings
from glean.core.environment import load_project_env

from ..simple_asr_store import RecordingStore
from .scheduler import Scheduler
from .service import EchoService
from .worker import Worker


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--env-file", default=".env")
    parser.add_argument("--database")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("scan")
    p = sub.add_parser("worker")
    p.add_argument("--tracking", action="store_true")
    p.add_argument("--once", action="store_true")
    p.add_argument("--concurrency", type=int, choices=[1], default=1)
    args = parser.parse_args()
    load_project_env(args.env_file)
    settings = Settings.from_env()
    path = (
        Path(args.database)
        if args.database
        else Path(os.environ.get("GLEAN_DATA_DIR", ".data")) / "recordings.sqlite3"
    )
    if not path.exists():
        raise SystemExit("echo requires existing account recording database")
    # RecordingStore schema installation is compatible; Intelligence is intentionally absent.
    from ..providers import ProviderStore, with_language

    recordings = RecordingStore(path)
    settings = ProviderStore(path.parent, with_language(settings, recordings)).current
    service = EchoService(recordings, settings)
    if not settings.echo_enabled:
        raise SystemExit("echo kill switch disabled")
    if args.command == "scan":
        print(Scheduler(service).scan())
        return

    async def run():
        from .tracking_jobs import TrackingWorker

        worker = (TrackingWorker if args.tracking else Worker)(service)
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, stop.set)
        while not stop.is_set():
            task = asyncio.create_task(worker.once())
            ending = asyncio.create_task(stop.wait())
            done, _ = await asyncio.wait([task, ending], return_when=asyncio.FIRST_COMPLETED)
            if ending in done:
                try:
                    await asyncio.wait_for(task, 20)
                except TimeoutError:
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
                break
            ending.cancel()
            await asyncio.gather(ending, return_exceptions=True)
            worked = await task
            if args.once:
                break
            if not worked:
                try:
                    await asyncio.wait_for(stop.wait(), 2)
                except TimeoutError:
                    pass

    asyncio.run(run())


if __name__ == "__main__":
    main()
