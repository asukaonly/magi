"""Provider-neutral projections for image-bearing model messages."""

from __future__ import annotations

from typing import Any

IMAGE_BLOCK_TYPES = frozenset({"image", "image_url", "input_image"})


def with_image_references(message: dict[str, Any]) -> dict[str, Any]:
    """Keep references and surrounding text without carrying pixels across turns."""
    normalized = dict(message)
    content = message.get("content")
    if not isinstance(content, list):
        return normalized
    blocks: list[Any] = []
    for block in content:
        if not isinstance(block, dict) or str(block.get("type") or "").strip() not in IMAGE_BLOCK_TYPES:
            blocks.append(dict(block) if isinstance(block, dict) else block)
            continue
        attachment_id = str(block.get("attachment_id") or "").strip()
        original_name = str(block.get("original_name") or "").strip()
        mime_type = str(block.get("mime_type") or "image/png").strip() or "image/png"
        details = ["[Attached image reference]"]
        if attachment_id:
            details.append(f"attachment_id={attachment_id}")
        if original_name:
            details.append(f"name={original_name}")
        details.append(f"mime_type={mime_type}")
        blocks.append({"type": "text", "text": " ".join(details)})
    normalized["content"] = blocks
    return normalized
