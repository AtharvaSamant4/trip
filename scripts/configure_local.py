"""Run with: uv run --project apps/api python scripts/configure_local.py --help."""

import argparse
import getpass
import json
import os
import secrets
from pathlib import Path
from urllib.parse import quote

from argon2 import PasswordHasher
from cryptography.fernet import Fernet
from dotenv import dotenv_values


def main():
    parser = argparse.ArgumentParser(
        description="Create private local configuration without printing secrets."
    )
    parser.add_argument(
        "--drive-credentials",
        type=Path,
        help="Private service-account JSON file; never committed.",
    )
    parser.add_argument("--backend", choices=["sface", "arcface"], default="sface")
    parser.add_argument("--accept-model-license", action="store_true")
    parser.add_argument(
        "--upgrade",
        action="store_true",
        help="Preserve existing local DB credentials; create a private backup.",
    )
    args = parser.parse_args()
    root = Path(__file__).resolve().parent.parent
    path = root / ".env"
    if path.exists() and not args.upgrade:
        parser.error(
            ".env exists. Use --upgrade to retain its database credentials; do not reset your database volume."
        )
    if not args.accept_model_license:
        parser.error(
            "Read MODEL_LICENSES.md, then explicitly pass --accept-model-license."
        )
    code = getpass.getpass("Choose the shared trip code (12+ characters): ")
    if len(code) < 12 or code != getpass.getpass("Repeat trip code: "):
        parser.error("Codes must match and contain at least twelve characters.")
    values = dict(dotenv_values(root / ".env.example"))
    if path.exists():
        previous = path.read_bytes()
        backup = root / ".env.backup"
        if backup.exists():
            parser.error(
                ".env.backup exists. Preserve it elsewhere before upgrading again."
            )
        backup.write_bytes(previous)
        os.chmod(backup, 0o600)
        values.update(
            {
                key: value
                for key, value in dotenv_values(path).items()
                if value is not None
            }
        )
    values.pop("TRIP_ACCESS_CODE", None)
    values.update(
        {
            "APP_ENV": "development",
            "DEMO_MODE": "false",
            "COOKIE_SECURE": "false",
            "TRIP_ACCESS_CODE_HASH": PasswordHasher().hash(code),
            "ARTIFACT_ENCRYPTION_KEY": values.get("ARTIFACT_ENCRYPTION_KEY")
            or Fernet.generate_key().decode(),
            "APP_DATABASE_PASSWORD": values.get("APP_DATABASE_PASSWORD")
            or secrets.token_urlsafe(24),
            "MODEL_BACKEND": args.backend,
            "MODEL_LICENSE_ACCEPTED": "true",
        }
    )
    if (
        not values.get("POSTGRES_PASSWORD")
        or values["POSTGRES_PASSWORD"] == "change-local-owner-password"
    ):
        values["POSTGRES_PASSWORD"] = secrets.token_urlsafe(24)
    values["DATABASE_URL"] = (
        f"postgresql+psycopg://trip_backend:{quote(values['APP_DATABASE_PASSWORD'], safe='')}@127.0.0.1:{values['POSTGRES_PORT']}/{values['POSTGRES_DB']}"
    )
    values["REDIS_URL"] = f"redis://127.0.0.1:{values['REDIS_PORT']}/0"
    values["BACKEND_URL"] = f"http://127.0.0.1:{values['API_PORT']}"
    if args.drive_credentials:
        document = json.loads(args.drive_credentials.read_text())
        if document.get("type") not in {"service_account", "authorized_user"}:
            parser.error(
                "Use a Google service-account or authorized-user credentials JSON."
            )
        values["DRIVE_CREDENTIALS_JSON"] = json.dumps(document, separators=(",", ":"))
    if args.backend == "arcface":
        values["ARCFACE_MODEL_URL"] = getpass.getpass(
            "Licensed ArcFace ONNX HTTPS URL (hidden): "
        )
        values["ARCFACE_MODEL_SHA256"] = input("Expected ArcFace SHA-256: ").strip()
    threshold = input(
        "Calibrated SIMILARITY_THRESHOLD (leave empty until evaluation): "
    ).strip()
    if threshold:
        number = float(threshold)
        if not -1 <= number <= 1:
            parser.error("Threshold must be between -1 and 1.")
        values["SIMILARITY_THRESHOLD"] = threshold
    text = (
        "\n".join(
            f"{key}='{str(value or '').replace(chr(39), chr(92) + chr(39))}'"
            for key, value in values.items()
        )
        + "\n"
    )
    temporary = path.with_name(".env.configuring")
    with temporary.open("w") as output:
        os.chmod(temporary, 0o600)
        output.write(text)
    temporary.replace(path)
    print(
        "Saved private local .env. No plaintext trip code was stored. Follow DEPLOYMENT.md for startup and calibration."
    )


if __name__ == "__main__":
    main()
