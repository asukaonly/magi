"""One original's direct relationships, independent of ranking work units."""
from __future__ import annotations

from dataclasses import dataclass, field

from .history_scan import HistoryScan
from .l1.ports import LocalHistoryReader
from .l2.experiences.authority import confirmed_anchor_groups
from .personal_history import Event, HistoryChanged, _matches

# Limit resident reverse links, never the set eligible for ranking. Dense
# neighborhoods use exact probes restricted to each governed work unit.
_REVERSE_LIMIT = 4096
Links = dict[str, set[tuple[str, str]]]


@dataclass(slots=True)
class AnchorRelations:
    """Only explicit, authorized rows can consume these private lookup hints."""

    scan: HistoryScan
    origin: str
    rejected: set[tuple[str, str]] = field(default_factory=set)
    _direct: Links = field(default_factory=dict)
    _wide_entities: set[str] = field(default_factory=set)
    _wide_episodes: bool = False
    _reader: LocalHistoryReader | None = None
    _entity_revision: int | None = None
    _episode_revision: int | None = None

    @classmethod
    async def load(cls, scan: HistoryScan, anchor: Event) -> AnchorRelations:
        """Resolve links before feedback or any per-tier result limit is applied."""
        result = cls(scan, anchor["event_id"])
        if scan.store:
            result.rejected = await scan.store.anchor_rejections(result.origin)
        if anchor.get("archived"):
            return result
        result._reader = scan.history.memory.l1.local_history_reader()
        if result._reader is not None:
            result._entity_revision = await result._reader.history_relation_revision()
        await result._load_entities()
        if scan.store:
            result._episode_revision = await scan.store.history_relation_revision()
            await result._load_groups()
        return result

    def _link(self, key: str, kind: str, ref: str) -> None:
        self._direct.setdefault(self.origin, set()).add((kind, ref))
        self._direct.setdefault(key, set()).add((kind, ref))

    async def _load_entities(self) -> None:
        history = self.scan.history
        store = history.memory.l1
        source = await store.get_event_entity_ids([self.origin])
        entities = {
            ref for ref in source.get(self.origin, ())
            if ref and ref != f"user:{history.user_id}" and not ref.startswith("site:")
        }
        if not entities:
            return
        per_entity = _REVERSE_LIMIT // len(entities)
        if per_entity < 2:
            self._wide_entities = entities
            return
        peers = await store.get_entity_event_ids(sorted(entities), limit_per_entity=per_entity)
        for ref in entities:
            ids = peers.get(ref, [])
            if len(ids) >= per_entity or self.origin not in ids:
                self._wide_entities.add(ref)
                continue
            for key in ids:
                if key != self.origin:
                    self._link(key, "entity", ref)

    async def _load_groups(self) -> None:
        history = self.scan.history
        store = self.scan.store
        assert store is not None
        episodes = await history.memory.l2.episodes.direct_episode_members(self.origin, limit=_REVERSE_LIMIT + 1)
        self._wide_episodes = len(episodes) > _REVERSE_LIMIT
        if not self._wide_episodes:
            for key, episode in episodes:
                self._link(key, "episode", episode)

        def active(row: Event) -> bool:
            return (
                row["correction_status"] == "uncorrected"
                and row.get("id") is not None and row["id"] <= self.scan.scope.watermark
                and _matches(row, self.scan.scope)
            )

        groups = await confirmed_anchor_groups(history, self.origin, in_scope=active)
        refs = {ref for group in groups for ref in group.event_ids if ref != self.origin}
        omitted = await store.omitted_previews(list(refs), calendar=False) if refs else set()
        for group in groups:
            if self.origin in group.event_ids and omitted.isdisjoint(group.event_ids):
                for key in group.event_ids:
                    self._link(key, "experience", group.item["experience_id"])

    async def links(self, active_ids: list[str]) -> Links:
        """Intersect direct memberships with the current authorized active records."""
        if not self._direct and not self._wide_entities and not self._wide_episodes:
            return {}
        if self.origin not in active_ids:
            return {}
        result = {key: self._direct[key].copy() for key in active_ids if key in self._direct}
        memory = self.scan.history.memory
        if self._wide_entities:
            for start in range(0, len(active_ids), 500):
                by_event = await memory.l1.get_event_entity_ids(active_ids[start:start + 500])
                for key, entities in by_event.items():
                    for ref in self._wide_entities.intersection(entities):
                        result.setdefault(key, set()).add(("entity", ref))
        if self._wide_episodes:
            for key, episode in await memory.l2.episodes.direct_episode_members(self.origin, event_ids=active_ids):
                result.setdefault(self.origin, set()).add(("episode", episode))
                result.setdefault(key, set()).add(("episode", episode))
        return result

    async def verify(self) -> None:
        """Visibility (including pair feedback) is separately fenced by HistoryScan."""
        if self._reader is not None and (
            self._reader is not self.scan.history.memory.l1.local_history_reader()
            or self._entity_revision != await self._reader.history_relation_revision()
        ):
            raise HistoryChanged
        if self.scan.store and self._episode_revision is not None:
            if self._episode_revision != await self.scan.store.history_relation_revision():
                raise HistoryChanged
