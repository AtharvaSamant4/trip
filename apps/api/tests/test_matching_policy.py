from types import SimpleNamespace

import numpy as np

from app.config import get_settings
from app.services import faces


def test_direct_sface_default_excludes_reported_false_match(monkeypatch):
    monkeypatch.setattr(get_settings(), "recognition_mode", "direct")
    monkeypatch.setattr(get_settings(), "similarity_threshold", None)
    monkeypatch.setattr(faces, "manifest", lambda *a: ({"backend": "sface"}, "version"))
    assert 0.4293 < faces.search_threshold() == 0.5
    monkeypatch.setattr(get_settings(), "similarity_threshold", 0.6)
    assert faces.search_threshold() == 0.6


def test_large_photo_quality_and_alignment_use_original_pixels(monkeypatch):
    # A detector box shrinks below 60px at 1600px, although the original face
    # is 80px. Downsampling must not discard it or degrade its aligned input.
    import threading

    model = faces.FaceEngine.__new__(faces.FaceEngine)
    model.backend, model.lock = "sface", threading.Lock()
    row = np.array(
        [100, 100, 40, 40, 110, 110, 130, 110, 120, 120, 110, 130, 130, 130, 1], dtype=np.float32
    )
    aligned = []
    detector_size = [1600]

    def detect(_):
        scaled = row.copy()
        scaled[:14] *= detector_size[0] / 1600
        return None, np.array([scaled])

    model.detector = SimpleNamespace(
        setInputSize=lambda size: detector_size.__setitem__(0, size[0]), detect=detect
    )
    model.recognizer = SimpleNamespace(
        alignCrop=lambda image, box: aligned.append((image.shape, box.copy())),
        feature=lambda _: np.ones(128, dtype=np.float32),
    )
    monkeypatch.setattr(get_settings(), "min_face_pixels", 60)
    monkeypatch.setattr(get_settings(), "min_blur_variance", 30)
    image = np.random.default_rng(0).integers(0, 256, (2000, 3200, 3), dtype=np.uint8)
    result = model.detect(image)
    assert len(result) == 1 and result[0].box == [200, 200, 80, 80]
    assert aligned[0][0] == image.shape
    np.testing.assert_allclose(aligned[0][1][:14], row[:14] * 2)
