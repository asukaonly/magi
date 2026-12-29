"""Remote embedding capability and its single-request response contract."""

from dataclasses import dataclass
from typing import Protocol, runtime_checkable


@dataclass(frozen=True, slots=True)
class EmbeddingBatch:
    """Vectors in input order. An empty set rejects the entire batch but can carry usage."""

    vectors: list[list[float]]
    input_tokens: int | None


@runtime_checkable
class EmbeddingAdapter(Protocol):
    @property
    def provider_name(self) -> str: ...

    @property
    def model_name(self) -> str: ...

    @property
    def embedding_dimension(self) -> int | None: ...

    async def request_embeddings(self, texts: list[str]) -> EmbeddingBatch:
        """Issue exactly one remote request with nonblank inputs."""
        ...
