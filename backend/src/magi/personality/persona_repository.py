"""Persona registry backed by SQLite.

Provides stable UUID-based persona identity, CRUD operations,
and active-persona tracking.
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from typing import Optional

from ..core.logger import get_logger
from ..core.sqlite import sqlite_connection_async
from ..utils.runtime import get_runtime_paths
from .authoring import validate_prompt_mode
from .loader import PersonalityConfig
from .presentation import PresentationOverrides, resolve_edit, with_name
from .reference_research.models import ReferenceDossier

logger = get_logger(__name__)


class PersonaConflictError(ValueError):
    """The persona changed after the caller read its snapshot."""

_CREATE_SCHEMA = """
CREATE TABLE IF NOT EXISTS personas (
    persona_id    TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    slug          TEXT NOT NULL UNIQUE,
    locale        TEXT NOT NULL DEFAULT 'en',
    config_json   TEXT NOT NULL,
    translations_json TEXT NOT NULL DEFAULT '{}',
    presentation_json TEXT NOT NULL DEFAULT '{}',
    avatar_path   TEXT,
    group_name    TEXT NOT NULL DEFAULT 'general',
    sort_order    INTEGER NOT NULL DEFAULT 0,
    is_builtin    INTEGER NOT NULL DEFAULT 0,
    seed_slug     TEXT,
    seed_user_modified INTEGER NOT NULL DEFAULT 0,
    description   TEXT NOT NULL DEFAULT '',
    created_at    REAL NOT NULL,
    updated_at    REAL NOT NULL,
    identity_revision REAL NOT NULL DEFAULT 0,
    deleted_at    REAL
);

