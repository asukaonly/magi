"""Load the current skill document without running embedded code."""

from __future__ import annotations

import logging
import re
from pathlib import Path

from .indexer import SkillIndexer
from .schema import SkillContent

logger = logging.getLogger(__name__)

MAX_SKILL_BODY_BYTES = 256 * 1024


class SkillLoader:
    """Resolve explicit local references within a single bounded document."""

    def __init__(self, indexer: SkillIndexer | None = None):
        self.indexer = indexer or SkillIndexer()

    def load_skill(self, name: str) -> SkillContent | None:
        """Consult the current index and revalidate the exact file to be rendered."""
        metadata = self.indexer.get_metadata(name)
        if metadata is None:
            return None
        source = metadata.directory / "SKILL.md"
        document = self.indexer.read_skill(source)
        if document is None:
            return None
        frontmatter, body = document
        bounded = self._enforce_body_size_limit(body, source)
        return SkillContent(
            name=name, frontmatter=frontmatter,
            prompt_template=self._resolve_file_references(bounded, metadata.directory),
            source_file=source,
        )

    def _enforce_body_size_limit(self, body: str, skill_file: Path) -> str:
        """Cap the SKILL.md body so a runaway file cannot exhaust the model context.

        The limit is measured in UTF-8 bytes (closer to what the LLM
        tokenizer cares about than character count for non-ASCII text).
        When exceeded, the body is truncated and a marker is appended so
        the model can see the cut happened — silent truncation would hide
        the problem.
        """
        encoded = body.encode("utf-8")
        if len(encoded) <= MAX_SKILL_BODY_BYTES:
            return body
        logger.warning(
            "SKILL.md body %s exceeds %d bytes (got %d); truncating",
            skill_file,
            MAX_SKILL_BODY_BYTES,
            len(encoded),
        )
        marker = f"\n\n<!-- SKILL.md truncated at {MAX_SKILL_BODY_BYTES} bytes by magi -->\n"
        return encoded[:MAX_SKILL_BODY_BYTES - len(marker)].decode("utf-8", errors="ignore") + marker

    def _resolve_file_references(self, content: str, skill_dir: Path) -> str:
        """Leave links as Markdown if the file is unreadable, outside scope or too large."""
        root = skill_dir.resolve()
        remaining = MAX_SKILL_BODY_BYTES - len(content.encode("utf-8"))

        def expand(match: re.Match[str]) -> str:
            nonlocal remaining
            name = match[1]
            if name.startswith(("http://", "https://", "mailto:")) or remaining <= 0:
                return match[0]
            target = self._resolve_safe_skill_file_reference(name, skill_dir, root)
            if target is None or not target.is_file():
                return match[0]
            try:
                budget = remaining + len(match[0].encode("utf-8"))
                if target.stat().st_size > budget:
                    return match[0]
                value = target.read_text(encoding="utf-8")
                if name.endswith(".md"):
                    value = "\n```\n" + value + "\n```\n"
                cost = len(value.encode("utf-8"))
                if cost > budget:
                    return match[0]
                remaining = budget - cost
                return value
            except (OSError, UnicodeError):
                logger.warning("Unable to load referenced skill file %s", name)
                return match[0]

        return re.sub(r"\[[^\]]*\]\(([^)]+)\)", expand, content)

    @staticmethod
    def _resolve_safe_skill_file_reference(
        filename: str,
        skill_dir: Path,
        skill_dir_resolved: Path,
    ) -> Path | None:
        try:
            candidate = Path(filename)
        except (ValueError, OSError):
            return None
        if candidate.is_absolute():
            logger.warning(
                "Rejecting absolute SKILL.md file reference: %s (skill_dir=%s)",
                filename,
                skill_dir_resolved,
            )
            return None

        try:
            resolved = (skill_dir / filename).resolve()
        except (OSError, RuntimeError) as exc:
            logger.warning("SKILL.md file reference unresolvable: %s (%s)", filename, exc)
            return None
        try:
            resolved.relative_to(skill_dir_resolved)
        except ValueError:
            logger.warning(
                "Rejecting out-of-tree SKILL.md file reference: %s -> %s (skill_dir=%s)",
                filename,
                resolved,
                skill_dir_resolved,
            )
            return None
        return resolved
