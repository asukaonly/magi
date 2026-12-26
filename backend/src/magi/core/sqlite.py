"""Shared SQLite connection helpers and transaction utilities."""

from __future__ import annotations

import asyncio
from contextlib import AsyncExitStack, asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from pathlib import Path
import sqlite3
import time
from threading import RLock
from typing import AsyncIterator, Iterator

import aiosqlite

from .async_cleanup import finish_cleanup
from .operation_timing import measure
from .read_session import session_readers


@dataclass(frozen=True, slots=True)
class SqliteProfile:
    """Connection policy for one SQLite workload."""

    journal_mode: str | None = "WAL"
    synchronous: str = "NORMAL"
    busy_timeout_ms: int = 30_000
    foreign_keys: bool = True


DEFAULT_SQLITE_PROFILE = SqliteProfile()
SQLITE_PROFILES: dict[str, SqliteProfile] = {
    "default": DEFAULT_SQLITE_PROFILE,
    "hot_write": DEFAULT_SQLITE_PROFILE,
    "mixed": DEFAULT_SQLITE_PROFILE,
    "readonly": SqliteProfile(journal_mode=None),
}

_JOURNAL_MODE_MAX_ATTEMPTS = 6
_JOURNAL_MODE_RETRY_BASE_SECONDS = 0.01
_JOURNAL_MODE_RETRY_BUDGET_SECONDS = 1.0
_JOURNAL_MODE_BUSY_TIMEOUT_MS = 250
_require_read_only = ContextVar("sqlite_require_read_only", default=False)


@contextmanager
def sqlite_read_only_scope() -> Iterator[None]:
    """Require existing, read-only files for every shared SQLite open in this operation."""
    token = _require_read_only.set(True)
    try:
        yield
    finally:
        _require_read_only.reset(token)


def get_sqlite_profile(profile: str | SqliteProfile = "default") -> SqliteProfile:
    """Resolve a named SQLite profile."""
    if isinstance(profile, SqliteProfile):
        return profile
    try:
        return SQLITE_PROFILES[profile]
    except KeyError as exc:
        raise ValueError(f"Unknown SQLite profile: {profile}") from exc


@dataclass(frozen=True, slots=True)
class _WalFileStamp:
    identity: tuple[int, int]
    mtime_ns: int
    ctime_ns: int
    size: int


_wal_lock = RLock()
_wal_files: dict[Path, _WalFileStamp] = {}


def invalidate_sqlite_wal_cache(db_path: str | Path | None = None) -> None:
    with _wal_lock:
        if db_path is None:
            _wal_files.clear()
        else:
            _wal_files.pop(Path(db_path).expanduser().resolve(), None)


def _wal_file_stamp(path: Path) -> _WalFileStamp | None:
    try:
        stat = path.stat()
        return _WalFileStamp((stat.st_dev, stat.st_ino), stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size)
    except OSError:
        return None


def _has_wal_header(path: Path) -> bool:
    # SQLite stores the file write/read format versions at offsets 18 and 19.
    try:
        with path.open("rb") as stream:
            header = stream.read(20)
        return header.startswith(b"SQLite format 3\x00") and header[18:20] == b"\x02\x02"
    except OSError:
        return False


def _remember_wal(path: Path, opened: _WalFileStamp | None) -> None:
    stamp = _wal_file_stamp(path)
    if opened and stamp and opened.identity == stamp.identity and _has_wal_header(path):
        with _wal_lock:
            if len(_wal_files) >= 1024:
                _wal_files.pop(next(iter(_wal_files)))
            _wal_files[path] = stamp


def _wal_profile(
    path: Path, profile: SqliteProfile
) -> tuple[SqliteProfile, _WalFileStamp | None]:
    stamp = _wal_file_stamp(path)
    with _wal_lock:
        previous = _wal_files.get(path)
    if previous and stamp and previous.identity == stamp.identity:
        # An external client can switch an existing inode back to DELETE mode.
        if previous == stamp or _has_wal_header(path):
            with _wal_lock:
                _wal_files[path] = stamp
            return replace(profile, journal_mode=None), None
    return profile, stamp


def _is_sqlite_lock_error(exc: sqlite3.OperationalError) -> bool:
    message = str(exc).lower()
    return "locked" in message or "busy" in message


