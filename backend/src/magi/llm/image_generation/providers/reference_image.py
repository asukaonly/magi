"""Inline reference images for native image-generation endpoints."""

from __future__ import annotations

import base64
from io import BytesIO

from PIL import Image
from magi_plugin_sdk.image_generation.errors import ImageGenInvalidParameterError


def encode_reference_image(image: bytes) -> tuple[str, str]:
    """Identify supported image bytes locally before embedding them in a provider request."""
    try:
        with Image.open(BytesIO(image)) as reference:
            mime = Image.MIME.get(reference.format or "")
            if mime not in {"image/png", "image/jpeg", "image/webp", "image/heif", "image/heic"}:
                raise ValueError("Unsupported reference image format.")
    except (Image.DecompressionBombError, ValueError, OSError) as exc:
        raise ImageGenInvalidParameterError("Unsupported reference image.", field="reference_images") from exc
    return mime, base64.b64encode(image).decode("ascii")
