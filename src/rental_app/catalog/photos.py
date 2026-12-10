"""Normalize bounded local demo photo content without retaining metadata."""

from io import BytesIO

from PIL import Image, ImageOps, UnidentifiedImageError

SOURCE_LIMIT = 5 * 1024 * 1024
OUTPUT_LIMIT = 3 * 1024 * 1024
FORMAT_BY_TYPE = {"image/jpeg": "JPEG", "image/png": "PNG", "image/webp": "WEBP"}
PIXEL_LIMIT = 20_000_000
DIMENSION_LIMIT = 1920


class InvalidPhotoError(Exception):
    """The input is not a suitable still picture."""


class PhotoFormatError(Exception):
    """The image format does not match the declared content type."""


def normalize(data: bytes, content_type: str) -> tuple[bytes, int, int]:
    try:
        with Image.open(BytesIO(data), formats=list(FORMAT_BY_TYPE.values())) as source:
            if source.format != FORMAT_BY_TYPE[content_type]:
                raise PhotoFormatError
            if source.width * source.height > PIXEL_LIMIT or getattr(source, "is_animated", False):
                raise InvalidPhotoError
            oriented = ImageOps.exif_transpose(source)
            oriented.thumbnail((DIMENSION_LIMIT, DIMENSION_LIMIT))
            cleaned = Image.new("RGB", oriented.size)
            cleaned.paste(oriented.convert("RGB"))
            output = BytesIO()
            cleaned.save(output, "JPEG", quality=86, optimize=True)
            encoded = output.getvalue()
            if len(encoded) > OUTPUT_LIMIT:
                raise InvalidPhotoError
            return encoded, cleaned.width, cleaned.height
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        raise InvalidPhotoError from None
