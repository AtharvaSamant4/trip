import hashlib
import json
import os
from pathlib import Path

import httpx

from app.errors import ProductError

# URLs resolve model blobs, not Git LFS pointer files. Licenses were inspected before selecting these.
COMMIT = "48b10fa505aeb51fbd127fc60a5c660040e823b7"
BASE = f"https://media.githubusercontent.com/media/opencv/opencv_zoo/{COMMIT}/models/"
YUNET = BASE + "face_detection_yunet/face_detection_yunet_2023mar.onnx"
SFACE = BASE + "face_recognition_sface/face_recognition_sface_2021dec.onnx"
LICENSE_BASE = f"https://raw.githubusercontent.com/opencv/opencv_zoo/{COMMIT}/models/"
YUNET_HASH = "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"
SFACE_HASH = "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79"


def download(url: str, destination: Path, expected: str | None = None):
    if not url.startswith("https://"):
        raise ProductError("model_url", "Model downloads require HTTPS.")
    partial = destination.with_suffix(".partial")
    digest, size = hashlib.sha256(), 0
    try:
        with httpx.stream("GET", url, follow_redirects=True, timeout=120) as response:
            if response.status_code != 200:
                raise ProductError(
                    "model_download", "Model download failed. Check the configured source."
                )
            with partial.open("wb") as output:
                for chunk in response.iter_bytes(1024 * 1024):
                    size += len(chunk)
                    if size > 600 * 1024 * 1024:
                        raise ProductError("model_size", "The model exceeds the supported size.")
                    digest.update(chunk)
                    output.write(chunk)
        if size < 1000 or (expected and digest.hexdigest() != expected):
            raise ProductError(
                "model_integrity", "The model download did not match its expected digest."
            )
        partial.replace(destination)
        os.chmod(destination, 0o644)
        return digest.hexdigest()
    except httpx.HTTPError:
        raise ProductError(
            "model_network",
            "The model source is unavailable. Check the private server configuration.",
            True,
        ) from None
    finally:
        partial.unlink(missing_ok=True)


def install(directory: Path, backend: str, accepted: bool, arcface_url="", arcface_sha256=""):
    if not accepted:
        raise ProductError(
            "model_license", "Read MODEL_LICENSES.md and explicitly accept the applicable licenses."
        )
    directory.mkdir(parents=True, exist_ok=True)
    if backend == "arcface" and (not arcface_url or len(arcface_sha256) != 64):
        raise ProductError(
            "arcface_license",
            "Supply your licensed ArcFace ONNX HTTPS URL and expected SHA-256. Restricted weights are not supplied.",
        )
    detector = directory / "yunet.onnx"
    recognizer = directory / ("arcface.onnx" if backend == "arcface" else "sface.onnx")
    detector_hash = download(YUNET, detector, YUNET_HASH)
    recognizer_hash = download(
        arcface_url if backend == "arcface" else SFACE,
        recognizer,
        arcface_sha256 if backend == "arcface" else SFACE_HASH,
    )
    for name, folder in (
        ("YUNET-LICENSE", "face_detection_yunet"),
        ("SFACE-LICENSE", "face_recognition_sface"),
    ):
        with httpx.Client(timeout=30, follow_redirects=True) as client:
            response = client.get(f"{LICENSE_BASE}{folder}/LICENSE")
            response.raise_for_status()
            (directory / name).write_text(response.text)
    manifest = {
        "backend": backend,
        "license_acknowledged": True,
        "detector": {
            "file": detector.name,
            "sha256": detector_hash,
            "license": "MIT",
            "source": YUNET,
        },
        "recognizer": {
            "file": recognizer.name,
            "sha256": recognizer_hash,
            "license": "operator-licensed" if backend == "arcface" else "Apache-2.0",
            "source": "operator-supplied" if backend == "arcface" else SFACE,
        },
    }
    path = directory / "manifest.json"
    path.write_text(json.dumps(manifest, indent=2) + "\n")
    os.chmod(path, 0o644)
    return path
