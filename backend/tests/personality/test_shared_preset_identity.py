"""End-to-end registry checks for a single identity across authored languages."""

import asyncio
import json
import sqlite3
from pathlib import Path

from alembic import command
import pytest

from magi.db.runner import MIGRATION_TARGETS, _build_config
from magi.personality import persona_seed
from magi.personality.persona_repository import PersonaRepository

pytestmark = pytest.mark.asyncio

PRESETS = {
    "xiaoman": ("小满", "May", "sumen.svg"),
    "qihao": ("七号", "Seven", "seven.svg"),
    "sichen_studio": ("司辰", "Iris", "sichen.svg"),
    "chichi": ("迟迟", "Cece", "echo.svg"),
}


async def test_concurrent_languages_install_four_stable_identities(tmp_path: Path) -> None:
    path = str(tmp_path / "personas.db")
    repo = PersonaRepository(path)
    await repo.init()
    created = await asyncio.gather(*(persona_seed.seed_builtin_personas(repo, lang) for lang in ("en", "zh")))
    assert sum(map(len, created)) == await repo.count() == 4
    records = [await repo.get(p.persona_id) for p in await repo.list_all()]
    assert [p.seed_slug for p in records] == list(PRESETS)
    for record in records:
        zh, en, avatar = PRESETS[record.seed_slug]
        for language, name in [("zh", zh), ("en", en)]:
            view = record.for_locale(language)
            assert view.name == view.config.name == name
            assert view.persona_id == record.persona_id
            assert view.config.avatar == view.avatar_path == avatar
            assert "translations" not in view.config.to_dict()

    seven = records[1]
    await repo.set_active(seven.persona_id)
    restarted = PersonaRepository(path)
    for lang in ("zh", "en", "zh"):
        assert await persona_seed.seed_builtin_personas(restarted, lang) == []
        assert [await restarted.get(p.persona_id) for p in await restarted.list_all()] == records
        assert await restarted.get_active_id() == seven.persona_id


@pytest.mark.parametrize("first", ["zh", "en"])
async def test_translation_and_core_refresh_are_distinct(tmp_path: Path, monkeypatch, first: str) -> None:
    repo = PersonaRepository(str(tmp_path / "personas.db"))
    await repo.init()
    monkeypatch.setattr(persona_seed, "_seed_dir", lambda lang: tmp_path / lang)

    def write(lang: str, identity: str) -> None:
        directory = tmp_path / lang
        directory.mkdir(exist_ok=True)
        (directory / "seed.json").write_text(json.dumps({
            "name": lang, "identity_core": {"identity_statement": identity},
        }))

    write("zh", "Original")
    write("en", "Translation")
    [pid] = await persona_seed.seed_builtin_personas(repo, first)
    original = await repo.get(pid)
    fingerprint = persona_seed.seed_bundle_fingerprint("zh")
    write("en", "Translation two")
    assert fingerprint != persona_seed.seed_bundle_fingerprint("zh")
    assert await persona_seed.seed_builtin_personas(repo, "zh") == []
    translated = await repo.get(pid)
    assert translated.for_locale("en").config.identity_core.identity_statement == "Translation two"
    assert translated.identity_revision == original.identity_revision
    assert translated.updated_at > original.updated_at
    write("zh", "Core change")
    assert await persona_seed.seed_builtin_personas(repo, "en") == []
    assert (await repo.get(pid)).identity_revision > translated.identity_revision


async def test_reordering_does_not_pick_a_language_for_the_persona(tmp_path: Path) -> None:
    repo = PersonaRepository(str(tmp_path / "personas.db"))
    await repo.init()
    await persona_seed.seed_builtin_personas(repo, "en")
    seven = await repo.get_by_seed_slug("qihao")
    changed, _ = await repo.update(seven.persona_id, sort_order=12)
    await persona_seed.seed_builtin_personas(repo, "zh")
    assert changed == await repo.get(seven.persona_id)
    assert changed.sort_order == 12 and changed.identity_revision == seven.identity_revision
    assert changed.for_locale("en").name == "Seven"
    assert changed.for_locale("zh").name == "七号"


async def test_explicit_edit_of_a_translation_is_user_owned(tmp_path: Path) -> None:
    repo = PersonaRepository(str(tmp_path / "personas.db"))
    await repo.init()
    await persona_seed.seed_builtin_personas(repo, "zh")
    seven = await repo.get_by_seed_slug("qihao")
    english = seven.for_locale("en").config.to_dict()
    english.update(name="My Seven", avatar="mine.svg")
    english["idiolect"]["sentence_style"] = "Deliberately calm."
    edited, _ = await repo.update(seven.persona_id, config_json=json.dumps(english))
    assert edited.identity_revision == seven.identity_revision
    assert edited.locale == "en"
    await persona_seed.seed_builtin_personas(repo, "zh")
    await persona_seed.seed_builtin_personas(repo, "en")
    current = await repo.get(seven.persona_id)
    assert current == edited
    assert current.for_locale("zh").name == "My Seven"
    assert current.for_locale("en").avatar_path == "mine.svg"


