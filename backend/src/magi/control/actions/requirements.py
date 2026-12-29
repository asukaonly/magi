"""Narrow receipt checks for direct requests, never a tool router or authorization."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, replace

from .calendar import Calendar, without_calendar
from .goals import Action, ActionGoal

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
_NOT_DISPATCH = re.compile(
    r"^(?:再|然后)?(?:由我|我(?:自己|来)?|留给我)(?:再|自己|来|直接)*(?:发给|发送)"
    r"|^(?:先|暂时)?(?:不要|别|不用|无需)(?:真的|直接)?发"
    r"|^(?:能|可以|适合)(?:直接)?发给[^。！？]{1,32}的[那这]?(?:种|话)?$"
    r"|^(?:and |then )?i(?: will|['’]ll| can) send\b", re.I,
)
_QUOTED_COPY = re.compile(r'["“「`][^"”」`\n]*["”」`]')
_NEGATED_REQUEST = re.compile(
    r"(?:但|并|先|(?:and|but|then)\s+)?(?:请你?|please\s+)?(?:不要|别|不用|无需|do not |don['’]t )", re.I,
)
_CLAUSE_BREAK = re.compile(
    r"[\n。；;!?！？]|(?<!\.)\.\s+"
    rf"|[，,]\s*(?=(?:再|然后|并|同时|帮我|请|and |then |{_NEGATED_REQUEST.pattern}))"
    rf"|\b(?:and|but|then)\s+(?={_NEGATED_REQUEST.pattern})", re.I,
)
_READ = re.compile(r"读取|打开|查看|查一下|看一下|读一下|\b(?:read|open|inspect)\b", re.I)
_DIRECT_READ = re.compile(r"^(?:(?:请你?|先|帮我|只|再|然后|麻烦你)\s*){0,4}(?P<verb>读)")
_FILE_REFERENT = re.compile(r"文件|附件|桌面|本地|\b(?:files?|attachments?)\b", re.I)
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
        r"(?:保存|写入|写到|另存|存为|修改|编辑|追加|新建).{0,100}(?:文件|桌面|本地|\.[a-z0-9]{1,8}(?![a-z0-9]))"
        r"|\b(?:save|append|edit|write|create)\b.{0,100}(?:\bfiles?\b|\.[a-z0-9]{1,8}\b)", re.I,
    ),
    "task": re.compile(
        r"(?:新建|创建|添加|加个|记个|更新|修改|完成|删除|取消|标记|记录).{0,48}?(?:待办|任务)"
        r"|(?:待办|任务).{0,48}?(?:改为|标记|设为|更新|删除|完成|取消)"
        r"|\b(?:create|add|mark|update|complete|cancel|delete)\b.{0,48}?\b(?:tasks?|to-?dos?)\b", re.I,
    ),
}
@dataclass(frozen=True, slots=True)
class _Clause:
    """Explicit user constraints for checking outcomes. Never used for admission."""

    kind: Action
    clause: str
    target: str = ""
    line: int = 0


_PATH = re.compile(
    r'(?P<quote>[\x60"“「])(?P<path>[^\x60"”」\n]{1,400}\.[a-zA-Z0-9]{1,12})[\x60"”」]'
    r"|(?:[a-zA-Z]:)?(?:[~./\\a-zA-Z0-9_-]{1,512}[/\\])?[a-zA-Z0-9_~.-]{1,255}\.[a-zA-Z][a-zA-Z0-9]{0,11}(?![a-zA-Z0-9])"
)
_ADDRESS = re.compile(r"[\w.+-]{1,100}@[\w.-]{1,250}\.[a-zA-Z]{2,32}")
_RECIPIENT = re.compile(
    r"(?:发送?给了?|(?:消息|短信|邮件|微信)给|给(?=.{1,20}发))\s*([\w·-]{1,36}?)(?=发|说|了(?:[\s。!！]|$)|[，,：:。！!、\s]|$)"
    r"|\bsend\s+([\w.-]+)\s+(?:an? |the )?(?:message|email|text|mail)\b"
    r"|\b(?:message|email|text|mail|sent|send (?:it|this|that))\s+to\s+([\w.-]+)", re.I,
)
_TASK_ID = re.compile(r"(?:任务|待办|\btask\b|\bto-?do\b)\s*(?:ID\s*[:：=]?\s*|#)([a-zA-Z0-9_-]+)", re.I)
def explicit_targets(kind: Action, text: str) -> tuple[str, ...]:
    """Unquoted names with spaces and ambiguous pronouns stay unspecified."""
    if kind in {"file", "save"}:
        values = [m["path"] or m[0] for m in _PATH.finditer(_ADDRESS.sub("", text))]
    elif kind == "send":
        values = _ADDRESS.findall(text) or [
            next(part for part in m.groups() if part) for m in _RECIPIENT.finditer(_QUOTED_COPY.sub(" ", text))
        ]
        values = [s.rstrip(".") for s in values if s.lower() not in {"me", "a", "an", "the", "我", "她", "他", "他们"}]
    elif kind == "task":
        values = _TASK_ID.findall(text)
    else:
        values = []
    return tuple(dict.fromkeys(values))


def _action_positions(clause: str) -> Iterator[tuple[int, Action]]:
    # Ignore quoted verbs, but preserve literal filenames and message contents.
    masked = _QUOTED_COPY.sub(lambda m: " " * len(m[0]), clause)
    for kind, pattern in _REQUESTS.items():
        if match := pattern.search(masked):
            yield match.start(), kind
        elif kind == "save" and pattern.search(clause) and re.search(r"写入|保存|另存|存为|save|write", masked, re.I):
            yield 0, kind
        elif kind == "reminder" and "提醒我" in masked:
            prefix = masked.partition("提醒我")[0]
            if re.fullmatch(r"(?:请|帮我|给我|麻烦你|记得|在|到|再|[，,\s])*", without_calendar(prefix)):
                yield len(prefix), kind
    if verb := _READ.search(masked):
        if _FILE_REFERENT.search(masked, verb.end()) or explicit_targets("file", clause[verb.end():]):
            yield verb.start(), "file"
    elif direct := _DIRECT_READ.match(masked):
        # A single syllable is a request only with a direct file object.
        obj = clause[direct.end():].lstrip()
        if _FILE_REFERENT.match(obj) or _PATH.match(obj):
            yield direct.start("verb"), "file"


def _action_clauses(text: str) -> Iterator[str]:
    """Preserve commands outside the message, including a later explicit send."""
    # Split outside quoted payloads while binding targets to the original text.
    masked = _QUOTED_COPY.sub(lambda m: "\ufffc" * len(m[0]), text)
    if not _MESSAGE_DRAFT.search(text):
        if not _draft(text):
            start = 0
            for separator in _CLAUSE_BREAK.finditer(masked):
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
        elif _NOT_DISPATCH.search(match[0].strip()) or not any(_action_positions(match[0].strip())):
            continue
        yield text[start:match.end()]


def _line_actions(text: str, line: int) -> tuple[_Clause, ...]:
    """Collect each direct obligation. The model need not first admit it acted."""
    goals: list[_Clause] = []
    for part in _action_clauses(text):
        clause = part.strip()
        if not clause or _draft(clause) or _NEGATED_REQUEST.match(clause):
            continue
        verbs = sorted(_action_positions(clause))
        for i, (start, kind) in enumerate(verbs):
            end = verbs[i + 1][0] if i + 1 < len(verbs) else len(clause)
            part = clause[start if i else 0:end]
            # A path after both verbs can refer to both operations.
            targeted = clause[start:end] if kind == "save" else part
            targets = explicit_targets(kind, targeted) or explicit_targets(kind, clause) or ("",)
            goals.extend(_Clause(kind, part, target, line) for target in targets)
    return tuple(goals)


_CORRECTION = re.compile(r"^(?:不对[，,]?\s*|(?:请|还是|那就)?改(?:成|为|到|读|看)|换成|更正|actually\b|instead\b)", re.I)


_WITHDRAW = re.compile(
    r"^(?:请|还是|先|现在|那)?(?:不用|不要|无需|别)(?:再)?"
    r"(?P<zh>读(?:取)?|打开|提醒(?:我)?|发送?|保存|写入)(?:了)?(?=$|[，,。！!；;\s])"
    r"|^(?:please )?(?:don['’]t|do not|no need to) (?P<en>read|open|remind|send|save|write)\b", re.I,
)
_WITHDRAW_KIND: dict[str, Action] = {
    "读": "file", "读取": "file", "打开": "file", "read": "file", "open": "file",
    "提醒": "reminder", "提醒我": "reminder", "remind": "reminder",
    "发": "send", "发送": "send", "send": "send",
    "保存": "save", "写入": "save", "write": "save", "save": "save",
}


def requested_actions(text: str) -> tuple[ActionGoal, ...]:
    """Revise outstanding objectives without turning a prohibition into a requirement."""
    goals: list[_Clause] = []
    calendar: dict[int, list[tuple[int, Calendar]]] = {}
    for index, source in enumerate(text.splitlines()):
        line = source.strip()
        incoming = _line_actions(line, index)
        if goals and (withdraw := _WITHDRAW.match(line)):
            kind = _WITHDRAW_KIND[(withdraw["zh"] or withdraw["en"]).lower()]
            targets = explicit_targets(kind, re.split(r"[，,。!！;；]", line)[0])
            goals = [g for g in goals if g.kind != kind or (targets and g.target not in targets)]
        if _CORRECTION.search(line):
            replaced = {item.kind for item in incoming}
            if not incoming and goals:
                previous = goals[-1]
                targets = explicit_targets(previous.kind, line)
                if targets:
                    goals.pop()
                    incoming = tuple(replace(previous, target=target, line=index) for target in targets)
                elif previous.kind == "reminder":
                    calendar.setdefault(previous.line, []).append((index, Calendar.parse(line)))
            else:
                goals = [g for g in goals if g.kind not in replaced]
        goals.extend(incoming)
    result = []
    for raw in _read_requirements(tuple(goals)):
        goal = ActionGoal.parse(raw.kind, raw.clause, raw.target, line=raw.line)
        for version, revision in calendar.get(raw.line, ()):
            if goal.calendar:
                goal = replace(goal, calendar=goal.calendar.revise(revision), source_line=version)
        result.append(goal)
    return tuple(result)


def _read_requirements(goals: tuple[_Clause, ...]) -> tuple[_Clause, ...]:
    """Collect constraints on one observed file before allocating receipts."""
    limits = {
        goal for goal in goals if goal.kind == "file" and not goal.target and _READ_LIMIT.match(goal.clause)
    }
    if not any(g.kind == "file" and g not in limits for g in goals):
        return goals
    scope = [g.clause for g in goals if g in limits]
    clauses: dict[str, list[str]] = {}
    for goal in goals:
        if goal.kind == "file" and goal.target:
            clauses.setdefault(goal.target, []).append(goal.clause)

    result: list[_Clause] = []
    for goal in goals:
        if goal in limits:
            continue
        if goal.kind == "file":
            # Separate unnamed objects still need independent evidence.
            parts = clauses.pop(goal.target, []) if goal.target else [goal.clause]
            if not parts:
                continue
            goal = replace(goal, clause="\n".join([*parts, *scope]))
        result.append(goal)
    return tuple(result)


def _draft(text: str) -> bool:
    start = text.strip()[:160]
    if _REQUESTS["save"].search(start) and re.match(
        r"^(?:请|帮我|给我|麻烦你|please )*(?:写(?:入|到)|write\b)", start, re.I,
    ):
        return False
    return bool(_DRAFT.search(start) or start.startswith(('“', '「', '"', '`')))


def prohibited_actions(text: str) -> tuple[ActionGoal, ...]:
    """Keep explicit prohibitions apart from obligations. Neither conveys permission."""
    forbidden: list[ActionGoal] = []
    for index, raw in enumerate(text.splitlines()):
        line = raw.strip()
        if _draft(line) and not _MESSAGE_DRAFT.search(line):
            continue
        masked = _QUOTED_COPY.sub(lambda m: " " * len(m[0]), line)
        for clause in _CLAUSE_BREAK.split(masked):
            clause = clause.strip()
            if not _NEGATED_REQUEST.match(clause):
                continue
            affirmative = _NEGATED_REQUEST.sub("", clause, count=1).strip()
            kinds = {kind for _, kind in _action_positions(affirmative)}
            if withdraw := _WITHDRAW.match(clause):
                kinds.add(_WITHDRAW_KIND[(withdraw["zh"] or withdraw["en"]).lower()])
            for kind in kinds:
                targets = explicit_targets(kind, clause)
                forbidden.extend(ActionGoal(kind, target, source_line=index) for target in targets or ("",))
    return tuple(forbidden)
