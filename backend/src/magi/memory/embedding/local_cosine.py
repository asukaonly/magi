"""Exact float32 arithmetic shared by local search and historical comparisons."""

import numpy as np

from .ports import LocalVector


def normalize_rows(matrix: LocalVector) -> None:
    """Normalize a private work matrix without modifying stored embeddings."""
    matrix /= np.maximum(np.linalg.norm(matrix, axis=1, keepdims=True), 1e-9)


def query_scores(normalized: LocalVector, query: list[float]) -> LocalVector:
    vector = np.asarray(query, dtype=np.float32)
    return normalized @ (vector / max(float(np.linalg.norm(vector)), 1e-9))
