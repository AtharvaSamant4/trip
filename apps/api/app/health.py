"""Local process freshness for Compose; never prints connection settings."""

import os
import sys
import time
from pathlib import Path


def process_start(pid):
    if os.name == "posix":
        # PID 1 is reused by every new container. Bind freshness to its actual
        # process generation, so a shared volume cannot bless a cold restart.
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[19]
    # Windows os.kill(pid, 0) can terminate the process. Read its creation time
    # instead, also distinguishing a reused PID in native development.
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    kernel.GetProcessTimes.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle:
        raise OSError("Process is unavailable")
    try:
        times = [wintypes.FILETIME() for _ in range(4)]
        if not kernel.GetProcessTimes(handle, *(ctypes.byref(value) for value in times)):
            raise OSError("Process is unavailable")
        return str((times[0].dwHighDateTime << 32) | times[0].dwLowDateTime)
    finally:
        kernel.CloseHandle(handle)


def heartbeat(role):
    from app.config import get_settings

    directory = get_settings().work_dir / "health"
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    pid = os.getpid()
    (directory / role).write_text(f"{pid}:{process_start(pid)}")


def main():
    # Probe without importing Pydantic/SQLAlchemy/model dependencies: health
    # checks must remain cheap even while cold worker imports compete for CPU.
    path = Path(os.environ.get("WORK_DIR", "./data/work")) / "health" / sys.argv[1]
    try:
        # A shared volume can retain an old heartbeat after a container restart.
        # Freshness alone must never bless a dead process in this container.
        identity, marker = path.read_text().split(":", 1)
        pid = int(identity)
        if os.name == "posix":
            os.kill(pid, 0)
        if marker != process_start(pid) or time.time() - path.stat().st_mtime > 60:
            raise ValueError()
    except (OSError, ValueError):
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
