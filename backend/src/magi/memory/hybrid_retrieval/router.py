"""Small routing helpers for hybrid retrieval."""

from __future__ import annotations

from typing import Any

from ..context_scope.models import normalize_context_resolution_signals
from .models import RetrievalQuery


def build_query(**kwargs: Any) -> RetrievalQuery:
    """Narrow external context signals before building a retrieval request."""
    kwargs["context_signals"] = normalize_context_resolution_signals(kwargs.get("context_signals"))
    return RetrievalQuery(**kwargs)
