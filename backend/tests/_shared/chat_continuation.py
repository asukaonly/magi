"""Storage-provider contract for a handoff whose acknowledgement was already delivered."""

import json

from magi_plugin_sdk.storage_models.chat_terminal import chat_continuation_task_id

from _shared.chat_inputs import accept_chat_input
from _shared.accepted_chat_outcome import commit_first_delivery
from magi.chat.contracts import ChatMessageRecord


async def verify_completed_continuation(store) -> None:
    for turn, status, target, expected in (
        ("same", "completed", "same", True),
        ("wrong", "completed", "other", False),
        ("blocked", "blocked", "blocked", False),
        ("partial", "partial", "partial", False),
        ("uncertain", "uncertain", "uncertain", False),
    ):
        await accept_chat_input(store,
            session_id="s", user_id="u", turn_id=turn, message_text="Check progress", created_at_ms=100,
        )
        await store.ensure_task_execution_budget(root_turn_id=turn, max_llm_calls=60, max_worker_launches=8)
        message = ChatMessageRecord(
            f"reply-{turn}", "s", turn, "u", "assistant", "assistant_final", "Queued",
            json.dumps({"background_task_id": chat_continuation_task_id(target)}),
            True, True, 201, 2, None, None,
        )
        assert await commit_first_delivery(store,
            post_turn_source="conversation", turn_id=turn, messages=[message],
            attachment_payloads_by_message_id={}, trace_id=None, execution_mode="agent_run",
            ux_plan={}, response_mode="final_only", started_at_ms=100, completed_at_ms=201,
            terminal_status=status,
        )
        origin = dict(root_turn_id=turn, session_id="s", user_id="u", run_id=f"run-{turn}")
        assert not await store.claim_task_continuation(**(origin | {"run_id": "foreign"}))
        assert await store.claim_task_continuation(**origin) is expected
        assert not await store.claim_task_continuation(**origin)
