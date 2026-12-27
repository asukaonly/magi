"""Tests for PersonaRepository and persona seed service."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import uuid

import pytest
import pytest_asyncio

from magi.core.initialization_state import InitializationStateStore
from magi.personality.persona_repository import PersonaConflictError, PersonaRepository, PersonaSummary
from magi.personality.reference_research.models import ReferenceDossier, ReferenceIdentity
from magi.personality import persona_seed


_SAMPLE_CONFIG = json.dumps({
    "meta": {"group": "test", "order": 5},
    "name": "Test Persona",
    "description": "A test persona",
    "avatar": "test.jpg",
    "identity_core": {"identity_statement": "A test persona."},
})


def _reference_dossier() -> ReferenceDossier:
    return ReferenceDossier(
        reference_fingerprint="reference-fingerprint",
        identity_status="verified",
        grounding_status="verified",
        research_level="representative",
        canonical_identity=ReferenceIdentity(
            source_kind="fictional_reference",
            name="Reference",
            work_title="Example Work",
        ),
        sufficient=True,
    )


@pytest_asyncio.fixture
async def repo(tmp_path: Path) -> PersonaRepository:
    db_path = str(tmp_path / "persona_registry.db")
    r = PersonaRepository(db_path)
    await r.init()
    return r


class TestPersonaRepository:
    """CRUD operations on PersonaRepository."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("builtin", [False, True])
    async def test_identity_revision_tracks_only_core_changes(self, repo: PersonaRepository, builtin: bool) -> None:
        if builtin:
            pid, _ = await repo.upsert_builtin(_SAMPLE_CONFIG, locale="en", seed_slug="test")
        else:
            pid = await repo.create(_SAMPLE_CONFIG)
        original = await repo.get(pid)

        async def write(data: dict):
            if builtin:
                await repo.upsert_builtin(json.dumps(data), locale="en", seed_slug="test")
            else:
                await repo.update(pid, config_json=json.dumps(data))
            return await repo.get(pid)

        data = json.loads(_SAMPLE_CONFIG)
        data.update(name="Other", avatar="updated.svg", idiolect={"sentence_style": "gentle"})
        edited = await write(data)
        assert edited.updated_at > original.updated_at
        assert edited.identity_revision == original.identity_revision == original.updated_at

        data["identity_core"]["values_loved"] = ["evidence"]
        changed = await write(data)
        assert changed.identity_revision == changed.updated_at > edited.updated_at
        reverted = await write(json.loads(_SAMPLE_CONFIG))
        assert reverted.identity_revision > changed.identity_revision

    @pytest.mark.asyncio
    async def test_concurrent_editors_share_one_configuration_and_dossier_version(self, repo: PersonaRepository) -> None:
        pid = await repo.create(_SAMPLE_CONFIG)
        original = await repo.get(pid)
        other = PersonaRepository(repo._db_path)
        results = await asyncio.gather(
            repo.update(pid, name="First", reference_dossier=_reference_dossier(), expected_updated_at=original.updated_at),
            other.update(pid, name="Second", expected_updated_at=original.updated_at),
            return_exceptions=True,
        )
        assert sum(isinstance(result, PersonaConflictError) for result in results) == 1
        receipt = next(result for result in results if isinstance(result, tuple))
        assert await repo.get_snapshot(pid) == receipt
        assert receipt[0].updated_at > original.updated_at
        next_receipt = await repo.update(pid, reference_dossier=_reference_dossier(), expected_updated_at=receipt[0].updated_at)
        assert next_receipt[0].updated_at > receipt[0].updated_at
        assert next_receipt[1] is not None
        with pytest.raises(PersonaConflictError):
            await other.delete(pid, expected_updated_at=receipt[0].updated_at)

    @pytest.mark.asyncio
    async def test_create_and_get(self, repo: PersonaRepository) -> None:
        other_id = await repo.create(_SAMPLE_CONFIG, slug="other-persona")
        pid = await repo.create(_SAMPLE_CONFIG, locale="en", slug="test_persona")
        assert pid

        record = await repo.get(pid)
        assert record.name == "Test Persona"
        assert record.slug == "test_persona"
        assert record.locale == "en"
        assert record.avatar_path == "test.jpg"
        assert record.group_name == "test"
        assert record.sort_order == 5
        assert not record.is_builtin

        assert pid != other_id
        assert await repo.get_by_slug("test_persona") == record
        assert record.config.name == "Test Persona"
        roundtrip = record.config.to_dict()
        assert roundtrip["identity_core"]["identity_statement"] == "A test persona."
        assert roundtrip["description"] == "A test persona"


    @pytest.mark.asyncio
    @pytest.mark.parametrize("operation", ["get", "update", "set_active"])
    async def test_missing_persona_operation_preserves_existing_active_snapshot(self, repo, operation):
        persona_id = await repo.create(_SAMPLE_CONFIG, slug="existing")
        await repo.set_active(persona_id)
        before = await repo.get_snapshot(persona_id)
        with pytest.raises(KeyError):
            await getattr(repo, operation)(
                "nonexistent-id", **({"name": "Should not persist"} if operation == "update" else {})
            )
        assert await repo.get_active_id() == persona_id
        assert await repo.get_snapshot(persona_id) == before
        assert [row.persona_id for row in await repo.list_all()] == [persona_id]

    @pytest.mark.asyncio
    async def test_slug_uniqueness(self, repo: PersonaRepository) -> None:
        await repo.create(_SAMPLE_CONFIG, slug="dup")
        pid2 = await repo.create(_SAMPLE_CONFIG, slug="dup")
        record2 = await repo.get(pid2)
        assert record2.slug == "dup_1"

    @pytest.mark.asyncio
    async def test_create_with_same_persona_id_is_idempotent_under_concurrency(
        self,
        repo: PersonaRepository,
    ) -> None:
        persona_id = str(uuid.uuid4())

        first_id, second_id = await asyncio.gather(
            repo.create(
                _SAMPLE_CONFIG,
                locale="en",
                slug="stable-custom",
                persona_id=persona_id,
            ),
            repo.create(
                _SAMPLE_CONFIG,
                locale="en",
                slug="stable-custom",
                persona_id=persona_id,
            ),
        )
        repeated_id = await repo.create(
            _SAMPLE_CONFIG,
            locale="en",
            slug="stable-custom",
            persona_id=persona_id,
        )

        assert first_id == second_id == repeated_id == persona_id
        assert await repo.count() == 1
        assert (await repo.get(persona_id)).slug == "stable-custom"

    @pytest.mark.asyncio
    async def test_list_orders_distinct_personas_by_declared_order(self, repo):
        late = json.loads(_SAMPLE_CONFIG)
        late.update(name="Late persona")
        late["meta"]["order"] = 90
        early = json.loads(_SAMPLE_CONFIG)
        early.update(name="Early persona")
        early["meta"]["order"] = 2
        late_id = await repo.create(json.dumps(late), slug="late")
        early_id = await repo.create(json.dumps(early), slug="early")
        items = await repo.list_all()
        assert all(isinstance(row, PersonaSummary) for row in items)
        assert [(row.persona_id, row.slug, row.name, row.sort_order) for row in items] == [
            (early_id, "early", "Early persona", 2),
            (late_id, "late", "Late persona", 90),
        ]

    @pytest.mark.asyncio
    async def test_update(self, repo: PersonaRepository) -> None:
        pid = await repo.create(_SAMPLE_CONFIG, slug="upd")
        await repo.update(pid, name="New Name", avatar_path="new.svg", sort_order=99)
        record = await repo.get(pid)
        assert record.config.name == record.name == "New Name"
        assert record.config.avatar == record.avatar_path == "new.svg"
        assert record.sort_order == 99


    @pytest.mark.asyncio
    async def test_delete(self, repo: PersonaRepository) -> None:
        pid = await repo.create(_SAMPLE_CONFIG, slug="del")
        await repo.delete(pid)
        assert await repo.count() == 0
        assert await repo.count(include_deleted=True) == 1
        with pytest.raises(KeyError):
            await repo.get(pid)
        deleted = await repo.get(pid, include_deleted=True)
        assert deleted.deleted_at is not None
        assert await repo.list_all() == []
        assert len(await repo.list_all(include_deleted=True)) == 1
        with pytest.raises(KeyError):
            await repo.set_active(pid)

    @pytest.mark.asyncio
    async def test_delete_active_raises(self, repo: PersonaRepository) -> None:
        pid = await repo.create(_SAMPLE_CONFIG, slug="act")
        await repo.set_active(pid)
        with pytest.raises(ValueError, match="active"):
            await repo.delete(pid)

    @pytest.mark.asyncio
    async def test_active_persona_lifecycle(self, repo: PersonaRepository) -> None:
        assert await repo.get_active_id() is None
        pid = await repo.create(_SAMPLE_CONFIG, slug="act2")
        await repo.set_active(pid)
        assert await repo.get_active_id() == pid


    @pytest.mark.asyncio
    async def test_get_by_seed_slug(self, repo: PersonaRepository) -> None:
        pid = await repo.create(
            _SAMPLE_CONFIG,
            slug="echo",
            is_builtin=True,
            seed_slug="echo_ai_assistant",
        )
        found = await repo.get_by_seed_slug("echo_ai_assistant")
        assert found is not None
        assert found.persona_id == pid

        not_found = await repo.get_by_seed_slug("nonexistent")
        assert not_found is None

        summaries = await repo.list_all()
        assert summaries[0].seed_slug == "echo_ai_assistant"

    @pytest.mark.asyncio
    async def test_ensure_active_persona_resolves_display_name(self, repo: PersonaRepository) -> None:
        from magi.personality.lifecycle import _ensure_active_persona

        pid = await repo.create(
            json.dumps(
                {
                    "name": "七号",
                    "description": "赛博乐子人",
                    "identity_core": {"identity_statement": "测试设定。"},
                }
            ),
            slug="seven_hacker",
            is_builtin=True,
            seed_slug="seven_hacker",
        )

        active_id = await _ensure_active_persona(repo, "七号")

        assert active_id == pid
        assert await repo.get_active_id() == pid


    @pytest.mark.asyncio
    async def test_create_retry_does_not_overwrite_reference_dossier(
        self,
        repo: PersonaRepository,
    ) -> None:
        persona_id = str(uuid.uuid4())
        dossier = _reference_dossier()
        await repo.create(
            _SAMPLE_CONFIG,
            slug="grounded",
            persona_id=persona_id,
            reference_dossier_json=dossier.model_dump_json(),
        )

        stored = await repo.get_reference_dossier(persona_id)
        assert stored is not None
        assert stored.reference_fingerprint == "reference-fingerprint"

        refreshed = dossier.model_copy(update={"grounding_status": "insufficient", "sufficient": False})
        with pytest.raises(PersonaConflictError, match="different draft"):
            await repo.create(
                _SAMPLE_CONFIG,
                slug="grounded",
                persona_id=persona_id,
                reference_dossier_json=refreshed.model_dump_json(),
            )

        stored = await repo.get_reference_dossier(persona_id)
        assert stored is not None
        assert stored.grounding_status == "verified"
        assert await repo.count() == 1


