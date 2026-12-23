"""Local process freshness for Compose; never prints connection settings."""

import os
import sys
import time
from pathlib import Path


def heartbeat(role):
    from app.config import get_settings

    directory = get_settings().work_dir / "health"
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    (directory / role).write_text(str(os.getpid()))


def main():
    # Probe without importing Pydantic/SQLAlchemy/model dependencies: health
    # checks must remain cheap even while cold worker imports compete for CPU.
    path = Path(os.environ.get("WORK_DIR", "./data/work")) / "health" / sys.argv[1]
    try:
        # A shared volume can retain an old heartbeat after a container restart.
        # Freshness alone must never bless a dead process in this container.
        pid = int(path.read_text())
        os.kill(pid, 0)
        if time.time() - path.stat().st_mtime > 60:
            raise ValueError()
    except (OSError, ValueError):
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
