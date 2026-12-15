from functools import partial
import json

import httpx
import pytest

from magi.config.memory_models import ChromaVectorSettings
from magi.memory.embedding.chroma_client import ChromaVectorClient


@pytest.fixture
async def chroma(monkeypatch):
    clients = []
    factory = httpx.AsyncClient

    def connect(handler, **settings):
        monkeypatch.setattr(
            httpx, "AsyncClient", partial(factory, transport=httpx.MockTransport(handler))
        )
        client = ChromaVectorClient(ChromaVectorSettings(**settings))
        clients.append(client)
        return client

    yield connect
    for client in clients:
        await client.close()


@pytest.mark.parametrize(
    "host", ["https://example.test/proxy", "https://example.test/proxy/api/v2/"]
)
async def test_missing_collection_checks_the_configured_database(chroma, monkeypatch, host):
    paths = []
    monkeypatch.setenv("MAGI_TEST_HEADERS", '{"Authorization": "Bearer example"}')

    def reply(request):
        assert request.headers["authorization"] == "Bearer example"
        assert request.url.host == "example.test" and request.url.port is None
        paths.append(request.url.raw_path.decode())
        if len(paths) == 1:
            return httpx.Response(404, json={"error": "NotFoundError"})
        return httpx.Response(200, json={"name": "db space", "tenant": "acme"})

    client = chroma(
        reply, host=host, tenant="acme", database="db space", headers_env="MAGI_TEST_HEADERS"
    )
    assert await client.search("missing", [1.0], 10, None) == []
    expected = "/proxy/api/v2/tenants/acme/databases/db%20space"
    assert paths == [f"{expected}/collections/missing", expected]


@pytest.mark.parametrize("endpoint", ["count", "query", "get"])
@pytest.mark.parametrize("database_status", [200, 404, 503])
async def test_missing_collection_after_lookup_checks_database(chroma, endpoint, database_status):
    requests = []

    def reply(request):
        target = request.url.path.rsplit("/", 1)[-1]
        requests.append(target)
        if target == "collection":
            return httpx.Response(200, json={"id": "10a20594-1671-4cb6-88bb-55732fb74e7d"})
        if target == endpoint:
            return httpx.Response(404, json={"error": "NotFoundError"})
        if target == "count":
            return httpx.Response(200, json=1)
        assert target == "default_database"
        detail = {"error": "NotFoundError"} if database_status == 404 else {}
        return httpx.Response(database_status, json=detail)

    client = chroma(reply)
    read = (
        client.vectors("collection", ["record"]) if endpoint == "get"
        else client.search("collection", [1.0], 1, None)
    )
    if database_status == 200:
        assert await read == ({} if endpoint == "get" else [])
    else:
        with pytest.raises(httpx.HTTPStatusError) as error:
            await read
        assert error.value.response.status_code == database_status
    expected_endpoints = ["count", "query"] if endpoint == "query" else [endpoint]
    assert requests == ["collection", *expected_endpoints, "default_database"]


@pytest.mark.parametrize(
    "status, detail",
    [(401, {"error": "Unauthorized"}), (503, {}), (404, {"detail": "Not Found"}), (404, None)],
)
async def test_service_errors_propagate_during_collection_cleanup(chroma, status, detail):
    def reply(request):
        assert request.method == "DELETE"
        return httpx.Response(status, json=detail) if detail else httpx.Response(status)

    with pytest.raises(httpx.HTTPStatusError):
        await chroma(reply).reconcile("collection", None)


async def test_missing_database_propagates_during_collection_lookup(chroma):
    client = chroma(lambda _: httpx.Response(404, json={"error": "NotFoundError"}))
    with pytest.raises(httpx.HTTPStatusError) as error:
        await client.vectors("collection", ["a"])
    assert error.value.request.url.path.endswith("/databases/default_database")


async def test_connection_failure_propagates(chroma):
    def offline(request):
        raise httpx.ConnectError("Unreachable", request=request)

    with pytest.raises(httpx.ConnectError):
        await chroma(offline).search("collection", [1.0], 1, None)


@pytest.mark.parametrize("headers", [None, "[]", '{"Authorization": 12}'])
async def test_invalid_credentials_fail_before_sending_a_request(chroma, monkeypatch, headers):
    def unexpected(request):
        pytest.fail("A request was sent without valid Chroma credentials")

    key = "MAGI_TEST_CHROMA_AUTH"
    if headers is None:
        monkeypatch.delenv(key, raising=False)
    else:
        monkeypatch.setenv(key, headers)
    with pytest.raises(ValueError, match="Chroma authentication"):
        await chroma(unexpected, headers_env=key).search("collection", [1.0], 1, None)


@pytest.mark.parametrize("distances", [[[-1.0]], [[]], []])
async def test_invalid_query_results_are_rejected(chroma, distances):
    def reply(request):
        if request.url.path.endswith("/count"):
            return httpx.Response(200, json=1)
        if request.url.path.endswith("/query"):
            return httpx.Response(
                200,
                json={
                    "ids": [["record"]],
                    "distances": distances,
                    "metadatas": [[{"entity_id": "entity"}]],
                },
            )
        return httpx.Response(200, json={"id": "10a20594-1671-4cb6-88bb-55732fb74e7d"})

    with pytest.raises(ValueError):
        await chroma(reply).search("collection", [1.0], 1, None)


async def test_chroma_restricts_neighbors_by_opaque_ids_and_partition(chroma):
    calls = []

    def reply(request):
        if request.method == "GET":
            if request.url.path.endswith("/count"):
                return httpx.Response(200, json=999)
            return httpx.Response(200, json={"id": "12345678-1234-1234-1234-123456789abc"})
        calls.append(json.loads(request.content))
        return httpx.Response(200, json={"ids": [[]], "metadatas": [[]], "distances": [[]]})

    client = chroma(reply)
    assert not await client.search("collection", [1.0], 500, "owner", record_ids=[])
    assert not await client.search("collection", [1.0], 500, "owner", record_ids=["opaque-a", "opaque-b"])
    assert calls == [{
        "where": {"partition": "owner"}, "query_embeddings": [[1.0]], "n_results": 2,
        "ids": ["opaque-a", "opaque-b"], "include": ["distances", "metadatas"],
    }]
