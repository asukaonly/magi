"""Explicit host grants for private channel journeys."""

from types import SimpleNamespace

import pytest

from magi.channels.private_access import owner_reference


@pytest.fixture
def approve_private_binding(monkeypatch):
    refs = []
    config = SimpleNamespace(agent=SimpleNamespace(memory=SimpleNamespace(owner_channel_refs=refs)))
    monkeypatch.setattr("magi.channels.private_access.get_config", lambda: config)

    def approve(mapping):
        ref = owner_reference(mapping)
        assert ref
        refs.append(ref)
        return refs

    return approve
