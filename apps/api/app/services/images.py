import io
import warnings

import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError
from pillow_heif import register_heif_opener

from app.errors import ProductError

register_heif_opener()
Image.MAX_IMAGE_PIXELS = 30_000_000
REFERENCE_LIMIT = 4 * 1024 * 1024


def decode_image(data: bytes, reference: bool = False) -> np.ndarray:
    if reference and len(data) > REFERENCE_LIMIT:
        raise ProductError("image_too_large", "Each reference photo must be 4 MiB or smaller.")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as image:
                if image.format not in {"JPEG", "PNG", "WEBP", "HEIF", "AVIF", "TIFF", "MPO"}:
                    raise ValueError()
                if reference and image.width * image.height > 20_000_000:
                    raise ProductError("image_too_large", "Reference photos must be under 20 MP.")
                image.load()
                rgb = np.asarray(ImageOps.exif_transpose(image).convert("RGB"))
                return np.ascontiguousarray(rgb[:, :, ::-1])
    except (
        UnidentifiedImageError,
        OSError,
        ValueError,
        Image.DecompressionBombWarning,
        Image.DecompressionBombError,
    ):
        raise ProductError(
            "invalid_image", "Use a valid JPEG, PNG, WebP, HEIC, or AVIF photo."
        ) from None


def thumbnail(bgr: np.ndarray) -> bytes:
    image = Image.fromarray(bgr[:, :, ::-1])
    image.thumbnail((720, 720))
    output = io.BytesIO()
    image.save(output, format="JPEG", quality=84)
    return output.getvalue()
