import os
import subprocess
from pathlib import Path

import numpy as np
import pytest

from app.errors import ProductError
from app.services.faces import FaceEngine, identify
from app.services.images import decode_image
from app.services.video import frames, needs_playback, probe, transcode

MODEL = os.environ.get("TEST_MODEL_MANIFEST")
pytestmark = [
    pytest.mark.real_model,
    pytest.mark.skipif(
        not MODEL, reason="Set TEST_MODEL_MANIFEST after explicitly installing licensed models."
    ),
]
FIXTURE = Path(__file__).parent / "fixtures" / "synthetic-pair.png"


@pytest.fixture(scope="module")
def model():
    return FaceEngine(Path(MODEL))


def test_actual_face_detection_multiple_people_and_matching(model):
    image = decode_image(FIXTURE.read_bytes())
    faces = model.detect(image)
    assert len(faces) == 2
    assert all(len(face.embedding) == 512 for face in faces)
    assert np.dot(faces[0].embedding, faces[1].embedding) < 0.5
    with pytest.raises(ProductError, match="exactly one"):
        model.detect(image, reference=True)
    for index, face in enumerate(faces):
        x, y, w, h = face.box
        # Synthetic reference preparation, not an original media result crop.
        reference = image[
            max(0, y - h // 4) : min(image.shape[0], y + h + h // 4),
            max(0, x - w // 4) : min(image.shape[1], x + w + w // 4),
        ]
        detected = model.detect(reference, reference=True)[0]
        match = identify(
            detected.embedding, {str(i): [f.embedding] for i, f in enumerate(faces)}, 0.5, 0.05
        )
        assert match and match[0] == str(index)


def test_real_no_face_and_quality_errors(model, monkeypatch):
    with pytest.raises(ProductError) as error:
        model.detect(np.zeros((512, 512, 3), dtype=np.uint8), reference=True)
    assert error.value.code == "no_face"
    from app.config import get_settings

    monkeypatch.setenv("MIN_FACE_PIXELS", "10000")
    get_settings.cache_clear()
    try:
        image = decode_image(FIXTURE.read_bytes())
        with pytest.raises(ProductError) as error:
            model.detect(image[:, : image.shape[1] // 2], reference=True)
        assert error.value.code == "poor_quality"
    finally:
        get_settings.cache_clear()


def test_actual_ffmpeg_sampling_timestamps_and_clip(model, tmp_path):
    video = tmp_path / "fixture.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-y",
            "-v",
            "error",
            "-loop",
            "1",
            "-framerate",
            "4",
            "-i",
            str(FIXTURE),
            "-t",
            "2",
            "-c:v",
            "libx264",
            "-threads",
            "2",
            "-pix_fmt",
            "yuv420p",
            str(video),
        ],
        check=True,
        timeout=60,
    )
    info = probe(video)
    assert not needs_playback(info, "video/mp4")
    assert needs_playback(info, "video/quicktime")
    assert needs_playback({**info, "pixel_format": "yuv444p"}, "video/mp4")
    assert needs_playback({**info, "audio_codecs": ["pcm_s16le"]}, "video/mp4")
    samples = list(frames(video, info))
    assert [timestamp for _, timestamp, _ in samples] == [0, 500, 1000, 1500]
    assert len(model.detect(samples[0][2])) == 2
    clip = tmp_path / "clip.mp4"
    transcode(video, clip, 0.25, 1.5)
    assert 1.0 <= probe(clip)["duration"] <= 1.6
    assert not needs_playback(probe(clip), "video/mp4")


def test_large_video_keeps_source_detail_for_face_alignment(model, tmp_path):
    video = tmp_path / "large.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-y",
            "-v",
            "error",
            "-loop",
            "1",
            "-i",
            str(FIXTURE),
            "-vf",
            "scale=3200:-2",
            "-t",
            "0.5",
            "-c:v",
            "libx264",
            "-threads",
            "2",
            "-pix_fmt",
            "yuv420p",
            str(video),
        ],
        check=True,
        timeout=90,
    )
    info = probe(video)
    samples = frames(video, info)
    try:
        _, _, image = next(samples)
        assert image.shape[:2] == (info["height"], info["width"])
        assert image.shape[1] == 3200
        assert len(model.detect(image)) == 2
    finally:
        samples.close()
