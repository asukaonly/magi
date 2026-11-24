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
        await repo.update(pid, name="New Name", sort_order=99)
        record = await repo.get(pid)
        assert record.name == "New Name"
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


@pytest.mark.asyncio
async def test_migration_preserves_unrecognized_builtin_and_custom_personas(tmp_path):
    import sqlite3

    from magi.db.runner import run_upgrade_database

    path = tmp_path / "personas.db"
    run_upgrade_database("persona_registry", path, revision="v3")
    with sqlite3.connect(path) as db:
        db.executemany(
            """INSERT INTO personas
               (persona_id, name, slug, config_json, is_builtin, seed_slug, created_at, updated_at)
               VALUES (?, 'Edited', ?, ?, ?, ?, 1, 2)""",
            [("builtin", "example", _SAMPLE_CONFIG, 1, "example"),
             ("custom", "custom", _SAMPLE_CONFIG, 0, None)],
        )
    run_upgrade_database("persona_registry", path)
    repo = PersonaRepository(str(path))
    await repo.upsert_builtin('{"name":"New default"}', locale="en", seed_slug="example")
    assert (await repo.get("builtin")).name == "Edited"
    assert (await repo.get("custom")).name == "Edited"


@pytest.mark.asyncio
async def test_v5_migration_repairs_missed_shipped_presets_without_touching_edits(
    tmp_path, monkeypatch
):
    import sqlite3

    from magi.core.initialization_state import InitializationStateStore
    from magi.db.runner import run_upgrade_database
    from magi.personality import persona_seed

    path = tmp_path / "personas.db"
    run_upgrade_database("persona_registry", path, revision="v4")

    # Use an actual shipped preset snapshot from df00b0500 that v4 mistakenly flagged.
    echo_path = Path(__file__).resolve().parent / "fixtures" / "echo_df00b0500.json"
    echo_raw = echo_path.read_text(encoding="utf-8")
    echo_data = json.loads(echo_raw)
    edited_config = '{"name":"司辰（自改）","avatar":"sichen.svg","description":"custom","meta":{"group":"general","order":4}}'

    with sqlite3.connect(path) as db:
        db.executemany(
            """INSERT INTO personas
               (persona_id, locale, seed_slug, slug, name, config_json, avatar_path,
                group_name, sort_order, description, is_builtin, seed_user_modified, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 1, 1, 2)""",
            [
                (
                    "untouched",
                    "zh",
                    "echo_ai_assistant",
                    "echo_ai_assistant",
                    echo_data["name"],
                    echo_raw,
                    echo_data["avatar"],
                    echo_data["meta"]["group"],
                    echo_data["meta"]["order"],
                    echo_data["description"],
                ),
                (
                    "edited",
                    "zh",
                    "sichen",
                    "sichen",
                    "司辰（自改）",
                    edited_config,
                    "sichen.svg",
                    "general",
                    4,
                    "custom",
                ),
            ],
        )

    run_upgrade_database("persona_registry", path)

    with sqlite3.connect(path) as db:
        flags = dict(
            db.execute("SELECT persona_id, seed_user_modified FROM personas").fetchall()
        )
    assert flags == {"untouched": 0, "edited": 1}

    # Simulate an existing bootstrap_state completed at revision "1" with the
    # current bundle fingerprint; bumping BUILTIN_PERSONA_SEED_REVISION to "2"
    # must still force a re-sync so repaired builtins receive the new bundle.
    seed_root = tmp_path / "seeds" / "zh"
    seed_root.mkdir(parents=True)
    (seed_root / "echo_ai_assistant.json").write_text(
        '{"name":"Echo-01","avatar":"echo.svg","description":"updated-echo","meta":{"group":"general","order":1}}',
        encoding="utf-8",
    )
    (seed_root / "sichen.json").write_text(
        '{"name":"司辰","avatar":"sichen.svg","description":"updated-sichen","meta":{"group":"general","order":4}}',
        encoding="utf-8",
    )
    monkeypatch.setattr(persona_seed, "_seed_dir", lambda locale: tmp_path / "seeds" / locale)

    state = InitializationStateStore(tmp_path / "bootstrap.db")
    await state.initialize()
    fp = persona_seed.seed_bundle_fingerprint("zh")

    async def _noop():
        return []

    await state.run_step(
        step_id="builtin_personas:zh",
        revision="1",
        fingerprint=fp,
        operation=_noop,
    )

    repo = PersonaRepository(str(path))
    ran, _ = await persona_seed.sync_builtin_personas(repo, "zh", state)
    assert ran is True
    assert (await repo.get("untouched")).config.description == "updated-echo"
    assert (await repo.get("edited")).config.description == "custom"


