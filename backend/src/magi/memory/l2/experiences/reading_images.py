"""Reader-only image locators for exact, authorized experience members."""

from __future__ import annotations

from typing import Any

from ....events.source_presentation import source_photo
from ...manual_entries.store import current_attachment_refs

Row = dict[str, Any]


async def member_images(db_path: str, originals: dict[str, Row]) -> dict[str, list[Row]]:
    """Check source bindings and manual projection ownership without loading image bytes."""
    images: dict[str, list[Row]] = {}
    notes: dict[tuple[str, str], Row] = {}
    for event_id, event in originals.items():
        if event["correction_status"] != "uncorrected":
            continue
        if event["source"] == "manual_entry":
            metadata = event.get("metadata_json") or event.get("metadata") or {}
            note = metadata.get("manual_entry")
            if (
                isinstance(note, dict)
                and isinstance(note.get("attachments"), list)
                and note["attachments"]
            ):
                entry_id = note.get("entry_id")
                if isinstance(entry_id, str) and entry_id:
                    notes[entry_id, event_id] = note
            continue
        image = source_photo(event)
        if not image or image.event_id != event_id:
            continue
        images[event_id] = [
            {
                "event_id": event_id,
                "asset_ref": image.asset_ref,
                "timestamp": image.occurred_at,
                "source": image.source_type,
                "connection_id": image.connection_id,
                **({"location": image.location} if image.location else {}),
            }
        ]

    owners = await current_attachment_refs(db_path, [entry for entry, _ in notes])
    for (entry_id, event_id), note in notes.items():
        owned = owners.get((entry_id, event_id))
        if not owned:
            continue
        location = note.get("location_label")
        images[event_id] = [
            {
                "event_id": event_id,
                "asset_ref": ref,
                "timestamp": originals[event_id]["timestamp"],
                "source": "manual_entry",
                **({"location": location} if isinstance(location, str) and location else {}),
            }
            for ref in note["attachments"]
            if isinstance(ref, str) and ref in owned
        ]
    return images


def image_candidates(images: dict[str, list[Row]], refs: list[str]) -> list[Row]:
    """Prefer authored images, then occurrence order, keeping attachment order within a note."""
    ordered = sorted(
        (item for ref in refs for item in images.get(ref, ())),
        key=lambda item: (item["source"] != "manual_entry", item["timestamp"], item["event_id"]),
    )
    unique: dict[str, Row] = {}
    for item in ordered:
        unique.setdefault(item["asset_ref"], item)
    return list(unique.values())
