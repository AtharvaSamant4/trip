"""Real local CPU inference. Never downloads weights implicitly."""

import hashlib
import json
import threading
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

from app.config import get_settings
from app.errors import ProductError

CALIBRATION_REQUIRED = (
    "Photo search is not ready yet. Ask the trip administrator to finish recognition calibration."
)


def unit(vector) -> np.ndarray:
    result = np.asarray(vector, dtype=np.float32).reshape(-1)
    length = float(np.linalg.norm(result))
    if not np.isfinite(result).all() or length < 1e-8:
        raise ProductError("invalid_embedding", "The face could not be represented reliably.")
    return result / length


def padded(vector) -> list[float]:
    value = unit(vector)
    if value.size not in (128, 512):
        raise ProductError(
            "model_dimension", "The configured model has an unsupported output shape."
        )
    # Zero-padding SFace's 128 dimensions preserves exact cosine in the existing 512-D schema.
    return np.pad(value, (0, 512 - value.size)).tolist()


def sharpness(crop: np.ndarray) -> float:
    if not crop.size:
        return 0.0
    # Laplacian variance is resolution-dependent. Normalize large face crops
    # before measuring, otherwise a sharp high-resolution face can fail merely
    # because its detail spans more pixels (including in 4K video frames).
    height, width = crop.shape[:2]
    scale = min(1.0, 256 / max(width, height))
    sample = (
        cv2.resize(crop, (max(1, round(width * scale)), max(1, round(height * scale))))
        if scale < 1
        else crop
    )
    return float(cv2.Laplacian(sample, cv2.CV_64F).var())


def manifest(path: Path, verify: bool = False) -> tuple[dict, str]:
    try:
        content = path.read_bytes()
        data = json.loads(content)
        if (
            data["backend"] not in {"arcface", "sface"}
            or data.get("license_acknowledged") is not True
        ):
            raise ValueError()
        for key in ("detector", "recognizer"):
            model = (path.parent / data[key]["file"]).resolve()
            if model.parent != path.parent.resolve() or not model.is_file():
                raise ValueError()
            if verify and hashlib.sha256(model.read_bytes()).hexdigest() != data[key]["sha256"]:
                raise ValueError()
        # The same installed weights must have the same identity on Windows,
        # Linux and an administrator's laptop, regardless of JSON formatting.
        identity = {
            "backend": data["backend"],
            "detector": data["detector"]["sha256"],
            "recognizer": data["recognizer"]["sha256"],
        }
        canonical = json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()
        return data, hashlib.sha256(canonical).hexdigest()[:24]
    except (OSError, ValueError, KeyError, TypeError):
        raise ProductError(
            "model_setup", "Install and verify the licensed recognition models first."
        ) from None


def search_threshold() -> float:
    settings = get_settings()
    if settings.similarity_threshold is not None:
        return settings.similarity_threshold
    # Album retrieval compares thousands of faces, unlike one verification pair.
    # Prefer precision over the OpenCV LFW example's permissive 0.363 cutoff.
    # This is an application default, NOT a trip-calibrated accuracy guarantee.
    data, _ = manifest(settings.model_manifest)
    if settings.recognition_mode == "direct" and data["backend"] == "sface":
        return 0.5
    raise ProductError("threshold_unset", CALIBRATION_REQUIRED)


def pipeline_version() -> str:
    settings = get_settings()
    if settings.recognition_mode == "enrolled" and settings.similarity_threshold is None:
        raise ProductError("threshold_unset", CALIBRATION_REQUIRED)
    _, version = manifest(settings.model_manifest)
    config = (
        version,
        settings.similarity_threshold if settings.recognition_mode == "enrolled" else None,
        settings.identity_margin if settings.recognition_mode == "enrolled" else None,
        settings.video_fps,
        settings.appearance_gap_seconds,
        settings.min_face_pixels,
        settings.min_blur_variance,
        "trip-direct-2" if settings.recognition_mode == "direct" else "trip-pipeline-3",
    )
    return hashlib.sha256(json.dumps(config).encode()).hexdigest()[:32]


@dataclass
class Face:
    embedding: list[float]
    box: list[int]
    score: float


