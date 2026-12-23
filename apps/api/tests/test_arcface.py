"""Operator-provided ArcFace weights are never silently downloaded by the test suite."""

import os
from pathlib import Path

import numpy as np
import pytest

from app.services.faces import FaceEngine
from app.services.images import decode_image


@pytest.mark.real_model
@pytest.mark.skipif(
    not os.environ.get("TEST_ARCFACE_MANIFEST"),
    reason="Supply explicitly licensed ArcFace weights and TEST_ARCFACE_MANIFEST.",
)
def test_operator_arcface_actual_inference():
    model = FaceEngine(Path(os.environ["TEST_ARCFACE_MANIFEST"]))
    assert model.backend == "arcface"
    image = decode_image((Path(__file__).parent / "fixtures/synthetic-pair.png").read_bytes())
    faces = model.detect(image)
    assert len(faces) == 2
    assert all(len(face.embedding) == 512 and np.isfinite(face.embedding).all() for face in faces)
    assert all(abs(np.linalg.norm(face.embedding) - 1) < 0.001 for face in faces)
