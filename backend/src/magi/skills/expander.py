"""Expand user-invoked skills without executing a model or external command."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from .loader import SkillLoader
from .provider import resolve_skill_loader
from .template import render_skill_template


@dataclass(slots=True)
class SkillExpansion:
    name: str
    rendered_prompt: str
    invocation_text: str
    description: str
    argument_hint: str | None
    allowed_tools: list[str] | None
    context_mode: str | None  # "fork" | None
    user_invocable: bool
    content_hash: str


def expand_skill(
    *,
    skill_name: str,
    arguments: list[str] | None = None,
    user_id: str = "",
    session_id: str = "",
    workspace: str | None = None,
    loader: SkillLoader | None = None,
) -> SkillExpansion | None:
    """Return a rendered SkillExpansion or None if the skill isn't found."""
    args = list(arguments or [])
    skill_loader = loader or resolve_skill_loader()
    skill = skill_loader.load_skill(skill_name)
    if skill is None:
        return None
    rendered = render_skill_template(
        skill.prompt_template,
        args,
        user_id=user_id,
        session_id=session_id,
        workspace=workspace,
    )
    invocation = f"/{skill_name}" + (f" {' '.join(args)}" if args else "")
    return SkillExpansion(
        name=skill_name,
        rendered_prompt=rendered,
        invocation_text=invocation,
        description=skill.frontmatter.description or "",
        argument_hint=skill.frontmatter.argument_hint,
        allowed_tools=list(skill.frontmatter.allowed_tools or []) or None,
        context_mode=skill.frontmatter.context,
        user_invocable=skill.frontmatter.user_invocable,
        content_hash=hashlib.sha256(
            skill.prompt_template.encode("utf-8")
        ).hexdigest(),
    )