CREATE TABLE IF NOT EXISTS persona_active (
    id            INTEGER PRIMARY KEY CHECK (id = 1),
    persona_id    TEXT NOT NULL REFERENCES personas(persona_id)
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_personas_active_builtin_seed
ON personas(seed_slug)
WHERE is_builtin = 1 AND seed_slug IS NOT NULL AND deleted_at IS NULL;

CREATE TABLE IF NOT EXISTS persona_reference_dossiers (
    persona_id             TEXT PRIMARY KEY REFERENCES personas(persona_id),
    reference_fingerprint  TEXT NOT NULL,
    grounding_status       TEXT NOT NULL,
    dossier_json           TEXT NOT NULL,
    created_at             REAL NOT NULL,
    updated_at             REAL NOT NULL
);
"""


def _slugify(name: str) -> str:
    """Derive a URL-friendly slug from a display name."""
    slug = re.sub(r"[^a-zA-Z0-9\u4e00-\u9fff]+", "_", name).strip("_").lower()
    return slug[:60] or "unnamed"


def _new_id() -> str:
    return str(uuid.uuid4())


@dataclass(frozen=True, slots=True)
class PersonaRecord:
    """Full persona row."""

    persona_id: str
    name: str
    slug: str
    locale: str
    config: PersonalityConfig
    avatar_path: str
    group_name: str
    sort_order: int
    is_builtin: bool
    seed_slug: Optional[str]
    created_at: float
    updated_at: float
    identity_revision: float
    deleted_at: float | None = None
    source_names: dict[str, str] = field(default_factory=dict)

    @property
    def default_name(self) -> str:
        """The authored name of this particular presentation."""
        return self.source_names.get(self.locale, self.name)

    def for_locale(self, locale: str) -> PersonaRecord:
        """Project one localized view while keeping the ID and both revisions."""
        localized = self.config.for_locale(locale)
        if localized is self.config:
            return self
        return replace(self, config=localized, locale=locale, name=localized.name, avatar_path=localized.avatar)


@dataclass(frozen=True, slots=True)
class PersonaSummary:
    """Lightweight listing view."""

    persona_id: str
    name: str
    slug: str
    locale: str
    avatar_path: str
    group_name: str
    sort_order: int
    is_builtin: bool
    seed_slug: Optional[str] = None
    description: str = ""
    deleted_at: float | None = None


def _resources(row: sqlite3.Row) -> dict[str, dict]:
    return {row["locale"]: json.loads(row["config_json"]), **json.loads(row["translations_json"])}


def _edit_resource(
    row: sqlite3.Row, current: PersonaRecord, data: dict, locale: str | None, now: float,
) -> tuple[dict[str, object], bool]:
    draft = PersonalityConfig.from_dict(data)
    view = current.for_locale(locale or current.locale)
    edit = resolve_edit(view.config, draft, builtin=current.is_builtin)
    # A direct repository caller can supply an entire translated resource.
    if not locale and not edit.presentation_only:
        for language in current.config.translations:
            other = current.for_locale(language)
            candidate = resolve_edit(other.config, draft, builtin=current.is_builtin)
            if candidate.presentation_only or (edit.core_changed and not candidate.core_changed):
                view, edit = other, candidate
                break
    source = PersonalityConfig.from_dict(_resources(row)[view.locale])
    presentation = PresentationOverrides.model_validate_json(row["presentation_json"])
    changes: dict[str, object] = {}
    if not edit.presentation_only:
        # Take ownership of one language. Keep its authored name available for reset.
        presentation = PresentationOverrides()
        owned = with_name(edit.config, source.name, builtin=current.is_builtin)
        owned.avatar, owned.description = source.avatar, source.description
        changes.update(
            config_json=json.dumps({**data, **owned.to_dict()}, ensure_ascii=False),
            name=source.name, avatar_path=source.avatar, description=source.description,
            locale=view.locale, translations_json="{}",
        )
        if edit.core_changed:
            changes["identity_revision"] = now
    changes["presentation_json"] = presentation.update(view.locale, source, edit.config)
    return changes, edit.presentation_only


class PersonaRepository:
    """CRUD for the persona registry backed by SQLite."""

    def __init__(self, db_path: str | None = None):
        self._db_path = db_path or str(get_runtime_paths().persona_registry_db_path)

    # ---- lifecycle ----

    async def init(self) -> None:
        """Idempotent schema fallback. Alembic remains the canonical owner;
        this lets tests and fresh-disk callers work without a migration run."""
        async with sqlite_connection_async(self._db_path) as db:
            await db.executescript(_CREATE_SCHEMA)
            await db.commit()

    # ---- create ----

    async def create(
        self,
        config_json: str,
        *,
        locale: str = "en",
        slug: str | None = None,
        is_builtin: bool = False,
        seed_slug: str | None = None,
        persona_id: str | None = None,
        reference_dossier_json: str | None = None,
    ) -> str:
        """Insert a new persona and return its persona_id."""
        data = json.loads(config_json)
        validate_prompt_mode(data)
        display_name = data.get("name", "") or "Unnamed"
        avatar = data.get("avatar", "")
        description = data.get("description", "")
        group = data.get("meta", {}).get("group", "general")
        order = data.get("meta", {}).get("order", 0)

        resolved_persona_id = persona_id or _new_id()
        final_slug = slug or _slugify(display_name)
        now = time.time()

        # Ensure slug uniqueness by appending a short suffix on conflict.
        async with sqlite_connection_async(self._db_path) as db:
            if persona_id is not None:
                await db.execute("BEGIN IMMEDIATE")
                existing = await db.execute_fetchall(
                    """SELECT p.deleted_at, p.is_builtin, p.locale, p.config_json, p.presentation_json, d.dossier_json
                       FROM personas p LEFT JOIN persona_reference_dossiers d USING (persona_id)
                       WHERE p.persona_id = ?""",
                    (persona_id,),
                )
                if existing:
                    prior = existing[0]
                    if prior["deleted_at"] is not None:
                        raise PersonaConflictError(f"Persona ID belongs to a deleted persona: {persona_id}")
                    if (
                        bool(prior["is_builtin"]) != is_builtin
                        or prior["locale"] != locale
                        or json.loads(prior["config_json"]) != data
                        or json.loads(prior["presentation_json"])
                        or json.loads(prior["dossier_json"] or "null") != json.loads(reference_dossier_json or "null")
                    ):
                        raise PersonaConflictError("Persona ID already belongs to a different draft")
                    await db.commit()
                    return persona_id

            base_slug = final_slug
            attempt = 0
            while True:
                row = await db.execute_fetchall(
                    "SELECT 1 FROM personas WHERE slug = ?", (final_slug,)
                )
                if not row:
                    break
                attempt += 1
                final_slug = f"{base_slug}_{attempt}"

            await db.execute(
                """INSERT INTO personas
                   (persona_id, name, slug, locale, config_json, avatar_path,
                    group_name, sort_order, is_builtin, seed_slug, description,
                    created_at, updated_at, identity_revision)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    resolved_persona_id, display_name, final_slug, locale, config_json,
                    avatar, group, order, int(is_builtin), seed_slug, description,
                    now, now, now,
                ),
            )
            if reference_dossier_json is not None:
                await self._upsert_reference_dossier(
                    db,
                    resolved_persona_id,
                    reference_dossier_json,
                )
            await db.commit()

        logger.info(
            "Created persona %s (slug=%s, builtin=%s)",
            resolved_persona_id,
            final_slug,
            is_builtin,
        )
        return resolved_persona_id

    async def upsert_builtin(
        self,
        config_json: str,
        *,
        locale: str,
        seed_slug: str,
        translations: dict[str, str] | None = None,
    ) -> tuple[str, bool]:
        """Synchronize all available presentations in one registry transaction."""
        sources = {**(translations or {}), locale: config_json}
        now = time.time()

        async with sqlite_connection_async(self._db_path) as db:
            await db.execute("BEGIN IMMEDIATE")
            rows = await db.execute_fetchall(
                """SELECT * FROM personas
                   WHERE is_builtin = 1 AND seed_slug = ?
                   ORDER BY deleted_at IS NULL DESC, created_at DESC LIMIT 1""",
                (seed_slug,),
            )
            if rows:
                persona_id = rows[0]["persona_id"]
                if rows[0]["deleted_at"] is not None or rows[0]["seed_user_modified"]:
                    await db.commit()
                    return persona_id, False
                # Never flip the stored authoring language on a subsequent seed.
                locale = rows[0]["locale"] if rows[0]["locale"] in sources else locale

            data = json.loads(sources.pop(locale))
            config_json = json.dumps(data, ensure_ascii=False, sort_keys=True)
            other = {lang: json.loads(raw) for lang, raw in sources.items()}
            translations_json = json.dumps(other, ensure_ascii=False, sort_keys=True)
            display_name = data.get("name", "") or "Unnamed"
            avatar = data.get("avatar", "")
            description = data.get("description", "")
            group = data.get("meta", {}).get("group", "general")
            order = data.get("meta", {}).get("order", 0)

            if rows:
                desired = {
                    "name": display_name, "locale": locale, "config_json": config_json,
                    "translations_json": translations_json,
                    "avatar_path": avatar, "group_name": group, "sort_order": order,
                    "description": description,
                }
                if all(rows[0][key] == value for key, value in desired.items()):
                    await db.commit()
                    return persona_id, False
                prior = _resources(rows[0])
                # The authored Chinese core owns the revision for bilingual seeds.
                # First attachment of a translation preserves the previous journal.
                core = PersonalityConfig.from_dict(other.get("zh", data)).identity_core
                has_baseline = "zh" in prior or "zh" not in other
                original_core = PersonalityConfig.from_dict(prior.get("zh", prior[locale])).identity_core
                changed = has_baseline and original_core != core
                now = max(now, math.nextafter(rows[0]["updated_at"], math.inf))
                await db.execute(
                    """UPDATE personas
                       SET name = ?, locale = ?, config_json = ?, avatar_path = ?,
                           group_name = ?, sort_order = ?, description = ?, updated_at = ?,
                           identity_revision = ?, translations_json = ?
                       WHERE persona_id = ?""",
                    (
                        display_name,
                        locale,
                        config_json,
                        avatar,
                        group,
                        order,
                        description,
                        now,
                        now if changed else rows[0]["identity_revision"],
                        translations_json,
                        persona_id,
                    ),
                )
                await db.commit()
                logger.debug("Synchronized builtin persona '%s' from seed", seed_slug)
                return persona_id, False

            final_slug = seed_slug
            attempt = 0
            while True:
                slug_rows = await db.execute_fetchall(
                    "SELECT 1 FROM personas WHERE slug = ?",
                    (final_slug,),
                )
                if not slug_rows:
                    break
                attempt += 1
                final_slug = f"{seed_slug}_{attempt}"

            persona_id = _new_id()
            await db.execute(
                """INSERT INTO personas
                   (persona_id, name, slug, locale, config_json, avatar_path,
                    group_name, sort_order, is_builtin, seed_slug, description,
                    created_at, updated_at, identity_revision, translations_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?)""",
                (
                    persona_id,
                    display_name,
                    final_slug,
                    locale,
                    config_json,
                    avatar,
                    group,
                    order,
                    seed_slug,
                    description,
                    now,
                    now,
                    now,
                    translations_json,
                ),
            )
            await db.commit()

        logger.info(
            "Created builtin persona %s (seed_slug=%s)",
            persona_id,
            seed_slug,
        )
        return persona_id, True

    # ---- read ----

    async def get(self, persona_id: str, *, include_deleted: bool = False) -> PersonaRecord:
        """Load a persona by stable ID.  Raises KeyError if not found."""
        async with sqlite_connection_async(self._db_path) as db:
            return self._row_to_record(await self._registry_row(db, persona_id, include_deleted=include_deleted))

    @staticmethod
    async def _registry_row(db, persona_id: str, *, include_deleted: bool = False) -> sqlite3.Row:
        sql = "SELECT * FROM personas WHERE persona_id = ?"
        if not include_deleted:
            sql += " AND deleted_at IS NULL"
        rows = await db.execute_fetchall(sql, (persona_id,))
        if not rows:
            raise KeyError(f"Persona not found: {persona_id}")
        return rows[0]

    async def get_by_slug(self, slug: str, *, include_deleted: bool = False) -> PersonaRecord:
        """Load a persona by slug.  Raises KeyError if not found."""
        async with sqlite_connection_async(self._db_path) as db:
            sql = "SELECT * FROM personas WHERE slug = ?"
            params: tuple[object, ...] = (slug,)
            if not include_deleted:
                sql += " AND deleted_at IS NULL"
            row = await db.execute_fetchall(sql, params)
            if not row:
                raise KeyError(f"Persona slug not found: {slug}")
            return self._row_to_record(row[0])

    async def get_by_seed_slug(self, seed_slug: str, *, include_deleted: bool = False) -> PersonaRecord | None:
        """Load the managed identity by its language-independent preset key."""
        async with sqlite_connection_async(self._db_path) as db:
            sql = "SELECT * FROM personas WHERE seed_slug = ? AND is_builtin = 1"
            params: tuple[object, ...] = (seed_slug,)
            if not include_deleted:
                sql += " AND deleted_at IS NULL"
            sql += " ORDER BY deleted_at IS NULL DESC, created_at DESC LIMIT 1"
            row = await db.execute_fetchall(sql, params)
            if not row:
                return None
            return self._row_to_record(row[0])

    async def get_reference_dossier(self, persona_id: str) -> ReferenceDossier | None:
        """Return the stored reference dossier for one persona, if present."""
        async with sqlite_connection_async(self._db_path) as db:
            rows = await db.execute_fetchall(
                "SELECT dossier_json FROM persona_reference_dossiers WHERE persona_id = ?",
                (persona_id,),
            )
            if not rows:
                return None
            return ReferenceDossier.model_validate_json(rows[0]["dossier_json"])

    async def get_snapshot(
        self, persona_id: str, *, include_deleted: bool = False,
    ) -> tuple[PersonaRecord, ReferenceDossier | None]:
        """Read configuration and provenance from the same database snapshot."""
        async with sqlite_connection_async(self._db_path) as db:
            return await self._read_snapshot(db, persona_id, include_deleted=include_deleted)

    async def _read_snapshot(
        self, db, persona_id: str, *, include_deleted: bool = False,
    ) -> tuple[PersonaRecord, ReferenceDossier | None]:
        sql = """SELECT p.*, d.dossier_json FROM personas p
                 LEFT JOIN persona_reference_dossiers d USING (persona_id)
                 WHERE p.persona_id = ?"""
        if not include_deleted:
            sql += " AND p.deleted_at IS NULL"
        rows = await db.execute_fetchall(sql, (persona_id,))
        if not rows:
            raise KeyError(f"Persona not found: {persona_id}")
        row = rows[0]
        dossier = ReferenceDossier.model_validate_json(row["dossier_json"]) if row["dossier_json"] else None
        return self._row_to_record(row), dossier

    async def list_all(self, *, include_deleted: bool = False, locale: str | None = None) -> list[PersonaSummary]:
        """Return all personas in display order."""
        async with sqlite_connection_async(self._db_path) as db:
            sql = "SELECT * FROM personas"
            if not include_deleted:
                sql += " WHERE deleted_at IS NULL"
            sql += " ORDER BY sort_order, created_at"
            rows = await db.execute_fetchall(sql)
            return [self._row_to_summary(r, locale) for r in rows]

    # ---- update ----

    async def update(
        self,
        persona_id: str,
        *,
        name: str | None = None,
        config_json: str | None = None,
        slug: str | None = None,
        avatar_path: str | None = None,
        group_name: str | None = None,
        sort_order: int | None = None,
        reference_dossier: ReferenceDossier | None = None,
        clear_reference_dossier: bool = False,
        expected_updated_at: float | None = None,
        presentation_locale: str | None = None,
        before_commit: Callable[[PersonaRecord], Awaitable[None]] | None = None,
    ) -> tuple[PersonaRecord, ReferenceDossier | None]:
        """Conditionally update a persona and return its committed snapshot."""
        async with sqlite_connection_async(self._db_path) as db:
            await db.execute("BEGIN IMMEDIATE")
            row = await self._registry_row(db, persona_id)
            current = self._row_to_record(row)
            if expected_updated_at is not None and current.updated_at != expected_updated_at:
                raise PersonaConflictError("Persona changed; reload its current snapshot")

            changes: dict[str, object] = {}
            now = max(time.time(), math.nextafter(current.updated_at, math.inf))
            presentation_only = False
            if config_json is not None or name is not None or avatar_path is not None:
                view = current.for_locale(presentation_locale or current.locale)
                data = json.loads(config_json) if config_json is not None else view.config.to_dict()
                if not isinstance(data, dict):
                    raise ValueError("Persona configuration must be an object")
                if name is not None:
                    data["name"] = name
                if avatar_path is not None:
                    data["avatar"] = avatar_path
                changes, presentation_only = _edit_resource(row, current, data, presentation_locale, now)
                meta = data.get("meta") or {}
                if group_name is None and "group" in meta and meta["group"] != row["group_name"]:
                    group_name = meta["group"]
                if sort_order is None and "order" in meta and meta["order"] != row["sort_order"]:
                    sort_order = meta["order"]
            if slug is not None:
                changes["slug"] = slug
            if group_name is not None:
                changes["group_name"] = group_name
            if sort_order is not None:
                changes["sort_order"] = sort_order
            if changes or reference_dossier is not None or clear_reference_dossier:
                if current.is_builtin and not (
                    presentation_only and changes.keys() == {"presentation_json"}
                    and reference_dossier is None and not clear_reference_dossier
                ):
                    changes["seed_user_modified"] = 1
                changes["updated_at"] = now
                assignments = ", ".join(f"{column} = ?" for column in changes)
                await db.execute(
                    f"UPDATE personas SET {assignments} WHERE persona_id = ? AND deleted_at IS NULL",
                    (*changes.values(), persona_id),
                )
                if reference_dossier is not None:
                    await self._upsert_reference_dossier(db, persona_id, reference_dossier.model_dump_json())
                elif clear_reference_dossier:
                    await db.execute("DELETE FROM persona_reference_dossiers WHERE persona_id = ?", (persona_id,))
            snapshot = await self._read_snapshot(db, persona_id)
            if before_commit is not None:
                await before_commit(snapshot[0])
            await db.commit()
            return snapshot

    # ---- delete ----

    async def delete(self, persona_id: str, *, expected_updated_at: float | None = None) -> None:
        """Soft-delete a persona.  Raises KeyError if not found."""
        async with sqlite_connection_async(self._db_path) as db:
            await db.execute("BEGIN IMMEDIATE")
            current, _ = await self._read_snapshot(db, persona_id)
            if expected_updated_at is not None and current.updated_at != expected_updated_at:
                raise PersonaConflictError("Persona changed; reload its current snapshot")
            # Prevent deleting the active persona.
            active_rows = await db.execute_fetchall(
                "SELECT persona_id FROM persona_active WHERE persona_id = ?",
                (persona_id,),
            )
            if active_rows:
                raise ValueError("Cannot delete the currently active persona")
            now = time.time()
            result = await db.execute(
                "UPDATE personas SET deleted_at = ?, updated_at = ? WHERE persona_id = ? AND deleted_at IS NULL",
                (now, now, persona_id),
            )
            if result.rowcount == 0:
                raise KeyError(f"Persona not found: {persona_id}")
            await db.commit()

        logger.info("Soft-deleted persona %s", persona_id)

    # ---- active persona ----

    async def get_active_id(self) -> str | None:
        """Return the active persona_id, or None if not set."""
        async with sqlite_connection_async(self._db_path) as db:
            rows = await db.execute_fetchall(
                "SELECT persona_id FROM persona_active WHERE id = 1"
            )
            if not rows:
                return None
            return rows[0]["persona_id"]

    async def set_active(self, persona_id: str) -> None:
        """Switch the active persona."""
        async with sqlite_connection_async(self._db_path) as db:
            await db.execute("BEGIN IMMEDIATE")
            # Verify persona exists.
            exists = await db.execute_fetchall(
                "SELECT 1 FROM personas WHERE persona_id = ? AND deleted_at IS NULL", (persona_id,)
            )
            if not exists:
                raise KeyError(f"Persona not found: {persona_id}")
            await db.execute(
                """INSERT INTO persona_active (id, persona_id) VALUES (1, ?)
                   ON CONFLICT(id) DO UPDATE SET persona_id = excluded.persona_id""",
                (persona_id,),
            )
            await db.commit()

        logger.info("Active persona set to %s", persona_id)

    async def clear_active(self) -> None:
        """Clear the active persona selection."""
        async with sqlite_connection_async(self._db_path) as db:
            await db.execute("DELETE FROM persona_active WHERE id = 1")
            await db.commit()

        logger.info("Cleared active persona")

    # ---- count ----

    async def count(self, *, include_deleted: bool = False) -> int:
        """Return total number of registered personas."""
        async with sqlite_connection_async(self._db_path) as db:
            sql = "SELECT COUNT(*) AS cnt FROM personas"
            if not include_deleted:
                sql += " WHERE deleted_at IS NULL"
            rows = await db.execute_fetchall(sql)
            return rows[0]["cnt"]

    # ---- helpers ----

    @staticmethod
    async def _upsert_reference_dossier(db, persona_id: str, dossier_json: str) -> None:
        dossier = ReferenceDossier.model_validate_json(dossier_json)
        now = time.time()
        await db.execute(
            """INSERT INTO persona_reference_dossiers
               (persona_id, reference_fingerprint, grounding_status, dossier_json, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(persona_id) DO UPDATE SET
                 reference_fingerprint = excluded.reference_fingerprint,
                 grounding_status = excluded.grounding_status,
                 dossier_json = excluded.dossier_json,
                 updated_at = excluded.updated_at""",
            (
                persona_id,
                dossier.reference_fingerprint,
                dossier.grounding_status,
                dossier.model_dump_json(),
                now,
                now,
            ),
        )

    @staticmethod
    def _row_to_record(row) -> PersonaRecord:
        overrides = PresentationOverrides.model_validate_json(row["presentation_json"])
        sources = {lang: PersonalityConfig.from_dict(data) for lang, data in _resources(row).items()}
        views = {lang: overrides.project(source, lang, builtin=bool(row["is_builtin"]))
                 for lang, source in sources.items()}
        config = views.pop(row["locale"])
        config.translations = views
        return PersonaRecord(
            persona_id=row["persona_id"],
            name=config.name,
            source_names={lang: source.name for lang, source in sources.items()},
            slug=row["slug"],
            locale=row["locale"],
            config=config,
            avatar_path=config.avatar,
            group_name=row["group_name"],
            sort_order=row["sort_order"],
            is_builtin=bool(row["is_builtin"]),
            seed_slug=row["seed_slug"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            identity_revision=row["identity_revision"],
            deleted_at=row["deleted_at"] if "deleted_at" in row.keys() else None,
        )

    @staticmethod
    def _row_to_summary(row, locale: str | None) -> PersonaSummary:
        record = PersonaRepository._row_to_record(row)
        view = record.for_locale(locale or record.locale)
        return PersonaSummary(
            persona_id=view.persona_id,
            name=view.name,
            slug=view.slug,
            locale=view.locale,
            avatar_path=view.avatar_path,
            group_name=view.group_name,
            sort_order=view.sort_order,
            is_builtin=view.is_builtin,
            seed_slug=view.seed_slug,
            description=view.config.description,
            deleted_at=view.deleted_at,
        )
