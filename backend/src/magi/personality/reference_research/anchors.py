"""Find user-confirmed names and scope markers in the retrieved text."""

from __future__ import annotations

import re

from .identity import account_handles, normalize
from .models import ReferenceIdentity

_CJK_GAP = re.compile(r"(?<=[\u3040-\u30ff\u3400-\u9fff]) +(?=[\u3040-\u30ff\u3400-\u9fff])")


def _literal(text: str) -> str:
    return _CJK_GAP.sub("", normalize(text).replace("・", "·"))


def _present(body: str, label: str) -> bool:
    token = _literal(label).strip("《》「」『』“”").lstrip("@")
    if not any(char.isalnum() for char in token):
        return False
    # Latin names and handles must not match an unrelated longer word.
    left = r"(?<![a-z0-9_])" if token[0].isascii() else ""
    right = r"(?![a-z0-9_])" if token[-1].isascii() else ""
    return re.search(left + re.escape(token) + right, body) is not None


def subject_in_text(identity: ReferenceIdentity, text: str, *, require_scope: bool) -> bool:
    """Check literal anchors, independently of model-suggested translations."""
    body = _literal(text)
    if not any(_present(body, name) for name in [identity.name, *identity.aliases]):
        return False
    if not require_scope:
        return True
    if identity.work_title and not any(
        _present(body, work) for work in [identity.work_title, *identity.work_aliases]
    ):
        return False
    if identity.version and not _present(body, identity.version):
        return False
    return all(
        re.search(r"(?<![a-z0-9_.-])" + re.escape(handle) + r"(?![a-z0-9_-]|\.[a-z0-9_])", body)
        for handle in account_handles(identity.context)
    )
