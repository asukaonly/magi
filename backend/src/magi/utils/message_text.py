"""Plain visible text shared by message preparation and model diagnostics."""

from collections.abc import Mapping


def extract_text_content(content: object) -> str:
    """Read typed text blocks only. Never stringify binary or native protocol data."""
    if isinstance(content, str):
        return content.strip()
    if not isinstance(content, list):
        return ""
    return "\n".join(
        text.strip() for block in content
        if isinstance(block, Mapping) and block.get("type") == "text"
        and isinstance(text := block.get("text"), str) and text.strip()
    )
