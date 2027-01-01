"""Configure a local test recipient without changing the production review contract."""
from typing import Any
from urllib.parse import urlsplit

import pytest

from magi.llm.openai import OpenAIAdapter


def local_url(url: str) -> str:
    parsed = urlsplit(url)
    assert parsed.scheme in {"http", "https"} and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
    assert not (parsed.username or parsed.password or parsed.query or parsed.fragment)
    return url


def local_adapter(url: str, model: str, effort: str, monkeypatch: pytest.MonkeyPatch) -> OpenAIAdapter:
    assert effort in {"", "none", "low", "medium", "high"}
    adapter = OpenAIAdapter(api_key="local", model=model, base_url=local_url(url))
    if effort:
        # Configure the local provider without changing the prompt or tool policy.
        completions = adapter._client.chat.completions
        create = completions.create

        async def configured_create(**kwargs: Any) -> Any:
            if not kwargs.get("tools") and kwargs.get("response_format", {}).get("type") == "json_object":
                kwargs["reasoning_effort"] = effort
            return await create(**kwargs)

        monkeypatch.setattr(completions, "create", configured_create)
    return adapter
