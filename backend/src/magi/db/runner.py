"""Runtime hooks for Alembic-managed schema migrations.

Each runtime SQLite database that participates in Alembic has its
schema versioned by an environment under ``magi/db/migrations/<name>``.
At process startup, ``DatabaseMigrationModule`` (``db/lifecycle.py``)
calls ``run_upgrade_head`` for each registered target after the runtime
paths have been resolved; this brings the on-disk schema up to the
latest committed revision before any store opens its connection.

Migration files are written by hand (no SQLAlchemy models, no
autogenerate). The ``v1`` revision in each environment loads the
canonical baseline DDL via ``op.executescript``; later revisions use
the high-level ``op.add_column`` / ``op.create_index`` APIs.
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
from threading import Lock
from typing import Any, Callable, Iterable, ParamSpec

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from alembic.script.revision import ResolutionError
from alembic.util import CommandError

from ..core.logger import get_logger
from ..utils.runtime import RuntimePaths
from .experience_upgrade import require_empty_legacy

logger = get_logger(__name__)


class MigrationRevisionError(ValueError):
    """Raised when an explicit database revision is not installed or reachable."""


class MigrationExecutionError(RuntimeError):
    """Raised when an explicit staged-database migration cannot be completed."""


_MIGRATIONS_ROOT = Path(__file__).resolve().parent / "migrations"
_ALEMBIC_COMMAND_LOCK = Lock()
_CommandArgs = ParamSpec("_CommandArgs")


def run_alembic_command(
    operation: Callable[_CommandArgs, object],
    /,
    *args: _CommandArgs.args,
    **kwargs: _CommandArgs.kwargs,
) -> None:
    """Serialize commands across databases because Alembic shares its context and op proxies."""
    with _ALEMBIC_COMMAND_LOCK:
        operation(*args, **kwargs)


@dataclass(frozen=True)
class MigrationTarget:
    """A single Alembic environment driving one runtime SQLite file."""

    name: str
    """Environment name (matches the directory under ``migrations/``)."""

    db_path: Callable[[RuntimePaths], Path]
    """Resolves the DB file path from the active runtime paths."""

    def script_location(self) -> Path:
        return _MIGRATIONS_ROOT / self.name


MIGRATION_TARGETS: tuple[MigrationTarget, ...] = (
    MigrationTarget(name="personal_tasks", db_path=lambda rp: rp.personal_tasks_db_path),
    MigrationTarget(name="chat", db_path=lambda rp: rp.chat_db_path),
    MigrationTarget(name="l1", db_path=lambda rp: rp.l1_memory_db_path),
    MigrationTarget(name="memory_shared", db_path=lambda rp: rp.memory_db_path),
    MigrationTarget(name="runtime_trace", db_path=lambda rp: rp.runtime_trace_db_path),
    MigrationTarget(name="llm_usage", db_path=lambda rp: rp.llm_usage_db_path),
    MigrationTarget(
        name="persona_registry",
        db_path=lambda rp: rp.persona_registry_db_path,
    ),
    MigrationTarget(name="behavior_evolution", db_path=lambda rp: rp.behavior_db_path),
    MigrationTarget(name="emotional", db_path=lambda rp: rp.emotional_db_path),
    MigrationTarget(name="growth_memory", db_path=lambda rp: rp.growth_db_path),
    MigrationTarget(name="scheduler", db_path=lambda rp: rp.scheduler_db_path),
    MigrationTarget(name="plugin_sources", db_path=lambda rp: rp.runtime_dir / "plugin_sources.db"),
    MigrationTarget(
        name="background_tasks",
        db_path=lambda rp: rp.background_tasks_db_path,
    ),
    MigrationTarget(
        name="message_queue",
        db_path=lambda rp: rp.message_queue_db_path,
    ),
    MigrationTarget(
        name="permission_rules",
        db_path=lambda rp: rp.permission_rules_db_path,
    ),
    MigrationTarget(name="channels", db_path=lambda rp: rp.channels_db_path),
    MigrationTarget(name="identity", db_path=lambda rp: rp.identity_db_path),
    MigrationTarget(name="batch", db_path=lambda rp: rp.batch_db_path),
)


def _build_config(target: MigrationTarget, db_path: Path) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(target.script_location()))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")
    cfg.set_main_option("version_path_separator", "os")
    return cfg


def run_upgrade_head(
    runtime_paths: RuntimePaths,
    *,
    targets: Iterable[MigrationTarget] | None = None,
) -> None:
    """Run ``alembic upgrade head`` for every registered migration target.

    ``targets`` is a hook for tests or partial rollouts; production
    callers omit it to upgrade everything.
    """
    selected = tuple(targets) if targets is not None else MIGRATION_TARGETS
    if any(target.name == "memory_shared" for target in selected):
        require_empty_legacy(runtime_paths.memory_db_path, paths=runtime_paths)
    for target in selected:
        db_path = target.db_path(runtime_paths)
        before = _database_file_snapshot(db_path)
        db_path.parent.mkdir(parents=True, exist_ok=True)
        cfg = _build_config(target, db_path)
        logger.info(
            "Database migration started",
            process_id=os.getpid(),
            target=target.name,
            db_path=str(db_path),
            existed_before=before["exists"],
            identity_before=before["identity"],
        )
        run_alembic_command(command.upgrade, cfg, "head")
        after = _database_file_snapshot(db_path)
        logger.info(
            "Database migration completed",
            process_id=os.getpid(),
            target=target.name,
            db_path=str(db_path),
            identity_after=after["identity"],
            size_bytes=after["size_bytes"],
        )


def get_migration_target(name: str) -> MigrationTarget:
    """Resolve one registered migration target by its stable environment name."""

    normalized = str(name or "").strip()
    for target in MIGRATION_TARGETS:
        if target.name == normalized:
            return target
    raise ValueError(f"Unknown migration target: {normalized}")


def migration_head(name: str) -> str:
    """Return the single installed Alembic head for one migration target."""

    try:
        target = get_migration_target(name)
        head = ScriptDirectory.from_config(
            _build_config(target, Path("unused.db"))
        ).get_current_head()
    except (AssertionError, CommandError, ResolutionError, ValueError) as exc:
        raise MigrationExecutionError("Migration metadata could not be loaded") from exc
    if not head:
        raise MigrationExecutionError("Migration metadata does not have one installed head")
    return str(head)


def validate_migration_revision(name: str, revision: str) -> None:
    """Reject unknown or non-ancestor revisions before candidate migration."""

    normalized = str(revision or "").strip()
    if not normalized:
        raise MigrationRevisionError("Database schema revision is empty")
    try:
        target = get_migration_target(name)
        scripts = ScriptDirectory.from_config(_build_config(target, Path("unused.db")))
        installed = scripts.get_revision(normalized)
        reachable = {
            str(candidate.revision)
            for candidate in scripts.iterate_revisions(scripts.get_heads(), "base")
        }
    except (AssertionError, CommandError, ResolutionError, ValueError) as exc:
        raise MigrationRevisionError("Database schema revision is not installed") from exc
    if installed is None:
        raise MigrationRevisionError("Database schema revision is not installed")
    if normalized not in reachable:
        raise MigrationRevisionError("Database schema revision is not an installed ancestor")


def run_upgrade_database(name: str, db_path: Path, *, revision: str = "head") -> None:
    """Upgrade one staged database at an explicit private path and revision."""

    try:
        target = get_migration_target(name)
        explicit_path = Path(db_path)
        if name == "memory_shared" and revision == "head":
            require_empty_legacy(explicit_path)
        explicit_path.parent.mkdir(parents=True, exist_ok=True)
        run_alembic_command(command.upgrade, _build_config(target, explicit_path), str(revision))
    except Exception as exc:
        raise MigrationExecutionError("Staged database migration failed") from exc


def _database_file_snapshot(db_path: Path) -> dict[str, Any]:
    """Return non-content file identity fields for startup diagnostics."""

    try:
        details = db_path.stat()
    except FileNotFoundError:
        return {
            "exists": False,
            "identity": None,
            "size_bytes": None,
        }
    except OSError:
        return {
            "exists": None,
            "identity": None,
            "size_bytes": None,
        }
    return {
        "exists": True,
        "identity": f"{details.st_dev}:{details.st_ino}",
        "size_bytes": int(details.st_size),
    }
