"""Chat ownership and durable admission of explicit tool commands."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
import json
import time
from typing import Any

from magi_plugin_sdk.storage_models.identities import identity_key
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .contracts import ChatMessageRecord
from .errors import ChatMessageConflictError, ChatTurnConflictError
from .ports import ChatTranscriptRepository


class CommandInProgress(RuntimeError):
    """An accepted command has no durable terminal reply yet."""


class CommandRunResult(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    success: bool
    message_id: str = Field(min_length=1)
    invocation_message_id: str | None = Field(min_length=1)
    output: str
    error: str | None
    error_code: str | None
    execution_time_ms: int = Field(ge=0)


@dataclass(frozen=True, slots=True)
class CommandSubmission:
    user_id: str
    session_id: str
    idempotency_key: str
    tool_name: str
    arguments: dict[str, Any]
    invocation_text: str
    agent_id: str
    workspace: str | None

    @property
    def turn_id(self) -> str:
        return "cmd_" + identity_key("command", self.user_id, self.idempotency_key)[:32]

    @property
    def entry_id(self) -> str:
        return "msg_" + identity_key(self.turn_id, "submitted")[:32]

    @property
    def result_id(self) -> str:
        return "msg_" + identity_key(self.turn_id, "result")[:32]

    @property
    def fingerprint(self) -> str:
        return identity_key(
            self.turn_id, self.user_id, self.session_id, self.agent_id, self.workspace or "",
            self.tool_name, self.invocation_text, json.dumps(self.arguments, sort_keys=True, allow_nan=False),
        )

    def row(
        self, *, result: CommandRunResult | None, arguments: dict[str, Any],
    ) -> ChatMessageRecord:
        kind = "command_result" if result else "command_invocation"
        payload: dict[str, Any] = {"tool_name": self.tool_name, "arguments": arguments}
        if result:
            payload.update(result.model_dump(exclude={"output", "message_id"}))
            if result.invocation_message_id is None:
                del payload["invocation_message_id"]
                payload["invocation_text"] = self.invocation_text
        return ChatMessageRecord(
            message_id=result.message_id if result else self.entry_id,
            session_id=self.session_id, turn_id=self.turn_id, user_id=self.user_id,
            role="tool" if result else "user", message_kind=kind,
            content_text=result.output if result else self.invocation_text or f"/{self.tool_name}",
            payload_json=json.dumps(
                {"request_fingerprint": self.fingerprint, kind if result else "command": payload},
                ensure_ascii=False, allow_nan=False,
            ),
            is_visible=True, is_final=True, created_at_ms=int(time.time() * 1000),
            sequence_no=2 if result and result.invocation_message_id else 1,
            replaces_message_id=None, replaced_by_message_id=None,
        )


class CommandTranscript:
    """One submitted identity can authorize at most one dispatch, even across restarts."""

    def __init__(self, store: ChatTranscriptRepository, notify: Callable[..., Awaitable[None]]) -> None:
        self._store = store
        self._notify = notify

    async def claim(
        self, command: CommandSubmission, rejection: CommandRunResult | None,
    ) -> CommandRunResult | None:
        """Return a recorded outcome on replay. Only a newly accepted invocation may proceed."""
        row = command.row(result=rejection, arguments=command.arguments)
        first, created = await self._append(row, command.workspace)
        if created:
            return rejection
        self._validate(command, first)
        if first.message_kind == "command_result":
            return self._read_result(command, first, invocation_id=None)
        if first.message_kind != "command_invocation" or first.role != "user":
            raise ChatMessageConflictError("Invalid command identity")
        terminal = await self._load(command, command.result_id)
        if terminal is None:
            raise CommandInProgress("Command already accepted. Check its outcome in the original session.")
        return self._read_result(command, terminal, invocation_id=first.message_id)

    async def require_current(self, command: CommandSubmission) -> None:
        """Recheck the exact durable entry after permission prompts and before execution."""
        try:
            first = await self._load(command, command.entry_id)
            if first is None or first.message_kind != "command_invocation" or first.role != "user":
                raise PermissionError("Command is unavailable")
            self._validate(command, first)
        except (ChatMessageConflictError, ChatTurnConflictError) as exc:
            raise PermissionError("Command is unavailable") from exc

    async def finish(
        self, command: CommandSubmission, result: CommandRunResult, arguments: dict[str, Any],
    ) -> CommandRunResult:
        record, _ = await self._append(
            command.row(result=result, arguments=arguments), command.workspace, parent_message_id=command.entry_id,
        )
        return self._read_result(command, record, invocation_id=command.entry_id)

    async def _append(
        self, row: ChatMessageRecord, workspace: str | None, *, parent_message_id: str | None = None,
    ) -> tuple[ChatMessageRecord, bool]:
        record, created = await self._store.append_session_message_once(
            row, workspace_path=workspace, parent_message_id=parent_message_id,
        )
        if created:
            await self._notify(user_id=row.user_id, session_id=row.session_id, message_id=row.message_id)
        return record, created

    async def _load(self, command: CommandSubmission, message_id: str) -> ChatMessageRecord | None:
        return await self._store.read_session_message(
            user_id=command.user_id, session_id=command.session_id, message_id=message_id,
            workspace_path=command.workspace,
        )

    @staticmethod
    def _validate(command: CommandSubmission, row: ChatMessageRecord) -> dict[str, Any]:
        try:
            payload = json.loads(row.payload_json)
        except (ValueError, TypeError) as exc:
            raise ChatMessageConflictError("Invalid stored command") from exc
        if (
            row.turn_id != command.turn_id or row.session_id != command.session_id
            or row.user_id != command.user_id or not row.is_visible or not row.is_final
            or not isinstance(payload, dict) or payload.get("request_fingerprint") != command.fingerprint
        ):
            raise ChatMessageConflictError("Command identity has different input")
        return payload

    @classmethod
    def _read_result(
        cls, command: CommandSubmission, row: ChatMessageRecord, *, invocation_id: str | None,
    ) -> CommandRunResult:
        data = cls._validate(command, row).get("command_result")
        if (
            row.message_kind != "command_result" or row.role != "tool"
            or row.message_id != (command.result_id if invocation_id else command.entry_id)
            or not isinstance(data, dict) or data.get("invocation_message_id") != invocation_id
        ):
            raise ChatMessageConflictError("Invalid stored command result")
        try:
            return CommandRunResult.model_validate({
                "message_id": row.message_id, "output": row.content_text,
                "invocation_message_id": invocation_id,
                **{key: data[key] for key in ("success", "error", "error_code", "execution_time_ms")},
            })
        except (KeyError, ValidationError) as exc:
            raise ChatMessageConflictError("Invalid stored command result") from exc