@pytest.mark.asyncio
async def test_list_seed_previews_exposes_default_metadata(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seed_dir = tmp_path / "en"
    seed_dir.mkdir()
    (seed_dir / "nova_assistant.json").write_text(
        json.dumps(
            {
                "meta": {"group": "general", "order": 1, "default": True},
                "name": "Nova",
                "description": "English default",
                "avatar": "nova.png",
                "identity_core": {
                    "identity_statement": "Nova test persona.",
                },
            }
        ),
        encoding="utf-8",
    )
    (seed_dir / "echo_ai_assistant.json").write_text(
        json.dumps(
            {
                "meta": {"group": "general", "order": 2, "recommended": True},
                "name": "Echo-01",
                "description": "Chinese default",
                "avatar": "echo.png",
                "identity_core": {
                    "identity_statement": "Echo test persona.",
                },
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(persona_seed, "_seed_dir", lambda _locale: seed_dir)

    previews = await persona_seed.list_seed_previews("en")

    assert previews[0]["seed_slug"] == "nova_assistant"
    assert previews[0]["is_default"] is True
    assert previews[1]["is_recommended"] is True


@pytest.mark.asyncio
async def test_seed_builtin_personas_syncs_existing_seed_config(
    repo: PersonaRepository,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seed_dir = tmp_path / "zh"
    seed_dir.mkdir()
    preset_path = seed_dir / "seven_hacker.json"
    preset_path.write_text(
        json.dumps(
            {
                "meta": {"group": "magi", "order": 1},
                "name": "七号",
                "description": "旧描述",
                "avatar": "seven.png",
                "identity_core": {"identity_statement": "旧设定。"},
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(persona_seed, "_seed_dir", lambda _locale: seed_dir)

    created_ids = await persona_seed.seed_builtin_personas(repo, "zh")
    assert len(created_ids) == 1

    preset_path.write_text(
        json.dumps(
            {
                "meta": {"group": "general", "order": 7},
                "name": "七号",
                "description": "新描述",
                "avatar": "seven-new.png",
                "identity_core": {"identity_statement": "新设定。"},
            }
        ),
        encoding="utf-8",
    )

    second_created_ids = await persona_seed.seed_builtin_personas(repo, "zh")
    record = await repo.get_by_seed_slug("seven_hacker")

    assert second_created_ids == []
    assert record is not None
    assert record.config.description == "新描述"
    assert record.avatar_path == "seven-new.png"
    assert record.group_name == "general"
    assert record.sort_order == 7
    assert record.config.identity_core.identity_statement == "新设定。"


@pytest.mark.asyncio
async def test_versioned_builtin_persona_sync_skips_unchanged_bundle(
    repo: PersonaRepository,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seed_dir = tmp_path / "en"
    seed_dir.mkdir()
    preset_path = seed_dir / "nova_assistant.json"
    preset_path.write_text(
        json.dumps(
            {
                "meta": {"group": "general", "order": 1},
                "name": "Nova",
                "description": "First",
                "avatar": "nova.png",
                "identity_core": {"identity_statement": "First version."},
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(persona_seed, "_seed_dir", lambda _locale: seed_dir)
    state = InitializationStateStore(tmp_path / "bootstrap_state.db")
    await state.initialize()

    first_ran, first_created = await persona_seed.sync_builtin_personas(
        repo,
        "en",
        state,
    )
    first_record = await repo.get_by_seed_slug("nova_assistant")
    second_ran, second_created = await persona_seed.sync_builtin_personas(
        repo,
        "en",
        state,
    )
    second_record = await repo.get_by_seed_slug("nova_assistant")

    assert first_ran is True
    assert len(first_created) == 1
    assert second_ran is False
    assert second_created == []
    assert first_record is not None
    assert second_record is not None
    assert second_record.updated_at == first_record.updated_at

    preset_path.write_text(
        json.dumps(
            {
                "meta": {"group": "general", "order": 1},
                "name": "Nova",
                "description": "Second",
                "avatar": "nova.png",
                "identity_core": {"identity_statement": "Second version."},
            }
        ),
        encoding="utf-8",
    )
    third_ran, _ = await persona_seed.sync_builtin_personas(repo, "en", state)
    third_record = await repo.get_by_seed_slug("nova_assistant")

    assert third_ran is True
    assert third_record is not None
    assert third_record.config.description == "Second"


@pytest.mark.asyncio
async def test_seed_builtin_personas_is_idempotent_under_concurrency(
    repo: PersonaRepository,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seed_dir = tmp_path / "en"
    seed_dir.mkdir()
    (seed_dir / "nova_assistant.json").write_text(
        json.dumps(
            {
                "meta": {"group": "general", "order": 1},
                "name": "Nova",
                "description": "Concurrent seed",
                "avatar": "nova.png",
                "identity_core": {"identity_statement": "Nova test persona."},
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(persona_seed, "_seed_dir", lambda _locale: seed_dir)

    original_get = repo.get_by_seed_slug
    both_lookups_finished = asyncio.Event()
    missing_lookup_count = 0

    async def synchronized_get(seed_slug: str, *, include_deleted: bool = False):
        nonlocal missing_lookup_count
        existing = await original_get(seed_slug, include_deleted=include_deleted)
        if existing is None:
            missing_lookup_count += 1
            if missing_lookup_count == 2:
                both_lookups_finished.set()
            await both_lookups_finished.wait()
        return existing

    monkeypatch.setattr(repo, "get_by_seed_slug", synchronized_get)

    first_result, second_result = await asyncio.gather(
        persona_seed.seed_builtin_personas(repo, "en"),
        persona_seed.seed_builtin_personas(repo, "en"),
    )

    records = [
        item
        for item in await repo.list_all()
        if item.is_builtin and item.seed_slug == "nova_assistant"
    ]
    assert len(records) == 1
    assert len(first_result) + len(second_result) == 1



@pytest.mark.parametrize("locale", ["zh", "en"])
async def test_new_builtin_identities_leave_an_older_active_choice_intact(repo, locale):
    from magi.personality.lifecycle import _ensure_active_persona
    from magi.personality.persona_seed import list_seed_previews, seed_builtin_personas

    previews = await list_seed_previews(locale)
    assert [p["seed_slug"] for p in previews] == ["xiaoman", "qihao", "sichen_studio", "chichi"]
    assert [p["is_default"] for p in previews] == [True, False, False, False]
    ids = await seed_builtin_personas(repo, locale)
    assert len(set(ids)) == 4
    assert await _ensure_active_persona(repo, "") == (await repo.get_by_seed_slug("xiaoman")).persona_id
    previous = await repo.create(config_json='{"name":"Previous"}', slug="earlier", is_builtin=True, seed_slug="earlier")
    await repo.set_active(previous)
    assert await seed_builtin_personas(repo, locale) == []
    assert await _ensure_active_persona(repo, "") == previous


async def test_new_sichen_preserves_same_name_but_distinct_active_identity(repo):
    from magi.personality.lifecycle import _ensure_active_persona
    from magi.personality.persona_seed import seed_builtin_personas

    previous = await repo.create(
        config_json='{"name":"司辰","description":"My settings"}',
        slug="sichen", is_builtin=True, seed_slug="sichen",
    )
    await repo.set_active(previous)
    assert len(await seed_builtin_personas(repo, "zh")) == 4
    current = await repo.get_by_seed_slug("sichen_studio")
    assert current.name == "司辰"
    assert current.persona_id != previous
    assert (await repo.get(previous)).config.description == "My settings"
    assert await _ensure_active_persona(repo, "司辰") == previous


@pytest.mark.asyncio
async def test_switching_to_freeform_preserves_a_literal_leading_name(repo):
    statement = "Kai likes to be called Kai."
    structured = {"name": "Kai", "identity_core": {"identity_statement": statement}}
    pid, _ = await repo.upsert_builtin(json.dumps(structured), locale="en", seed_slug="test")
    original = await repo.get(pid)
    draft = {"name": "Lin", "identity_core": {"prompt_mode": "freeform", "identity_statement": statement}}
    edited, _ = await repo.update(pid, config_json=json.dumps(draft), expected_updated_at=original.updated_at)
    assert edited.identity_revision > original.identity_revision
    assert edited.name == "Lin" and edited.config.identity_core.identity_statement == statement
    renamed, _ = await repo.update(pid, name="Taylor", expected_updated_at=edited.updated_at)
    assert renamed.identity_revision == edited.identity_revision
    assert renamed.name == "Taylor" and renamed.config.identity_core.identity_statement == statement


@pytest.mark.asyncio
async def test_custom_copy_gets_new_identity_and_rebinds_only_paired_names(repo):
    config = persona_seed.load_preset("qihao", "en").to_dict()
    config["identity_core"]["identity_statement"] = "Seven likes Seven Mile Beach."
    config["bootstrap"]["opening_line"] = "I'm Seven."
    data = json.dumps(config)
    first = await repo.create(data)
    await repo.set_active(first)
    duplicate = await repo.create(data)
    original = await repo.get(first)
    copied = await repo.get(duplicate)
    assert first != duplicate
    assert await repo.get_active_id() == first
    assert copied.slug != original.slug and not copied.is_builtin
    await repo.update(duplicate, name="June", expected_updated_at=copied.updated_at)
    renamed = await repo.get(duplicate)
    assert renamed.identity_revision == copied.identity_revision
    assert renamed.config.bootstrap.opening_line == "I'm June."
    assert renamed.config.identity_core.identity_statement == "June likes Seven Mile Beach."
    assert (await repo.get(first)).name == "Seven"

    config["identity_core"]["identity_statement"] = "Seventeen small things."
    custom = await repo.create(json.dumps(config))
    await repo.update(custom, name="June", expected_updated_at=(await repo.get(custom)).updated_at)
    assert (await repo.get(custom)).config.identity_core.identity_statement == "Seventeen small things."
