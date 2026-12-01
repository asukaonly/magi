import importlib.util
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[3]
SPEC = importlib.util.spec_from_file_location("file_size_ratchet", ROOT / "scripts/check-file-size-ratchet.py")
ratchet = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ratchet)


def write_source(root, name, lines):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("x\n" * lines, encoding="utf-8")


@pytest.mark.parametrize("name", [
    "backend/src/magi/db/models.py", "chat-storage/src/chat.py", "sdk/src/tool.py",
    "frontend/src/api/model.ts", "frontend/src/pages/Home.tsx",
    "frontend/src-tauri/src/host.rs", "crates/gateway/src/api/request.rs",
])
def test_new_and_existing_files_obey_their_ceiling(tmp_path, name):
    write_source(tmp_path, name, 800)
    assert ratchet.check(tmp_path, {}) == []
    write_source(tmp_path, name, 801)
    assert ratchet.check(tmp_path, {}) == [f"{name}: 801 lines exceeds 800"]
    assert ratchet.check(tmp_path, {name: 801}) == []
    write_source(tmp_path, name, 802)
    assert ratchet.check(tmp_path, {name: 801}) == [f"{name}: 802 lines exceeds 801"]


def test_only_production_files_are_checked(tmp_path):
    for name in (
        "backend/src/magi/db/migrations/chat/versions/schema.py", "frontend/src/__tests__/test.tsx",
        "frontend/src/api/generated/contract.ts", "frontend/src-tauri/src/host/tests.rs",
        "crates/gateway/src/tests.rs", "crates/gateway/tests/example.rs", "crates/gateway/build.rs",
    ):
        write_source(tmp_path, name, 801)
    assert ratchet.check(tmp_path, {}) == []


def test_removed_files_cannot_lend_their_allowance_to_a_replacement(tmp_path):
    name = "sdk/src/old.py"
    assert ratchet.check(tmp_path, {name: 900}) == [f"{name}: remove obsolete ceiling"]


def test_changes_can_only_reduce_existing_allowances():
    prior = {"sdk/src/a.py": 1100, "sdk/src/b.py": 900}
    assert ratchet.raised_ceilings({"sdk/src/a.py": 950}, prior) == []
    assert ratchet.raised_ceilings({"sdk/src/b.py": 910, "sdk/src/c.py": 801}, prior) == [
        "sdk/src/b.py: ceiling raised from 900 to 910",
        "sdk/src/c.py: ceiling raised from 800 to 801",
    ]
