"""In-memory previews for authorized images. Never persist originals or derivatives."""

from __future__ import annotations

import asyncio
from io import BytesIO

from magi_plugin_sdk.objects import ObjectData

from ..core.async_cleanup import finish_cleanup

_MAX_PIXELS = 64_000_000
_FORMATS = {
    "image/jpg": "JPEG", "image/jpeg": "JPEG", "image/png": "PNG",
    "image/webp": "WEBP", "image/gif": "GIF", "image/heif": "HEIF", "image/heic": "HEIF",
}


def _render(image: ObjectData, edge: int) -> ObjectData | None:
    from PIL import Image, ImageOps

    data, media_type = image
    kind = _FORMATS.get(media_type)
    if kind is None:
        return None
    try:
        if kind == "HEIF":
            import pillow_heif

            pillow_heif.register_heif_opener()
        with Image.open(BytesIO(data), formats=[kind]) as original:
            if original.width * original.height > _MAX_PIXELS:
                return None
            # Reduce first so JPEG decoders can subsample before the orientation copy.
            original.thumbnail((edge, edge), Image.Resampling.LANCZOS)
            oriented = ImageOps.exif_transpose(original)
            alpha = "A" in oriented.getbands() or "transparency" in oriented.info
            preview = oriented.convert("RGBA" if alpha else "RGB")
            preview.info.clear()
            output = BytesIO()
            if alpha:
                preview.save(output, "PNG")
                return output.getvalue(), "image/png"
            preview.save(output, "JPEG", quality=85)
            return output.getvalue(), "image/jpeg"
    except (
        Image.DecompressionBombError, ImportError, OSError, ValueError,
        SyntaxError, IndexError, KeyError, TypeError, OverflowError,
    ):
        # A malformed or unsupported preview must never fall back to the original bytes.
        return None


async def thumbnail(image: ObjectData, *, edge: int) -> ObjectData | None:
    """Keep the caller's admission slot until native decoding actually stops."""
    return await finish_cleanup(asyncio.to_thread(_render, image, edge))
