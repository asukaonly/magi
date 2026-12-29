"""Human-readable, non-restorable memory export packages."""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from .backup import (
    _fsync_directory,
    _fsync_file,
    _magi_version,
    _open_private_exclusive,
    _require_free_space,
    _require_output_directory,
)
from .errors import MemoryPortabilityError, is_no_space_error
from .export_events import (
    EVENT_RECORDS,
)
from .export_experiences import (
    EXPERIENCE_RECORDS,
)
from .export_fields import (
    _ExportSpec,
)
from .export_governance import (
    GOVERNANCE_RECORDS,
)
from .export_identity import (
    IDENTITY_RECORDS,
)
from .export_knowledge import (
    KNOWLEDGE_RECORDS,
)
from .export_seals import export_seals, publish_guard, seal_predicate
from ..sealed_originals import SealedOriginals
from .export_optional import (
    _ARCHIVE_EXPORT_SPECS,
    _L0_EXPORT_SPECS,
)
from .models import EXPORT_FORMAT, EXPORT_FORMAT_VERSION, SnapshotBundle, utc_now_iso

_RECORD_SCHEMA_VERSION = 1


# Covers sixfold JSON control-character escaping, repeated DTO field names, and ZIP metadata.
_STRUCTURED_EXPORT_EXPANSION_FACTOR = 16


_EXPORT_FIXED_OVERHEAD_BYTES = 8 * 1024 * 1024


_COMMON_FIELDS = (
    {"name": "record_type", "type": "string"},
    {"name": "schema_version", "type": "integer"},
    {"name": "layer", "type": "string"},
)


_CURRENT_EXPORT_SPECS = (
    *EVENT_RECORDS,
    *KNOWLEDGE_RECORDS,
    *EXPERIENCE_RECORDS,
    *GOVERNANCE_RECORDS,
    *IDENTITY_RECORDS,
)


def build_readable_export(
    *,
    snapshot: SnapshotBundle,
    output_directory: Path,
    include_l0: bool,
    live_memory: Path | None = None,
) -> tuple[Path, dict[str, object]]:
    """Write stable JSONL DTOs, their exact field contract, and managed assets."""

    output_directory = _require_output_directory(output_directory)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    output_path = output_directory / (f"magi-memory-export-{timestamp}-{uuid.uuid4().hex[:8]}.zip")
    partial_path = output_directory / f".{output_path.name}.partial"
    _require_free_space(output_directory, _required_export_free_bytes(snapshot))
    manifest: dict[str, object] = {
        "format": EXPORT_FORMAT,
        "format_version": EXPORT_FORMAT_VERSION,
        "created_at": utc_now_iso(),
        "magi_version": _magi_version(),
        "restorable": False,
        "includes_l0": bool(include_l0),
        "files": {},
        "record_contract": {
            "contract_version": _RECORD_SCHEMA_VERSION,
            "encoding": "UTF-8 JSON Lines",
            "record_type_field": "record_type",
            "schema_version_field": "schema_version",
            "layer_field": "layer",
            "timestamps": (
                "Numeric timestamp fields use Unix seconds; calendar date fields use "
                "ISO 8601 strings"
            ),
            "additional_fields": False,
        },
    }
    try:
        with (
            _open_private_exclusive(partial_path) as output_handle,
            zipfile.ZipFile(
                output_handle,
                mode="w",
                compression=zipfile.ZIP_DEFLATED,
                compresslevel=6,
                allowZip64=True,
            ) as archive,
        ):
            export_files: dict[str, dict[str, object]] = {}
            referenced_assets: set[str] = set()
            database_paths = {
                "l1": _snapshot_file(snapshot, "databases/l1_events.db"),
                "memory": _snapshot_file(snapshot, "databases/memory.db"),
            }
            seals = export_seals(database_paths["memory"])
            if seals.events:
                include_l0 = False
                manifest["includes_l0"] = False
                manifest["selection"] = "unsealed_originals"
            specs = (*_CURRENT_EXPORT_SPECS, *(_L0_EXPORT_SPECS if include_l0 else ()))
            for spec in specs:
                export_files[spec.archive_path] = _write_spec_jsonl(
                    archive,
                    database_paths[spec.database],
                    spec,
                    spec.archive_path,
                    referenced_assets,
                    seals,
                )
            for item in snapshot.files:
                if item.purpose == "archive":
                    date = Path(item.archive_path).stem
                    for spec in _ARCHIVE_EXPORT_SPECS:
                        archive_path = spec.archive_path.format(date=date)
                        export_files[archive_path] = _write_spec_jsonl(
                            archive,
                            Path(item.source_path),
                            spec,
                            archive_path,
                            referenced_assets,
                            seals,
                        )
            assets = [
                item
                for item in snapshot.files
                if item.purpose == "manual_entry_asset" and item.archive_path in referenced_assets
            ]
            for item in assets:
                _write_asset(archive, item.archive_path, Path(item.source_path))
            manifest["source_counts"] = {
                **snapshot.counts,
                "l2_episodes": export_files["l2/episodes.jsonl"]["record_count"],
                "l2_experiences": export_files["l2/experiences.jsonl"]["record_count"],
                "l3_summaries": export_files["l3/summaries.jsonl"]["record_count"],
                "manual_entry_assets": len(assets),
            }
            if seals.events:
                manifest["source_counts"] = {
                    "l1_events": export_files["l1/events.jsonl"]["record_count"],
                    "manual_entries": export_files["l2/manual_entries.jsonl"]["record_count"],
                    "manual_entry_assets": len(assets),
                    "archives": sum(
                        1 for name, spec_file in export_files.items()
                        if name.startswith("archives/") and spec_file["record_count"]
                    ),
                }
            manifest["files"] = export_files
            _write_text(
                archive,
                "schema.json",
                json.dumps(export_files, ensure_ascii=False, indent=2, sort_keys=True),
            )
            _write_text(archive, "README.txt", _export_readme(include_l0, export_files, bool(seals.events)))
            _write_text(
                archive,
                "manifest.json",
                json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True),
            )
        partial_path.chmod(0o600)
        _fsync_file(partial_path)
        with publish_guard(live_memory, seals):
            os.replace(partial_path, output_path)
        _fsync_directory(output_directory)
        return output_path, manifest
    except MemoryPortabilityError:
        partial_path.unlink(missing_ok=True)
        raise
    except (OSError, sqlite3.DatabaseError, zipfile.BadZipFile) as exc:
        partial_path.unlink(missing_ok=True)
        if is_no_space_error(exc):
            raise MemoryPortabilityError(
                "insufficient_space",
                "The selected directory does not have enough free space.",
            ) from exc
        raise MemoryPortabilityError(
            "export_write_failed",
            "The readable memory export could not be created.",
            status_code=500,
        ) from exc


