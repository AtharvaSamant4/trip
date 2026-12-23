"""Upload consented references into a running local Compose deployment through its private CLI."""

import argparse
import io
import subprocess
import zipfile
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--slot", type=int, required=True)
parser.add_argument("--name", required=True)
parser.add_argument("--notice-version", required=True)
parser.add_argument("--consent-received", action="store_true", required=True)
parser.add_argument("references", type=Path, nargs="+")
args = parser.parse_args()
if not 3 <= len(args.references) <= 5 or args.slot not in range(1, 9):
    parser.error("Use slot 1–8 and 3–5 references.")
archive = io.BytesIO()
with zipfile.ZipFile(archive, "w", zipfile.ZIP_STORED) as output:
    for index, path in enumerate(args.references):
        if not path.is_file() or path.stat().st_size > 4 * 1024 * 1024:
            parser.error("Each reference must be readable and at most 4 MiB.")
        output.writestr(f"reference-{index}", path.read_bytes())
subprocess.run(
    [
        "docker",
        "compose",
        "exec",
        "-T",
        "api",
        "python",
        "-m",
        "app.cli",
        "enroll-stdin",
        str(args.slot),
        args.name,
        "--notice-version",
        args.notice_version,
        "--consent-received",
    ],
    input=archive.getvalue(),
    check=True,
)