class FaceEngine:
    def __init__(self, path: Path):
        # Prefork pools must not each spawn a thread for every host CPU.
        cv2.setNumThreads(2)
        data, self.version = manifest(path, verify=True)
        self.backend = data["backend"]
        self.lock = threading.Lock()
        self.detector = cv2.FaceDetectorYN.create(
            str(path.parent / data["detector"]["file"]), "", (640, 640), 0.85, 0.3, 5000
        )
        self.recognizer = (
            cv2.FaceRecognizerSF.create(str(path.parent / data["recognizer"]["file"]), "")
            if self.backend == "sface"
            else None
        )
        if self.backend == "arcface":
            import onnxruntime as ort

            options = ort.SessionOptions()
            options.intra_op_num_threads = 2
            self.onnx = ort.InferenceSession(
                str(path.parent / data["recognizer"]["file"]),
                options,
                providers=["CPUExecutionProvider"],
            )
            shape = self.onnx.get_inputs()[0].shape
            if shape[1:] != [3, 112, 112]:
                raise ProductError("model_shape", "ArcFace requires an NCHW 112×112 RGB model.")

    def detect(self, image: np.ndarray, reference: bool = False) -> list[Face]:
        settings = get_settings()
        height, width = image.shape[:2]
        if min(width, height) < 32:
            raise ProductError("poor_quality", "The photo is too small. Use a clearer reference.")
        with self.lock:
            # YuNet can lose a genuine face at one resize (including after
            # video compression). Union two bounded scales, then suppress
            # duplicate boxes before the one-person reference check.
            rows, scales = [], []
            for edge in (1600, 1280):
                scale = min(1.0, edge / max(width, height))
                if scale in scales:
                    continue
                scales.append(scale)
                sample = (
                    cv2.resize(image, (round(width * scale), round(height * scale)))
                    if scale < 1
                    else image
                )
                self.detector.setInputSize((sample.shape[1], sample.shape[0]))
                _, detected = self.detector.detect(sample)
                if detected is not None:
                    for row in detected:
                        row = row.copy()
                        row[:14] /= scale
                        rows.append(row)
            if rows:
                keep = cv2.dnn.NMSBoxes(
                    [row[:4].tolist() for row in rows],
                    [float(row[-1]) for row in rows],
                    0.0,
                    0.4,
                )
                rows = [rows[int(index)] for index in np.asarray(keep).reshape(-1)]
            if reference and len(rows) != 1:
                code = "no_face" if not rows else "multiple_faces"
                raise ProductError(code, "Use a photo with exactly one clearly visible face.")
            output = []
            for row in rows:
                # Detect on a bounded image, but assess and align the original.
                # A 60-pixel face in a 4K group photo must not be rejected just
                # because detector downscaling made its box smaller than 60px.
                x, y, w, h = row[:4]
                crop = image[
                    max(0, int(y)) : min(height, int(y + h)),
                    max(0, int(x)) : min(width, int(x + w)),
                ]
                quality = (
                    min(w, h) >= settings.min_face_pixels
                    and crop.size > 0
                    and sharpness(crop) >= settings.min_blur_variance
                )
                if not quality:
                    if reference:
                        raise ProductError(
                            "poor_quality", "Use a sharper photo with a larger, well-lit face."
                        )
                    continue
                if self.backend == "sface":
                    aligned = self.recognizer.alignCrop(image, row)
                    vector = self.recognizer.feature(aligned)
                else:
                    # Five landmarks in YuNet order: right eye, left eye, nose, mouth corners.
                    points = row[4:14].reshape(5, 2).astype(np.float32)
                    target = np.array(
                        [
                            [38.2946, 51.6963],
                            [73.5318, 51.5014],
                            [56.0252, 71.7366],
                            [41.5493, 92.3655],
                            [70.7299, 92.2041],
                        ],
                        dtype=np.float32,
                    )
                    # YuNet outputs the person's right eye at image-left, matching ArcFace's template.
                    matrix, _ = cv2.estimateAffinePartial2D(points, target, method=cv2.LMEDS)
                    if matrix is None:
                        continue
                    aligned = cv2.warpAffine(image, matrix, (112, 112))
                    tensor = (aligned[:, :, ::-1].astype(np.float32) - 127.5) / 127.5
                    tensor = np.transpose(tensor, (2, 0, 1))[None]
                    vector = self.onnx.run(None, {self.onnx.get_inputs()[0].name: tensor})[0]
                output.append(
                    Face(
                        padded(vector),
                        [round(float(v)) for v in (x, y, w, h)],
                        float(row[-1]),
                    )
                )
            return output


@lru_cache(maxsize=1)
def _cached_engine(path: str, version: str) -> FaceEngine:
    return FaceEngine(Path(path))


def engine() -> FaceEngine:
    path = get_settings().model_manifest
    _, version = manifest(path)
    return _cached_engine(str(path.resolve()), version)


engine.cache_clear = _cached_engine.cache_clear


def identify(vector, references: dict, threshold: float, margin: float = 0.0):
    scores = sorted(
        (
            (max(float(np.dot(unit(vector), unit(ref))) for ref in refs), participant)
            for participant, refs in references.items()
            if len(refs)
        ),
        reverse=True,
    )
    if not scores or scores[0][0] < threshold:
        return None
    if len(scores) > 1 and scores[0][0] - scores[1][0] < margin:
        return None
    return scores[0][1], min(1.0, max(-1.0, scores[0][0]))
