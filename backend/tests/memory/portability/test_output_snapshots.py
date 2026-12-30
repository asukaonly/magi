"""Exercise the lifetime of private staging for both portability outputs."""

from unittest.mock import AsyncMock, Mock

import pytest
from pydantic import ValidationError

from magi.memory.portability import service as module
from magi.memory.portability.models import SnapshotBundle
from magi.utils.runtime import RuntimePaths


@pytest.mark.asyncio
@pytest.mark.parametrize(("kind", "include_l0", "phase"), [
    ("backup", True, "packaging"),
    ("export", True, "exporting"),
    ("export", False, "exporting"),
])
@pytest.mark.parametrize("fail_during", ["progress", "write"])
async def test_output_failure_discards_private_staging(
    tmp_path, monkeypatch, kind, include_l0, phase, fail_during
):
    service = module.MemoryPortabilityService(runtime_paths=RuntimePaths(tmp_path / "home"))
    staging = tmp_path / "private"
    staging.mkdir()
    (staging / "record").write_text("local")
    snapshot = SnapshotBundle(root=staging, files=[], schema_revisions={}, counts={"events": 2})
    prepare = AsyncMock(return_value=snapshot)
    monkeypatch.setattr(service, "_create_consistent_snapshot", prepare)

    def progress(_operation_id, **values):
        if values["phase"] == phase and fail_during == "progress":
            raise OSError("progress")

    update = Mock(side_effect=progress)
    monkeypatch.setattr(service.operations, "update", update)
    write = Mock(side_effect=OSError("write"))
    monkeypatch.setattr(module, "build_memory_backup" if kind == "backup" else "build_readable_export", write)

    with pytest.raises(OSError, match=fail_during):
        if kind == "backup":
            await service._run_backup(
                operation_id="id", destination_directory=tmp_path, encryption="none", password=None,
            )
        else:
            await service._run_export(operation_id="id", destination_directory=tmp_path, include_l0=include_l0)

    prepare.assert_awaited_once()
    options = prepare.await_args.kwargs
    assert options["include_l0"] is include_l0
    assert options["include_vault"] is (kind == "backup")
    assert [call.kwargs["phase"] for call in update.call_args_list] == ["snapshotting", phase]
    assert update.call_args.kwargs["record_counts"] == {"events": 2}
    assert write.call_count == int(fail_during == "write")
    assert not staging.exists()


@pytest.mark.asyncio
@pytest.mark.parametrize("manifest", [{}, {"source_counts": {"events": True}}, {"source_counts": {"events": "2"}}])
async def test_invalid_counts_never_publish_a_fabricated_success(tmp_path, monkeypatch, manifest):
    service = module.MemoryPortabilityService(runtime_paths=RuntimePaths(tmp_path / "home"))
    staging = tmp_path / "private"
    staging.mkdir()
    snapshot = SnapshotBundle(root=staging, files=[], schema_revisions={}, counts={"events": 2})
    monkeypatch.setattr(service, "_create_consistent_snapshot", AsyncMock(return_value=snapshot))
    monkeypatch.setattr(service.operations, "update", Mock())
    succeed = Mock()
    monkeypatch.setattr(service.operations, "succeed", succeed)
    output = tmp_path / "archive"
    output.touch()
    monkeypatch.setattr(module, "build_readable_export", Mock(return_value=(output, manifest)))
    with pytest.raises(ValidationError):
        await service._run_export(operation_id="id", destination_directory=tmp_path, include_l0=False)
    succeed.assert_not_called()
    assert not staging.exists()
