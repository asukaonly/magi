"""History cache eligibility and exact-turn reads share one terminal state set."""

from magi_plugin_sdk.storage_models.chat_terminal import TERMINAL_CHAT_STATUSES

CLOSED_TURN_STATES = TERMINAL_CHAT_STATUSES | {"discarded", "superseded"}

# SQLite uses the partial index only if the predicate matches its definition.
ACTIVE_TURN_PREDICATE = "status NOT IN (" + ", ".join(repr(value) for value in sorted(CLOSED_TURN_STATES)) + ")"