def _journal_mode_retry_delay(attempt: int) -> float:
    return _JOURNAL_MODE_RETRY_BASE_SECONDS * float(2**attempt)


async def _configure_async_journal_mode(
    db: aiosqlite.Connection,
    journal_mode: str,
) -> None:
    retry_deadline = time.monotonic() + _JOURNAL_MODE_RETRY_BUDGET_SECONDS
    for attempt in range(_JOURNAL_MODE_MAX_ATTEMPTS):
        try:
            await db.execute(f"PRAGMA journal_mode={journal_mode}")
            return
        except sqlite3.OperationalError as exc:
            if not _is_sqlite_lock_error(exc) or attempt == _JOURNAL_MODE_MAX_ATTEMPTS - 1:
                raise
            delay = _journal_mode_retry_delay(attempt)
            if time.monotonic() + delay >= retry_deadline:
                raise
            await measure("sqlite_busy_retry", asyncio.sleep(delay))


def _configure_sync_journal_mode(
    cursor: sqlite3.Cursor,
    journal_mode: str,
) -> None:
    retry_deadline = time.monotonic() + _JOURNAL_MODE_RETRY_BUDGET_SECONDS
    for attempt in range(_JOURNAL_MODE_MAX_ATTEMPTS):
        try:
            cursor.execute(f"PRAGMA journal_mode={journal_mode}")
            return
        except sqlite3.OperationalError as exc:
            if not _is_sqlite_lock_error(exc) or attempt == _JOURNAL_MODE_MAX_ATTEMPTS - 1:
                raise
            delay = _journal_mode_retry_delay(attempt)
            if time.monotonic() + delay >= retry_deadline:
                raise
            time.sleep(delay)


async def configure_aiosqlite(
    db: aiosqlite.Connection,
    *,
    profile: str | SqliteProfile = "default",
    use_row_factory: bool = True,
) -> aiosqlite.Connection:
    """Apply the shared SQLite policy to an async connection."""
    resolved = get_sqlite_profile(profile)
    if use_row_factory:
        db.row_factory = aiosqlite.Row
    if resolved.journal_mode is not None:
        configuration_timeout_ms = min(
            max(0, int(resolved.busy_timeout_ms)),
            _JOURNAL_MODE_BUSY_TIMEOUT_MS,
        )
        await db.execute(f"PRAGMA busy_timeout = {configuration_timeout_ms}")
        await _configure_async_journal_mode(db, resolved.journal_mode)
    await db.execute(f"PRAGMA busy_timeout = {int(resolved.busy_timeout_ms)}")
    await db.execute(f"PRAGMA synchronous={resolved.synchronous}")
    await db.execute(f"PRAGMA foreign_keys = {1 if resolved.foreign_keys else 0}")
    return db


def configure_sqlite3(
    conn: sqlite3.Connection,
    *,
    profile: str | SqliteProfile = "default",
    use_row_factory: bool = True,
) -> sqlite3.Connection:
    """Apply the shared SQLite policy to a sync connection."""
    resolved = get_sqlite_profile(profile)
    if use_row_factory:
        conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    try:
        if resolved.journal_mode is not None:
            configuration_timeout_ms = min(
                max(0, int(resolved.busy_timeout_ms)),
                _JOURNAL_MODE_BUSY_TIMEOUT_MS,
            )
            cursor.execute(f"PRAGMA busy_timeout = {configuration_timeout_ms}")
            _configure_sync_journal_mode(cursor, resolved.journal_mode)
        cursor.execute(f"PRAGMA busy_timeout = {int(resolved.busy_timeout_ms)}")
        cursor.execute(f"PRAGMA synchronous={resolved.synchronous}")
        cursor.execute(f"PRAGMA foreign_keys = {1 if resolved.foreign_keys else 0}")
    finally:
        cursor.close()
    return conn


def _open_database(db_path: str | Path, timeout_seconds: float) -> sqlite3.Connection:
    path = Path(db_path).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    return sqlite3.connect(str(path), timeout=timeout_seconds)


