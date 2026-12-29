"""Typed direct-action requirements. Text alone never grants authority."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass
from typing import Literal

from magi.events.literals import QUOTED, mask_quoted

from .calendar import Calendar, without_calendar

Action = Literal["file", "save", "task", "reminder", "send"]

_STATUS = (
    ("completed", r"完成|\b(?:complete|completed|done)\b"),
    ("cancelled", r"取消|\bcancel(?:led)?\b"),
    ("waiting", r"等待|\bwaiting\b"),
    ("active", r"进行中|\bactive\b"),
)
_TASK_OP = (
    ("delete", r"删除|\bdelete\b"),
    ("create", r"新建|创建|添加|加个|记个|\b(?:create|add)\b"),
    ("update", r"修改|更新|\bupdate\b"),
)


_COMMAND = re.compile(
    r"^(?:(?:好的?|请你?|麻烦你?|再|然后|帮我|给我|替我|为我|我要|我想|记得|到时|在|于|已(?:经)?|我|帮你|为你|给你)\s*)*"
    r"(?:(?:设(?:置)?|加|创建|安排|订|建|定)(?:好|了|完成)?(?:一个|个|一下)?)?\s*"
)
_REMINDER_WORD = re.compile(
    r"^(?:提醒[我你]|叫我)(?:一下)?\s*|(?:的?(?:提醒|闹钟|日程|日历))(?:已经|已)?(?:安排|设置|设定)?(?:好|了|啦)*$"
)
_EN_COMMAND = re.compile(
    r"^(?:please\s+)?(?:(?:remind (?:me|you)|(?:set|create|schedule|add)(?: an?| the)?"
    r" (?:reminder|alarm|event))(?:\s+(?:me|to|for|about))?\b|(?:the |your )?(?:reminder|alarm|event)"
    r" (?:has been |is )?(?:set|scheduled))", re.I,
)


def _subject(text: str) -> str:
    """Remove command and calendar syntax in either order. Retain the literal subject."""
    text = re.split(r"[，,](?=(?:设好|完成|办好|记好|到时|然后|届时|请|并|告诉我))", text, maxsplit=1)[0]
    text = without_calendar(text).strip(" ，,。.！!：:")
    text = re.sub(r"\s+", " ", text)
    if _EN_COMMAND.match(text):
        text = _EN_COMMAND.sub("", text).strip()
        text = re.sub(r"\b(?:at|on|for)\s*(?=$|\b(?:to|at|on)\b)", "", text, flags=re.I)
        text = re.sub(r"^(?:to|for|about)\b", "", text.strip(), flags=re.I)
    else:
        text = _COMMAND.sub("", text, count=1).strip()
        text = _REMINDER_WORD.sub("", text).strip()
    return text.strip(" ，,。.!！:：").strip()


@dataclass(frozen=True, slots=True)
class ActionGoal:
    """The same literal constraints apply to a request, plan objective and answer."""

    kind: Action
    target: str = ""
    subject: str = ""
    calendar: Calendar | None = None
    content_digest: str = ""
    status: str = ""
    operation: str = ""
    first_line: bool = False
    full_file: bool = False
    instruction_index: int = 0

    @classmethod
    def parse(
        cls, kind: Action, text: str, target: str = "", *, index: int = 0, targets: tuple[str, ...] = (),
    ) -> ActionGoal:
        literals = (m[0][1:-1] for m in QUOTED.finditer(text))
        names = () if kind == "send" else targets or (target,)
        quoted = next((value for value in literals if value and value not in names), "")
        outside = mask_quoted(text)
        goal = cls(kind, target, instruction_index=index)
        if kind == "file":
            return cls(
                kind, target, instruction_index=index,
                first_line=bool(re.search(r"第一行|first line", outside, re.I)),
                full_file=bool(re.search(r"全文|完整|所有内容|entire file|whole file", outside, re.I)),
            )
        if kind in {"save", "send"}:
            if quoted:
                return cls(kind, target, instruction_index=index, content_digest=hashlib.sha256(quoted.encode()).hexdigest())
            return goal
        if kind == "task":
            return cls(
                kind, target, quoted, instruction_index=index,
                operation=next((op for op, pattern in _TASK_OP if re.search(pattern, outside, re.I)), ""),
                status=next((s for s, pattern in _STATUS if re.search(pattern, outside, re.I)), ""),
            )
        return cls(kind, target, quoted or _subject(text), Calendar.parse(outside), instruction_index=index)

    def amend(self, revision: ActionGoal) -> ActionGoal:
        """Revise one existing obligation, retaining its other literal constraints."""
        if self.kind != revision.kind:
            raise ValueError("An amendment must refer to the same type of action")
        calendar = self.calendar
        if revision.calendar:
            calendar = calendar.revise(revision.calendar) if calendar else revision.calendar
        return ActionGoal(
            self.kind,
            target=revision.target or self.target,
            subject=revision.subject or self.subject,
            calendar=calendar,
            content_digest=revision.content_digest or self.content_digest,
            status=revision.status or self.status,
            operation=revision.operation or self.operation,
            first_line=revision.first_line or self.first_line,
            full_file=revision.full_file or self.full_file,
            instruction_index=revision.instruction_index,
        )

    def fingerprint(self) -> str:
        """Bind proof to a literal objective without publishing source words."""
        data = json.dumps(asdict(self), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(data.encode()).hexdigest()

    def specifies_content(self, body: str | None) -> bool:
        """True only for exact content quoted by the owner."""
        return bool(
            self.content_digest and isinstance(body, str)
            and hashlib.sha256(body.encode()).hexdigest() == self.content_digest
        )

    def matches_label(self, value: str) -> bool:
        if not self.subject:
            return True
        label = _subject(value) if self.kind == "reminder" and value.startswith(("提醒我", "提醒你")) else value
        return self.subject.casefold() == label.strip(" 。.!！").casefold()
