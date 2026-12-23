"""Thumbnails of attached images: derived, content-addressed, cached - and never a replacement of the original.

The original keeps its bytes and its SHA-256 (evidence). A thumbnail is made from it on first request, named after the
original's hash and the size, and served from the cache afterwards; deleting the cache directory only costs the
recalculation. Metadata (EXIF, GPS, ICC, comments) is not copied into a thumbnail, but the camera orientation is
applied, so a photo taken upright shows upright. SVG is never rendered. Pixel count is checked from the header before
anything is decoded, so a decompression bomb costs nothing.

Decoding is the one expensive step, so it is bounded: at most two images are decoded at the same time in the process
(a third request waits a few seconds, then gets 503 and may try again), the reader is restricted to the four accepted
formats, a JPEG is scaled down while it is read, other formats have a lower pixel cap than JPEG because they cannot be
decoded in reduced form, and the orientation is applied to the small image, never to a full-size copy.
"""

from __future__ import annotations

import os
import tempfile
import threading
import warnings
from pathlib import Path

from almlight.core.config import get_settings
from almlight.core.errors import DomainError, NotFound
from almlight.modules.images.service import FORMATS, TooLarge, UnsupportedMedia
from almlight.modules.items import storage

SIZES = (128, 256, 512)
DEFAULT_SIZE = 256
MAX_PIXELS = 64_000_000  # JPEG: 64 megapixels, any current phone camera; the decoder scales it down while reading
MAX_PIXELS_OTHER = 32_000_000  # PNG, GIF, WebP: decoded in full (up to 4 bytes a pixel), so a lower cap
QUALITY = 80
CONCURRENT_DECODES = 2
WAIT_SECONDS = 5.0
_SLOTS = threading.BoundedSemaphore(CONCURRENT_DECODES)
# the camera orientation (EXIF tag 0x0112) as the transposition that makes the picture upright
_ORIENTATION = {2: "FLIP_LEFT_RIGHT", 3: "ROTATE_180", 4: "FLIP_TOP_BOTTOM", 5: "TRANSPOSE", 6: "ROTATE_270",
                7: "TRANSVERSE", 8: "ROTATE_90"}


class Busy(DomainError):
    status_code = 503
    code = "busy"


def cache_path(sha256: str, size: int) -> Path:
    if not storage.valid_sha256(sha256):
        raise NotFound("File not found")
    return get_settings().data_dir / "thumbnails" / str(size) / sha256[:2] / f"{sha256}.jpg"


def thumbnail(sha256: str, size: int) -> Path:
    """The cached thumbnail of the stored file ``sha256`` (longest edge ``size``), made when missing.

    Raises ``UnsupportedMedia`` (415) when the file is not a PNG, JPEG, GIF or WebP image, ``TooLarge`` (413) when it
    has more pixels than allowed (``MAX_PIXELS`` for JPEG, ``MAX_PIXELS_OTHER`` for the rest) and ``Busy`` (503) when
    two other images are being decoded and none finishes within ``WAIT_SECONDS``."""
    target = cache_path(sha256, size)
    if target.exists():
        return target
    if not _SLOTS.acquire(timeout=WAIT_SECONDS):
        raise Busy("Thumbnails are being made for other requests; try again in a moment",
                   headers={"Retry-After": "5"})
    try:
        if target.exists():  # another request made it while this one waited
            return target
        flat = _decode(storage.blob_path(sha256), size)
    finally:
        _SLOTS.release()
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".thumb-", suffix=".jpg")
    try:
        with os.fdopen(fd, "wb") as out:
            flat.save(out, "JPEG", quality=QUALITY, optimize=True)  # no exif=, no icc_profile=: nothing is carried over
        os.replace(tmp, target)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    return target


def _decode(source: Path, size: int):  # noqa: ANN202 - a PIL image; Pillow is imported lazily
    from PIL import Image, UnidentifiedImageError

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)
            with Image.open(source, formats=list(FORMATS)) as im:  # only the four accepted readers are tried
                limit = MAX_PIXELS if im.format == "JPEG" else MAX_PIXELS_OTHER
                pixels = im.width * im.height
                if pixels > limit:
                    raise TooLarge(f"The image has too many pixels for a thumbnail ({pixels // 1_000_000} megapixels, "
                                   f"at most {limit // 1_000_000})")
                orientation = im.getexif().get(0x0112)
                if im.format == "JPEG":
                    im.draft("RGB", (size * 2, size * 2))  # the decoder scales down while reading: fast, little memory
                im.thumbnail((size, size), Image.Resampling.LANCZOS)  # reduce first, in place: no full-size copy
                small = im
                if orientation in _ORIENTATION:  # on the small image, so the rotation costs nothing
                    small = im.transpose(getattr(Image.Transpose, _ORIENTATION[orientation]))
                if small.mode in ("RGBA", "LA", "PA") or "transparency" in small.info or small.mode == "P":
                    rgba = small.convert("RGBA")
                    flat = Image.new("RGB", rgba.size, (255, 255, 255))
                    flat.paste(rgba, mask=rgba.getchannel("A"))
                else:
                    flat = small.convert("RGB")
    except Image.DecompressionBombError:
        raise TooLarge("The image has too many pixels for a thumbnail") from None
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError):
        raise UnsupportedMedia("Not a readable image (PNG, JPEG, GIF or WebP)") from None
    return flat
