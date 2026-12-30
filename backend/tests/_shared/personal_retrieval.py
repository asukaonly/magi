"""Use the production personal coordinator with isolated local-memory ports."""
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from magi_plugin_sdk import PluginConnection
from magi_plugin_sdk.source_query import SourceQueryCapabilities
from magi_plugin_sdk.sources import SourceSpec
from magi.awareness.source_store import SourceStore
from magi.awareness.retrieval.service import PersonalRetrievalService
from magi.memory.hybrid_retrieval.models import RetrievalPayload
from magi.plugins.sources import SourceRegistry


def memory_query_port(payload: RetrievalPayload | None = None, db_path: str | None = None):
    """Observe real query construction and supply only production-shaped evidence."""
    from magi.memory.hybrid_retrieval import build_query
    from magi.memory.l2.entities.catalog.lookup import get_canonical_names

    async def resolve(entity_ids):
        return await get_canonical_names(db_path, entity_ids) if db_path else {}

    return SimpleNamespace(
        build_query=Mock(wraps=build_query),
        query=AsyncMock(return_value=payload if payload is not None else RetrievalPayload()),
        get_canonical_names=AsyncMock(side_effect=resolve),
    )


def personal_port(memory_port, *, owner=None):
    service = PersonalRetrievalService(
        memory=memory_port, registry=SourceRegistry(), store=None,
        get_connection=lambda _: None,
        governance=SimpleNamespace(
            capture=AsyncMock(return_value=0), unchanged=AsyncMock(return_value=True),
            visible=AsyncMock(return_value=True), all_visible=AsyncMock(return_value=True),
        ),
        resolve_names=memory_port.get_canonical_names,
    )
    async def retrieve(request, *, source_scope, retrieval_policy, context):
        from magi.memory.use_context import OWNER_PRIVATE, UseContext, bind_use, current_use, model_lookup

        if owner is None:
            return await service.retrieve(request, source_scope=source_scope, retrieval_policy=retrieval_policy)
        # These journey fixtures bypass the channel and chat admission steps.
        with bind_use(current_use() or UseContext.capture(
            owner_id=owner, sender_ref=owner, persona_id=None, purpose="chat",
            visibility_scope=OWNER_PRIVATE, explicit_lookup=True,
        )):
            async with model_lookup(request.user_id):
                return await service.retrieve(request, source_scope=source_scope, retrieval_policy=retrieval_policy)
    return SimpleNamespace(retrieve=retrieve)

def make_source(registry, connections, name="work", provider="gmail", query=None):
    connection = PluginConnection(connection_id=name, plugin_id=provider, display_name=name, enabled=True)
    connections[name] = connection
    source = SimpleNamespace(source_id="mail", source_type="mail", connection=connection,
                             query_source=query or AsyncMock())
    registry.register(provider, name + ":mail", source, SourceSpec(
        source_id=name + ":mail", display_name=name, domain="mail",
        query_capabilities=SourceQueryCapabilities(provider=provider, operations=["search", "read", "thread"], fields=["content", "thread", "labels"]),
        metadata={"connection_id": name},
    ))
    return source


def local_event(account="work", text="A travel plan", version="1"):
    return {"evidence_class": "external_observation",
            "event_id": "event-" + account, "content": text, "source": "mail", "timestamp": 100,
            "metadata": {"source_connection_id": account, "source_id": "mail", "source_object_id": "m1",
                         "source_object_version": version, "source_content_fields": ["content"], "thread_id": "t1"}}


def local_payload(events=(), **shape):
    return RetrievalPayload(l1_events=list(events), trace={"recall_shape": {
        "domain_hint": "mail", "operation": "search", "search_query": "travel", **shape}})


def setup_service(tmp_path, payload):
    registry, connections = SourceRegistry(), {}
    memory = SimpleNamespace(query=AsyncMock(return_value=payload), memory_db_path="unused")
    governance = SimpleNamespace(capture=AsyncMock(return_value="epoch"), unchanged=AsyncMock(return_value=True),
                                 visible=AsyncMock(return_value=True), all_visible=AsyncMock(return_value=True))
    service = PersonalRetrievalService(memory=memory, registry=registry, store=SourceStore(tmp_path / "sources.db"),
        get_connection=connections.get, governance=governance)
    return service, registry, connections
