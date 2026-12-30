"""Thin orchestration layer for benchmark-facing memory evaluation support."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .contracts import EvalMemoryQuery, EvalMemoryQueryResult, EvalMemoryWriteRecord
from .namespace import EvalNamespaceManager

if TYPE_CHECKING:
    from .reader import EvalMemoryReader
    from .writer import EvalMemoryWriter


class EvalMemoryService:
    """Coordinate namespace management, replay writes, and memory reads."""

    def __init__(
        self, *, namespace_manager: EvalNamespaceManager, writer: EvalMemoryWriter, reader: EvalMemoryReader,
    ) -> None:
        self.namespace_manager = namespace_manager
        self.writer = writer
        self.reader = reader

    def create_namespace(self, *, benchmark_name: str, run_id: str, question_id: str) -> str:
        return self.namespace_manager.create_namespace(
            benchmark_name=benchmark_name,
            run_id=run_id,
            question_id=question_id,
        )

    async def reset_namespace(self, namespace: str) -> int:
        return await self.namespace_manager.reset_namespace(namespace)

    async def write_records(
        self,
        *,
        namespace: str,
        records: list[EvalMemoryWriteRecord],
    ) -> list[dict[str, Any]]:
        results = await self.writer.write_records(namespace=namespace, records=records)
        self.namespace_manager.register_namespace(namespace)
        return results

    async def query_memory(self, query: EvalMemoryQuery) -> EvalMemoryQueryResult:
        self.namespace_manager.register_namespace(query.namespace)
        return await self.reader.query_memory(query)
