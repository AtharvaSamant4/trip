import os
import sys
import time
from types import SimpleNamespace

import pytest

from app import config, health


def test_freshness_rejects_old_process_generation_and_expiry(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "get_settings", lambda: SimpleNamespace(work_dir=tmp_path))
    monkeypatch.setenv("WORK_DIR", str(tmp_path))
    monkeypatch.setattr(sys, "argv", ["health", "beat"])
    health.heartbeat("beat")
    health.main()
    path = tmp_path / "health" / "beat"
    path.write_text(f"{os.getpid()}:previous-container-generation")
    with pytest.raises(SystemExit):
        health.main()
    path.write_text(str(os.getpid()))  # Legacy PID-only heartbeats are also stale.
    with pytest.raises(SystemExit):
        health.main()
    health.heartbeat("beat")
    os.utime(path, (time.time() - 70, time.time() - 70))
    with pytest.raises(SystemExit):
        health.main()