@pytest.mark.asyncio
async def test_v6_migration_converts_legacy_persona_schema_in_place(tmp_path: Path) -> None:
    import sqlite3

    from magi.db.runner import run_upgrade_database

    path = tmp_path / "personas.db"
    run_upgrade_database("persona_registry", path, revision="v5")

    legacy_config = {
        "name": "Legacy Custom",
        "description": "Custom persona before v6",
        "identity_core": {"identity_statement": "Custom voice."},
        "signature_triggers": [
            {
                "trigger_id": "absurdity",
                "activates_when": "User tells a surreal joke",
                "behavior_shift": "Riff briefly then settle back.",
            },
            {
                "trigger_id": "crisis",
                "activates_when": "User faces urgent risk",
                "behavior_shift": "Give calm operational steps.",
            },
        ],
        "quiet_hours": [
            {
                "condition": "User asks for focused debugging",
                "clamps": {"persona_intensity_max": 1, "jokes": "none"},
            }
        ],
        "persona_layers": [
            {"layer_id": "surface", "unlock_condition": None, "modifiers": {}},
            {
                "layer_id": "crack",
                "unlock_condition": {"trust_level_gte": 0.45, "interaction_count_gte": 20},
                "modifiers": {"behavior_shifts": ["More relaxed banter."]},
            },
            {
                "layer_id": "revealed",
                "unlock_condition": {"trust_level_gte": 0.75, "milestone_required": "custom_tp"},
                "modifiers": {"behavior_shifts": ["Candid and protective."]},
            },
        ],
        "dynamic_state_rules": {"low_energy": "Be shorter."},
        "milestone_conditions": {"custom_tp": "Resolved an honest disagreement together."},
    }

    with sqlite3.connect(path) as db:
        db.execute(
            """INSERT INTO personas
               (persona_id, locale, seed_slug, slug, name, config_json, avatar_path,
                group_name, sort_order, description, is_builtin, seed_user_modified, created_at, updated_at)
               VALUES ('legacy-1', 'en', NULL, 'legacy_custom', 'Legacy Custom', ?, '', 'general', 0,
                       'Custom persona before v6', 0, 0, 1, 2)""",
            (json.dumps(legacy_config, ensure_ascii=False),),
        )

    run_upgrade_database("persona_registry", path)

    with sqlite3.connect(path) as db:
        raw_after = db.execute(
            "SELECT config_json FROM personas WHERE persona_id = 'legacy-1'"
        ).fetchone()[0]
    migrated = json.loads(raw_after)
    for legacy_key in (
        "signature_triggers",
        "quiet_hours",
        "persona_layers",
        "dynamic_state_rules",
        "milestone_conditions",
    ):
        assert legacy_key not in migrated
    assert len(migrated["situational_shifts"]) == 3
    assert migrated["situational_shifts"][0] == {
        "when": "User tells a surreal joke",
        "shift": "Riff briefly then settle back.",
        "serious_clamp": False,
    }
    assert migrated["situational_shifts"][1]["serious_clamp"] is True
    assert migrated["situational_shifts"][2]["serious_clamp"] is True
    assert migrated["closeness_growth"] == {
        "familiar": "More relaxed banter.",
        "close": "Candid and protective.",
        "turning_point": "Resolved an honest disagreement together.",
    }
    repo = PersonaRepository(str(path))
    record = await repo.get("legacy-1")
    assert record.config.closeness_growth.turning_point == "Resolved an honest disagreement together."
