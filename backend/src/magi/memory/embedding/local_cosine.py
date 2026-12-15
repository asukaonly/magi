"""Exact float32 arithmetic shared by local search and historical comparisons."""

import numpy as np

from .ports import LocalVector


def normalize_rows(matrix: LocalVector) -> None:
    """Normalize a private work matrix without modifying stored embeddings."""
    matrix /= np.maximum(np.linalg.norm(matrix, axis=1, keepdims=True), 1e-9)


def query_scores(normalized: LocalVector, query: list[float]) -> LocalVector:
    """Keep duplicate rows tied across changes in batch size or segment boundaries."""
    vector = np.asarray(query, dtype=np.float32)
    if vector.shape != (normalized.shape[1],):
        raise ValueError("Query vector dimension does not match the scoring matrix")
    # A BLAS matrix-vector kernel may change reduction order with the number
    # of rows, even at fixed width. Contract each row in the same float32 order.
    unit = vector / max(float(np.linalg.norm(vector)), 1e-9)
    values: LocalVector = np.einsum("ij,j->i", normalized, unit, dtype=np.float32, optimize=False)
    return values
