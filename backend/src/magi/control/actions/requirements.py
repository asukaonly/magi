"""Narrow receipt checks for direct requests, never a tool router or authorization."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, replace

from magi.events.literals import QUOTED, instruction_text, mask_quoted, quoted_literal

from .calendar import Calendar, without_calendar
from .goals import TASK_CREATE, Action, ActionGoal

# Limit matching to explicit requests. Quoted examples, drafts and explanations
# must remain speakable, including a verbatim confirmation the user supplied.
_DRAFT = re.compile(
    r"^(?:请|帮我|给我|麻烦你|能不能|你能|可以|你|我想){0,4}(?:写|润色|翻译|改写|草拟|解释|教我|如何|怎么|假设|模拟|复述|举例)"
    r"|^(?:please |can you |could you )*(?:write|draft|translate|explain|rewrite|how |quote|pretend)\b",
    re.I,
)
# A delivery verb can modify the requested copy ("a line I can send").
# Keep an independent command to send that copy as a separate obligation.
_MESSAGE_DRAFT = re.compile(
    r"(?:^|[，,。；;：:！？!?\n])\s*"
    r"(?:(?:请|先|只|帮我|给我|替我|麻烦你|能不能|你能|可以|我想|再|直接){0,5}"
    r"(?:写(?!入|到)|拟|起草|润色|改写|草拟|(?:给我|来|要)一?[句段条封份版])"
    r"[^，,。；;！？!?\n]{0,64}?(?:发给|发送|短信|微信|消息|邮件|话术|文案|通知|回复|话)"
    r"|(?:please |can you |could you )*(?:draft|write|rewrite|compose|give me|suggest)\b"
    r"[^,.;!?\n]{0,80}?\b(?:send|message|text|e-?mail|reply)\b)", re.I,
)
_DISPATCH = re.compile(
    r"(?:(?:再|并且?|然后|后|[好完]后?)\s*(?:帮我|请|直接|替我|再){0,3}|直接|帮我|替我)"
    r"(?=发给|发送|(?:给[\w·-]{1,36})?发(?:一?[条个封])?(?:邮件|消息|微信|短信))"
    r"|\b(?:and|then)\s+(?=send\b)", re.I,
)
_COPY_MODIFIER = re.compile(r"(?:能|可|可以|适合|方便|让我|供我|由我|我自己)\s*$")
_DECLINE = r"(?:不(?:需)?要|不用|无需|别)"
_NOT_DISPATCH = re.compile(
    r"^(?:再|然后)?(?:由我|我(?:自己|来)?|留给我)(?:再|自己|来|直接)*(?:发给|发送)"
    rf"|^(?:先|暂时)?{_DECLINE}(?:真的|直接)?发"
    r"|^(?:能|可以|适合)(?:直接)?发给[^。！？]{1,32}的[那这]?(?:种|话)?$"
    r"|^(?:and |then )?i(?: will|['’]ll| can) send\b", re.I,
)
_NEGATED_REQUEST = re.compile(
    rf"(?:但|并|先|(?:and|but|then)\s+)?(?:请你?|please\s+)?(?:{_DECLINE}|do not |don['’]t )", re.I,
)
_CLAUSE_BREAK = re.compile(
    r"[\n。；;!?！？]|(?<!\.)\.\s+"
    rf"|[，,]\s*(?=(?:再|然后|并|同时|帮我|请|and |then |{_NEGATED_REQUEST.pattern}))"
    rf"|\b(?:and|but|then)\s+(?=(?:{_NEGATED_REQUEST.pattern}|send\b|remind\b))"
    rf"|(?P<join>再|然后|接着|并且?)(?=(?:帮我|请)?(?:发|给|提醒|读|保存|写入|{_NEGATED_REQUEST.pattern}))", re.I,
)
_READ = re.compile(r"读取|打开|查看|查一下|看一下|读一下|\b(?:read|open|inspect)\b", re.I)
_DIRECT_READ = re.compile(r"^(?:(?:请你?|先|帮我|只|再|然后|麻烦你)\s*){0,4}(?P<verb>读)")
_FILE_REFERENT = re.compile(r"文件|附件|桌面|本地|\b(?:files?|attachments?)\b", re.I)
_DESTINATION = re.compile(r"文件|桌面|本地|\bfiles?\b", re.I)
_COORDINATE = re.compile(r"并且?|和|然后|再|and(?: then)?|then", re.I)
_READ_LIMIT = re.compile(
    r"^(?:你?(?:只|仅)(?:能|允许)|(?:you\s+)?(?:(?:may|can)\s+only|(?:are\s+)?only\s+allowed\s+to)\b)",
    re.I,
)
_REQUESTS: dict[Action, re.Pattern[str]] = {
    "reminder": re.compile(
        r"(?:(?:^|[\s，,。!！]|天|点|钟|请|你|时|再|我|后|半|[0-9])提醒我|(?:设(?:置)?|加|创建|安排|订|建|定).{0,80}?(?:提醒|闹钟|日程|日历))"
        r"|\b(?:remind me|(?:set|add|create|schedule)\b.{0,42}?\b(?:alarm|reminder|calendar|event)\b)", re.I,
    ),
    "send": re.compile(
        r"(?:发给|发(?:一?[条个封])?(?:邮件|消息|微信|短信)|发送)"
        r"|\bsend\b.{0,48}\b(?:email|message|text|mail)\b"
        r"|^(?:please |then |and )*send (?:it|this|that)\b", re.I,
    ),
    "save": re.compile(
        r"保存|写入|写到|另存|存为|修改|编辑|追加|新建|\b(?:save|append|edit|write|create)\b", re.I,
    ),
    "task": re.compile(
        r"(?:新建|创建|添加|加个|记个|更新|修改|完成|删除|取消|标记|记录).{0,48}?(?:待办|任务)"
        r"|(?:待办|任务).{0,48}?(?:改为|标记|设为|更新|删除|完成|取消)"
        r"|\b(?:create|add|mark|update|complete|cancel|delete)\b.{0,48}?\b(?:tasks?|to-?dos?)\b", re.I,
    ),
}


# Read the entire operand before validating its suffix. A bounded match
# starting inside a long path could designate a different file.
_PATH_TOKEN = re.compile(
    rf"(?P<quoted>{QUOTED.pattern})|(?:[a-zA-Z]:)?[~./\\a-zA-Z0-9_-]+"
)
_EXTENSION = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]*")
_ADDRESS = re.compile(r"[\w.+-]{1,100}@[\w.-]{1,250}\.[a-zA-Z]{2,32}")
_RECIPIENT = re.compile(
    r"(?:发送?给了?|(?:消息|短信|邮件|微信)给|给(?=.{1,20}发))\s*([\w·-]{1,36}?)(?=发|说|[了吗](?:[\s。!！]|$)|[，,：:。！!、\s]|$)"
    r"|\bsend\s+([\w.-]+)\s+(?:an? |the )?(?:message|email|text|mail)\b"
    r"|\b(?:message|email|text|mail|sent|send(?: (?:it|this|that))?)\s+to\s+([\w.-]+)", re.I,
)
_TASK_ID = re.compile(r"(?:任务|待办|\btask\b|\bto-?do\b)\s*(?:ID\s*[:：=]?\s*|#)([a-zA-Z0-9_-]+)", re.I)


def _path(match: re.Match[str]) -> str:
    quoted = match["quoted"] is not None
    literal = match[0][1:-1] if quoted else match[0].rstrip(".")
    stem, _, extension = literal.rpartition(".")
    if not stem or "\n" in stem or not _EXTENSION.fullmatch(extension):
        return ""
    if not quoted and extension[0].isdigit():
        return ""
    return literal


def explicit_targets(kind: Action, text: str) -> tuple[str, ...]:
    """Unquoted names with spaces and ambiguous pronouns stay unspecified."""
    if kind in {"file", "save"}:
        values = [value for m in _PATH_TOKEN.finditer(_ADDRESS.sub("", text)) if (value := _path(m))]
    elif kind == "send":
        outside = QUOTED.sub(" ", text)
        values = _ADDRESS.findall(outside) or [
            next(part for part in m.groups() if part) for m in _RECIPIENT.finditer(outside)
        ]
        values = [s.rstrip(".") for s in values if s.lower() not in {"me", "a", "an", "the", "我", "她", "他", "他们"}]
    elif kind == "task":
        values = _TASK_ID.findall(mask_quoted(text))
    else:
        values = []
    return tuple(dict.fromkeys(values))


@dataclass(frozen=True, slots=True)
class _Predicate:
    kind: Action
    start: int
    end: int
    direct: bool = False

    def creates_task(self, text: str) -> bool:
        return self.kind == "task" and bool(TASK_CREATE.match(text, self.start))


@dataclass(frozen=True, slots=True)
class _Phrase:
    kind: Action
    text: str
    targets: tuple[str, ...]


def _predicates(masked: str) -> Iterator[_Predicate]:
    """Locate verbs outside file names and quoted contents, preserving source offsets."""
    if "." in masked:
        masked = _PATH_TOKEN.sub(lambda m: " " * len(m[0]) if _path(m) else m[0], masked)
    for kind, pattern in _REQUESTS.items():
        if match := pattern.search(masked):
            yield _Predicate(kind, *match.span())
        elif kind == "reminder" and "提醒我" in masked:
            prefix = masked.partition("提醒我")[0]
            if re.fullmatch(r"(?:请|帮我|给我|麻烦你|记得|在|到|再|[，,\s])*", without_calendar(prefix)):
                yield _Predicate(kind, len(prefix), len(prefix) + len("提醒我"))
    if verb := _READ.search(masked):
        yield _Predicate("file", *verb.span())
    elif direct := _DIRECT_READ.match(masked):
        yield _Predicate("file", *direct.span("verb"), direct=True)


def _phrases(clause: str) -> Iterator[_Phrase]:
    """One object per predicate, except for an explicit coordination such as 'read and edit'."""
    masked = mask_quoted(clause, fill=" ")
    verbs = sorted(_predicates(masked), key=lambda verb: (verb.start, verb.end))
    for i, verb in enumerate(verbs):
        # Commands in a reminder or a new task's body describe future work.
        # _instructions splits independent requests outside quoted payloads.
        if verb.kind == "reminder" or verb.creates_task(masked):
            yield _Phrase(verb.kind, clause[verb.start if i else 0:], ())
            if verb.kind == "task" and any(v.kind == "reminder" for v in verbs[i + 1:]):
                # A due day in the activity alone does not request a second operation.
                trigger = Calendar.for_reminder(masked[verb.end:])
                if trigger.clocks or trigger.durations:
                    yield _Phrase("reminder", clause[verb.end:], ())
            return
        following = verbs[i + 1] if i + 1 < len(verbs) else None
        end = following.start if following else len(clause)
        if (verb.kind == "file" and following and following.kind == "save"
                and _COORDINATE.fullmatch(clause[verb.end:end].strip())):
            end = verbs[i + 2].start if i + 2 < len(verbs) else len(clause)
        part = clause[verb.start if i else 0:end]
        if verb.kind in {"file", "save"}:
            obj = clause[verb.end:end].lstrip()
            targets = explicit_targets(verb.kind, obj)
            referent = _FILE_REFERENT if verb.kind == "file" else _DESTINATION
            if verb.direct:
                # A single syllable is a request only with a direct file object.
                if not referent.match(obj) and not ((path := _PATH_TOKEN.match(obj)) and _path(path)):
                    continue
            elif not targets and not referent.search(masked, verb.end, end):
                continue
        else:
            targets = explicit_targets(verb.kind, part)
        yield _Phrase(verb.kind, part, targets)


def _action_clauses(text: str) -> Iterator[str]:
    """Preserve commands outside the message, including a later explicit send."""
    # Split outside quoted payloads while binding targets to the original text.
    masked = mask_quoted(text)
    if not _MESSAGE_DRAFT.search(masked):
        if not _draft(text):
            start = 0
            for separator in _CLAUSE_BREAK.finditer(masked):
                if separator["join"]:
                    before = masked[start:separator.start()]
                    if not before.endswith("\ufffc"):
                        head = _REQUESTS["reminder"].search(before) or _REQUESTS["task"].search(before)
                        if not head or not without_calendar(before[head.end():]).strip():
                            continue
                yield text[start:separator.start()]
                start = separator.end()
            yield text[start:]
        return
    for match in re.finditer(r"(?:[^，,。；;!?！？\n.]|\.(?!\s|$))+", masked):
        start = match.start()
        if _MESSAGE_DRAFT.search(match[0]):
            # “Can send directly” describes the copy. Look past that modifier
            # for an independent delivery command in the same clause.
            dispatch = next((
                m for m in _DISPATCH.finditer(match[0])
                if not _COPY_MODIFIER.search(match[0][:m.start()])
            ), None)
            if dispatch is None:
                continue
            start += dispatch.end()
        elif not _NEGATED_REQUEST.match(match[0].strip()) and (
            _NOT_DISPATCH.search(match[0].strip()) or not any(_phrases(match[0].strip()))
        ):
            continue
        yield text[start:match.end()]


_WITHDRAW = re.compile(
    rf"^(?:请|还是|先|现在|那)?{_DECLINE}(?:再)?"
    r"(?P<zh>读(?:取)?|打开|提醒(?:我)?|发送?|保存|写入)(?:了)?(?=$|[，,。！!；;\s])"
    r"|^(?:please )?(?:don['’]t|do not|no need to) (?P<en>read|open|remind|send|save|write)\b", re.I,
)
_WITHDRAW_KIND: dict[str, Action] = {
    "读": "file", "读取": "file", "打开": "file", "read": "file", "open": "file",
    "提醒": "reminder", "提醒我": "reminder", "remind": "reminder",
    "发": "send", "发送": "send", "send": "send",
    "保存": "save", "写入": "save", "write": "save", "save": "save",
}


def _draft(text: str) -> bool:
    start = text.strip()[:160]
    if re.match(
        r"^(?:请|帮我|给我|麻烦你|please )*(?:写(?:入|到)|write\b)", start, re.I,
    ) and any(phrase.kind == "save" for phrase in _phrases(text)):
        return False
    return bool(_DRAFT.search(start) or quoted_literal(text.strip()))


_CORRECTION = re.compile(
    r"^(?:不对[，,]?\s*|(?:请|还是|那就)?改(?:成|为|到|(?=读|看|发))|换成|更正|actually\b|instead\b)\s*", re.I,
)
_INDEPENDENT = re.compile(r"分别|分开发|\bseparately\b", re.I)


def _instructions(text: str) -> Iterator[str]:
    """Keep modifiers with their verb. A second command starts its own instruction."""
    for line in re.finditer(r"[^\r\n]+", mask_quoted(text)):
        for raw in _action_clauses(text[line.start():line.end()].strip()):
            if not raw.strip():
                continue
            masked = mask_quoted(raw)
            start = 0
            has_verb = False
            for part in re.finditer(r"[^，,]+", masked):
                body = raw[part.start():part.end()].strip()
                command = any(_phrases(body)) or bool(_CORRECTION.match(body))
                if has_verb and command:
                    yield raw[start:part.start() - 1].strip()
                    start = part.start()
                has_verb |= command
            yield raw[start:].strip()


_PAST_ATTRIBUTE = re.compile(
    r"(?:上次|上回|昨天|昨日|昨晚|前天|当时|那次|此前|之前|以前|过去)[^，,。！？?!\n的]*的"
)
_PAST_EN = re.compile(
    r"\s*(?:who|what|why|where|when|which|how)\b[^,]*\b(?:did|had)\s+(?:i|we|you|they)\b", re.I,
)
_QUESTION_ROLE = re.compile(r"谁|哪位|哪天|什么|何时|为何")
_COMPLETED_ASPECT = re.compile(r"了|过")


def _current_instruction(clause: str) -> str:
    """Separate a reported action from any current instruction about its result."""
    outside = mask_quoted(clause)
    if not (_PAST_ATTRIBUTE.search(outside) or _QUESTION_ROLE.search(outside) or _PAST_EN.match(outside)):
        return clause
    verbs = [verb.start for verb in _predicates(outside)]
    spans: list[tuple[int, int]] = []
    for part in re.finditer(r"[^，,]+", outside):
        if _PAST_EN.match(part[0]):
            spans.append(part.span())
            continue
        # A question about a completed event cannot create a fresh effect.
        # Only remove the question through its last predicate marker.
        role = _QUESTION_ROLE.search(outside, *part.span())
        aspect = _COMPLETED_ASPECT.search(outside, *part.span())
        if role and aspect:
            end = max(role.end(), aspect.end())
            if any(part.start() <= pos < end for pos in verbs):
                spans.append((part.start(), end))
                continue
        # In a modifier, neither the old action nor its recipient is a
        # current command. Keep the outer predicate, including a prohibition.
        for attribute in _PAST_ATTRIBUTE.finditer(outside, *part.span()):
            if any(attribute.start() <= pos < attribute.end() for pos in verbs):
                spans.append(attribute.span())
    if not spans:
        return clause
    pieces = []
    start = 0
    for left, right in spans:
        pieces.append(clause[start:left])
        start = right
    return " ".join([*pieces, clause[start:]]).strip()


def _direct_goals(clause: str, index: int) -> Iterator[ActionGoal]:
    for phrase in _phrases(clause):
        kind, part, targets = phrase.kind, phrase.text, phrase.targets or ("",)
        if kind == "send" and len(targets) == 1 and _INDEPENDENT.search(QUOTED.sub("", part)):
            payloads = QUOTED.findall(part)
            if len(payloads) > 1:
                for body in payloads:
                    yield ActionGoal.parse(kind, body, targets[0], index=index)
                continue
        for target in targets:
            yield ActionGoal.parse(kind, part, target, index=index, targets=targets)


def _withdrawals(clause: str, index: int) -> Iterator[ActionGoal]:
    """A negated command never contributes a new obligation."""
    affirmative = _NEGATED_REQUEST.sub("", clause, count=1).strip()
    phrases = tuple(_phrases(affirmative))
    for phrase in phrases:
        for target in phrase.targets or ("",):
            yield ActionGoal(phrase.kind, target, instruction_index=index)
    if withdraw := _WITHDRAW.match(clause):
        kind = _WITHDRAW_KIND[(withdraw["zh"] or withdraw["en"]).lower()]
        if not any(phrase.kind == kind for phrase in phrases):
            for target in explicit_targets(kind, clause) or ("",):
                yield ActionGoal(kind, target, instruction_index=index)


def _amend(goals: list[ActionGoal], correction: str, index: int) -> None:
    """Apply an explicit amendment to the latest matching obligation only."""
    incoming = list(_direct_goals(correction, index))
    if not incoming and goals:
        previous = goals[-1]
        targets = explicit_targets(previous.kind, correction)
        incoming = [
            ActionGoal.parse(previous.kind, correction, target, index=index, targets=targets)
            for target in targets or (previous.target,)
        ]
    if not incoming:
        return
    first, *others = incoming
    for i in reversed(range(len(goals))):
        if goals[i].kind == first.kind:
            goals[i] = goals[i].amend(first)
            break
    else:
        goals.append(first)
    goals.extend(others)


def _read_requirements(goals: list[ActionGoal], limits: set[int]) -> Iterator[ActionGoal]:
    """A permission qualifier constrains reads without requiring an extra file."""
    scoped = [goal for goal in goals if goal.kind == "file" and goal.instruction_index in limits]
    reads = [goal for goal in goals if goal.kind == "file" and goal.instruction_index not in limits]
    if not reads:
        yield from goals
        return
    by_path: dict[str, list[ActionGoal]] = {}
    for read in reads:
        if read.target:
            by_path.setdefault(read.target, []).append(read)
    for goal in goals:
        if goal.kind != "file":
            yield goal
            continue
        if goal.instruction_index in limits:
            continue
        parts = by_path.pop(goal.target, []) if goal.target else [goal]
        if parts:
            yield replace(
                goal,
                first_line=any(g.first_line for g in [*parts, *scoped]),
                full_file=any(g.full_file for g in [*parts, *scoped]),
            )


@dataclass(frozen=True, slots=True)
class ActionRequirements:
    """Ordered constraints for dispatch and proof. They never grant permission."""

    required: tuple[ActionGoal, ...]
    forbidden: tuple[ActionGoal, ...]


def action_requirements(text: str) -> ActionRequirements:
    goals: list[ActionGoal] = []
    forbidden: list[ActionGoal] = []
    limits: set[int] = set()
    for index, part in enumerate(_instructions(text)):
        clause = _current_instruction(part)
        if not clause:
            continue
        if _NEGATED_REQUEST.match(clause) or _WITHDRAW.match(clause):
            for withdrawal in _withdrawals(clause, index):
                forbidden.append(withdrawal)
                goals = [
                    g for g in goals if g.kind != withdrawal.kind
                    or (withdrawal.target and g.target != withdrawal.target)
                ]
        elif match := _CORRECTION.match(clause):
            _amend(goals, clause[match.end():], index)
        elif not _draft(clause):
            for goal in _direct_goals(clause, index):
                if goal.kind == "file" and not goal.target and _READ_LIMIT.match(clause):
                    limits.add(index)
                goals.append(goal)
    return ActionRequirements(tuple(_read_requirements(goals, limits)), tuple(forbidden))


def action_conditions(text: str) -> str:
    """Exclude quoted and future work from prerequisites for every tool in this revision."""
    def current(clause: str) -> str:
        for verb in _predicates(clause):
            head, rest = clause[:verb.end], clause[verb.end:]
            if verb.kind == "reminder" and head.endswith("提醒我"):
                return head
            if verb.creates_task(clause) or (verb.kind == "reminder" and head.lower().endswith("remind me")):
                body = rest.lstrip()
                if body.startswith((":", "：")) and not body[1:].lstrip().lower().startswith(("标题", "title")):
                    return head
                return head + rest.lower().partition(" to ")[0]
        return clause

    return "".join(current(part) for part in re.split(r"([，,。；;！？!?\n.])", instruction_text(text)))


def requested_actions(text: str) -> tuple[ActionGoal, ...]:
    """Return the current obligations for the journal, plan or evidence check."""
    return action_requirements(text).required
