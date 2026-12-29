"""Shared relational implementation of the per-endpoint delivery ledger."""
from __future__ import annotations

import hashlib
import json
import uuid

from magi_plugin_sdk.audio import AudioPlaybackState
from magi_plugin_sdk.delivery import DeliveryContent, DeliveryReceipt
from magi_plugin_sdk.endpoints import EndpointRef
from magi_plugin_sdk.storage_models.delivery_outbox import (
    DeliveryState,
    DeliveryStatus,
    OutboundDelivery,
)
from magi_plugin_sdk.storage_models.delivery_plan import DeliveryPlan
from magi_plugin_sdk.storage_models.delivery_policy import (
    LEASE_MS,
    LIFETIME_MS,
    MAX_ATTEMPTS,
)

from magi_chat_storage.recall_citations import channel_content
from magi_chat_storage.relational import AsyncChatConnection, ChatDatabase, ChatRow
from magi_chat_storage.statements import mysql_ascii_lower, statement

_LIVE = statement("""NOT EXISTS (SELECT 1 FROM chat_global_clear_intent)
AND EXISTS (SELECT 1 FROM chat_sessions s WHERE s.session_id=chat_outbound_deliveries.session_id
    AND s.deleted_at_ms IS NULL AND s.archived_at_ms IS NULL)
AND EXISTS (SELECT 1 FROM chat_messages m WHERE m.message_id=chat_outbound_deliveries.message_id
    AND m.is_visible=1)
AND NOT EXISTS (SELECT 1 FROM chat_cleared_session_scopes s
    WHERE s.session_id=chat_outbound_deliveries.session_id COLLATE NOCASE)
AND NOT EXISTS (SELECT 1 FROM chat_cleared_message_scopes c
    WHERE c.session_id=chat_outbound_deliveries.session_id COLLATE NOCASE
    AND (c.message_id=chat_outbound_deliveries.message_id COLLATE NOCASE
      OR EXISTS (SELECT 1 FROM chat_messages u JOIN chat_messages m ON u.turn_id=m.turn_id
        WHERE m.message_id=chat_outbound_deliveries.message_id AND u.role='user'
          AND u.message_id=c.message_id COLLATE NOCASE)))""", mysql="""NOT EXISTS (SELECT 1 FROM chat_global_clear_intent)
AND EXISTS (SELECT 1 FROM chat_sessions s WHERE s.session_id=chat_outbound_deliveries.session_id
    AND s.deleted_at_ms IS NULL AND s.archived_at_ms IS NULL)
AND EXISTS (SELECT 1 FROM chat_messages m WHERE m.message_id=chat_outbound_deliveries.message_id
    AND m.is_visible=1)
AND NOT EXISTS (SELECT 1 FROM chat_cleared_session_scopes s
    WHERE {fold0} = {fold1})
AND NOT EXISTS (SELECT 1 FROM chat_cleared_message_scopes c
    WHERE {fold2} = {fold3}
    AND ({fold4} = {fold5}
      OR EXISTS (SELECT 1 FROM chat_messages u JOIN chat_messages m ON u.turn_id=m.turn_id
        WHERE m.message_id=chat_outbound_deliveries.message_id AND u.role='user'
          AND {fold6} = {fold7})))""", fold0=mysql_ascii_lower('s.session_id'), fold1=mysql_ascii_lower('chat_outbound_deliveries.session_id'), fold2=mysql_ascii_lower('c.session_id'), fold3=mysql_ascii_lower('chat_outbound_deliveries.session_id'), fold4=mysql_ascii_lower('c.message_id'), fold5=mysql_ascii_lower('chat_outbound_deliveries.message_id'), fold6=mysql_ascii_lower('u.message_id'), fold7=mysql_ascii_lower('c.message_id'))


_PRIOR_SEGMENTS = """chat_messages current_message
    JOIN chat_messages earlier ON earlier.turn_id=current_message.turn_id
        AND earlier.sequence_no<current_message.sequence_no
    JOIN chat_outbound_deliveries prior ON prior.message_id=earlier.message_id"""

