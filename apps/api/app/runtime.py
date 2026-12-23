"""Container entrypoint; CLI maintenance commands can bypass runtime model preparation."""

import os
import signal
import subprocess
import sys
import time


def main():
    from app.cli import prepare_models
    from app.errors import ProductError

    role = sys.argv[1] if len(sys.argv) > 1 else "api"
    if role in {"api", "worker"}:
        try:
            prepare_models()
        except ProductError as error:
            print(f"{error.code}: {error.message}", file=sys.stderr)
            raise SystemExit(1) from None
    if role == "api":
        from app.bootstrap import bootstrap

        bootstrap()
        command = [
            "uvicorn",
            "app.main:create_app",
            "--factory",
            "--host",
            "0.0.0.0",
            "--port",
            os.environ.get("PORT", "8002"),
            "--no-proxy-headers",
            "--limit-concurrency",
            "24",
        ]
    elif role == "worker":
        supervise_workers()
        return
    elif role == "beat":
        command = [sys.executable, "-m", "app.scheduler"]
    else:
        raise SystemExit("Choose api, worker, or beat.")
    os.execvp(command[0], command)


def supervise_workers():
    """Three queue pools in one Render worker service; long videos cannot starve selfies/ZIPs."""
    stopped = False

    def stop(*_):
        nonlocal stopped
        stopped = True

    for name in (signal.SIGTERM, signal.SIGINT):
        signal.signal(name, stop)
    processes = []
    try:
        for queue in ("interactive,celery", "media", "exports"):
            from app.config import get_settings

            concurrency = (
                str(get_settings().media_worker_concurrency)
                if queue == "media"
                else os.environ.get("WORKER_CONCURRENCY", "1")
            )
            processes.append(
                subprocess.Popen(
                    [
                        "celery",
                        "-A",
                        "app.worker:celery_app",
                        "worker",
                        "--pool=solo" if os.name == "nt" else "--pool=prefork",
                        "--loglevel=INFO",
                        "--concurrency",
                        concurrency,
                        "-Q",
                        queue,
                        "-n",
                        f"trip-{queue.split(',')[0]}-{os.getpid()}@%h",
                        "--without-gossip",
                        "--without-mingle",
                    ],
                    start_new_session=True,
                )
            )
        last_cleanup = 0.0
        while not stopped:
            if any(process.poll() is not None for process in processes):
                raise SystemExit(
                    "A worker pool stopped; restart the service to recover its leases."
                )
            from app.health import heartbeat

            heartbeat("worker")
            if time.monotonic() - last_cleanup > 60:
                from app.maintenance import cleanup_local_work

                cleanup_local_work()
                last_cleanup = time.monotonic()
            time.sleep(1)
    finally:
        for process in processes:
            if process.poll() is None:
                process.terminate()
        for process in processes:
            try:
                process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                if os.name == "nt":
                    process.kill()
                else:
                    os.killpg(process.pid, signal.SIGKILL)
                process.wait()


if __name__ == "__main__":
    main()
