"""Canonical image reference and upload format contract."""

import re

# Content-Type → file extension. The keys are what we accept on upload;
# anything else gets a 415 at the route layer.
ACCEPTED_CONTENT_TYPES: dict[str, str] = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/gif": "gif",
    "image/webp": "webp",
}

# Content types we explicitly recognize but don't yet support — produces
# a clearer error message than a generic "not allowed".
KNOWN_UNSUPPORTED_CONTENT_TYPES: dict[str, str] = {
    "image/heic": "HEIC 暂不支持，请先转换为 JPG 或 PNG。",
    "image/heif": "HEIF 暂不支持，请先转换为 JPG 或 PNG。",
}

# Reverse map for content-type lookup on serve.
EXT_TO_CONTENT_TYPE: dict[str, str] = {
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "gif": "image/gif",
    "webp": "image/webp",
}

ASSET_SCHEME = "manual-entry-asset"
MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB

_CANONICAL_EXTENSIONS = frozenset(ACCEPTED_CONTENT_TYPES.values())
_ASSET_REF_PATTERN = re.compile(
    rf"{re.escape(ASSET_SCHEME)}://"
    rf"(?P<digest>[0-9a-f]{{64}})\."
    rf"(?P<ext>{'|'.join(sorted(_CANONICAL_EXTENSIONS))})\Z"
)


def parse_asset_ref(asset_ref: object) -> tuple[str, str] | None:
    """Check a canonical attachment reference without resolving its bytes."""
    match = _ASSET_REF_PATTERN.fullmatch(asset_ref) if isinstance(asset_ref, str) else None
    if match is None:
        return None
    return match.group("digest"), match.group("ext")