def _open_reader(db_path: str | Path, timeout_seconds: float) -> sqlite3.Connection:
    uri = Path(db_path).expanduser().absolute().as_uri() + "?mode=ro"
    connection = sqlite3.connect(uri, timeout=timeout_seconds, uri=True)
    try:
        connection.execute("PRAGMA query_only=ON").close()
    except BaseException:
        connection.close()
        raise
    return connection


def _existing_database_path(db_path: str | Path) -> Path | None:
    path = Path(db_path).expanduser()
    return path if path.exists() else None


async def connect_aiosqlite(
    db_path: str | Path,
    *,
    profile: str | SqliteProfile = "default",
    timeout_seconds: float = 30.0,
    use_row_factory: bool = True,
) -> aiosqlite.Connection:
    """Open an async SQLite connection with the shared policy applied."""
    # aiosqlite opens on its own thread. Capture the constraint in the caller.
    read_only = _require_read_only.get()
    resolved = get_sqlite_profile("readonly" if read_only else profile)
    effective = resolved
    path = None
    stamp = None

    def open_with_profile() -> sqlite3.Connection:
        nonlocal effective, path, stamp
        if read_only:
            return _open_reader(db_path, timeout_seconds)
        connection = _open_database(db_path, timeout_seconds)
        if resolved.journal_mode == "WAL":
            path = Path(db_path).expanduser().resolve()
            effective, stamp = _wal_profile(path, resolved)
        return connection

    opening = asyncio.ensure_future(aiosqlite.Connection(open_with_profile, iter_chunk_size=64))
    try:
        db = await measure("sqlite_open", asyncio.shield(opening))
    except asyncio.CancelledError:
        # Cancelling the await cannot stop sqlite3.connect in its worker thread.
        # Keep ownership until that operation settles and close any result.
        async def close_cancelled_open() -> None:
            opened = await opening
            await opened.close()

        await finish_cleanup(close_cancelled_open())
        raise
    try:
        await configure_aiosqlite(
            db,
            profile=effective,
            use_row_factory=use_row_factory,
        )
        if path is not None and stamp is not None:
            await asyncio.to_thread(_remember_wal, path, stamp)
        return db
    except BaseException:
        # Configuration performs worker-thread I/O. If the caller is cancelled
        # during that work, close the partially opened connection before the
        # event loop can go away.
        await finish_cleanup(db.close())
        raise


def connect_sqlite(
    db_path: str | Path,
    *,
    profile: str | SqliteProfile = "default",
    timeout_seconds: float = 30.0,
    use_row_factory: bool = True,
) -> sqlite3.Connection:
    """Open a sync SQLite connection with the shared policy applied."""
    read_only = _require_read_only.get()
    conn = (_open_reader if read_only else _open_database)(db_path, timeout_seconds)
    try:
        effective = get_sqlite_profile("readonly" if read_only else profile)
        stamp = None
        if effective.journal_mode == "WAL":
            path = Path(db_path).expanduser().resolve()
            effective, stamp = _wal_profile(path, effective)
        configure_sqlite3(conn, profile=effective, use_row_factory=use_row_factory)
        if stamp is not None:
            _remember_wal(path, stamp)
        return conn
    except BaseException:
        conn.close()
        raise


_ReaderKey = tuple[str, float, bool]


class _SqliteReaders:
    """Idle handles for a single request, never shared between tasks or transactions."""

    def __init__(self) -> None:
        self.idle: dict[_ReaderKey, tuple[aiosqlite.Connection, tuple[int, int]]] = {}

    async def close(self) -> None:
        async with AsyncExitStack() as stack:
            for db, _ in self.idle.values():
                stack.push_async_callback(db.close)
            self.idle.clear()

    @asynccontextmanager
    async def borrow(
        self, db_path: str | Path, timeout_seconds: float, use_row_factory: bool,
    ) -> AsyncIterator[aiosqlite.Connection]:
        key = (str(db_path), timeout_seconds, use_row_factory)
        stamp = await asyncio.to_thread(lambda: _wal_file_stamp(Path(db_path).expanduser()))
        cached = self.idle.pop(key, None)
        if cached:
            db, identity = cached
            if stamp is None or stamp.identity != identity:
                await finish_cleanup(db.close())
                raise sqlite3.OperationalError("Database replaced during a read session")
        else:
            db = await connect_aiosqlite(
                db_path, profile="readonly", timeout_seconds=timeout_seconds,
                use_row_factory=use_row_factory,
            )
        try:
            if not cached:
                await db.execute("PRAGMA query_only = ON")
            yield db
            # A caller may have used BEGIN to read a consistent group of rows.
            # End that snapshot before the next borrow can check current policy.
            if db.in_transaction:
                await db.rollback()
        except BaseException:
            # A cancelled statement can still be queued in the worker.
            await finish_cleanup(db.close())
            raise
        if stamp is None or key in self.idle or len(self.idle) >= 8:
            await finish_cleanup(db.close())
        else:
            db.row_factory = aiosqlite.Row if use_row_factory else None
            self.idle[key] = db, stamp.identity


