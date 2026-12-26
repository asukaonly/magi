"""Local JSON Schema contracts for host tools and plugin operations."""

from __future__ import annotations

import json
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry
from referencing.exceptions import Unresolvable
from referencing.jsonschema import DRAFT202012


def compile_local_schema(schema: dict[str, Any]) -> Draft202012Validator:
    """Reject remote references; validating tool data must never fetch URLs."""

    json.dumps(schema, allow_nan=False)
    Draft202012Validator.check_schema(schema)
    pending = [DRAFT202012.create_resource(schema)]
    while pending:
        resource = pending.pop()
        if isinstance(resource.contents, dict):
            for key in ("$ref", "$dynamicRef"):
                ref = resource.contents.get(key)
                if ref is not None and (not isinstance(ref, str) or not ref.startswith("#")):
                    raise ValueError("JSON schemas may only reference local definitions")
            pending.extend(resource.subresources())
    # A registry with no retriever also fences references hidden in extensions.
    return Draft202012Validator(schema, format_checker=FormatChecker(), registry=Registry())


def validate_json(validator: Draft202012Validator, value: Any) -> None:
    """Check JSON representation and the exact declared contract."""
    json.dumps(value, allow_nan=False)
    try:
        validator.validate(value)
    except (Unresolvable, RecursionError) as exc:
        raise ValueError("Unresolvable local JSON schema reference") from exc
