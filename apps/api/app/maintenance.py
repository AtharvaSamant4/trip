import logging
import re
import shutil
import time
import uuid

from app.config import get_settings
from app.db import Job, get_db, now

PATTERN = re.compile(r"^trip-job-([a-f0-9]{32})-([a-f0-9]{16})-")


def cleanup_local_work():
    """Reap application scratch data only after its owning processing lease is no longer live."""
    root = get_settings().work_dir
    if not root.exists():
        return
    for path in root.glob("trip-job-*"):
        try:
            if not path.is_dir() or time.time() - path.stat().st_mtime < 300:
                continue
            match = PATTERN.match(path.name)
            if match:
                with get_db() as db:
                    job = db.get(Job, uuid.UUID(hex=match[1]))
                    if (
                        job
                        and job.status == "running"
                        and job.lease_token
                        and job.lease_token.startswith(match[2])
                        and job.lease_until
                        and job.lease_until.replace(tzinfo=now().tzinfo) > now()
                    ):
                        continue
            elif time.time() - path.stat().st_mtime < 86400:
                continue
            shutil.rmtree(path)
        except FileNotFoundError:
            continue
        except Exception as error:
            logging.getLogger("trip.cleanup").warning(
                "scratch_cleanup_retry type=%s", type(error).__name__
            )