_SAME_DESTINATION = """current_message.message_id=chat_outbound_deliveries.message_id
    AND prior.session_id=chat_outbound_deliveries.session_id
    AND prior.endpoint_json=chat_outbound_deliveries.endpoint_json"""

_CANCEL_BLOCKED = statement(
    """UPDATE chat_outbound_deliveries
       SET state='cancelled',last_error='EarlierSegmentNotConfirmed',content_json='{{}}',updated_at_ms=?
       WHERE state='pending' AND EXISTS (
           SELECT 1 FROM {prior} WHERE {same} AND {stopped}
       )""",
    mysql="""UPDATE chat_outbound_deliveries JOIN ({prior}) ON {same}
       SET chat_outbound_deliveries.state='cancelled',chat_outbound_deliveries.last_error='EarlierSegmentNotConfirmed',
           chat_outbound_deliveries.content_json='{{}}',chat_outbound_deliveries.updated_at_ms=?
       WHERE chat_outbound_deliveries.state='pending' AND {stopped}""",
    prior=_PRIOR_SEGMENTS, same=_SAME_DESTINATION,
    stopped="prior.state IN ('failed','uncertain','cancelled','expired')",
)


def _encode(value: dict) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


async def insert_outbound_deliveries(
    db: AsyncChatConnection, *, content: DeliveryContent, plan: DeliveryPlan,
    now_ms: int, lifetime_ms: int = LIFETIME_MS,
) -> None:
    """Insert immutable intents in the transaction accepting the message itself."""
    if not content.message_id or lifetime_ms <= 0:
        raise ValueError("Outbound delivery requires a durable message and positive lifetime")
    for target in plan.targets:
        if target.registry_key == "chat_sse":
            continue
        endpoint = _encode(target.to_dict())
        delivery_id = hashlib.sha256(_encode({"message": content.message_id, "endpoint": target.to_dict()}).encode()).hexdigest()
        payload = _encode(channel_content(content.to_dict()))
        rows = await db.execute_fetchall("SELECT endpoint_json,content_json FROM chat_outbound_deliveries WHERE delivery_id=?", (delivery_id,))
        if rows:
            if rows[0][0] != endpoint or _encode(channel_content(json.loads(rows[0][1]))) != payload:
                raise ValueError("A delivery identity cannot be reused for different content")
            continue
        inserted = await db.execute("""INSERT INTO chat_outbound_deliveries
            (delivery_id,message_id,session_id,user_id,endpoint_json,content_json,state,
             expires_at_ms,created_at_ms,updated_at_ms)
            SELECT ?,?,?,?,?,?,'pending',?,?,? WHERE EXISTS (
                SELECT 1 FROM chat_messages m WHERE m.message_id=? AND m.session_id=?
                    AND m.user_id=? AND m.role='assistant' AND m.is_visible=1 AND m.is_final=1)
            """, (delivery_id, content.message_id, plan.session_id, plan.user_id, endpoint, payload,
                   now_ms+lifetime_ms, now_ms, now_ms, content.message_id, plan.session_id, plan.user_id))
        if inserted.rowcount != 1:
            raise ValueError("Delivery intent does not belong to an accepted assistant message")


def _decode(row: ChatRow) -> OutboundDelivery:
    return OutboundDelivery(
        delivery_id=row["delivery_id"], message_id=row["message_id"], session_id=row["session_id"],
        user_id=row["user_id"], endpoint=EndpointRef.from_dict(json.loads(row["endpoint_json"])),
        content=DeliveryContent.from_dict(channel_content(json.loads(row["content_json"]))), state=row["state"],
        attempt_count=row["attempt_count"], lease_token=row["lease_token"], expires_at_ms=row["expires_at_ms"],
        receipt=DeliveryReceipt.from_dict(json.loads(row["receipt_json"])) if row["receipt_json"] else None,
    )


