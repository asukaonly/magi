"""Tests for skill expander."""

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from magi.skills.expander import expand_skill
from magi.skills.schema import SkillContent, SkillFrontmatter


def _fake_skill(prompt: str, **fm_overrides) -> SkillContent:
    fm_kwargs = {"name": "demo", "description": "Demo skill"}
    fm_kwargs.update(fm_overrides)
    fm = SkillFrontmatter(**fm_kwargs)
    return SkillContent(
        name=fm.name,
        frontmatter=fm,
        prompt_template=prompt,
        source_file=Path("/tmp/skill.md"),
    )


def _loader_returning(skill: SkillContent | None) -> MagicMock:
    loader = MagicMock()
    loader.load_skill.return_value = skill
    return loader


def test_returns_none_when_skill_not_found():
    loader = _loader_returning(None)
    assert expand_skill(skill_name="missing", loader=loader) is None


def test_argument_substitution_and_invocation_matrix():
    for template, arguments, rendered, invocation in [
        ("Hello $0, you ran $@.", ["world"], "Hello world, you ran world.", "/demo world"),
        ("hi", [], "hi", "/demo"),
        ("got $ARGUMENTS", ["a", "b"], "got a b", "/demo a b"),
        ("count=$#", ["a", "b", "c"], "count=3", "/demo a b c"),
    ]:
        loader = _loader_returning(_fake_skill(template))
        out = expand_skill(skill_name="demo", arguments=arguments, loader=loader)
        assert out is not None
        assert (out.rendered_prompt, out.invocation_text) == (rendered, invocation)
        loader.load_skill.assert_called_once_with("demo")


def test_user_session_id_substitution():
    loader = _loader_returning(_fake_skill("user=${user_id} session=${session_id}"))
    out = expand_skill(
        skill_name="demo",
        loader=loader,
        user_id="alice",
        session_id="s1",
    )
    assert out.rendered_prompt == "user=alice session=s1"


def test_propagates_metadata():
    loader = _loader_returning(
        _fake_skill(
            "x",
            argument_hint="<file>",
            allowed_tools=["read_file", "list_files"],
            context="fork",
        )
    )
    out = expand_skill(skill_name="demo", loader=loader)
    assert out.argument_hint == "<file>"
    assert out.allowed_tools == ["read_file", "list_files"]
    assert out.context_mode == "fork"
    assert out.user_invocable is True


@pytest.mark.asyncio
async def test_runner_and_slash_expansion_use_one_non_recursive_pass(tmp_path, monkeypatch):
    from magi.skills.runner import SkillRunner

    monkeypatch.setenv("SENSITIVE", "private")
    workspace = str(tmp_path / "$SENSITIVE")
    template = (
        "$10 $1 $0 $11 $12 $# ${session_id} ${user_id} ${PWD} "
        "$ARGUMENTS | $@ | ${SENSITIVE} ${HOME} $argumentS $ARGUMENTS_SUFFIX"
    )
    arguments = ["$1", "${session_id}", *map(str, range(2, 10)), "$@", "eleven"]
    joined = " ".join(arguments)
    expected = (
        "$@ ${session_id} $1 eleven $12 12 session owner " + workspace
        + " " + joined + " | " + joined + " | ${SENSITIVE} ${HOME} $argumentS $ARGUMENTS_SUFFIX"
    )
    loader = _loader_returning(_fake_skill(template))
    expanded = expand_skill(
        skill_name="demo", arguments=arguments, loader=loader, workspace=workspace, session_id="session", user_id="owner",
    )
    result = await SkillRunner(loader=loader).execute(
        "demo", arguments=arguments,
        context={
            "session_id": "session", "user_id": "owner", "workspace": workspace,
            "env_vars": {"SENSITIVE": "private", "user_id": "untrusted"},
        },
    )
    assert result.success
    assert expanded.rendered_prompt == result.content == expected


@pytest.mark.asyncio
async def test_expansion_budget_includes_substituted_utf8_text():
    from magi.skills.runner import SkillRunner
    from magi.skills.template import SkillTemplateError

    loader = _loader_returning(_fake_skill("$0" * 1000))
    args = ["你" * 100]
    with pytest.raises(SkillTemplateError, match="document budget"):
        expand_skill(skill_name="demo", arguments=args, loader=loader)
    result = await SkillRunner(loader=loader).execute("demo", arguments=args)
    assert not result.success and "document budget" in result.error
