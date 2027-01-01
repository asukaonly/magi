"""Explicit review stub for tests focused on downstream storage, not semantics."""

import json

from magi.memory.l2.self_report_review import PERSON_ALIAS_REVIEW_PROMPT, SELF_REPORT_REVIEW_PROMPT


def supported_review_response(kwargs):
    messages = kwargs.get("messages", [])
    if not any(str(m.get("content")).startswith((SELF_REPORT_REVIEW_PROMPT, PERSON_ALIAS_REVIEW_PROMPT)) for m in messages):
        return None
    # A format retry appends repair instructions after the same JSON request.
    data, _ = json.JSONDecoder().raw_decode(messages[-1]["content"])
    return json.dumps(
        {
            "reviews": [
                {
                    "claim_index": candidate["claim_index"], "verdict": "supported",
                    **({"preference_scope": "general"} if candidate["predicate"].upper() in
                       {"LIKES", "DISLIKES", "INTERESTED_IN"} else {}),
                }
                for candidate in data["candidates"]
            ]
        }
    )
