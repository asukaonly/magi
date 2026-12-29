"""Reply publishers for isolated chat transaction tests."""

from types import SimpleNamespace

from magi.delivery.routing import build_delivery_plan


async def native_plan(context):
    return build_delivery_plan(session_id=context.session_id, user_id=context.user_id)


def reply_port(publish, *, plan=native_plan):
    return SimpleNamespace(resolve_delivery_plan=plan, deliver_final_response=publish)
