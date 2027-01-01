"""Tests for eval namespace helpers."""

from __future__ import annotations

import pytest

from magi.memory.eval_support.namespace import (
    EvalNamespaceManager,
    build_eval_namespace,
)


@pytest.mark.parametrize(
    "parts,expected",
    [
        (("LongMemEval", "run 01", "question/1"), "benchmark/longmemeval/run_01/question_1"),
        ((" LongMemEval / Run:01 ", "", "..."), "benchmark/longmemeval_run_01/unknown/unknown"),
        (("BENCH", "r-1.2", "a___b"), "benchmark/bench/r-1.2/a_b"),
    ],
)
def test_namespace_normalizes_each_component(parts, expected):
    assert (
        build_eval_namespace(benchmark_name=parts[0], run_id=parts[1], question_id=parts[2])
        == expected
    )


@pytest.mark.asyncio
async def test_unscoped_cleanup_never_calls_cleaner():
    deleted = []

    async def clean(scope):
        deleted.append(scope)
        return 1

    manager = EvalNamespaceManager(cleaner=clean)
    for namespace in ("local_user", "benchmark/a/b", "benchmark/test/run/q "):
        with pytest.raises(ValueError):
            manager.register_namespace(namespace)
        with pytest.raises(ValueError):
            await manager.reset_namespace(namespace)
    namespace = manager.create_namespace(benchmark_name="bench", run_id="1", question_id="q")
    assert await manager.reset_namespace(namespace) == 1
    assert deleted == [namespace]
    assert not manager.is_registered(namespace)
