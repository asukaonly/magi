"""Identity binding and public-only disambiguation for reference research."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from typing import Any

from pydantic import ValidationError

from .models import ReferenceIdentity

_ACCOUNT = re.compile(
    r"(?:(?<![a-z0-9_.+-])@|(?:账号|帐号|uid\b|\bhandle\b|\baccount\b|\bid\b)"
    r"\s*(?:[:=]|是|为|\s)\s*@?)([\w.-]{1,64})(?![\w.@-])"
)
_PRIVATE = re.compile(
    r"https?://|www\.|[\w.+-]+@[\w.-]+\.[\w.-]+|(?:\d[ -]?){9,}|"
    r"电话|住址|地址|手机|微信|邮箱|我[们的家朋友同]|私[聊人密]|密码|联系|"
    r"\b(?:my|our|private|contact|phone|address|email|password|wechat)\b",
    re.I,
)


def normalize(text: str | None) -> str:
    """Normalize presentation differences without inferring aliases."""
    return " ".join(unicodedata.normalize("NFKC", text or "").casefold().split())


def account_handles(context: str | None) -> set[str]:
    return {value.rstrip(".") for value in _ACCOUNT.findall(normalize(context))}


def clean_public_clues(text: str | None) -> str:
    """Drop clauses containing contact details, links or private context before lookup."""
    return " ".join(
        part.strip()
        for part in re.split(r"[，,。；;\n]", text or "")
        if part.strip() and not _PRIVATE.search(unicodedata.normalize("NFKC", part))
    )[:240]


def public_identity(identity: ReferenceIdentity) -> dict[str, Any]:
    """Include the user's public disambiguation clues, never creative constraints."""
    return {**identity.model_dump(), "context": clean_public_clues(identity.context) or None}


def _scope(identity: ReferenceIdentity) -> tuple[str, ...]:
    return (
        identity.source_kind,
        normalize(identity.name),
        normalize(identity.work_title),
        normalize(identity.version),
    )


def _aliases(values: list[str]) -> list[str]:
    return sorted({normalize(v) for v in values if v.strip()})


def build_reference_fingerprint(identity: ReferenceIdentity) -> str:
    """Bind a selection to the complete confirmed public identity, never a model guess."""
    payload = json.dumps(
        [
            *_scope(identity),
            normalize(identity.context),
            _aliases(identity.aliases),
            _aliases(identity.work_aliases),
        ],
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


def identity_matches(confirmed: ReferenceIdentity, observed: ReferenceIdentity) -> bool:
    """Allow descriptive elaboration, never replace a selected identifier or scope."""
    if _scope(confirmed) != _scope(observed):
        return False
    for key in ("aliases", "work_aliases"):
        if key in observed.model_fields_set and _aliases(getattr(observed, key)) != _aliases(
            getattr(confirmed, key)
        ):
            return False
    if account_handles(confirmed.context) != account_handles(observed.context):
        return False
    previous, current = normalize(confirmed.context), normalize(observed.context)
    return previous in current


def parse_identity(value: Any) -> ReferenceIdentity | None:
    """Do not silently fill missing or invalid observed fields from the selection."""
    if not isinstance(value, dict):
        return None
    try:
        candidate = ReferenceIdentity.model_validate(value)
    except ValidationError:
        return None
    return candidate if candidate.name.strip() else None
