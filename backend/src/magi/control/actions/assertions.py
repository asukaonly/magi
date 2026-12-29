"""Identify statements requiring current-run proof, outside quoted examples."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass

from magi.events.literals import QUOTED, mask_quoted
from magi.events.record_access import declines_record_lookup

from .calendar import Calendar, without_calendar
from .goals import Action, ActionGoal
from .requirements import _MESSAGE_DRAFT, _NEGATED_REQUEST, _draft, explicit_targets, requested_actions

# Scope verbs to their own domain. Looking something up is not a claim
# that the requested reminder was set or the message was delivered.
_ZH = (
    r"(?:^|[\n。！？!?，,‖；;])\s*(?:\*\*)?(?:✅\s*)?"
    r"(?![^，。！？\n]{0,40}(?:[？?]|，还是|几[点时]))(?:(?:好[的嘞]?|没问题|行)[，,。!！\s]*)?(?:我这边|我|这边)?"
)
_EN = r"(?:^|[.!?\n,‖])\s*(?:(?:ok(?:ay)?|sure)[,!\s]+)?"
_DONE = re.compile(
    _ZH + r"(?:已(?:经)?)?(?:帮你|为你|替你|给你)?(?:搞定|办好|完成)(?:了|啦|[。！!\s]|$)"
    + "|" + _EN + r"(?:done|all set)\b", re.I,
)


def _confirmation(subject: str, verb: str, english: str) -> re.Pattern[str]:
    helper = r"(?:帮你|替你|给你|为你)?(?:(?:把|将)[^，。\n]{1,32}?)?"
    return re.compile(
        _ZH + rf"(?:{subject})?(?:已(?:经)?{helper}(?:{subject})?{verb}(?!置|送|取|失败|中|不|错)"
        + rf"|(?:刚刚?)?{helper}(?:{subject})?(?:已(?:经)?)?{verb}(?:好|完|成功|过|了|啦))"
        + "|" + _EN + rf"(?:{english})\b", re.I,
    )


_CONFIRMATIONS = {
    "reminder": _confirmation(
        "提醒|闹钟|日程|日历", "(?:设置?|安排|添加|创建|订|定|加|建)",
        r"scheduled|i(?:['’]ve| have| just)? (?:set|scheduled|created|added)"
        r"|(?:your |the )?(?:reminder|alarm|event) (?:is |has been )?(?:set|scheduled)",
    ),
    "send": _confirmation(
        "邮件|消息|短信|微信", r"(?:发送?给[^，。！？\n]{1,36}?(?=了|啦)|发送?|发出(?:去)?|寄出)",
        r"sent|i(?:['’]ve| have| just)? sent|(?:your |the )?(?:message|email) (?:is |has been )?sent",
    ),
    "file": _confirmation(
        "文件", "(?:读(?:取)?|打开|查看|看)",
        r"i(?:['’]ve| have| just)? (?:opened|read|checked)",
    ),
    "save": _confirmation(
        "文件", "(?:保存|写入|存|修改|编辑|追加)", r"(?:i(?:['’]ve| have)? )?(?:saved|wrote|edited|updated the file)",
    ),
    "task": _confirmation(
        "待办|任务", "(?:删除|标记|更新|创建|添加|取消|完成)", r"(?:i(?:['’]ve| have)? )?(?:marked|deleted|completed|updated|added|created)",
    ),
}
_PROMISES = {
    # A terminal progress line cannot open a file. Restrict this to a
    # standalone promise so instructions, conditions and limitations survive.
    "file": re.compile(
        r"^\s*(?:好[的嘞]?[，,。!！\s]*)?我(?:先|这就|马上|会|稍后)(?:帮你)?"
        r"(?![^。\n]{0,80}(?:就能|就可以|如果|等你|你(?:贴|上传|发来)))"
        r"(?:看看|看一?下|查查|查一?下|打开|读一?下|读取)[^，,。！？!?\n]{0,80}[。！!…]*\s*$"
        r"|^\s*(?:let me|i['’]ll|i will) (?:first )?(?:check|open|read|take a look)\b"
        r"(?!.*\b(?:if|once|when|after)\b)(?:[^,.:;!?\n]|\.(?=\w)){0,80}[.!…]*\s*$", re.I,
    ),
    "reminder": re.compile(
        _ZH + r"(?:会|到时(?:候)?|这就|明天|后天|稍后|今晚)[^不没无，。？?\n]{0,24}?(?:提醒你|帮你设|帮你安排)"
        + "|" + _EN + r"i(?:['’]ll| will) (?:remind|set|schedule)\b", re.I,
    ),
    "send": re.compile(
        _ZH + r"(?:会|这就|稍后)[^不没无，。？?\n]{0,24}?(?:帮你发|发给|发送)"
        + "|" + _EN + r"i(?:['’]ll| will) send\b", re.I,
    ),
}
_RETRY = re.compile(
    _ZH + r"(?:等[^，。\n]{0,12}恢复[^，。\n]{0,5}|稍后|晚点|过会儿)(?:，?我)?(?:会)?(?:再|自动)(?:帮你|替你)?(?:重试|补上|补设|尝试|试一次)"
    + "|" + _EN + r"i(?:['’]ll| will) (?:retry|try again)\b", re.I,
)

# Scope this to a declined lookup. An unknown answer is fine; an absolute
# statement about all prior conversations cannot follow from an opt-out.
_HISTORY_DENIAL = re.compile(
    r"(?:^|[\n。！？!?，,‖；;])\s*(?:你|我们|咱们)(?:之前|以前|从来|从|还|也|一直){0,3}"
    r"(?:没(?:有)?|未(?:曾)?)(?:跟我|和我|对我|给我)?(?:说|提|聊|讲|告诉|谈)过"
    r"(?![^。！\n，,]{0,48}(?:吗|[?？]))"
    r"|(?:^|[.!,\n‖])\s*(?:you|we)(?:['’]ve| have)? never (?:told me|mentioned|said|discussed|talked)\b"
    r"(?![^.!?\n]{0,60}(?:\?|\b(?:here|in this (?:chat|conversation|message))\b))", re.I,
)
_PLAN_SCOPE = re.compile(
    r"(?:安排|行程|日程|计划).{0,24}(?:什么|哪些|吗|啥|[?？])|(?:有没|什么|哪些|核对).{0,20}(?:安排|行程|日程|计划)"
    r"|\b(?:my|our) (?:plans?|schedule|appointments?|calendar)\b|\b(?:have|did) (?:i|we) (?:plan|schedule)",
    re.I,
)
_PLAN_DENIAL = re.compile(
    r"(?:^|[\n。！？!?，,‖；;—])\s*(?:(?:你|你?(?:今天|明天|后天|这周|下周|周[一二三四五六日天]))"
    r"(?:是空的|没(?:有)?(?:任何|别的|什么)?(?:安排|行程|日程|计划)(?:什么事)?)|(?:我也?)?没找到(?:别的|其他)记录)"
    r"(?=$|[\s。，！—])"
    r"|(?:^|[.!\n‖])\s*(?:you (?:have no|don['’]t have any) (?:plans|appointments)"
    r"|your (?:schedule|calendar) is (?:empty|clear))\b(?![^.!?\n]{0,48}(?:\?|\b(?:tasks?|to-dos?)\b))",
    re.I,
)



_NEGATIVE = re.compile(
    r"(?:[?？]|(?:未|无法|不能|没法|没能|没(?:有)?(?:发|设|保存|写入|创建)|失败|不确定|找不到|打不开|没有找到|你可以|就能|如果|上传后|请上传))"
    r"|\b(?:cannot|can['’]t|couldn['’]t|unable|failed|not|haven['’]t|didn['’]t|if|once|after you|please provide)\b",
    re.I,
)
_DENIAL = re.compile(
    r"失败|没能|没(?:有)?(?:发|设|保存|写入|创建)|未能|未(?:发|设|保存|写入|创建)"
    r"|\b(?:failed|haven['’]t|didn['’]t|couldn['’]t|not (?:sent|saved|scheduled|set))\b", re.I,
)
_DATA_ANSWER = re.compile(r"(?:第[一二三\d]+行|内容是|文件里|first line|file contains)", re.I)


def requires_claim_review(text: str) -> bool:
    """Hold replies that need an evidence check before displaying any tokens."""
    return bool(requested_actions(text) or _MESSAGE_DRAFT.search(text) or _NEGATED_REQUEST.search(text)) or any(
        not _draft(line) and (declines_record_lookup(line) or _PLAN_SCOPE.search(line)) for line in text.splitlines()
    )


def unsupported_read_claim(text: str, reply: str, *, tasks_only: bool) -> str | None:
    """Return the missing scope without initiating any additional lookup."""
    if _draft(text):
        return None
    if declines_record_lookup(text) and _HISTORY_DENIAL.search(reply):
        return "history"
    if tasks_only and _PLAN_SCOPE.search(text) and (_HISTORY_DENIAL.search(reply) or _PLAN_DENIAL.search(reply)):
        return "tasks_only"
    return None


# A delivery has an externally observable recipient even outside a draft or
# when the user expressly forbids it. Never promote a quoted payload to a claim.
_DISPATCHED = re.compile(
    _ZH + r"(?:也|并且?|还|另外)?(?:已(?:经)?|刚刚?)?(?:帮你|为你|替你)?"
    r"(?:给[\w·-]{1,32}发(?:送)?了|(?:[一二两三四五六七八九十\d]+条)?(?:消息|邮件|短信|微信)?"
    r"(?:都)?(?:已(?:经)?)?发(?:送)?给了?[\w·-]{1,32}(?:啦|了)|(?:已(?:经)?)发(?:送)?给)"
    + "|" + _EN + r"(?:i )?(?:also )?(?:sent|emailed)\b", re.I,
)
_SUBJECT: dict[Action, re.Pattern[str]] = {
    "send": re.compile(r"邮件|消息|短信|微信|发给|发送|sent|emailed", re.I),
    "reminder": re.compile(r"提醒|闹钟|日历|日程|remind|alarm|calendar", re.I),
    "task": re.compile(r"待办|任务|\b(?:task|todo)s?\b", re.I),
    "file": re.compile(r"文件|附件|\b(?:file|attachment)s?\b", re.I),
    "save": re.compile(r"文件|保存|写入|\b(?:saved|wrote)\b", re.I),
}
_COUNT = re.compile(r"([一二两三四五六七八九十]|\d{1,4})条(?:消息|短信|微信|邮件)")
_CLAUSES = re.compile(
    r"[\n。；;！!]|(?<!\.)\.(?=\s|$)|[，,]\s*(?=(?:也|并|还有|已|再|另外|我|而且|但|also |i ))"
    r"|[，,]?\s*(?:不过|但是|而且|并且?|同时|也|and |but )(?=(?:消息|邮件|短信|提醒|文件|我)?(?:已|刚|给|发|i |sent))", re.I,
)


@dataclass(frozen=True, slots=True)
class AssertionReview:
    claims: tuple[ActionGoal, ...] = ()
    limitation: bool = False
    denial: bool = False
    details: tuple[ActionGoal, ...] = ()


def _positive(kind: Action, outside: str, requested: set[Action]) -> bool:
    promise = _PROMISES.get(kind)
    if promise and promise.search(outside):
        return True
    if kind == "send" and _DISPATCHED.search(outside):
        return True
    if kind != "file" and kind not in requested and not _SUBJECT[kind].search(outside):
        return False
    if kind in {"task", "reminder"}:
        other: Action = "task" if kind == "reminder" else "reminder"
        if _SUBJECT[other].search(outside) and not _SUBJECT[kind].search(outside):
            return False
    return bool(_CONFIRMATIONS[kind].search(outside))


def _claim(kind: Action, clause: str, target: str, targets: tuple[str, ...]) -> ActionGoal:
    if kind == "reminder":
        if detail := _reminder_detail(clause, QUOTED.sub("", clause)):
            return detail
        # A bare confirmation can restate the clock without restating the title.
        if not re.search(r"的(?:提醒|闹钟|日程)|提醒[你我]|remind (?:you|me) to", clause, re.I):
            return ActionGoal(kind, target, calendar=Calendar.parse(clause))
        clause = re.sub(r"^(?:好[的嘞]?[，,]?|我)?(?:会|这就)?", "", clause)
    return ActionGoal.parse(kind, clause, target, targets=targets)


_DETAIL_LABEL = re.compile(
    r"^(?:(?P<label>事项|内容|标题|subject|title)|时间|日期|time|date|when)\s*[:：]\s*(?P<value>.+)$", re.I,
)


def _reminder_detail(clause: str, outside: str) -> ActionGoal | None:
    """A single reminder may be described by a header and adjacent detail lines."""
    body = clause.replace("**", "").strip(" -*•\t。.")
    if field := _DETAIL_LABEL.fullmatch(body):
        value = field["value"].strip(' "“”「」')
        if field["label"]:
            return ActionGoal("reminder", subject=value)
        return ActionGoal("reminder", calendar=Calendar.parse(value))

    # Only calendar-bearing prose supplies an implicit detail. Keep unrelated
    # explanation, instructions and quoted examples out of the proof.
    calendar = Calendar.parse(outside)
    if not any((calendar.dates, calendar.relative, calendar.weekdays, calendar.durations, calendar.clocks)):
        return None
    if header := _CONFIRMATIONS["reminder"].match(body):
        body = body[header.end():].strip()
        body = re.sub(r"^(?:好了?|了|啦)?(?:提醒[，,：:]|(?:an? |the )?reminder\b)?", "", body, flags=re.I)
    body = re.sub(r"^(?:好[的嘞]?[，,]\s*)?(?:我会|我这就|我)?(?:到时)?", "", body.strip(" ，,：:"))
    body = re.sub(r"^i(?: will|['’]ll) ", "", body, flags=re.I)
    body = without_calendar(body)
    body = re.sub(r"^(?:(?:at|on|for|about|to)\b\s*)+", "", body.strip(), flags=re.I)
    body = re.sub(r"(?:\b(?:at|on|for)\s*)+$", "", body, flags=re.I)
    subject = ActionGoal.parse("reminder", body).subject
    return ActionGoal("reminder", subject=subject, calendar=calendar)


def _count(text: str) -> int:
    match = _COUNT.search(text)
    if not match:
        return 1
    raw = match[1].replace("两", "二")
    return max(1, int(raw) if raw.isdecimal() else "零一二三四五六七八九十".index(raw))


# A completed file operation can govern a coordinated predicate. Keep the
# original span of each reported operation, including quoted operands.
_FILE_LINK = re.compile(
    r"(?:(?:并且?|然后|后)\s*|\b(?:and(?: then)?|then|after)\s+)"
    r"(?:(?P<read>读取|打开|查看|(?:opened|read|reading|opening)\b)"
    r"|(?P<write>保存|写入|另存|编辑|修改|追加|(?:saved|wrote|edited|saving|writing|editing)\b))"
    r"(?![./\\]|失败|中|不|错)", re.I,
)


def _assertion_parts(reply: str, masked: str) -> Iterator[tuple[str, Action | None]]:
    """Independent assertions start fresh. Only an affirmative head can supply shared tense."""
    start = 0
    for separator in [*_CLAUSES.finditer(masked), None]:
        end = separator.start() if separator else len(reply)
        origin, start = start, separator.end() if separator else end
        outside = masked[origin:end]
        head = _CONFIRMATIONS["file"].match(outside) or _CONFIRMATIONS["save"].match(outside)
        part = origin
        inherited: Action | None = None
        if head and not _NEGATIVE.search(outside):
            for link in _FILE_LINK.finditer(outside, head.end()):
                yield reply[part:origin + link.start()].strip(), inherited
                inherited = "file" if link["read"] else "save"
                part = origin + link.start("read" if link["read"] else "write")
        yield reply[part:end].strip(), inherited


def review_assertions(text: str, reply: str, goals: tuple[ActionGoal, ...]) -> AssertionReview:
    """Separate limitations from affirmative claims before checking any receipt."""
    if not reply or (_draft(text) and not goals and not _MESSAGE_DRAFT.search(text)):
        return AssertionReview()
    requested = {g.kind for g in goals}
    masked = mask_quoted(reply, fill=" ")
    claims: list[ActionGoal] = []
    details: list[ActionGoal] = []
    single_reminder = sum(g.kind == "reminder" for g in goals) == 1
    success = bool(_DONE.search(masked) or _RETRY.search(masked))
    limitation = False
    for clause, inherited in _assertion_parts(reply, masked):
        outside = mask_quoted(clause, fill=" ").strip()
        if not outside:
            continue
        limited = bool(_NEGATIVE.search(outside))
        limitation |= limited
        if "file" in requested and _DATA_ANSWER.search(outside) and not limited:
            success = True
        positives = [inherited] if inherited else [kind for kind in _SUBJECT if _positive(kind, outside, requested)]
        if single_reminder and not limited and not positives:
            if detail := _reminder_detail(clause, outside):
                details.append(detail)
        for kind in positives:
            targets = explicit_targets(kind, clause)
            if kind == "file" and kind not in requested and not targets:
                continue
            success = True
            for target in targets or ("",):
                goal = _claim(kind, clause, target, targets)
                count = _count(outside) if kind == "send" and len(targets) < 2 else 1
                claims.extend([goal] * min(count, len(goals) + 1))
    # A named object or calendar assertion in an otherwise short reply is
    # still checkable when the verb is elided ("Read B.txt.", "10:30.").
    if len(requested) == 1 and not limitation:
        kind = next(iter(requested))
        if not any(goal.kind == kind for goal in (*claims, *details)):
            targets = explicit_targets(kind, reply)
            if targets or kind == "reminder":
                for target in targets or ("",):
                    claims.append(_claim(kind, reply, target, targets))
    # A promise followed by its confirmation reports one requested state.
    # Independent delivery counts still need separate evidence.
    if single_reminder:
        bare = ActionGoal("reminder", calendar=Calendar.parse(""))
        if any(g.kind == "reminder" and g != bare for g in claims):
            claims = [g for g in claims if g != bare]
    return AssertionReview(
        claims=tuple(claims), limitation=limitation and not (success or claims or details),
        denial=bool(_DENIAL.search(masked)), details=tuple(details),
    )
