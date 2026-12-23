"""Source MIME normalization shared by public and authenticated discovery."""

from pathlib import PurePosixPath


def media_mime(name: str, mime: str) -> str:
    # Google's public download endpoint and Python mimetypes can both classify
    # DNG photographs as generic binary, silently excluding them from discovery.
    if PurePosixPath(name).suffix.lower() == ".dng" and (
        mime == "application/octet-stream" or mime.startswith("image/")
    ):
        return "image/x-adobe-dng"
    return mime
