# Model installation and license checklist

No model weights are bundled in this repository or its source ZIP. Inference never silently downloads an InsightFace model pack. The administrator must explicitly install models and acknowledge their applicable licenses.

## ArcFace (supported, operator supplied)

The ArcFace adapter executes a 512-dimensional, NCHW, RGB, 112×112 ONNX model with CPU ONNX Runtime and YuNet five-point alignment. It uses the common `(pixel - 127.5) / 127.5` preprocessing contract. Supply a model whose documented input/output convention matches this adapter, and evaluate it using the calibration procedure below.

InsightFace's [upstream license statement](https://github.com/deepinsight/insightface#license) distinguishes MIT-licensed source code from pretrained models/training data restricted to non-commercial research. A private holiday application is not automatically a licensed research use. We do not supply or automatically download `buffalo_l` or other restricted packs. Obtain the necessary rights from the model owner before configuring your own ArcFace ONNX URL and expected SHA-256.

```sh
cd apps/api
# Set these in the server shell/secret manager; do not commit signed/private URLs.
export ARCFACE_MODEL_URL='<your-licensed-model-https-url>'
export ARCFACE_MODEL_SHA256='<expected-64-character-digest>'
uv run python -m app.cli models --backend arcface --directory ./models --accept-license
```

## SFace + YuNet (explicit alternative, tested with fictional faces)

For a reproducible CPU setup without assuming rights to InsightFace weights, the application also supports OpenCV's SFace recognizer. This is a real recognition backend, not a mock. It changes the recognizer, not the product flow or privacy constraints.

- [SFace directory and model license](https://github.com/opencv/opencv_zoo/tree/48b10fa505aeb51fbd127fc60a5c660040e823b7/models/face_recognition_sface): **Apache 2.0**, explicitly covering all files in that directory.
- [YuNet detector license](https://github.com/opencv/opencv_zoo/blob/48b10fa505aeb51fbd127fc60a5c660040e823b7/models/face_detection_yunet/LICENSE): **MIT**, copyright Shiqi Yu.
- Downloads pin that upstream commit and validate the SHA-256 values recorded in its Git LFS pointers. License files are retained next to downloaded weights.
- SFace emits 128 dimensions. The adapter normalizes then zero-pads to the existing 512-dimensional pgvector schema, preserving exact cosine values. Never compare vectors from different recognizer versions. Model changes require re-enrollment and reindexing.

```sh
cd apps/api
uv run python -m app.cli models --backend sface --directory ./models --accept-license
```

Set `MODEL_MANIFEST` to the generated manifest path. For containers, use `/models/manifest.json`. On Render, `prepare-models` can restore an ephemeral cache at startup only when `MODEL_LICENSE_ACCEPTED=true`; choose `MODEL_BACKEND=sface`, or provide the licensed ArcFace URL/digest. There are no implicit acceptance defaults. Model URLs containing credentials are server secrets and never appear in public errors or logs.

To verify your separately licensed ArcFace weights, run from `apps/api`: `TEST_ARCFACE_MANIFEST=/absolute/private/models/manifest.json uv run pytest -q tests/test_arcface.py`. This test is explicitly skipped until that model is supplied; SFace test results do not validate a different ArcFace model.

## Operator checklist

- [ ] Read the code, detector, recognition-model and training-data terms; they may differ.
- [ ] Confirm the planned biometric use is permitted in your location and by the model owner.
- [ ] Obtain explicit consent from each participant before enrollment or indexing.
- [ ] Keep a record of model provenance, terms, version/digests and any separately obtained license.
- [ ] Do not redistribute restricted weights in the source ZIP or a public container image.
- [ ] Verify preprocessing, dimensions and identity consistency on consented reference images.
- [ ] Calibrate the threshold and identity margin using consented trip samples.
- [ ] Re-enroll and rebuild when the recognizer/version changes; calibrate again for any pipeline change.

## Threshold calibration

In default **direct SFace** mode, an empty `SIMILARITY_THRESHOLD` uses the application's stricter **0.5 cosine cutoff**. The former 0.363 cutoff came from OpenCV's [pair-verification example](https://docs.opencv.org/4.13.0/d0/dd4/tutorial_dnn_face.html); searching thousands of faces exposed a reported false match at 0.4293. The new default rejects that score, but is not trip-calibrated and can also exclude valid appearances. Neither number guarantees recognition accuracy. Direct indexing stores unnamed features independently of this query threshold; changing the threshold does not require reindexing. Existing result/media/ZIP authorization also enforces the current cutoff. No enrollment or review is required.

ArcFace and legacy enrolled mode have **no default threshold** and require an explicit evaluated value. Use held-out consenting examples containing the same person, different people, groups, distant faces, different lighting and video frames. Report false matches and misses separately. The legacy identity margin applies only when selecting among enrolled participants. A numerical score is not a probability or identity proof. Model changes require reindexing; only legacy mode needs re-enrollment.

Run `python -m app.calibrate --help` for a CSV/JSON evaluation procedure. Keep evaluation portraits outside the repository. The synthetic unit/integration fixtures verify functional execution, not accuracy for your eight friends. Tune `MIN_FACE_PIXELS` and `MIN_BLUR_VARIANCE` conservatively when references are rejected; inspect quality rather than blindly lowering recognition thresholds. A 2 fps video sampler can miss appearances shorter than 0.5 seconds.

## RAW decoding dependency

DNG source photographs use [rawpy](https://github.com/letmaik/rawpy) and its bundled LibRaw decoder, rather than a face model. The lockfile pins rawpy 0.26.1. rawpy is MIT licensed; the distributed LibRaw library carries its LGPL 2.1 terms, retained in the installed wheel. Its upstream repository provides the corresponding source and build instructions. These decoder licenses are separate from recognition model acceptance. DNG originals remain unchanged and downloadable; developed whole-image JPEG previews are browser artifacts.
