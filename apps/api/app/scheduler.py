"""Lightweight reconciler, independent of CPU-heavy Celery execution queues."""

import logging
import signal
import threading
import time

from app.config import get_settings
from app.jobs import cleanup_artifacts, dispatch
from app.worker import cleanup_sessions, schedule_sync

log = logging.getLogger("trip.scheduler")


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    stopped = threading.Event()
    for name in (signal.SIGTERM, signal.SIGINT):
        signal.signal(name, lambda *_: stopped.set())
    next_sync = 0.0
    next_index = 0.0
    while not stopped.is_set():
        try:
            cleanup_sessions.run()
            dispatch()
            cleanup_artifacts()
            from app.maintenance import cleanup_local_work

            cleanup_local_work()
            interval = get_settings().drive_sync_interval_seconds
            if time.monotonic() >= next_index:
                from app.bootstrap import reconcile_index

                reconcile_index()
                next_index = time.monotonic() + 60
            if interval and time.monotonic() >= next_sync:
                schedule_sync.run()
                next_sync = time.monotonic() + interval
            from app.health import heartbeat

            heartbeat("beat")
        except Exception as error:
            # No exception payloads: they may contain driver parameters or private upstream URLs.
            log.warning("reconciliation_retry type=%s", type(error).__name__)
        stopped.wait(10)


if __name__ == "__main__":
    main()
