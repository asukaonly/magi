"""Read normalized recall hints from a stored L1 event."""

from __future__ import annotations

import json
from typing import Any


def recall_profile(event: dict[str, Any]) -> dict[str, Any]:
    """Corrected observations must not contribute their original grouping hints."""
    if event.get("correction_status", "uncorrected") != "uncorrected":
        return {}
    metadata = event.get("metadata_json")
    if isinstance(metadata, str):
        try:
            metadata = json.loads(metadata)
        except ValueError:
            return {}
    projection = metadata.get("projection") if isinstance(metadata, dict) else None
    recall = projection.get("recall") if isinstance(projection, dict) else None
    return recall if isinstance(recall, dict) else {}
