"""HTTP API contract tests for POST /api/chat/preview."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from magi.api.routers import chat_preview_routes
from magi.api.routers.chat_preview_routes import build_default_chat_preview_router
from magi.config.models import (
    LLMProviderSettings,
    LLMScenario,
    LLMSelectionSettings,
    LLMSettings,
)
from magi.personality.loader import PersonalityConfig


def _persona_config(name: str = "Nova") -> PersonalityConfig:
    return PersonalityConfig.from_dict(
        {
            "name": name,
            "identity_core": {
                "identity_statement": "A calm, curious companion.",
                "values_loved": ["honesty"],
                "attention_biases": ["the user's emotional tone"],
            },
            "idiolect": {
                "sentence_style": "Short and warm.",
                "structural_quirks": ["Uses short chat messages."],
                "chattiness": 0.8,
            },
            "registers": {
                "chat": {
                    "description": "Ordinary conversation",
                    "behavior": "Use short sentences and a quick rhythm.",
                    "examples": ["[User: hi]\n* Good: hey."],
                }
            },
        }
    )


def _llm_settings(api_key: str) -> LLMSettings:
    provider = LLMProviderSettings(
        enabled=True,
        provider_type="openai",
        api_key=api_key,
    )
    provider.services.chat.api_key = api_key
    return LLMSettings(
        providers={"openai": provider},
        selections={
            LLMScenario.AUXILIARY.value: LLMSelectionSettings(
                provider_id="openai",
                model="gpt-5.6-mini",
            ),
            LLMScenario.CORE.value: LLMSelectionSettings(
                provider_id="openai",
                model="gpt-5.6",
            ),
        },
    )


@pytest.fixture
def app_with_preview():
    async def fake_llm(*, system_prompt, messages, model):
        for chunk in ["hi", " ", "there"]:
            yield chunk

    def fake_loader(seed_slug: str, locale: str) -> PersonalityConfig:
        if seed_slug == "ghost":
            raise ValueError("unknown seed: ghost")
        return _persona_config(f"{seed_slug}-{locale}")

    # The LLM deps now receive the request's optional ``llm_override``; the
    # fakes ignore it but must accept the positional arg.
    def fake_core_model(llm_override=None) -> str:
        return "test-core-model"

    app = FastAPI()
    app.include_router(
        build_default_chat_preview_router(
            persona_loader_dep=lambda: fake_loader,
            llm_call_dep=lambda _override=None: fake_llm,
            core_model_dep=fake_core_model,
        ),
    )
    return app


def test_post_preview_returns_delivery_segments(app_with_preview) -> None:
    client = TestClient(app_with_preview)
    response = client.post(
        "/chat/preview",
        json={
            "seed_slug": "nova",
            "history": [],
            "message": {"role": "user", "content": "hello"},
        },
    )
    assert response.status_code == 200
    assert response.json() == {
        "segments": [{"content": "hi there", "delay_ms": 0}],
    }


def test_post_preview_returns_delays_for_buffered_desktop_transport(monkeypatch) -> None:

    async def fake_llm(*, system_prompt, messages, model):
        yield "first short message‖second short message"

    monkeypatch.setattr("magi.agent.response_rhythm.get_user_preference", lambda key, default: True)
    app = FastAPI()
    app.include_router(
        build_default_chat_preview_router(
            persona_loader_dep=lambda: (lambda slug, locale: _persona_config(slug)),
            llm_call_dep=lambda _override=None: fake_llm,
            core_model_dep=lambda _override=None: "core-model",
        ),
    )
    client = TestClient(app)
    response = client.post(
        "/chat/preview",
        json={
            "seed_slug": "nova",
            "history": [],
            "message": {"role": "user", "content": "hello"},
        },
    )

    assert response.status_code == 200
    segments = response.json()["segments"]
    assert segments[0] == {"content": "first short message", "delay_ms": 0}
    assert segments[1]["content"] == "second short message"
    assert 1000 <= segments[1]["delay_ms"] <= 4000


def test_post_preview_validates_seed_slug(app_with_preview) -> None:
    client = TestClient(app_with_preview)
    response = client.post(
        "/chat/preview",
        json={
            "seed_slug": "ghost",
            "history": [],
            "message": {"role": "user", "content": "hi"},
        },
    )
    assert response.status_code == 400
    assert "unknown seed" in response.text


def test_post_preview_rejects_empty_message(app_with_preview) -> None:
    client = TestClient(app_with_preview)
    response = client.post(
        "/chat/preview",
        json={
            "seed_slug": "nova",
            "history": [],
            "message": {"role": "user", "content": ""},
        },
    )
    assert response.status_code == 422  # Pydantic validation


@pytest.mark.parametrize("count,status", [(20, 200), (21, 422)])
def test_preview_history_limit_precedes_model_invocation(count, status):
    calls = []

    async def llm(**kwargs):
        calls.append(kwargs)
        yield "Preview reply"

    app = FastAPI()
    app.include_router(
        build_default_chat_preview_router(
            persona_loader_dep=lambda: lambda slug, locale: _persona_config(),
            llm_call_dep=lambda override=None: llm,
            core_model_dep=lambda override=None: "core",
        )
    )
    history = [{"role": "user", "content": f"history-{index}"} for index in range(count)]
    response = TestClient(app).post(
        "/chat/preview",
        json={
            "seed_slug": "nova",
            "history": history,
            "message": {"role": "user", "content": "hi"},
        },
    )
    assert response.status_code == status
    if count == 20:
        assert len(calls) == 1
        assert calls[0]["messages"][:20] == history
    else:
        assert calls == []


def test_post_preview_threads_llm_override_to_deps() -> None:
    """An unsaved ``llm_override`` from onboarding reaches both LLM deps."""
    seen: dict[str, object] = {}

    async def fake_llm(*, system_prompt, messages, model):
        yield "ok"

    def llm_call_dep(override=None):
        seen["llm_call_override"] = override
        return fake_llm

    def core_model_dep(override=None) -> str:
        seen["core_model_override"] = override
        return "override-core-model"

    app = FastAPI()
    app.include_router(
        build_default_chat_preview_router(
            persona_loader_dep=lambda: (lambda slug, locale: _persona_config(slug)),
            llm_call_dep=llm_call_dep,
            core_model_dep=core_model_dep,
        ),
    )

    override = {
        "providers": {
            "openai": {
                "enabled": True,
                "provider_type": "openai",
                "api_key": "sk-test",
            }
        },
        "selections": {
            "core": {"provider_id": "openai", "model": "gpt-4o"},
            "auxiliary": {"provider_id": "openai", "model": "gpt-4o-mini"},
        },
    }
    client = TestClient(app)
    with client.stream(
        "POST",
        "/chat/preview",
        json={
            "seed_slug": "nova",
            "history": [],
            "message": {"role": "user", "content": "hi"},
            "llm_override": override,
        },
    ) as response:
        assert response.status_code == 200
        b"".join(response.iter_bytes())

    # Both deps received the parsed LLMSettings override (not None).
    assert seen["llm_call_override"] is not None
    assert seen["core_model_override"] is not None
    assert seen["core_model_override"].selections["core"].model == "gpt-4o"


def test_post_preview_restores_masked_llm_override_before_resolving_deps(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, LLMSettings] = {}

    async def fake_llm(*, system_prompt, messages, model):
        _ = system_prompt, messages, model
        yield "ok"

    def llm_call_dep(override=None):
        seen["llm_call_override"] = override
        return fake_llm

    def core_model_dep(override=None) -> str:
        seen["core_model_override"] = override
        return "gpt-5.6"

    monkeypatch.setattr(
        chat_preview_routes,
        "get_config",
        lambda: SimpleNamespace(llm=_llm_settings("sk-backend-owned")),
    )
    app = FastAPI()
    app.include_router(
        build_default_chat_preview_router(
            persona_loader_dep=lambda: (lambda slug, locale: _persona_config(slug)),
            llm_call_dep=llm_call_dep,
            core_model_dep=core_model_dep,
        ),
    )

    response = TestClient(app).post(
        "/chat/preview",
        json={
            "seed_slug": "nova",
            "history": [],
            "message": {"role": "user", "content": "hi"},
            "llm_override": _llm_settings("***").model_dump(mode="json"),
        },
    )

    assert response.status_code == 200
    assert (
        seen["llm_call_override"].providers["openai"].services.chat.api_key
        == "sk-backend-owned"
    )
    assert (
        seen["core_model_override"].providers["openai"].services.chat.api_key
        == "sk-backend-owned"
    )


def _capture_prompt_app(captured: dict) -> FastAPI:
    """Build a preview app whose fake LLM records its provider inputs."""

    async def fake_llm(*, system_prompt, messages, model):
        captured["system_prompt"] = system_prompt
        captured["messages"] = messages
        yield "ok"

    def fake_loader(seed_slug: str, locale: str) -> PersonalityConfig:
        if not seed_slug:
            raise ValueError("unknown seed: ")
        return _persona_config(f"{seed_slug}-{locale}")

    app = FastAPI()
    app.include_router(
        build_default_chat_preview_router(
            persona_loader_dep=lambda: fake_loader,
            llm_call_dep=lambda _override=None: fake_llm,
            core_model_dep=lambda _override=None: "core-model",
        ),
    )
    return app


def test_post_preview_accepts_complete_persona_override() -> None:
    """An unsaved persona uses the normal prompt with its complete behavior config."""
    captured: dict = {}
    client = TestClient(_capture_prompt_app(captured))
    with client.stream(
        "POST",
        "/chat/preview",
        json={
            "history": [],
            "message": {"role": "user", "content": "hello"},
            "persona_override": {
                "name": "Aria",
                "identity_core": {
                    "identity_statement": "a calm, curious companion",
                    "values_loved": ["honesty"],
                },
                "idiolect": {
                    "sentence_style": "short and warm",
                    "structural_quirks": ["Never turns casual chat into a list."],
                    "chattiness": 0.9,
                },
                "registers": {
                    "chat": {
                        "description": "ordinary chat",
                        "behavior": "Use short sentences and quick particles.",
                        "examples": ["[User: hello]\n* Good: hey."],
                    }
                },
            },
        },
    ) as response:
        assert response.status_code == 200
        b"".join(response.iter_bytes())

    prompt = captured["system_prompt"]
    working_context = next(
        message["content"]
        for message in captured["messages"]
        if str(message.get("content") or "").startswith("<working_context>")
    )
    # The complete override (not the seed loader) supplied the normal prompt.
    assert "# System Definition" in prompt
    assert "# Persona: Aria" in prompt
    assert "# Persona Turn Steer" not in prompt
    assert "# Persona Turn Steer" in working_context
    assert "Aria" in prompt
    assert "a calm, curious companion" in prompt
    assert "short and warm" in prompt
    assert "Use short sentences and quick particles." in working_context
    assert "[User: hello]" not in prompt
    assert "[User: hello]" in working_context
    assert "Skip what's obvious or already understood" in prompt
    assert "You can take a side, be unsure or just listen" in prompt
    assert "Be truthful about your AI identity when asked" in prompt
    assert "Leave unstated feelings and facts open" in prompt
    assert "deliver what was requested in full" in prompt
    assert "Only claim a reminder or other action succeeded after confirmation" in prompt
    assert "# Tool Use Guidance" not in working_context
    assert "Persona preview scene" not in working_context
    assert "seed prompt" not in working_context


class _FakeBridge:
    """Captures the kwargs and yields a mixed reasoning/text/usage stream."""

    def __init__(self) -> None:
        self.kwargs: dict = {}

    def chat_response_stream(self, **kwargs):
        self.kwargs = kwargs

        async def _gen():
            yield SimpleNamespace(kind="reasoning_delta", text="(thinking...)")
            yield SimpleNamespace(kind="text_delta", text="Hello")
            yield SimpleNamespace(kind="text_delta", text=" there")
            yield SimpleNamespace(kind="usage", text=None)

        return _gen()


@pytest.mark.asyncio
async def test_stream_preview_text_yields_visible_text_with_thinking_off() -> None:
    """The preview streams only visible text_delta and requests thinking OFF."""
    from magi.api.routers.chat_preview_routes import _stream_preview_text
    from magi.config.models import ThinkingDepth

    bridge = _FakeBridge()
    out = [
        chunk
        async for chunk in _stream_preview_text(
            bridge, system_prompt="sys", messages=[{"role": "user", "content": "hi"}]
        )
    ]

    # Reasoning + usage events are dropped; only visible text is yielded.
    assert out == ["Hello", " there"]
    # Thinking is disabled and the system prompt is forwarded.
    assert bridge.kwargs["thinking_depth"] == ThinkingDepth.NONE
    assert bridge.kwargs["system_prompt"] == "sys"
    assert bridge.kwargs["messages"] == [{"role": "user", "content": "hi"}]


@pytest.mark.asyncio
async def test_locale_preset_reaches_normal_prompt_assembly(tmp_path, monkeypatch):
    import json
    from magi.personality import persona_seed
    from magi.api.routers.chat_preview_routes import _resolve_persona_config
    from magi.chat_preview import build_preview_prompt_package
    from magi.personality.communication import ConversationLanguage

    bundled = json.loads((persona_seed._seed_dir("zh") / "xiaoman.json").read_text())
    expected = PersonalityConfig.from_dict(bundled)
    actual = _resolve_persona_config("xiaoman", "zh")
    assert actual.identity_core == expected.identity_core
    assert actual.idiolect == expected.idiolect
    for locale, identity, style in [
        ("zh", "Fixture Mandarin persona identity.", "Mandarin fixture short style."),
        ("en", "Fixture English persona identity.", "English fixture long style."),
    ]:
        data = json.loads((persona_seed._seed_dir(locale) / "xiaoman.json").read_text())
        data["identity_core"]["identity_statement"] = identity
        data["idiolect"]["sentence_style"] = style
        directory = tmp_path / locale
        directory.mkdir()
        (directory / "xiaoman.json").write_text(json.dumps(data))
    monkeypatch.setattr(persona_seed, "_seed_dir", lambda locale: tmp_path / locale)
    for locale, identity, other in [
        ("zh", "Fixture Mandarin persona identity.", "Fixture English persona identity."),
        ("en", "Fixture English persona identity.", "Fixture Mandarin persona identity."),
    ]:
        config = _resolve_persona_config("xiaoman", locale)
        assert config.identity_core.identity_statement == identity
        package = await build_preview_prompt_package(
            persona_config=config, user_message="hi", conversation_language=ConversationLanguage("auto", locale),
        )
        assert identity in package.system_prompt and other not in package.system_prompt
        assert ("# 角色：小满" if locale == "zh" else "# Persona: May") in package.system_prompt
        marker = "# 本轮指引" if locale == "zh" else "# Persona Turn Steer"
        assert marker not in package.system_prompt
        assert marker in package.working_context
        assert "# Memory Library" not in package.working_context
        assert "* (empty)" not in package.working_context
        assert "# Tool Use Guidance" not in package.working_context


def test_resolve_persona_config_unknown_seed_raises() -> None:
    from magi.api.routers.chat_preview_routes import _resolve_persona_config

    with pytest.raises(ValueError):
        _resolve_persona_config("does_not_exist", "zh")


def test_post_preview_threads_locale_to_loader() -> None:
    """The request's ``locale`` selects which preset folder the seed resolves in."""
    seen: dict[str, str] = {}

    async def fake_llm(*, system_prompt, messages, model):
        yield "ok"

    def fake_loader(seed_slug: str, locale: str) -> PersonalityConfig:
        seen["seed_slug"] = seed_slug
        seen["locale"] = locale
        return _persona_config(seed_slug)

    app = FastAPI()
    app.include_router(
        build_default_chat_preview_router(
            persona_loader_dep=lambda: fake_loader,
            llm_call_dep=lambda _override=None: fake_llm,
            core_model_dep=lambda _override=None: "core-model",
        ),
    )
    client = TestClient(app)
    with client.stream(
        "POST",
        "/chat/preview",
        json={
            "seed_slug": "sumen_listener",
            "locale": "zh",
            "history": [],
            "message": {"role": "user", "content": "hi"},
        },
    ) as response:
        assert response.status_code == 200
        b"".join(response.iter_bytes())

    assert seen == {"seed_slug": "sumen_listener", "locale": "zh"}