class OutboundDeliveries:
    """Lease arbitration and evidence-preserving recovery within one logical center."""

    def __init__(self, database: ChatDatabase) -> None:
        self.database = database

    async def claim_outbound_delivery(self, *, now_ms: int, message_id: str | None = None,
                                     lease_ms: int = LEASE_MS) -> OutboundDelivery | None:
        if lease_ms <= 0:
            raise ValueError("Delivery lease must be positive")
        async with self.database.session() as db:

            await db.begin_write()
            # In-flight calls without provider idempotency cannot be replayed safely.
            await db.execute("""UPDATE chat_outbound_deliveries SET
                state=CASE WHEN state='leased' THEN 'pending'
                           WHEN retry_safe=1 AND attempt_count<? THEN 'pending' ELSE 'uncertain' END,
                lease_token=NULL,lease_expires_at_ms=NULL,last_error='LeaseExpired',updated_at_ms=?
                WHERE state IN ('leased','sending') AND lease_expires_at_ms<=?""", (MAX_ATTEMPTS, now_ms, now_ms))
            await db.execute(statement("""UPDATE chat_outbound_deliveries SET state='cancelled',content_json='{{}}',
                lease_token=NULL,lease_expires_at_ms=NULL,updated_at_ms=?
                WHERE state IN ('pending','leased','sending') AND NOT ({part0})""", part0=_LIVE), (now_ms,))
            await db.execute("""UPDATE chat_outbound_deliveries SET state='expired',updated_at_ms=?
                WHERE state='pending' AND expires_at_ms<=?""", (now_ms, now_ms))
            await db.execute(_CANCEL_BLOCKED, (now_ms,))
            rows = await db.execute_fetchall(statement("""SELECT * FROM chat_outbound_deliveries
                WHERE state='pending' AND next_attempt_at_ms<=? AND (? IS NULL OR message_id=?)
                AND {live} AND NOT EXISTS (
                    SELECT 1 FROM {prior} WHERE {same}
                      AND (prior.state!='succeeded' OR prior.receipt_json IS NULL)
                ) ORDER BY created_at_ms,delivery_id LIMIT 1""",
                live=_LIVE, prior=_PRIOR_SEGMENTS, same=_SAME_DESTINATION,
            ), (now_ms, message_id, message_id))
            if not rows:
                await db.commit()
                return None
            row = rows[0]
            token = uuid.uuid4().hex
            await db.execute("""UPDATE chat_outbound_deliveries SET state='leased',lease_token=?,
                lease_expires_at_ms=?,updated_at_ms=? WHERE delivery_id=?""",
                (token, now_ms+lease_ms, now_ms, row["delivery_id"]))
            result = await db.execute_fetchall("SELECT * FROM chat_outbound_deliveries WHERE delivery_id=?", (row["delivery_id"],))
            await db.commit()
            return _decode(result[0])

    async def begin_outbound_attempt(self, item: OutboundDelivery, *, retry_safe: bool, now_ms: int) -> bool:
        async with self.database.session() as db:
            changed = await db.execute(statement("""UPDATE chat_outbound_deliveries SET state='sending',
                attempt_count=attempt_count+1,retry_safe=?,updated_at_ms=?
                WHERE delivery_id=? AND lease_token=? AND state='leased'
                AND message_id=? AND session_id=? AND user_id=? AND endpoint_json=?
                AND lease_expires_at_ms>? AND expires_at_ms>? AND {part0}""", part0=_LIVE),
                (int(retry_safe), now_ms, item.delivery_id, item.lease_token,
                 item.message_id, item.session_id, item.user_id, _encode(item.endpoint.to_dict()), now_ms, now_ms))
            await db.commit()
            return changed.rowcount == 1

    async def settle_outbound_delivery(self, item: OutboundDelivery, *, state: DeliveryState, now_ms: int,
                                       receipt: DeliveryReceipt | None = None, error: str | None = None,
                                       retry_at_ms: int = 0) -> bool:
        if state not in {"pending", "succeeded", "uncertain", "failed", "cancelled"}:
            raise ValueError("Unsupported delivery settlement")
        if (state == "succeeded") != (receipt is not None):
            raise ValueError("Successful delivery requires a receipt")
        if receipt is not None and not receipt.confirms(
            channel_id=item.endpoint.registry_key, session_id=item.session_id, delivery_id=item.delivery_id,
        ):
            return False
        async with self.database.session() as db:
            changed = await db.execute(statement("""UPDATE chat_outbound_deliveries SET state=?,receipt_json=?,last_error=?,
                next_attempt_at_ms=?,lease_token=NULL,lease_expires_at_ms=NULL,updated_at_ms=?
                WHERE delivery_id=? AND lease_token=? AND state IN ('leased','sending')
                AND message_id=? AND session_id=? AND user_id=? AND endpoint_json=?
                AND (state='sending' OR ?!='succeeded')
                AND (?!='pending' OR state='leased' OR (retry_safe=1 AND attempt_count<?))
                AND lease_expires_at_ms>? AND {part0}""", part0=_LIVE),
                (state, _encode(receipt.to_dict()) if receipt else None, error, retry_at_ms, now_ms,
                 item.delivery_id, item.lease_token, item.message_id, item.session_id, item.user_id,
                 _encode(item.endpoint.to_dict()), state, state, MAX_ATTEMPTS, now_ms))
            await db.commit()
            return changed.rowcount == 1

    async def list_outbound_deliveries(self, *, message_id: str) -> list[OutboundDelivery]:
        async with self.database.session() as db:

            rows = await db.execute_fetchall("SELECT * FROM chat_outbound_deliveries WHERE message_id=? ORDER BY delivery_id", (message_id,))
            return [_decode(row) for row in rows]

    async def cancel_run_outbound_deliveries(self, *, session_id: str, run_id: str, now_ms: int) -> None:
        async with self.database.session() as db:
            await db.execute("""UPDATE chat_outbound_deliveries SET state='cancelled',lease_token=NULL,
                lease_expires_at_ms=NULL,updated_at_ms=? WHERE session_id=?
                AND state IN ('pending','leased') AND message_id IN (
                    SELECT m.message_id FROM chat_messages m JOIN chat_turns t ON m.turn_id=t.turn_id
                    WHERE t.session_id=? AND t.run_id=?)""", (now_ms, session_id, session_id, run_id))
            await db.commit()

    async def list_run_outbound_deliveries(self, *, session_id: str, run_id: str) -> list[OutboundDelivery]:
        async with self.database.session() as db:

            rows = await db.execute_fetchall("""SELECT d.* FROM chat_outbound_deliveries d
                JOIN chat_messages m ON m.message_id=d.message_id JOIN chat_turns t ON t.turn_id=m.turn_id
                WHERE d.session_id=? AND t.run_id=? ORDER BY d.created_at_ms,d.delivery_id""", (session_id, run_id))
            return [_decode(row) for row in rows]

    async def list_recent_outbound_status(self, *, limit: int = 50) -> list[DeliveryStatus]:
        if not 1 <= limit <= 100:
            raise ValueError("Delivery status limit must be between 1 and 100")
        async with self.database.session() as db:

            rows = await db.execute_fetchall(statement("""SELECT delivery_id,message_id,session_id,
                endpoint_json,state,attempt_count,updated_at_ms,receipt_json FROM chat_outbound_deliveries
                WHERE {part0} ORDER BY created_at_ms DESC,delivery_id LIMIT ?""", part0=_LIVE), (limit,))
            return [DeliveryStatus(
                delivery_id=row["delivery_id"], message_id=row["message_id"], session_id=row["session_id"],
                endpoint=EndpointRef.from_dict(json.loads(row["endpoint_json"])), state=row["state"],
                attempt_count=row["attempt_count"], updated_at_ms=row["updated_at_ms"],
                playback_state=_playback_state(row["receipt_json"]),
            ) for row in rows]


def _playback_state(raw: str | None) -> AudioPlaybackState | None:
    receipt = DeliveryReceipt.from_dict(json.loads(raw)) if raw else None
    return receipt.playback.state if receipt is not None and receipt.playback is not None else None
