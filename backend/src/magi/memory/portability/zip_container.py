"""Validate the vault ZIP structure and provide bounded access to its files."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path, PurePosixPath
import stat
import struct
from typing import BinaryIO, TypedDict
import zipfile

from .errors import MemoryPortabilityError
from .fs_helpers import open_private_exclusive
from .models import (
    MAX_BACKUP_CONTAINER_BYTES,
    MAX_BACKUP_FILE_COUNT,
    MAX_BACKUP_MANIFEST_BYTES,
    MAX_BACKUP_MEMBER_BYTES,
    MAX_BACKUP_UNCOMPRESSED_BYTES,
)

MAX_ZIP_DIRECTORY_BYTES = 128 * 1024 * 1024
MAX_BACKUP_PATH_BYTES = 1024
MAX_BACKUP_PATH_DEPTH = 8
MAX_BACKUP_COMPONENT_BYTES = 255
MAX_COMPRESSION_RATIO = 1000

_ZIP_END_RECORD = struct.Struct("<4s4H2LH")
_ZIP_END_SIGNATURE = b"PK\x05\x06"
_ZIP64_LOCATOR_RECORD = struct.Struct("<4sLQL")
_ZIP64_LOCATOR_SIGNATURE = b"PK\x06\x07"
_ZIP64_END_RECORD = struct.Struct("<4sQHHLLQQQQ")
_ZIP64_END_SIGNATURE = b"PK\x06\x06"
_ZIP_CENTRAL_RECORD = struct.Struct("<4s6H3L5H2L")
_ZIP_CENTRAL_SIGNATURE = b"PK\x01\x02"
_ZIP_LOCAL_RECORD = struct.Struct("<4s5H3L2H")
_ZIP_LOCAL_SIGNATURE = b"PK\x03\x04"
_ZIP_MAX_COMMENT_BYTES = (1 << 16) - 1
_ZIP_SENTINEL_16 = (1 << 16) - 1
_ZIP_SENTINEL_32 = (1 << 32) - 1
_ZIP_ALLOWED_FLAGS = 0x800
_ZIP_ALLOWED_METHODS = {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}
_ZIP_MAX_VERSION_NEEDED = 45


class _DirectoryEntry(TypedDict):
    name: bytes
    flags: int
    method: int
    crc32: int
    compressed_size: int
    file_size: int
    local_offset: int


@contextmanager
def open_vault_zip(
    path: Path,
) -> Iterator[tuple[zipfile.ZipFile, dict[str, zipfile.ZipInfo]]]:
    """Check raw directory bounds before zipfile reads or materializes its inventory."""
    _validate_zip_directory(path)
    try:
        with zipfile.ZipFile(path, mode="r", allowZip64=False) as archive:
            infos = archive.infolist()
            if not infos or len(infos) > MAX_BACKUP_FILE_COUNT + 1:
                raise MemoryPortabilityError(
                    "backup_member_count_invalid",
                    "The backup contains an unsupported number of files.",
                )
            yield archive, _validate_member_names(infos)
    except MemoryPortabilityError:
        raise
    except (
        NotImplementedError,
        OSError,
        RuntimeError,
        zipfile.BadZipFile,
        zipfile.LargeZipFile,
    ) as exc:
        raise MemoryPortabilityError(
            "backup_archive_invalid",
            "The backup payload is not a supported ZIP archive.",
        ) from exc


def _validate_zip_directory(archive_path: Path) -> None:
    """Bound and validate ZIP records before ``zipfile`` inventories members."""

    try:
        archive_size = archive_path.stat().st_size
        if archive_size <= 0 or archive_size > MAX_BACKUP_CONTAINER_BYTES:
            raise MemoryPortabilityError(
                "backup_too_large",
                "The selected backup exceeds the version-1 size limit.",
            )
        tail_size = min(archive_size, _ZIP_END_RECORD.size + _ZIP_MAX_COMMENT_BYTES)
        with archive_path.open("rb") as archive:
            archive.seek(archive_size - tail_size)
            tail = archive.read(tail_size)
            end_record = _find_zip_end_record(tail)
            if end_record is None:
                raise MemoryPortabilityError(
                    "backup_archive_invalid",
                    "The backup ZIP end record is invalid.",
                )
            end_offset_in_tail, values = end_record
            (
                _signature,
                disk_number,
                central_disk_number,
                entries_on_disk,
                total_entries,
                central_size,
                central_offset,
                _comment_size,
            ) = values
            if disk_number != 0 or central_disk_number != 0 or entries_on_disk != total_entries:
                raise MemoryPortabilityError(
                    "backup_archive_unsupported",
                    "Multi-disk ZIP backups are not supported.",
                )
            end_offset = archive_size - tail_size + end_offset_in_tail
            expected_central_end = end_offset
            has_zip64_sentinels = (
                total_entries == _ZIP_SENTINEL_16
                or central_size == _ZIP_SENTINEL_32
                or central_offset == _ZIP_SENTINEL_32
            )
            locator_offset = end_offset - _ZIP64_LOCATOR_RECORD.size
            locator_present = False
            if locator_offset >= 0:
                archive.seek(locator_offset)
                raw_locator = archive.read(_ZIP64_LOCATOR_RECORD.size)
                if (
                    len(raw_locator) == _ZIP64_LOCATOR_RECORD.size
                    and raw_locator[:4] == _ZIP64_LOCATOR_SIGNATURE
                ):
                    locator_present = True
                    (
                        _loc_sig,
                        eocd64_disk,
                        eocd64_offset,
                        total_disks,
                    ) = _ZIP64_LOCATOR_RECORD.unpack(raw_locator)
                    if eocd64_disk != 0 or total_disks != 1:
                        raise MemoryPortabilityError(
                            "backup_archive_unsupported",
                            "Multi-disk ZIP backups are not supported.",
                        )
                    if eocd64_offset + _ZIP64_END_RECORD.size > locator_offset:
                        raise MemoryPortabilityError(
                            "backup_archive_invalid",
                            "The backup ZIP64 end record has invalid bounds.",
                        )
                    archive.seek(eocd64_offset)
                    raw_eocd64 = archive.read(_ZIP64_END_RECORD.size)
                    if len(raw_eocd64) != _ZIP64_END_RECORD.size:
                        raise MemoryPortabilityError(
                            "backup_archive_invalid",
                            "The backup ZIP64 end record is truncated.",
                        )
                    (
                        eocd64_sig,
                        eocd64_size,
                        _ver_made,
                        ver_needed,
                        disk64,
                        cd_disk64,
                        entries_on_disk64,
                        total_entries64,
                        central_size64,
                        central_offset64,
                    ) = _ZIP64_END_RECORD.unpack(raw_eocd64)
                    if (
                        eocd64_sig != _ZIP64_END_SIGNATURE
                        or eocd64_size < 44
                        or ver_needed > _ZIP_MAX_VERSION_NEEDED
                        or eocd64_offset + 12 + eocd64_size != locator_offset
                    ):
                        raise MemoryPortabilityError(
                            "backup_archive_invalid",
                            "The backup ZIP64 end record is invalid.",
                        )
                    if (
                        disk64 != 0
                        or cd_disk64 != 0
                        or entries_on_disk64 != total_entries64
                    ):
                        raise MemoryPortabilityError(
                            "backup_archive_unsupported",
                            "Multi-disk ZIP backups are not supported.",
                        )
                    total_entries = total_entries64
                    central_size = central_size64
                    central_offset = central_offset64
                    expected_central_end = eocd64_offset
            if has_zip64_sentinels and not locator_present:
                raise MemoryPortabilityError(
                    "backup_archive_invalid",
                    "The backup ZIP64 end record is missing.",
                )
            if total_entries == 0 or total_entries > MAX_BACKUP_FILE_COUNT + 1:
                raise MemoryPortabilityError(
                    "backup_member_count_invalid",
                    "The backup contains an unsupported number of files.",
                )
            if central_size > MAX_ZIP_DIRECTORY_BYTES:
                raise MemoryPortabilityError(
                    "backup_archive_invalid",
                    "The backup ZIP directory exceeds its metadata limit.",
                )
            if central_offset + central_size != expected_central_end:
                raise MemoryPortabilityError(
                    "backup_archive_invalid",
                    "The backup ZIP directory has invalid bounds.",
                )
            archive.seek(central_offset)
            entries = _parse_zip_directory(archive, central_size=central_size)
            if len(entries) != total_entries:
                raise MemoryPortabilityError(
                    "backup_archive_invalid",
                    "The backup ZIP directory entry count is inconsistent.",
                )
            _validate_zip_local_records(
                archive,
                entries=entries,
                central_offset=central_offset,
            )
    except MemoryPortabilityError:
        raise
    except (OSError, struct.error) as exc:
        raise MemoryPortabilityError(
            "backup_archive_invalid",
            "The backup payload is not a valid ZIP archive.",
        ) from exc


def _find_zip_end_record(
    tail: bytes,
) -> tuple[int, tuple[bytes, int, int, int, int, int, int, int]] | None:
    search_end = len(tail)
    while True:
        offset = tail.rfind(_ZIP_END_SIGNATURE, 0, search_end)
        if offset < 0:
            return None
        if offset + _ZIP_END_RECORD.size <= len(tail):
            values = _ZIP_END_RECORD.unpack_from(tail, offset)
            if offset + _ZIP_END_RECORD.size + values[-1] == len(tail):
                return offset, values
        search_end = offset


def _parse_zip_directory(archive: BinaryIO, *, central_size: int) -> list[_DirectoryEntry]:
    remaining = central_size
    entries: list[_DirectoryEntry] = []
    while remaining:
        if remaining < _ZIP_CENTRAL_RECORD.size:
            raise MemoryPortabilityError(
                "backup_archive_invalid",
                "The backup ZIP directory is truncated.",
            )
        header = archive.read(_ZIP_CENTRAL_RECORD.size)
        if len(header) != _ZIP_CENTRAL_RECORD.size:
            raise MemoryPortabilityError(
                "backup_archive_invalid",
                "The backup ZIP directory is truncated.",
            )
        values = _ZIP_CENTRAL_RECORD.unpack(header)
        if values[0] != _ZIP_CENTRAL_SIGNATURE:
            raise MemoryPortabilityError(
                "backup_archive_invalid",
                "The backup ZIP directory contains an invalid entry.",
            )
        (
            _signature,
            _version_made,
            version_needed,
            flags,
            method,
            _modified_time,
            _modified_date,
            crc32,
            compressed_size,
            file_size,
            name_size,
            extra_size,
            comment_size,
            disk_start,
            _internal_attr,
            _external_attr,
            local_offset,
        ) = values
        variable_size = name_size + extra_size + comment_size
        record_size = _ZIP_CENTRAL_RECORD.size + variable_size
        if record_size > remaining:
            raise MemoryPortabilityError(
                "backup_archive_invalid",
                "A backup ZIP directory entry exceeds its bounds.",
            )
        name = archive.read(name_size)
        extra = archive.read(extra_size)
        archive.seek(comment_size, os.SEEK_CUR)
        remaining -= record_size
        if version_needed > _ZIP_MAX_VERSION_NEEDED:
            raise MemoryPortabilityError(
                "backup_archive_unsupported",
                "The backup ZIP uses an unsupported feature.",
            )
        file_size, compressed_size, local_offset, disk_start = _resolve_zip64_extra(
            extra,
            file_size=file_size,
            compressed_size=compressed_size,
            local_offset=local_offset,
            disk_start=disk_start,
            is_central=True,
        )
        if disk_start != 0:
            raise MemoryPortabilityError(
                "backup_archive_unsupported",
                "Multi-disk ZIP backups are not supported.",
            )
        if flags & ~_ZIP_ALLOWED_FLAGS or method not in _ZIP_ALLOWED_METHODS:
            raise MemoryPortabilityError(
                "backup_archive_unsupported",
                "The backup ZIP uses an unsupported feature.",
            )
        if file_size > MAX_BACKUP_MEMBER_BYTES or compressed_size > MAX_BACKUP_MEMBER_BYTES:
            raise MemoryPortabilityError(
                "backup_too_large",
                "A backup ZIP member exceeds the supported size limit.",
            )
        entries.append(
            {
                "name": name,
                "flags": flags,
                "method": method,
                "crc32": crc32,
                "compressed_size": compressed_size,
                "file_size": file_size,
                "local_offset": local_offset,
            }
        )
    return entries


def _validate_zip_local_records(
    archive: BinaryIO,
    *,
    entries: list[_DirectoryEntry],
    central_offset: int,
) -> None:
    intervals: list[tuple[int, int]] = []
    for entry in entries:
        local_offset = entry["local_offset"]
        if local_offset < 0 or local_offset + _ZIP_LOCAL_RECORD.size > central_offset:
            raise MemoryPortabilityError(
                "backup_archive_invalid",
                "A backup ZIP member has invalid local bounds.",
            )
        archive.seek(local_offset)
        header = archive.read(_ZIP_LOCAL_RECORD.size)
        if len(header) != _ZIP_LOCAL_RECORD.size:
            raise MemoryPortabilityError(
                "backup_archive_invalid",
                "A backup ZIP local record is truncated.",
            )
        values = _ZIP_LOCAL_RECORD.unpack(header)
        if values[0] != _ZIP_LOCAL_SIGNATURE:
            raise MemoryPortabilityError(
                "backup_archive_invalid",
                "A backup ZIP local record is invalid.",
            )
        (
            _signature,
            version_needed,
            flags,
            method,
            _modified_time,
            _modified_date,
            crc32,
            compressed_size,
            file_size,
            name_size,
            extra_size,
        ) = values
        name = archive.read(name_size)
        extra = archive.read(extra_size)
        if version_needed > _ZIP_MAX_VERSION_NEEDED:
            raise MemoryPortabilityError(
                "backup_archive_unsupported",
                "The backup ZIP uses an unsupported feature.",
            )
        file_size, compressed_size, _unused_offset, _unused_disk = _resolve_zip64_extra(
            extra,
            file_size=file_size,
            compressed_size=compressed_size,
            local_offset=0,
            disk_start=0,
            is_central=False,
        )
        if (
            flags != entry["flags"]
            or method != entry["method"]
            or crc32 != entry["crc32"]
            or compressed_size != entry["compressed_size"]
            or file_size != entry["file_size"]
            or name != entry["name"]
        ):
            raise MemoryPortabilityError(
                "backup_archive_invalid",
                "A backup ZIP local record does not match its directory.",
            )
        end = (
            local_offset
            + _ZIP_LOCAL_RECORD.size
            + name_size
            + extra_size
            + entry["compressed_size"]
        )
        if end > central_offset:
            raise MemoryPortabilityError(
                "backup_archive_invalid",
                "A backup ZIP member exceeds its local bounds.",
            )
        intervals.append((local_offset, end))
    intervals.sort()
    expected_offset = 0
    for start, end in intervals:
        if start != expected_offset or end < start:
            raise MemoryPortabilityError(
                "backup_archive_invalid",
                "The backup ZIP member layout is inconsistent.",
            )
        expected_offset = end
    if expected_offset != central_offset:
        raise MemoryPortabilityError(
            "backup_archive_invalid",
            "The backup ZIP member layout is inconsistent.",
        )


def _extract_zip_extra_payload(extra: bytes, target_id: int) -> bytes | None:
    offset = 0
    found: bytes | None = None
    while offset < len(extra):
        if offset + 4 > len(extra):
            raise MemoryPortabilityError(
                "backup_archive_invalid",
                "A backup ZIP extra field is truncated.",
            )
        field_id, field_size = struct.unpack_from("<HH", extra, offset)
        offset += 4
        if offset + field_size > len(extra):
            raise MemoryPortabilityError(
                "backup_archive_invalid",
                "A backup ZIP extra field exceeds its bounds.",
            )
        if field_id == target_id:
            if found is not None:
                raise MemoryPortabilityError(
                    "backup_archive_invalid",
                    "A backup ZIP header contains duplicate ZIP64 extra fields.",
                )
            found = extra[offset : offset + field_size]
        offset += field_size
    return found


def _resolve_zip64_extra(
    extra: bytes,
    *,
    file_size: int,
    compressed_size: int,
    local_offset: int,
    disk_start: int,
    is_central: bool,
) -> tuple[int, int, int, int]:
    payload = _extract_zip_extra_payload(extra, 0x0001)
    needs_file_size = file_size == _ZIP_SENTINEL_32
    needs_compressed = compressed_size == _ZIP_SENTINEL_32
    needs_offset = is_central and local_offset == _ZIP_SENTINEL_32
    needs_disk = is_central and disk_start == _ZIP_SENTINEL_16
    if payload is None:
        if needs_file_size or needs_compressed or needs_offset or needs_disk:
            raise MemoryPortabilityError(
                "backup_archive_invalid",
                "A backup ZIP64 header is missing its extended size metadata.",
            )
        return file_size, compressed_size, local_offset, disk_start

    cursor = 0
    # In local headers, APPNOTE requires both 64-bit sizes when ZIP64 extra is present.
    if needs_file_size or (not is_central and len(payload) >= 16 and not needs_compressed):
        if cursor + 8 > len(payload):
            raise MemoryPortabilityError(
                "backup_archive_invalid",
                "A backup ZIP64 extra field is truncated.",
            )
        file_size = struct.unpack_from("<Q", payload, cursor)[0]
        cursor += 8
    if needs_compressed or (not is_central and cursor == 8 and len(payload) >= 16):
        if cursor + 8 > len(payload):
            raise MemoryPortabilityError(
                "backup_archive_invalid",
                "A backup ZIP64 extra field is truncated.",
            )
        compressed_size = struct.unpack_from("<Q", payload, cursor)[0]
        cursor += 8
    if needs_offset:
        if cursor + 8 > len(payload):
            raise MemoryPortabilityError(
                "backup_archive_invalid",
                "A backup ZIP64 extra field is truncated.",
            )
        local_offset = struct.unpack_from("<Q", payload, cursor)[0]
        cursor += 8
    if needs_disk:
        if cursor + 4 > len(payload):
            raise MemoryPortabilityError(
                "backup_archive_invalid",
                "A backup ZIP64 extra field is truncated.",
            )
        disk_start = struct.unpack_from("<L", payload, cursor)[0]
        cursor += 4
    if cursor != len(payload):
        raise MemoryPortabilityError(
            "backup_archive_invalid",
            "A backup ZIP64 extra field has unexpected trailing bytes.",
        )
    return file_size, compressed_size, local_offset, disk_start


def _validate_member_names(infos: list[zipfile.ZipInfo]) -> dict[str, zipfile.ZipInfo]:
    by_name: dict[str, zipfile.ZipInfo] = {}
    folded_names: set[str] = set()
    file_paths: set[str] = set()
    total_bytes = 0
    for info in infos:
        name = str(info.filename)
        path = PurePosixPath(name)
        try:
            encoded_name = name.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise MemoryPortabilityError(
                "backup_member_invalid",
                "The backup contains a non-portable archive path.",
            ) from exc
        parts = path.parts
        mode = info.external_attr >> 16
        if (
            not name
            or "\\" in name
            or "\x00" in name
            or any(ord(character) < 32 for character in name)
            or path.is_absolute()
            or path.as_posix() != name
            or any(part in {"", ".", ".."} for part in parts)
            or len(encoded_name) > MAX_BACKUP_PATH_BYTES
            or len(parts) > MAX_BACKUP_PATH_DEPTH
            or any(len(part.encode("utf-8")) > MAX_BACKUP_COMPONENT_BYTES for part in parts)
            or info.is_dir()
            or (mode and stat.S_IFMT(mode) != stat.S_IFREG)
            or info.flag_bits & ~_ZIP_ALLOWED_FLAGS
            or info.compress_type not in _ZIP_ALLOWED_METHODS
            or info.file_size < 0
            or info.file_size > MAX_BACKUP_MEMBER_BYTES
            or info.compress_size < 0
        ):
            raise MemoryPortabilityError(
                "backup_member_invalid",
                "The backup contains an unsafe archive member.",
            )
        if info.file_size > 0 and info.compress_size == 0:
            raise MemoryPortabilityError(
                "backup_compression_invalid",
                "A backup member has invalid compressed bounds.",
            )
        if (
            info.file_size > 1024 * 1024
            and info.file_size > info.compress_size * MAX_COMPRESSION_RATIO
        ):
            raise MemoryPortabilityError(
                "backup_compression_invalid",
                "A backup member has an unsafe compression ratio.",
            )
        folded = name.casefold()
        if name in by_name or folded in folded_names:
            raise MemoryPortabilityError(
                "backup_member_duplicate",
                "The backup contains duplicate file paths.",
            )
        for index in range(1, len(parts)):
            if "/".join(parts[:index]).casefold() in file_paths:
                raise MemoryPortabilityError(
                    "backup_member_invalid",
                    "A backup path is nested below another file.",
                )
        if any(existing.startswith(f"{folded}/") for existing in folded_names):
            raise MemoryPortabilityError(
                "backup_member_invalid",
                "A backup file conflicts with an existing path.",
            )
        by_name[name] = info
        folded_names.add(folded)
        file_paths.add(folded)
        total_bytes += info.file_size
        if total_bytes > MAX_BACKUP_UNCOMPRESSED_BYTES + MAX_BACKUP_MANIFEST_BYTES:
            raise MemoryPortabilityError(
                "backup_too_large",
                "The backup expands beyond the supported size.",
            )
    return by_name


def extract_vault_member(
    archive: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    destination: Path,
    expected_bytes: int,
) -> str:
    digest = hashlib.sha256()
    written = 0
    try:
        with (
            archive.open(info, "r") as input_handle,
            open_private_exclusive(destination) as output_handle,
        ):
            while chunk := input_handle.read(1024 * 1024):
                written += len(chunk)
                if written > expected_bytes:
                    raise MemoryPortabilityError(
                        "backup_size_invalid",
                        "A backup file expanded beyond its declared size.",
                    )
                digest.update(chunk)
                output_handle.write(chunk)
            output_handle.flush()
            os.fsync(output_handle.fileno())
    except MemoryPortabilityError:
        destination.unlink(missing_ok=True)
        raise
    except (OSError, RuntimeError, zipfile.BadZipFile) as exc:
        destination.unlink(missing_ok=True)
        raise MemoryPortabilityError(
            "backup_member_invalid",
            "A backup file could not be extracted safely.",
        ) from exc
    if written != expected_bytes:
        destination.unlink(missing_ok=True)
        raise MemoryPortabilityError(
            "backup_size_invalid",
            "A backup file size does not match its manifest.",
        )
    return digest.hexdigest()