def test_preview_uses_unsaved_communication_language_without_editing_device_or_center() -> None:
    captured = {}
    client = TestClient(_capture_prompt_app(captured))
    payload = {
        "seed_slug": "qihao", "locale": "en", "communication_language": "zh", "history": [],
        "message": {"role": "user", "content": "OK"},
    }
    result = client.post("/chat/preview", json=payload, headers={"Accept-Language": "en"})
    assert result.status_code == 200
    assert "qihao-zh" in captured["system_prompt"]
    assert any("Default conversation language: Simplified Chinese" in entry["content"]
               for entry in captured["messages"])
    assert client.post("/chat/preview", json={**payload, "communication_language": "XX"}).status_code == 422


def test_post_preview_requires_seed_or_override() -> None:
    """A request with neither seed_slug nor persona_override is a 400."""
    captured: dict[str, str] = {}
    client = TestClient(_capture_prompt_app(captured))
    response = client.post(
        "/chat/preview",
        json={
            "history": [],
            "message": {"role": "user", "content": "hi"},
        },
    )
    assert response.status_code == 400


@pytest.mark.asyncio
async def test_build_preview_delivery_strips_invalid_bubble_markers(monkeypatch) -> None:
    from magi.api.routers.chat_preview_routes import _build_preview_delivery

    monkeypatch.setattr("magi.agent.response_rhythm.get_user_preference", lambda key, default: True)
    result = await _build_preview_delivery("one‖two‖three‖four‖five‖six‖seven")
    assert result.model_dump(exclude_none=True) == {
        "segments": [{"content": "one two three four five six seven", "delay_ms": 0}],
    }


