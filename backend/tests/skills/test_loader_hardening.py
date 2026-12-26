"""Skill loading is declarative, bounded and scoped to the owning directory."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from magi.skills.indexer import SkillIndexer
from magi.skills.loader import SkillLoader, MAX_SKILL_BODY_BYTES


def _write_skill(root: Path, name: str, body: str, frontmatter_extra: str = "") -> Path:
    skill_dir = root / name
    skill_dir.mkdir(parents=True, exist_ok=True)
    skill = skill_dir / "SKILL.md"
    extra_line = f"\n{frontmatter_extra}" if frontmatter_extra else ""
    skill.write_text(
        f"---\nname: {name}\ndescription: test{extra_line}\n---\n{body}\n",
        encoding="utf-8",
    )
    return skill_dir


@pytest.fixture
def loader_with_root(tmp_path):
    indexer = SkillIndexer(skill_locations=[tmp_path])
    yield tmp_path, indexer


def test_file_reference_inlines_when_inside_skill_dir(loader_with_root):
    root, indexer = loader_with_root
    skill_dir = _write_skill(root, "ok-skill", "See: [doc](allowed.txt)")
    (skill_dir / "allowed.txt").write_text("INSIDE", encoding="utf-8")

    indexer.scan_all()
    skill = SkillLoader(indexer).load_skill("ok-skill")
    assert skill is not None
    assert "INSIDE" in skill.prompt_template


def test_file_reference_rejected_on_traversal(loader_with_root, monkeypatch):
    root, indexer = loader_with_root
    outside = root / "outside.txt"
    outside.write_text("PRIVATE-CANARY", encoding="utf-8")
    directory = _write_skill(
        root, "traversal-skill", "See: [secret](../outside.txt) and [inside](inside.txt)"
    )
    (directory / "inside.txt").write_text("ALLOWED-CANARY", encoding="utf-8")
    original = Path.read_text
    accessed = []

    def read(path, *args, **kwargs):
        accessed.append(path.resolve())
        return original(path, *args, **kwargs)

    indexer.scan_all()
    monkeypatch.setattr(Path, "read_text", read)
    skill = SkillLoader(indexer).load_skill("traversal-skill")
    assert skill is not None
    assert "[secret](../outside.txt)" in skill.prompt_template
    assert "PRIVATE-CANARY" not in skill.prompt_template
    assert "ALLOWED-CANARY" in skill.prompt_template
    assert outside.resolve() not in accessed
    assert (directory / "inside.txt").resolve() in accessed


def test_file_reference_rejected_on_absolute_path(loader_with_root):
    root, indexer = loader_with_root
    _write_skill(root, "abs-skill", "See: [secret](/etc/passwd)")
    indexer.scan_all()
    skill = SkillLoader(indexer).load_skill("abs-skill")
    assert skill is not None
    assert "[secret](/etc/passwd)" in skill.prompt_template
    assert "root:" not in skill.prompt_template


def test_file_reference_rejected_on_symlink_escape(tmp_path, loader_with_root):
    root, indexer = loader_with_root
    skill_dir = _write_skill(root, "symlink-skill", "See: [bad](link)")

    outside = tmp_path.parent / f"outside_{os.getpid()}.txt"
    try:
        outside.write_text("EXFIL", encoding="utf-8")
        (skill_dir / "link").symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks not supported on this platform")

    indexer.scan_all()
    skill = SkillLoader(indexer).load_skill("symlink-skill")
    try:
        assert skill is not None
        assert "EXFIL" not in skill.prompt_template
    finally:
        try:
            outside.unlink()
        except FileNotFoundError:
            pass


@pytest.mark.parametrize("enabled", [None, "1"])
def test_commands_remain_literal_during_loading(loader_with_root, monkeypatch, enabled):
    from unittest.mock import Mock

    if enabled:
        monkeypatch.setenv("MAGI_SKILLS_ALLOW_COMMAND_RESOLUTION", enabled)
    else:
        monkeypatch.delenv("MAGI_SKILLS_ALLOW_COMMAND_RESOLUTION", raising=False)
    root, indexer = loader_with_root
    _write_skill(root, "cmd-skill", "Tag: !`echo SHOULD-NOT-RUN`")
    indexer.scan_all()
    subprocess_run = Mock(side_effect=AssertionError("Unexpected shell execution"))
    monkeypatch.setattr("subprocess.run", subprocess_run)
    skill = SkillLoader(indexer).load_skill("cmd-skill")
    assert skill is not None
    assert "!`echo SHOULD-NOT-RUN`" in skill.prompt_template
    subprocess_run.assert_not_called()


def test_body_truncated_when_oversize(loader_with_root, caplog):
    root, indexer = loader_with_root
    big = "A" * (MAX_SKILL_BODY_BYTES + 4096)
    _write_skill(root, "big-skill", big)
    indexer.scan_all()
    skill = SkillLoader(indexer).load_skill("big-skill")
    assert skill is not None
    encoded = skill.prompt_template.encode("utf-8")
    # Truncated to the cap plus the appended marker.
    assert len(encoded) < MAX_SKILL_BODY_BYTES + 200
    assert "truncated at" in skill.prompt_template


def test_unreadable_policy_after_indexing_fails_closed(loader_with_root):
    root, indexer = loader_with_root
    directory = _write_skill(root, "changed-yaml", "original body")
    indexer.scan_all()
    skill_file = directory / "SKILL.md"
    skill_file.write_text(
        "---\nname: changed-yaml\ndescription: ok\n: : invalid\n---\nretained body\n",
        encoding="utf-8",
    )
    skill = SkillLoader(indexer).load_skill("changed-yaml")
    assert skill is None


def test_reference_expansion_is_bounded_and_never_loads_unreferenced_files(loader_with_root, monkeypatch):
    root, indexer = loader_with_root
    directory = _write_skill(root, "bounded", "[one](data.md) [two](data.md)")
    (directory / "data.md").write_text("字" * (MAX_SKILL_BODY_BYTES // 4))
    (directory / "examples").mkdir()
    (directory / "examples" / "unused.txt").write_text("private")
    indexer.scan_all()
    opened = []
    read_text = Path.read_text

    def read(path, *args, **kwargs):
        opened.append(path.name)
        return read_text(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read)
    skill = SkillLoader(indexer).load_skill("bounded")
    assert skill and "字" in skill.prompt_template and "[two](data.md)" in skill.prompt_template
    assert len(skill.prompt_template.encode()) <= MAX_SKILL_BODY_BYTES
    assert opened == ["SKILL.md", "data.md"]


@pytest.mark.parametrize("policy", [
    "disable-model-invocation: 'no'", "user-invocable: 1",
    "disable-model-invocation: true\ndisable_model_invocation: false",
])
def test_invalid_invocation_policy_is_not_indexed(loader_with_root, policy):
    root, indexer = loader_with_root
    _write_skill(root, "bad", "body", policy)
    assert not indexer.scan_all()
