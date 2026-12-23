import hashlib
import json

from app.services.faces import manifest


def test_model_identity_is_portable_and_tracks_weights(tmp_path):
    (tmp_path / "detector.onnx").write_bytes(b"fictional detector bytes")
    (tmp_path / "recognizer.onnx").write_bytes(b"fictional recognizer bytes")
    data = {
        "backend": "sface",
        "license_acknowledged": True,
        **{
            name: {
                "file": filename,
                "sha256": hashlib.sha256((tmp_path / filename).read_bytes()).hexdigest(),
            }
            for name, filename in [("detector", "detector.onnx"), ("recognizer", "recognizer.onnx")]
        },
    }
    path = tmp_path / "manifest.json"
    path.write_bytes(json.dumps(data, indent=2).replace("\n", "\r\n").encode())
    _, windows = manifest(path, verify=True)
    path.write_text(json.dumps(data, sort_keys=True, separators=(",", ":")))
    _, linux = manifest(path, verify=True)
    assert windows == linux
    data["recognizer"]["sha256"] = hashlib.sha256(b"changed weights").hexdigest()
    (tmp_path / "recognizer.onnx").write_bytes(b"changed weights")
    path.write_text(json.dumps(data))
    assert manifest(path, verify=True)[1] != windows
