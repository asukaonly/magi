"""Memory API for the rewritten L0-L4 memory system."""

from __future__ import annotations

from .router import memory_router

# Import route modules for registration side effects.
from . import storage_routes as _storage_routes  # noqa: F401
from . import dashboard_routes as _dashboard_routes  # noqa: F401
from . import maintenance_routes as _maintenance_routes  # noqa: F401
from . import overview_routes as _overview_routes  # noqa: F401
from . import search_routes as _search_routes  # noqa: F401
from . import library_routes as _library_routes  # noqa: F401
from . import archive_routes as _archive_routes  # noqa: F401
from .eval import routes as _eval_routes  # noqa: F401
from . import embedding_routes as embedding_routes  # noqa: E402,F401
from .l0 import routes as _l0_routes  # noqa: F401
from .l1 import routes as _l1_routes  # noqa: F401
from .l2 import episodes_routes as _l2_episodes_routes  # noqa: F401
from .l2 import chat_change_routes as _l2_chat_change_routes  # noqa: F401
from .l2 import correction_routes as _l2_correction_routes  # noqa: F401
from .l2 import context_routes as _l2_context_routes  # noqa: F401
from .l2 import forget_routes as _l2_forget_routes  # noqa: F401
from .l2 import knowledge_routes as _l2_knowledge_routes  # noqa: F401
from .l2 import entity_identity_routes as _l2_entity_identity_routes  # noqa: F401
from .l2 import operations_routes as _l2_operations_routes  # noqa: F401
from .l2 import failure_routes as _l2_failure_routes  # noqa: F401
from .l2 import review_routes as _l2_review_routes  # noqa: F401
from .l2 import consolidation_routes as _l2_consolidation_routes  # noqa: F401
from .l2 import status_routes as _l2_status_routes  # noqa: F401
from .l3 import routes as _l3_routes  # noqa: F401
from .l4 import routes as _l4_routes  # noqa: F401
from . import manual_entries_routes as _manual_entries_routes  # noqa: F401
from . import history_import_routes as _history_import_routes  # noqa: F401
from . import portability_routes as _portability_routes  # noqa: F401
from .portrait_routes import build_router as _build_portrait_router
from .stories_routes import build_router as _build_stories_router
from .portrait_self_routes import build_router as _build_portrait_self_router

memory_router.include_router(_build_portrait_router())
memory_router.include_router(_build_stories_router())
memory_router.include_router(_build_portrait_self_router())

__all__ = ["memory_router"]

from . import quality_routes  # noqa: F401,E402
