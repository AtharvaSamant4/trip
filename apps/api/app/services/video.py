import json
import subprocess
import threading
from pathlib import Path

import numpy as np

from app.config import get_settings
from app.errors import ProductError

# Downloaded media must be self-contained. Reject playlists and network/file
# indirection before a decoder can fetch URLs or open unrelated local files.
LOCAL_INPUT = [
    "-protocol_whitelist",
    "file,pipe",
    "-format_whitelist",
    "mov,matroska,webm,avi,mpeg,mpegts,ogg,asf,flv",
]


def probe(path: Path) -> dict:
    try:
        result = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                *LOCAL_INPUT,
                "-show_streams",
                "-show_format",
                "-of",
                "json",
                str(path),
            ],
            capture_output=True,
            timeout=45,
            check=True,
        )
        data = json.loads(result.stdout)
        video = next(s for s in data["streams"] if s.get("codec_type") == "video")
        width, height = int(video["width"]), int(video["height"])
        rotation = float(video.get("tags", {}).get("rotate", 0))
        for side in video.get("side_data_list", []):
            if "rotation" in side:
                rotation = float(side["rotation"])
        if round(abs(rotation)) % 180 == 90:
            width, height = height, width
        return {
            "width": width,
            "height": height,
            "duration": float(data["format"].get("duration", video.get("duration", 0))),
            "codec": video.get("codec_name"),
            "pixel_format": video.get("pix_fmt"),
            "audio_codecs": [
                s.get("codec_name") for s in data["streams"] if s.get("codec_type") == "audio"
            ],
            "format": data["format"].get("format_name", ""),
        }
    except (subprocess.SubprocessError, OSError, ValueError, KeyError, StopIteration):
        raise ProductError("video_decode", "The video could not be decoded by FFmpeg.") from None


def needs_playback(info: dict, mime_type: str) -> bool:
    # H.264 alone is insufficient: 10-bit/4:4:4 video and unsupported audio can
    # still fail in phone browsers. Preserve the original and make a safe copy.
    return (
        mime_type != "video/mp4"
        or info.get("codec") != "h264"
        or info.get("pixel_format") != "yuv420p"
        or any(codec != "aac" for codec in info.get("audio_codecs", []))
    )


def frames(path: Path, info: dict, check=lambda: None):
    settings = get_settings()
    if not 0 < info["duration"] <= settings.max_video_seconds:
        raise ProductError(
            "video_duration", "The video exceeds the configured duration limit or has no duration."
        )
    # Preserve ordinary 4K source detail for original-pixel quality/alignment.
    # FaceEngine bounds detector input separately. The former 1280px resize
    # discarded small group faces before the recognizer ever saw them.
    scale = min(1, 4096 / max(info["width"], info["height"]))
    width, height = max(2, int(info["width"] * scale)), max(2, int(info["height"] * scale))
    args = [
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-threads",
        "2",
        *LOCAL_INPUT,
        "-i",
        str(path),
        "-an",
        "-vf",
        f"fps={settings.video_fps},scale={width}:{height}",
        "-pix_fmt",
        "bgr24",
        "-threads",
        "1",
        "-f",
        "rawvideo",
        "pipe:1",
    ]
    try:
        process = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except OSError:
        raise ProductError("ffmpeg_missing", "Install FFmpeg on the worker.") from None
    timer = threading.Timer(settings.video_timeout_seconds, process.kill)
    timer.start()
    frame_size = width * height * 3
    index = 0
    try:
        while True:
            check()
            data = bytearray()
            while len(data) < frame_size:
                chunk = process.stdout.read(frame_size - len(data))
                if not chunk:
                    break
                data.extend(chunk)
            if not data:
                break
            if len(data) != frame_size:
                raise ProductError("video_truncated", "The video stream ended unexpectedly.", True)
            # FFmpeg's fps filter samples the normalized presentation timeline, including VFR input.
            timestamp = round(index * 1000 / settings.video_fps)
            image = np.frombuffer(data, np.uint8).reshape(height, width, 3).copy()
            yield index, timestamp, image
            index += 1
        if process.wait(timeout=10) != 0:
            raise ProductError("video_decode", "FFmpeg could not finish decoding the video.")
    finally:
        timer.cancel()
        if process.poll() is None:
            process.kill()
        process.wait()
        process.stdout.close()


def transcode(
    source: Path, destination: Path, start: float | None = None, end: float | None = None
):
    args = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-threads", "2"]
    if start is not None:
        args += ["-ss", str(start)]
    args += [*LOCAL_INPUT, "-i", str(source)]
    if start is not None and end is not None:
        args += ["-t", str(end - start)]
    args += [
        "-map",
        "0:v:0",
        "-map",
        "0:a:0?",
        "-vf",
        "scale='trunc(min(1280,iw)/2)*2':-2",
        "-c:v",
        "libx264",
        "-threads",
        "2",
        "-preset",
        "fast",
        "-crf",
        "25",
        "-c:a",
        "aac",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        str(destination),
    ]
    try:
        subprocess.run(
            args,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=get_settings().video_timeout_seconds,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        raise ProductError(
            "video_encode", "The compatible video or clip could not be generated."
        ) from None


def intervals(timestamps: list[int], duration_ms: int) -> list[tuple[int, int]]:
    if not timestamps:
        return []
    step = round(1000 / get_settings().video_fps)
    gap = get_settings().appearance_gap_seconds * 1000
    result = []
    start = previous = timestamps[0]
    for timestamp in sorted(set(timestamps))[1:]:
        if timestamp - previous > gap:
            result.append((start, min(duration_ms, previous + step)))
            start = timestamp
        previous = timestamp
    result.append((start, min(duration_ms, previous + step)))
    return result