@asynccontextmanager
async def sqlite_connection_async(
    db_path: str | Path,
    *,
    profile: str | SqliteProfile = "default",
    timeout_seconds: float = 30.0,
    use_row_factory: bool = True,
) -> AsyncIterator[aiosqlite.Connection]:
    """Borrow a request reader or close the standalone connection on exit."""
    if profile == "readonly" and str(db_path) != ":memory:" and not _require_read_only.get():
        readers = session_readers(_SqliteReaders)
        if readers is not None:
            async with readers.borrow(db_path, timeout_seconds, use_row_factory) as db:
                yield db
            return
    db = await connect_aiosqlite(
        db_path,
        profile=profile,
        timeout_seconds=timeout_seconds,
        use_row_factory=use_row_factory,
    )
    try:
        yield db
    finally:
        await finish_cleanup(db.close())


@asynccontextmanager
async def sqlite_transaction_async(
    db_path: str | Path,
    *,
    profile: str | SqliteProfile = "default",
    timeout_seconds: float = 30.0,
    use_row_factory: bool = True,
) -> AsyncIterator[aiosqlite.Connection]:
    """Yield an async SQLite connection and commit or roll back automatically."""
    db = await connect_aiosqlite(
        db_path,
        profile=profile,
        timeout_seconds=timeout_seconds,
        use_row_factory=use_row_factory,
    )
    try:
        yield db
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    finally:
        await finish_cleanup(db.close())


async def secure_compact_sqlite(
    db_path: str | Path,
    *,
    profile: str | SqliteProfile = "default",
    timeout_seconds: float = 30.0,
) -> None:
    """Rewrite one SQLite file and truncate its WAL after sensitive deletion.

    Callers must quiesce writers before invoking this maintenance boundary.
    The pre-VACUUM checkpoint makes committed WAL content part of the database
    image, VACUUM rebuilds that image from live rows only, and the final
    checkpoint removes maintenance writes from the WAL sidecar.
    """

    expanded = await asyncio.to_thread(_existing_database_path, db_path)
    if expanded is None:
        return

    invalidate_sqlite_wal_cache(expanded)
    try:
        async with sqlite_connection_async(
            expanded,
            profile=profile,
            timeout_seconds=timeout_seconds,
            use_row_factory=False,
        ) as db:
            await db.execute("PRAGMA secure_delete=ON")
            await _require_truncated_wal(db, db_path=expanded)
            await db.execute("VACUUM")
            await _require_truncated_wal(db, db_path=expanded)
    finally:
        invalidate_sqlite_wal_cache(expanded)


async def _require_truncated_wal(
    db: aiosqlite.Connection,
    *,
    db_path: Path,
) -> None:
    cursor = await db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    row = await cursor.fetchone()
    await cursor.close()
    if row is not None and int(row[0] or 0) != 0:
        raise RuntimeError(f"SQLite WAL is busy during secure compaction: {db_path}")


@contextmanager
def sqlite_transaction(
    db_path: str | Path,
    *,
    profile: str | SqliteProfile = "default",
    timeout_seconds: float = 30.0,
    use_row_factory: bool = True,
) -> Iterator[sqlite3.Connection]:
    """Yield a sync SQLite connection and commit or roll back automatically."""
    conn = connect_sqlite(
        db_path,
        profile=profile,
        timeout_seconds=timeout_seconds,
        use_row_factory=use_row_factory,
    )
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
