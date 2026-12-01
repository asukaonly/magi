"""DTO fields, decoding and schema contracts for readable exports."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

_Decoder = Callable[[object], object]


@dataclass(frozen=True, slots=True)
class _ExportField:
    """One deliberately public field in a readable-export DTO."""

    name: str
    value_type: str
    source: str
    decoder: _Decoder | None = None
    json_path: tuple[str, ...] = ()

    def read(self, row: sqlite3.Row) -> object:
        value: object = row[self.source]
        if self.json_path:
            value = _json_path_value(value, self.json_path)
        if self.decoder is not None:
            value = self.decoder(value)
        return value


@dataclass(frozen=True, slots=True)
class _ExportSpec:
    """A versioned JSONL record contract backed by explicit SQLite columns."""

    database: str
    archive_path: str
    table: str
    record_type: str
    layer: str
    description: str
    fields: tuple[_ExportField, ...]
    order_by: tuple[str, ...]
    table_optional: bool = False
    visibility_sql: str = "1"


def _field(
    name: str,
    value_type: str,
    source: str | None = None,
    *,
    decoder: _Decoder | None = None,
    json_path: tuple[str, ...] = (),
) -> _ExportField:
    return _ExportField(
        name=name,
        value_type=value_type,
        source=source or name,
        decoder=decoder,
        json_path=json_path,
    )


def _json_field(
    name: str,
    value_type: str,
    source: str | None = None,
) -> _ExportField:
    return _field(name, value_type, source, decoder=_json_decoder(value_type))


class _LabeledValue(Protocol):
    @property
    def label(self) -> str: ...


def _optional_enum_label(parse: Callable[[int | str], _LabeledValue]) -> _Decoder:
    def decode(value: object) -> object:
        if value is None:
            return None
        return parse(value if isinstance(value, int) else str(value)).label

    return decode


def _as_bool(value: object) -> object:
    return None if value is None else bool(value)


def _status_from_deleted_at(value: object) -> str:
    return "active" if value is None else "deleted"


def _status_from_success(value: object) -> str:
    return "succeeded" if value else "failed"


def _status_from_active(value: object) -> str:
    return "active" if value else "inactive"


def _status_from_invalidated_at(value: object) -> str:
    return "active" if value is None else "invalidated"


def _archived_status(_value: object) -> str:
    return "archived"


def _decode_json(value: object) -> object:
    if value is None or value == "":
        return None
    if isinstance(value, (dict, list, int, float, bool)):
        return value
    return json.loads(str(value))


def _json_decoder(value_type: str) -> _Decoder:
    allowed_types = frozenset(value_type.split("|"))

    def decode(value: object) -> object:
        parsed = _decode_json(value)
        if parsed is None:
            actual_type = "null"
        elif isinstance(parsed, bool):
            actual_type = "boolean"
        elif isinstance(parsed, dict):
            actual_type = "object"
        elif isinstance(parsed, list):
            actual_type = "array"
        elif isinstance(parsed, str):
            actual_type = "string"
        elif isinstance(parsed, (int, float)):
            actual_type = "number"
        else:
            raise ValueError("Unsupported JSON value in readable export")
        if actual_type not in allowed_types:
            raise ValueError(f"Expected readable export JSON type {value_type}, got {actual_type}")
        return parsed

    return decode


def _json_path_value(value: object, path: tuple[str, ...]) -> object:
    current = _decode_json(value)
    for part in path:
        if not isinstance(current, dict):
            return None
        current = current.get(part)
    return current