async def test_migrate_dual_histories_edits_tombstones_and_active_english(tmp_path: Path) -> None:
    path = tmp_path / "personas.db"
    target = next(item for item in MIGRATION_TARGETS if item.name == "persona_registry")
    config = _build_config(target, path)
    command.upgrade(config, "v1")
    with sqlite3.connect(path) as conn:
        for slug, name, edited, deleted in [
            ("qihao", "Edited Chinese", True, None),
            ("qihao_en", "Seven", False, None),
            ("sichen_studio", "司辰", False, None),
            ("sichen_studio_en", "Edited English", True, None),
            ("chichi_en", "Chichi", False, 21),
            ("xiaoman_en", "Xiaoman", False, None),
            ("sichen", "Older person", False, None),
        ]:
            conn.execute("""
                INSERT INTO personas(persona_id, name, slug, locale, config_json, is_builtin,
                                     seed_slug, seed_user_modified, created_at, updated_at, deleted_at)
                VALUES (?, ?, ?, ?, ?, 1, ?, ?, 11, 17.625, ?)
            """, (
                f"id-{slug}", name, slug, "en" if slug.endswith("_en") else "zh",
                json.dumps({"name": name, "identity_core": {"identity_statement": name}}),
                slug, edited, deleted,
            ))
        conn.execute("INSERT INTO persona_active VALUES (1, 'id-qihao_en')")
    command.upgrade(config, "head")
    repo = PersonaRepository(str(path))
    await repo.init()
    for lang in ("en", "zh"):
        assert await persona_seed.seed_builtin_personas(repo, lang) == []
    assert await repo.get_active_id() == "id-qihao_en"
    assert await repo.count(include_deleted=True) == 7
    seven = await repo.get_by_seed_slug("qihao")
    assert (seven.persona_id, seven.slug, seven.identity_revision) == ("id-qihao_en", "qihao_en", 17.625)
    assert seven.for_locale("zh").name == "七号"
    retained = await repo.get("id-qihao")
    assert retained.name == "Edited Chinese"
    assert retained.seed_slug is None and not retained.is_builtin
    assert retained.updated_at == retained.identity_revision == 17.625
    edited = await repo.get_by_seed_slug("sichen_studio")
    assert edited.persona_id == "id-sichen_studio_en"
    assert edited.for_locale("zh").name == "Edited English"
    assert not (await repo.get("id-sichen_studio")).is_builtin
    assert (await repo.get_by_seed_slug("sichen")).name == "Older person"
    assert await repo.get_by_seed_slug("chichi") is None
    assert (await repo.get_by_seed_slug("chichi", include_deleted=True)).deleted_at == 21
    may = await repo.get_by_seed_slug("xiaoman")
    assert (may.name, may.persona_id, may.identity_revision) == ("May", "id-xiaoman_en", 17.625)
    await repo.delete(may.persona_id)
    assert await persona_seed.seed_builtin_personas(repo, "zh") == []
    assert await repo.get_by_seed_slug("xiaoman") is None


@pytest.mark.parametrize("first", ["zh", "en"])
async def test_presentation_follows_bundle_without_owning_voice(tmp_path, first):
    path = str(tmp_path / "registry.db")
    repo = PersonaRepository(path)
    await repo.init()
    await persona_seed.seed_builtin_personas(repo, first)
    original = await repo.get_by_seed_slug("qihao")
    view = original.for_locale("zh")
    data = view.config.to_dict()
    data.update(name="小七", avatar="shared.svg", description="Custom card")
    data["identity_core"]["identity_statement"] = "小七" + data["identity_core"]["identity_statement"][2:]
    updated, _ = await repo.update(
        original.persona_id, config_json=json.dumps(data), presentation_locale="zh",
        expected_updated_at=original.updated_at,
    )
    assert updated.identity_revision == original.identity_revision
    assert updated.for_locale("zh").config.identity_core.identity_statement.startswith("小七对")
    assert updated.for_locale("zh").config.bootstrap.opening_line.startswith("我是小七。")
    assert updated.for_locale("en").config.to_dict() == {**original.for_locale("en").config.to_dict(), "avatar": "shared.svg"}
    zh = view.config.to_dict()
    zh["idiolect"]["sentence_style"] = "New bundle voice"
    await repo.upsert_builtin(json.dumps(zh), locale="zh", seed_slug="qihao",
                              translations={"en": json.dumps(original.for_locale("en").config.to_dict())})
    record = await PersonaRepository(path).get(original.persona_id)
    assert record.identity_revision == original.identity_revision
    assert record.for_locale("zh").config.idiolect.sentence_style == "New bundle voice"
    assert record.for_locale("zh").config.description == "Custom card"
    assert record.for_locale("zh").name == "小七"
    assert record.for_locale("en").name == "Seven"
    localized = record.for_locale("zh").config.to_dict()
    localized["idiolect"]["sentence_style"] = "My voice"
    changed, _ = await repo.update(original.persona_id, config_json=json.dumps(localized), presentation_locale="zh")
    assert not changed.config.translations and changed.name == "小七"
    assert changed.default_name == "七号" and changed.identity_revision == original.identity_revision
    assert changed.config.to_dict() == localized
    await persona_seed.seed_builtin_personas(repo, "en")
    assert await repo.get(original.persona_id) == changed


async def test_registry_upgrade_keeps_existing_content_and_author_revision(tmp_path):
    path = tmp_path / "registry.db"
    target = next(item for item in MIGRATION_TARGETS if item.name == "persona_registry")
    cfg = _build_config(target, path)
    command.upgrade(cfg, "v3_shared_presets")
    with sqlite3.connect(path) as con:
        con.execute("""INSERT INTO personas(persona_id, name, slug, config_json, created_at, updated_at, identity_revision)
                       VALUES ('test', 'Name', 'slug', '{"name":"Name"}', 11, 12, 11)""")
    command.upgrade(cfg, "head")
    repo = PersonaRepository(str(path))
    record = await repo.get("test")
    assert (record.default_name, record.updated_at, record.identity_revision) == ("Name", 12, 11)
    edited, _ = await repo.update("test", name="New", expected_updated_at=12)
    assert (edited.name, edited.default_name, edited.identity_revision) == ("New", "Name", 11)
