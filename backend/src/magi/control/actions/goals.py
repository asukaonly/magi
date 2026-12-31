"""Typed direct-action requirements. Text alone never grants authority."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass
from typing import Literal

from magi.events.literals import QUOTED, mask_quoted

from .calendar import Calendar

Action = Literal["file", "save", "task", "reminder", "send"]

_STATUS = (
    ("completed", r"完成|\b(?:complete|completed|done)\b"),
    ("cancelled", r"取消|\bcancel(?:led)?\b"),
    ("waiting", r"等待|\bwaiting\b"),
    ("active", r"进行中|\bactive\b"),
)
TASK_CREATE = re.compile(r"新建|创建|添加|加个|记个|记录|\b(?:create|add)\b", re.I)
_TASK_OP = (
    ("delete", r"删除|\bdelete\b"),
    ("create", TASK_CREATE.pattern),
    ("update", r"修改|更新|\bupdate\b"),
)


_TITLE_HEAD = re.compile(
    r"(?:^|标题|事项|提醒[我你]|(?:待办|任务)|\b(?:title|subject|remind (?:me|you) to|reminder to|task))"
    r"\s*(?:[:：]|为|是)?\s*$", re.I,
)


def _literal_title(text: str) -> str:
    """Keep quoted title operands separate from names embedded in the activity."""
    if label := re.search(r"(?:^|[，,；;]\s*)(?:标题|title)\s*[:：]\s*([^，,。；;\n]+)", mask_quoted(text), re.I):
        return text[label.start(1):label.end(1)].strip(' ."“”「」')
    for match in QUOTED.finditer(text):
        if _TITLE_HEAD.search(text[:match.start()]) or text[match.end():].startswith("的提醒"):
            return text[match.start() + 1:match.end() - 1]
    return ""


def _task_fields(text: str) -> tuple[str, str]:
    """A creation's object describes the work, not a transition on an existing item."""
    operations = ((m.start(), op) for op, pattern in _TASK_OP if (m := re.search(pattern, text, re.I)))
    operation = min(operations, default=(0, ""))[1]
    if operation == "create":
        return operation, ""
    return operation, next((s for s, pattern in _STATUS if re.search(pattern, text, re.I)), "")


@dataclass(frozen=True, slots=True)
class ActionGoal:
    """The same literal constraints apply to a request, plan objective and answer."""

    kind: Action
    target: str = ""
    literal_title: str = ""
    calendar: Calendar | None = None
    content_digest: str = ""
    status: str = ""
    operation: str = ""
    first_line: bool = False
    full_file: bool = False
    instruction_index: int = 0
    instruction_digest: str = ""

    @classmethod
    def parse(
        cls, kind: Action, text: str, target: str = "", *, index: int = 0, targets: tuple[str, ...] = (),
    ) -> ActionGoal:
        outside = mask_quoted(text)
        if kind == "file":
            return cls(
                kind, target, instruction_index=index,
                first_line=bool(re.search(r"第一行|first line", outside, re.I)),
                full_file=bool(re.search(r"全文|完整|所有内容|entire file|whole file", outside, re.I)),
            )
        if kind in {"save", "send"}:
            literals = (m[0][1:-1] for m in QUOTED.finditer(text))
            names = () if kind == "send" else targets or (target,)
            quoted = next((value for value in literals if value and value not in names), "")
            if quoted:
                return cls(kind, target, instruction_index=index, content_digest=hashlib.sha256(quoted.encode()).hexdigest())
            return cls(kind, target, instruction_index=index)
        # Preserve objective identity across revisions without using prose as a tool field.
        quoted = _literal_title(text)
        digest = hashlib.sha256(text.encode()).hexdigest()
        if kind == "task":
            operation, status = _task_fields(outside)
            return cls(
                kind, target, quoted, instruction_index=index, instruction_digest=digest,
                operation=operation, status=status,
            )
        return cls(
            kind, target, quoted, Calendar.for_reminder(outside), instruction_index=index, instruction_digest=digest,
        )

    def amend(self, revision: ActionGoal) -> ActionGoal:
        """Revise one existing obligation, retaining its other literal constraints."""
        if self.kind != revision.kind:
            raise ValueError("An amendment must refer to the same type of action")
        calendar = self.calendar
        if revision.calendar:
            calendar = calendar.revise(revision.calendar) if calendar else revision.calendar
        title = revision.literal_title
        if revision.calendar is None or revision.calendar.has_constraint:
            title = title or self.literal_title
        return ActionGoal(
            self.kind,
            target=revision.target or self.target,
            literal_title=title,
            calendar=calendar,
            content_digest=revision.content_digest or self.content_digest,
            status=revision.status or self.status,
            operation=revision.operation or self.operation,
            first_line=revision.first_line or self.first_line,
            full_file=revision.full_file or self.full_file,
            instruction_index=revision.instruction_index,
            instruction_digest=(
                hashlib.sha256((self.instruction_digest + revision.instruction_digest).encode()).hexdigest()
                if revision.instruction_digest else self.instruction_digest
            ),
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

    def matches_fields(
        self, *, title: str, operation: str, status: str, instant: float | None,
        zone: str, clock: tuple[float, str], display: bool = False,
    ) -> bool:
        """Check explicit fields identically before dispatch and against the settled readback."""
        if self.operation and self.operation != operation:
            return False
        if self.status and self.status != status:
            return False
        if self.literal_title and self.literal_title != title.strip():
            # Sentence punctuation in a caption is not part of the stored field.
            if not (display and title and self.literal_title.rstrip(".。") == title.strip()):
                return False
        return not self.calendar or self.calendar.matches(
            instant, zone, reference=clock[0], client_zone=clock[1],
        )
