from unittest.mock import Mock

import pytest

from magi.config.loader import ConfigLoader
from magi.config.secret_refs import externalize_yaml_secrets
from magi.core import secret_store as stores
from test_secret_store_migration import _patch_loader_home


def test_cached_os_reads_follow_writes_and_environment(monkeypatch, tmp_path):
    store = stores.OSSecretStore(magi_home=tmp_path)
    monkeypatch.setattr(stores.sys, "platform", "win32")
    read = Mock(return_value="one")
    monkeypatch.setattr(store, "_windows_get", read)
    monkeypatch.setattr(store, "_windows_set", Mock())
    monkeypatch.setattr(store, "_windows_delete", Mock())
    ref = stores.make_secret_ref("agent", "sample", "secret")
    assert store.get(ref) == store.get(ref) == "one"
    read.assert_called_once_with(ref)
    store.set(ref, "two")
    env = stores._env_var_name_for_ref(ref)
    monkeypatch.setenv(env, "override")
    assert store.get(ref) == "override"
    monkeypatch.delenv(env)
    assert store.get(ref) == "two"
    store.delete(ref)
    assert store.get(ref) is None
    assert read.call_count == 1
    store.clear_cache()
    assert store.get(ref) == "one" and read.call_count == 2


def test_externalization_skips_unchanged_and_rolls_back_changed():
    store = stores.InMemorySecretStore()
    ref = stores.make_secret_ref("agent", "first", "secret")
    store.set(ref, "existing")
    put = store.set
    def fail_last(key, value):
        if value == "failure":
            raise OSError("Store unavailable")
        put(key, value)
    store.set = Mock(side_effect=fail_last)
    with pytest.raises(OSError):
        externalize_yaml_secrets(
            {"first": {"secret": "existing"}, "second": {"secret": "new"}, "third": {"secret": "failure"}},
            namespace="agent", secret_store=store,
        )
    assert [call.args[1] for call in store.set.call_args_list] == ["new", "failure"]
    assert store.get(ref) == "existing"
    assert store.get(stores.make_secret_ref("agent", "second", "secret")) is None


def test_preference_save_preserves_unrelated_files(tmp_path, monkeypatch):
    _patch_loader_home(monkeypatch, tmp_path)
    loader = ConfigLoader()
    loader.load()
    files = [loader._config_file, loader._llm_config_file, loader._lifecycle_config_file, loader._plugins_index_file]
    before = [path.stat().st_mtime_ns for path in files]
    assert loader.save({"preferences.developer_mode": True})
    after = [path.stat().st_mtime_ns for path in files]
    assert after[0] != before[0]
    assert after[1:] == before[1:]
    assert loader.load() == loader.reload()


def test_last_file_failure_restores_all_prior_files_and_secrets(tmp_path, monkeypatch):
    _patch_loader_home(monkeypatch, tmp_path)
    loader = ConfigLoader()
    loader.load()
    files = [loader._config_file, loader._llm_config_file, loader._lifecycle_config_file, loader._plugins_index_file]
    before = [path.read_bytes() for path in files]
    write = loader._write_yaml_file

    attempts = []

    def fail_index(path, data):
        attempts.append(path)
        if path == loader._plugins_index_file:
            raise OSError("Disk unavailable")
        write(path, data)

    monkeypatch.setattr(loader, "_write_yaml_file", fail_index)
    assert not loader.save({
        "preferences.developer_mode": True,
        "llm.providers.sample.api_key": "sample",
        "lifecycle.runtime_trace.raw_retention_days": 12,
        "plugins.packages.sample.trusted": True,
    })
    assert attempts == files
    assert [path.read_bytes() for path in files] == before
    assert stores.get_secret_store().get(stores.make_secret_ref("llm", "providers", "sample", "api_key")) is None


def test_invalid_config_never_writes_or_rolls_back_secrets(tmp_path, monkeypatch):
    _patch_loader_home(monkeypatch, tmp_path)
    loader = ConfigLoader()
    loader.load()
    store = stores.get_secret_store()
    write = Mock(wraps=store.set)
    delete = Mock(wraps=store.delete)
    monkeypatch.setattr(store, "set", write)
    monkeypatch.setattr(store, "delete", delete)
    assert not loader.save({"llm.providers.openai.api_key": "sample", "llm.selections.core": []})
    write.assert_not_called()
    delete.assert_not_called()


def test_null_lifecycle_can_be_loaded_and_updated(tmp_path, monkeypatch):
    _patch_loader_home(monkeypatch, tmp_path)
    loader = ConfigLoader()
    original = loader.load().lifecycle
    loader._lifecycle_config_file.write_text("lifecycle: null\n", encoding="utf-8")
    assert loader.reload().lifecycle == original
    assert loader.save({"preferences.developer_mode": True})
    assert loader.load().lifecycle == original
    assert loader.save({"lifecycle.runtime_trace.raw_retention_days": 12})
    assert loader.reload().lifecycle.runtime_trace.raw_retention_days == 12


def test_save_cache_reads_effective_secret_after_writing(tmp_path, monkeypatch):
    _patch_loader_home(monkeypatch, tmp_path)
    store = stores.OSSecretStore(magi_home=tmp_path)
    native = stores.InMemorySecretStore()
    monkeypatch.setattr(stores.sys, "platform", "win32")
    monkeypatch.setattr(store, "_windows_get", native.get)
    monkeypatch.setattr(store, "_windows_set", native.set)
    ref = stores.make_secret_ref("llm", "providers", "openai", "api_key")
    monkeypatch.setenv(stores._env_var_name_for_ref(ref), "environment-value")
    with stores.override_secret_store(store):
        loader = ConfigLoader()
        loader.load()
        assert loader.save({"llm.providers.openai.api_key": "stored-value"})
        assert native.get(ref) == "stored-value"
        assert loader.load().llm.providers["openai"].api_key == "environment-value"
        assert loader.load() == loader.reload()
