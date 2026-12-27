"""Narrow receipt checks for direct requests, never a tool router or authorization."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, replace

from magi.core.memory_lookup_policy import declines_record_lookup
from magi.i18n import catalog_reply_locale, get_current_language, t

from .action_binding import Action
from .action_time import replace_time_constraints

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
    helper = r"(?:帮你|替你|给你|为你)?(?:把[^，。\n]{1,32}?)?"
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



@dataclass(frozen=True, slots=True)
class ActionGoal:
    """Explicit user constraints for checking outcomes. Never used for admission."""

    kind: Action
    clause: str
    target: str = ""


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
_NEGATIVE = re.compile(
    r"(?:[?？]|(?:未|无法|不能|没法|没能|失败|不确定|找不到|打不开|没有找到|你可以|就能|如果|上传后|请上传))"
    r"|\b(?:cannot|can['’]t|couldn['’]t|unable|failed|not|haven['’]t|didn['’]t|if|once|after you|please provide)\b",
    re.I,
)
_DATA_ANSWER = re.compile(r"(?:第[一二三\d]+行|内容是|文件里|first line|file contains)", re.I)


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
    for kind, pattern in _REQUESTS.items():
        if match := pattern.search(clause):
            yield match.start(), kind

    # Ignore quoted verbs, but preserve literal filenames when binding the object.
    masked = _QUOTED_COPY.sub(lambda m: " " * len(m[0]), clause)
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


def _line_actions(text: str) -> tuple[ActionGoal, ...]:
    """Collect each direct obligation. The model need not first admit it acted."""
    goals: list[ActionGoal] = []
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
            goals.extend(ActionGoal(kind, part, target) for target in targets)
    return tuple(dict.fromkeys(goals))


_CORRECTION = re.compile(r"^(?:不对[，,]?\s*|(?:请|还是|那就)?改(?:成|为|到|读|看)|换成|更正|actually\b|instead\b)", re.I)


def requested_actions(text: str) -> tuple[ActionGoal, ...]:
    """Apply explicit replacements while retaining independent outstanding work."""
    goals: list[ActionGoal] = []
    for line in text.splitlines():
        line = line.strip()
        incoming = _line_actions(line)
        if _CORRECTION.search(line):
            replaced = {item.kind for item in incoming}
            if not incoming and goals:
                previous = goals[-1]
                targets = explicit_targets(previous.kind, line)
                if targets:
                    goals.pop()
                    incoming = tuple(replace(previous, target=target) for target in targets)
                elif previous.kind == "reminder":
                    goals[-1] = replace(previous, clause=replace_time_constraints(previous.clause, line))
            else:
                goals = [g for g in goals if g.kind not in replaced]
        goals.extend(incoming)
    return _read_requirements(tuple(dict.fromkeys(goals)))


def _read_requirements(goals: tuple[ActionGoal, ...]) -> tuple[ActionGoal, ...]:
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

    result: list[ActionGoal] = []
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


def requires_claim_review(text: str) -> bool:
    """Hold replies that need an evidence check before displaying any tokens."""
    return bool(requested_actions(text) or _MESSAGE_DRAFT.search(text)) or any(
        not _draft(line) and (declines_record_lookup(line) or _PLAN_SCOPE.search(line)) for line in text.splitlines()
    )


def claims_draft_delivery(text: str, reply: str) -> bool:
    """Check an unsolicited delivery claim outside the proposed wording."""
    if not _MESSAGE_DRAFT.search(text):
        return False
    outside_copy = _QUOTED_COPY.sub(" ", reply)
    return bool(_CONFIRMATIONS["send"].search(outside_copy) or _PROMISES["send"].search(outside_copy))


def disclaims_action(goals: tuple[ActionGoal, ...], reply: str) -> bool:
    """Permit limitations and questions, without overriding positive claims."""
    if _DONE.search(reply) or _RETRY.search(reply):
        return False
    for goal in goals:
        promise = _PROMISES.get(goal.kind)
        if _CONFIRMATIONS[goal.kind].search(reply) or (promise and promise.search(reply)):
            return False
        if goal.kind == "file" and _DATA_ANSWER.search(reply) and not re.search(r"无法|没能|没有|cannot", reply):
            return False
    return bool(_NEGATIVE.search(reply))


def unsupported_read_claim(text: str, reply: str, *, tasks_only: bool) -> str | None:
    """Return the missing scope without initiating any additional lookup."""
    if _draft(text):
        return None
    if declines_record_lookup(text) and _HISTORY_DENIAL.search(reply):
        return "history"
    if tasks_only and _PLAN_SCOPE.search(text) and (_HISTORY_DENIAL.search(reply) or _PLAN_DENIAL.search(reply)):
        return "tasks_only"
    return None


def _draft(text: str) -> bool:
    start = text.strip()[:160]
    if _REQUESTS["save"].search(start) and re.match(
        r"^(?:请|帮我|给我|麻烦你|please )*(?:写(?:入|到)|write\b)", start, re.I,
    ):
        return False
    return bool(_DRAFT.search(start) or start.startswith(('“', '「', '"', '`')))


def unconfirmed_message(user_input: str, *, key: str = "unconfirmed", locale: str | None = None) -> str:
    """Keep unsupported assertions out of user-facing fallback text."""
    language = locale or get_current_language(default="") or catalog_reply_locale(user_input)
    return str(t(f"chat.action.{key}", language=language))