@pytest.mark.parametrize(
    "reply,status,expected",
    [
        (" [[SILENT]]\n", 200, {"segments": []}),
        ("[[REACT:👩🏽‍💻]]", 200, {"segments": [], "reaction_emoji": "👩🏽‍💻"}),
        ("😂", 200, {"segments": [{"content": "😂", "delay_ms": 0}]}),
        ("Quoted `[[SILENT]]`", 200, {"segments": [{"content": "Quoted `[[SILENT]]`", "delay_ms": 0}]}),
        ("OK <tool_result>secret</tool_result>", 200, {"segments": [{"content": "OK", "delay_ms": 0}]}),
        ('{"name":"memory_query","arguments":{"query":"secret"}}', 502, None),
        ("<invoke>secret", 502, None),
        ("[[REACT:😂😂]]", 502, None),
        ("OK‖[[REACT:😂]]", 502, None),
        ("[[SILENT]]‖", 502, None),
        ("[[STICKER:st_123456789012345678901234]]", 502, None),
        ("", 502, None),
        (" \n ", 502, None),
    ],
)
def test_public_preview_consumes_expressions_before_delivery(reply, status, expected) -> None:
    from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router

    async def fake_llm(**kwargs):
        yield reply[:5]
        yield reply[5:]

    router = build_default_chat_preview_router(
        persona_loader_dep=lambda: lambda slug, locale: _persona_config(),
        llm_call_dep=lambda override=None: fake_llm,
        core_model_dep=lambda override=None: "core",
    )
    app = FastAPI()
    app.include_router(_build_public_router(router, _PUBLIC_ROUTE_METHODS["chat_preview"]), prefix="/api")
    response = TestClient(app).post(
        "/api/chat/preview",
        json={"seed_slug": "nova", "message": {"role": "user", "content": "Thanks!"}},
    )
    assert response.status_code == status
    if expected is not None:
        assert response.json() == expected
    else:
        assert "[[" not in response.text