def _required_export_free_bytes(snapshot: SnapshotBundle) -> int:
    structured_bytes = 0
    asset_bytes = 0
    try:
        for item in snapshot.files:
            size_bytes = Path(item.source_path).stat().st_size
            if item.purpose == "manual_entry_asset":
                asset_bytes += size_bytes
            else:
                structured_bytes += size_bytes
    except OSError as exc:
        raise MemoryPortabilityError(
            "export_write_failed",
            "Readable export space requirements could not be determined.",
            status_code=500,
        ) from exc
    return (
        structured_bytes * _STRUCTURED_EXPORT_EXPANSION_FACTOR
        + asset_bytes
        + _EXPORT_FIXED_OVERHEAD_BYTES
    )


def _write_spec_jsonl(
    archive: zipfile.ZipFile,
    database_path: Path,
    spec: _ExportSpec,
    archive_path: str,
    referenced_assets: set[str],
    seals: SealedOriginals,
) -> dict[str, object]:
    identifiers = {spec.table, *spec.order_by, *(field.source for field in spec.fields)}
    if any(re.fullmatch(r"[a-z0-9_]+", identifier) is None for identifier in identifiers):
        raise ValueError("Unsafe SQLite identifier in readable export contract")
    with sqlite3.connect(f"file:{database_path}?mode=ro", uri=True) as connection:
        connection.row_factory = sqlite3.Row
        table_row = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
            (spec.table,),
        ).fetchone()
        if table_row is None:
            if spec.table_optional:
                _write_text(archive, archive_path, "")
                return _file_contract(spec, record_count=0)
            raise _schema_mismatch(spec, [spec.table])
        available_columns = {
            str(row[1]) for row in connection.execute(f'PRAGMA table_info("{spec.table}")')
        }
        source_columns = tuple(dict.fromkeys(field.source for field in spec.fields))
        required_columns = {*source_columns, *spec.order_by}
        missing_columns = sorted(required_columns - available_columns)
        if missing_columns:
            raise _schema_mismatch(spec, missing_columns)
        select_list = ", ".join(f'"{column}"' for column in source_columns)
        order_by = ", ".join(f'"{column}"' for column in spec.order_by)
        allowed = seal_predicate(connection, spec.table, seals)
        cursor = connection.execute(
            f'SELECT {select_list} FROM "{spec.table}" '
            f"WHERE ({spec.visibility_sql}) AND ({allowed}) ORDER BY {order_by}"
        )
        info = zipfile.ZipInfo(archive_path)
        info.compress_type = zipfile.ZIP_DEFLATED
        info.external_attr = 0o100600 << 16
        count = 0
        with archive.open(info, "w", force_zip64=True) as handle:
            for row in cursor:
                try:
                    payload = {
                        "record_type": spec.record_type,
                        "schema_version": _RECORD_SCHEMA_VERSION,
                        "layer": spec.layer,
                        **{field.name: field.read(row) for field in spec.fields},
                    }
                except (TypeError, ValueError, KeyError, json.JSONDecodeError) as exc:
                    raise MemoryPortabilityError(
                        "export_data_invalid",
                        f"Stored memory data does not match readable export {spec.record_type} v1.",
                        status_code=500,
                    ) from exc
                handle.write(
                    (json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")
                )
                for name in (
                    "asset_references",
                    "user_cover_asset_ref",
                    "representative_asset_ref",
                ):
                    value = payload.get(name)
                    for reference in value if isinstance(value, list) else [value]:
                        if not isinstance(reference, str):
                            continue
                        match = re.fullmatch(
                            r"manual-entry-asset://([0-9a-f]{64}\.(?:gif|jpg|png|webp))",
                            reference,
                        )
                        if match is not None:
                            filename = match.group(1)
                            referenced_assets.add(
                                f"assets/manual_entries/{filename[:2]}/{filename}"
                            )
                count += 1
    return _file_contract(spec, record_count=count)


def _file_contract(spec: _ExportSpec, *, record_count: int) -> dict[str, object]:
    return {
        "record_count": record_count,
        "record_type": spec.record_type,
        "schema_version": _RECORD_SCHEMA_VERSION,
        "layer": spec.layer,
        "description": spec.description,
        "fields": [
            *_COMMON_FIELDS,
            *({"name": field.name, "type": field.value_type} for field in spec.fields),
        ],
    }


def _schema_mismatch(spec: _ExportSpec, missing: list[str]) -> MemoryPortabilityError:
    return MemoryPortabilityError(
        "export_schema_mismatch",
        f"Readable export {spec.record_type} v1 is missing required storage fields: "
        f"{', '.join(missing)}.",
        status_code=500,
    )


def _snapshot_file(snapshot: SnapshotBundle, archive_path: str) -> Path:
    for item in snapshot.files:
        if item.archive_path == archive_path:
            return Path(item.source_path)
    raise MemoryPortabilityError(
        "snapshot_incomplete",
        "The consistent snapshot is missing a required database.",
        status_code=500,
    )


def _write_asset(archive: zipfile.ZipFile, archive_path: str, source: Path) -> None:
    info = zipfile.ZipInfo(archive_path)
    info.compress_type = zipfile.ZIP_STORED
    info.external_attr = 0o100600 << 16
    with source.open("rb") as input_handle, archive.open(info, "w", force_zip64=True) as handle:
        shutil.copyfileobj(input_handle, handle, length=1024 * 1024)


def _write_text(archive: zipfile.ZipFile, archive_path: str, content: str) -> None:
    info = zipfile.ZipInfo(archive_path)
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = 0o100600 << 16
    archive.writestr(info, content.encode("utf-8"))


def _export_readme(
    include_l0: bool,
    export_files: dict[str, dict[str, object]],
    sealed: bool,
) -> str:
    l0_note = (
        "L0 short-term attention is included because it was explicitly requested."
        if include_l0
        else "L0 short-term attention is omitted by default because it is disposable chat context."
    )
    if sealed:
        l0_note = (
            "Sealed records are excluded. This package contains only eligible originals and their managed assets. "
            "Short-term context, derived records and governance records are omitted to protect sealed sources."
        )
    field_guide = []
    for path, contract in sorted(export_files.items()):
        fields = contract.get("fields")
        if not isinstance(fields, list):
            raise ValueError("Readable export field contract must be a list")
        field_names = ", ".join(
            str(field["name"]) for field in fields if isinstance(field, dict) and "name" in field
        )
        field_guide.append(f"- {path} ({contract['record_type']} v1): {field_names}")
    return (
        "Magi readable memory export\n\n"
        "This is a stable, version-1 DTO export for reading and data portability. "
        "Each JSONL file contains one JSON object per line, and schema.json is the "
        "machine-readable source of truth for the exact fields. Fields not listed there "
        "are not part of the contract; internal SQLite columns are intentionally omitted.\n\n"
        "This export cannot be restored into Magi. Use a .magibackup file for restore. "
        "Vector and full-text indexes, worker leases, background jobs, chat transcripts, "
        "chat attachments, runtime logs, product tasks, models, plugins, credentials, "
        "configuration, and persona state are not included. Original chat evidence "
        "referenced by an L1 event may not exist on another device.\n\n"
        "Deleted memories and their owned source payloads or procedure traces are omitted. "
        "Unrestricted packages also include content-free forgetting markers.\n\n"
        f"{l0_note}\n\n"
        "JSONL field guide\n" + "\n".join(field_guide) + "\n"
    )


__all__ = ["build_readable_export"]
