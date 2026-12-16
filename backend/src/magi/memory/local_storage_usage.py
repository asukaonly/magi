"""Local database and managed-file accounting for the selected memory store."""

import asyncio
from collections.abc import Callable
from pathlib import Path
import stat
from threading import Event
from time import monotonic

from magi_plugin_sdk.async_cleanup import finish_cleanup
from magi_plugin_sdk.fs import path_is_link

from .archives.catalogue import ARCHIVE_NAME
from .sqlite_semantic_inventory import inspect_semantics
from .sqlite_storage_pages import inspect_database_pages
from .storage_usage import StorageBreakdown


class _Inventory:
    """Assign shared files once, giving active and archive databases priority."""

    def __init__(self, interrupted: Callable[[], bool]) -> None:
        self.interrupted = interrupted
        self._claimed: set[tuple[int, int]] = set()

    def _file(self, path: Path, *, database: bool = False) -> int:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or path_is_link(path, path_stat=info):
            raise OSError("Storage file is unavailable")
        identity = (info.st_dev, info.st_ino)
        if identity in self._claimed:
            return 0
        # Managed roots are disjoint. Track only databases and possible aliases.
        if database or info.st_nlink > 1:
            self._claimed.add(identity)
        return info.st_size

    def databases(self, paths: tuple[Path, ...] | None) -> tuple[int | None, list[Path]]:
        if paths is None:
            return None, []
        total = 0
        present = []
        try:
            for database in paths:
                if self.interrupted():
                    return None, []
                for suffix in ("", "-wal", "-shm", "-journal"):
                    try:
                        size = self._file(Path(f"{database}{suffix}"), database=True)
                    except FileNotFoundError:
                        continue
                    if not suffix and size:
                        present.append(database)
                    total += size
        except OSError:
            return None, []
        return total, present

    def archives(self, root: Path | None) -> tuple[int | None, list[Path]]:
        if root is None:
            return None, []
        try:
            if path_is_link(root):
                return None, []
            paths = tuple(path for path in root.iterdir() if ARCHIVE_NAME.fullmatch(path.name))
        except FileNotFoundError:
            return (0, []) if root.parent.is_dir() else (None, [])
        except OSError:
            return None, []
        return self.databases(paths)

    def directories(self, roots: tuple[Path, ...]) -> int | None:
        if not roots:
            return None
        total = 0
        pending = list(roots)
        try:
            while pending:
                root = pending.pop()
                if path_is_link(root):
                    return None
                try:
                    for path in root.iterdir():
                        if self.interrupted() or path_is_link(path):
                            return None
                        if path.is_dir():
                            pending.append(path)
                        else:
                            total += self._file(path)
                except FileNotFoundError:
                    if root in roots and not root.exists():
                        continue
                    return None
        except OSError:
            return None
        return total


class LocalMemoryStorageUsage:
    def __init__(
        self, database_paths: tuple[Path, ...] | None, *, archive: Path | None = None,
        resources: tuple[Path, ...] = (), models: tuple[Path, ...] = (), backups: tuple[Path, ...] = (),
        events: Path | None = None, dimension: Callable[[], int | None] | None = None,
    ) -> None:
        self._paths = database_paths
        self._archive = archive
        self._resources = resources
        self._models = models
        self._backups = backups
        self._events = events
        self._dimension = dimension
        self._inspection = asyncio.Lock()

    async def measure_bytes(self) -> int | None:
        size, _ = await asyncio.to_thread(_Inventory(lambda: False).databases, self._paths)
        return size

    async def breakdown(self, *, inspect_pages: bool) -> StorageBreakdown:
        """Yield the shared memory guard only after the local reader has stopped."""
        stop = Event()
        async with self._inspection:
            task = asyncio.create_task(asyncio.to_thread(self._breakdown, inspect_pages, stop))
            try:
                return await asyncio.shield(task)
            except asyncio.CancelledError:
                stop.set()
                await finish_cleanup(task)
                raise

    def _breakdown(self, inspect_pages: bool, stop: Event) -> StorageBreakdown:
        # Leave headroom under the gateway read budget. Deep scans may be large.
        deadline = monotonic() + 18
        inventory = _Inventory(lambda: stop.is_set() or monotonic() >= deadline)
        active, active_files = inventory.databases(self._paths)
        archives, archive_files = inventory.archives(self._archive)
        resources = inventory.directories(self._resources)
        models = inventory.directories(self._models)
        backups = inventory.directories(self._backups)
        semantic = None
        if inspect_pages and self._events is not None and not inventory.interrupted():
            # Reserve most of the remaining budget for the page inspection.
            until = monotonic() + 6
            semantic = inspect_semantics(
                self._events if self._events in active_files else None,
                self._archive if archives is not None else None, archive_files,
                self._dimension() if self._dimension else None,
                lambda: inventory.interrupted() or monotonic() >= until,
            )
        return StorageBreakdown(
            active=active, archives=archives, resources=resources, models=models, backups=backups,
            semantic=semantic,
            active_pages=inspect_database_pages(active_files, inventory.interrupted)
            if inspect_pages and active is not None else None,
            archive_pages=inspect_database_pages(archive_files, inventory.interrupted)
            if inspect_pages and archives is not None else None,
        )
