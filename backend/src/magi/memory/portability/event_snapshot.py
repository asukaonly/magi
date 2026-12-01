"""Private portable containers for logical event state, independent of the live driver."""

from __future__ import annotations

import asyncio
from pathlib import Path

from magi_plugin_sdk.async_cleanup import finish_cleanup

from ...db.runner import run_upgrade_database
from ..l1.storage.snapshots import SqliteEventStateTransfer
from ..l1.storage_snapshot import EventStorageSnapshot


def _create_container(path: Path) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with path.open("xb"):
        pass
    path.chmod(0o600)
    run_upgrade_database("l1", path)


async def materialize_event_snapshot(path: Path, snapshot: EventStorageSnapshot) -> None:
    """Create a fresh private SQLite container; never accept a live database path."""
    await finish_cleanup(asyncio.to_thread(_create_container, path))
    await SqliteEventStateTransfer(str(path)).import_state(snapshot)