@pytest.mark.parametrize("pref,ask,example", [
    ("en", "写一句已经设置提醒的例句", "I have set the reminder."),
    ("zh", "Write an alarm confirmation example.", "已经设好了。"),
])
def test_public_preview_streams_the_requested_example_as_text(pref, ask, example):
    from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router

    async def invoke(*, messages, system_prompt, model):
        assert messages[-1]["content"] == ask
        yield example

    router = build_default_chat_preview_router(
        persona_loader_dep=lambda: lambda slug, locale: _persona_config(),
        llm_call_dep=lambda override=None: invoke,
        core_model_dep=lambda override=None: "core",
    )
    app = FastAPI()
    app.include_router(_build_public_router(router, _PUBLIC_ROUTE_METHODS["chat_preview"]), prefix="/api")
    response = TestClient(app).post("/api/chat/preview", json={
        "seed_slug": "qihao", "communication_language": pref,
        "message": {"role": "user", "content": ask},
    })
    assert response.status_code == 200
    assert response.json()["segments"][0]["content"] == example


@pytest.mark.parametrize("key_source", ["account", "service"])
def test_preview_rejects_reusing_a_masked_key_at_a_changed_destination(monkeypatch, key_source):
    from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router

    stored = _llm_settings("fixture-saved")
    draft = _llm_settings("***")
    if key_source == "account":
        stored.providers["openai"].services.chat.api_key = None
        draft.providers["openai"].services.chat.api_key = "  "
    draft.providers["openai"].services.chat.base_url = "https://new.invalid/v1"
    monkeypatch.setattr(chat_preview_routes, "get_config", lambda: SimpleNamespace(llm=stored))
    router = build_default_chat_preview_router(
        persona_loader_dep=lambda: (lambda slug, locale: _persona_config(slug)),
        llm_call_dep=lambda _: pytest.fail("Refuse a changed destination before dispatch"),
        core_model_dep=lambda _: "gpt-6-luna",
    )
    app = FastAPI()
    app.include_router(_build_public_router(router, _PUBLIC_ROUTE_METHODS["chat_preview"]), prefix="/api")
    response = TestClient(app).post("/api/chat/preview", json={
        "seed_slug": "nova", "history": [], "message": {"role": "user", "content": "hi"},
        "llm_override": draft.model_dump(mode="json"),
    })
    assert response.status_code == 400
    assert "fixture-saved" not in response.text
