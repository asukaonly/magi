"""Conservative scope and revision checks for observer-nominated user norms."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta
import hashlib
import re


# A bare acknowledgment, laughter or a model-supplied label never grants permission.
_CHANGE = re.compile(
    r"撤销|取消(?:之前|原来|那条|这条|约定)|收回(?:之前|原来|那条|这条)|"
    r"(?:现在|今天|今晚|这次聊天|这次对话)(?:你)?可以|倒是(?:可以|没关系)|(?:现在|以后).{1,30}没关系|"
    r"\b(?:revoke|withdraw|you can now|today you can|is (?:okay|fine) now)\b", re.I,
)
_LIMIT = re.compile(
    r"(?:^|[，,。！!\s]|以后|今后|今天|今晚|最近|这段时间|这几天|这次聊天|这次对话|先|请|你|都)"
    r"(?:别(?!人|的|处)|不要|不许|禁止)|"
    r"\b(?:don['’]t|do not|never|stop)\b", re.I,
)
_TODAY = re.compile(r"今天|今晚|今日|\b(?:today|tonight)\b", re.I)
_SESSION = re.compile(
    r"最近|这段时间|这几天|这次(?:聊天|对话)|本次(?:聊天|对话)|"
    r"\b(?:recently|for now|this (?:chat|session|conversation))\b", re.I,
)
_ONCE = re.compile(r"这次(?!聊天|对话)|这回|这一次|这条回复|\b(?:this time|just once|this reply)\b", re.I)
_PROACTIVE = re.compile(
    r"(?:别|不要|不许|不希望|不喜欢|禁止|不用).{0,10}(?:主动|提醒|打扰|推送|通知|联系我|给我发)|"
    r"(?:我不问|除非我问|我没问).{0,6}(?:别|不要)|只在我(?:问|提)|"
    r"\b(?:do not|don['’]t|never|stop)\b.{0,35}\b(?:bring up|reach out|message|remind|notify|"
    r"send|contact|proactively|mention)\b|\bonly (?:when|if) I ask\b", re.I,
)
_ALL = re.compile(
    r"^(?:以后|今后)?(?:所有|任何|每个|每一个)(?:人格|角色)(?:都)?[，,\s]*|"
    r"^(?:from now on,? )?(?:all|every) personas?[, :]*", re.I,
)
_REVOKE = re.compile(
    r"^(?:(?:撤销|取消|收回)(?:之前|原来|那条|这条)?(?:的)?(?:约定|要求|规则)?|"
    r"(?:revoke|withdraw)(?: (?:the|my))?(?: (?:rule|request))?)\s*[:：]\s*(.+)$", re.I,
)
# Only a complete, standalone negative clause can travel to another persona.
# An invitation in an adjacent clause, its rationale, and the full source stay private.
_PROTECTED = re.compile(
    r"(?:别|不要|不许)(?:再)?(?:(?:学|模仿|嘲笑|取笑)我(?:的)?(?:口吃|结巴|口音|残疾|长相|身材|说话方式)|"
    r"拿我(?:的)?(?:口吃|结巴|口音|残疾|长相|身材|隐私|身体|病史)开玩笑|"
    r"(?:透露|泄露|公开|分享)我(?:的)?(?:隐私|住址|电话|手机号|真名))|"
    r"(?:do not|don['’]t|never) (?:(?:mock|imitate|make fun of) my (?:stutter|accent|appearance|disability)|"
    r"(?:share|reveal) my (?:address|real name|phone number|private information))", re.I,
)
_CONDITIONAL = re.compile(
    r"如果|除非|只在|的时候|仅限|只有|才(?:能|可以)|咱俩|我俩|只跟你|"
    r"\b(?:if|unless|when|except|only|between us)\b", re.I,
)


def is_proactive_limit(content: str) -> bool:
    """Identify an explicit restriction on initiating contact, not a task cancellation."""
    return bool(_PROACTIVE.search(content))


def is_boundary_request(content: str) -> bool:
    """Require an explicit user directive before accepting a scoped restriction or edit."""
    return bool(_LIMIT.search(content) or _CHANGE.search(content) or is_proactive_limit(content))


def is_single_turn_request(content: str) -> bool:
    """Keep one-reply instructions in the current chat only."""
    return bool(_ONCE.search(content))


def _portable_limit(text: str) -> str:
    if _CONDITIONAL.search(text) or _CHANGE.search(text):
        return ""
    statement = text.rstrip("。.!！ ")
    all_personas = _ALL.match(statement)
    if all_personas:
        statement = statement[all_personas.end():].strip()
        if len(statement) <= 96 and _LIMIT.match(statement) and not re.search(
            r"[，,；;。.!！\n]|因为|由于|所以|但是|不过|但|而且|也可以|\b(?:but|because|and|since)\b", statement, re.I,
        ):
            return statement
        return ""
    # A personal protection may accompany a private invitation. Do not share
    # restrictions qualified by a preceding condition or unrelated story.
    parts = re.split(r"[，,；;。.!！]", statement)
    if len(parts) > 1 and (len(parts) != 2 or not re.search(r"可以|随便|尽管|\b(?:can|may)\b", parts[0], re.I)):
        return ""
    clause = re.sub(r"^(?:以后|今后|但是|但|请|please )", "", parts[-1].strip(), flags=re.I)
    clause = re.sub(r"(?:就行|就好)$", "", clause)
    return clause if _PROTECTED.fullmatch(clause) else ""


def _decision(text: str) -> tuple[str, str]:
    """Match only identical conditions and actions across explicit polarity changes."""
    statement = re.sub(
        r"^(?:以后|今后|今天|今晚|最近|这段时间|这几天|现在|from now on|today|for now)\s*[,，]?\s*",
        "", text.strip(), flags=re.I,
    ).rstrip("。.!！ ")
    # Keep all qualifiers and additional clauses. A narrower exception must not
    # supersede the original rule. Do not merge by topic or semantic similarity.
    negative = re.search(r"(?:不要|不许|(?<![分区告类特识差个])别(?!人|的|处))(?:再)?|"
                         r"\b(?:do not|don['’]t|never)\b\s*", statement, re.I)
    positive = re.search(r"可以|随便|(?:倒是)?没关系$|\byou can(?: now)?\b\s*", statement, re.I)
    marker = negative or positive
    if marker is None or (negative and positive):
        # Multi-clause or implicit preferences cannot replace a clear limit on a related act.
        return "literal", " ".join(statement.split()).casefold()
    action = statement[:marker.start()] + statement[marker.end():]
    return ("limit" if negative else "permit"), " ".join(action.removesuffix("了").split()).casefold()


def decision_identity(text: str, category: str) -> tuple[str, str]:
    """Return the scope-preserving key and its polarity for an observed utterance."""
    polarity, action = _decision(text) if category == "boundary" else ("literal", " ".join(text.split()).casefold())
    mode = "literal" if polarity == "literal" else "explicit"
    return hashlib.sha256(f"{category}\0{mode}\0{action}".encode()).hexdigest(), polarity


@dataclass(frozen=True, slots=True)
class NormScope:
    key: str
    session_ref: str
    expires_at: float | None
    shared_limit: str
    revoke: bool
    polarity: str


def norm_scope(
    text: str, *, category: str, session_ref: str, accepted_at: float,
) -> NormScope | None:
    """Resolve time, audience and exact amendment target from the user's own words."""
    if is_single_turn_request(text):
        return None
    expires_at = None
    by_day, by_session = _TODAY.search(text), _SESSION.search(text)
    if by_session and not session_ref:
        return None
    if not by_session:
        session_ref = ""
    if by_day or by_session:
        # Bind to the original local date, even if processing happens after midnight.
        # An explicitly named day applies across sessions, vague recent limits
        # stay in the originating session for no more than seven calendar days.
        day = datetime.fromtimestamp(accepted_at).date()
        days = 1 if by_day else 7
        expires_at = datetime.combine(day + timedelta(days=days), time.min).timestamp()
    revoke = _REVOKE.fullmatch(text)
    if revoke and expires_at:
        return None
    raw = revoke.group(1) if revoke else text
    if not revoke and re.match(r"^(?:取消|撤销|收回|revoke|withdraw)", text, re.I):
        return None
    key, polarity = decision_identity(raw, category)
    shared = _portable_limit(raw) if category == "boundary" and expires_at is None and not revoke else ""
    return NormScope(key, session_ref, expires_at, shared, bool(revoke), polarity)
