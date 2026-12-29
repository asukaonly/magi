"""Check whether a visible record supports a requested fact, independently of rank."""
from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from typing import Any, Iterator, Literal

from .evidence.recall import requests_conversation
from .fact_fields import RequestedField, named_reading_field, requested_event, requested_field

CONDITIONAL_GUIDANCE = (
    "If a record is a plausible match, quote its relevant detail and name the source as a possibility. "
    "Say what remains uncertain and ask whether this is the intended event. Do not assert the match."
)


class FactLimit(str, Enum):
    """Limits on a host assertion, independent of ranking and search coverage."""

    UNREVIEWED = "unreviewed_fact"
    SUBJECT = "unconfirmed_fact_subject"
    ATTRIBUTE = "unconfirmed_fact_attribute"
    CONDITIONAL = "conditional_fact_support"
    CONFLICT = "conflicting_fact_values"

    def project(self, hints: dict[str, Any]) -> str:
        """Expose one position on the released page, without promoting a search hit."""
        hints.update(can_claim_total=False, must_not_claim_absence=True)
        hints.pop("subject_evidence_unconfirmed", None)
        if self is FactLimit.UNREVIEWED:
            hints.pop("prefer_direct_findings", None)
            return ""
        hints["prefer_direct_findings"] = False
        if self is FactLimit.SUBJECT:
            hints["subject_evidence_unconfirmed"] = True
            return "The records do not establish a fact about the requested subject."
        if self is FactLimit.CONFLICT:
            return "The originals give competing values. Ask which record applies before using either value."
        if self is FactLimit.CONDITIONAL:
            return CONDITIONAL_GUIDANCE
        return "The records do not establish the requested detail."


_QUESTION = re.compile(r"[?？]|哪里|在哪|放哪|多少|是谁|哪位|什么|如何|怎么|怎样|几号|几时|谁唱|哪家|哪年|哪天|哪个|哪本|几点|多长|多久|多远|\b(?:who|what|which|where|when|how)\b", re.I)
_LOCATION = re.compile(
    r"(?:^|[，,。？！\s])(?:请问|还记得|你记得|记得)?(?:我(?:的|把)?|那(?:个|台|份|本|把))?"
    r"(?P<zh>[\w-]{1,24}?)(?:上次|最后|之前|现在|到底)?(?:被我)?(?:放|搁|收|藏|存|丢|留|落|是)?(?:在|到|的)?哪(?:儿|里|个地方)?[了呢吗啊?？\s]*$"
    r"|\bwhere (?:did I (?:put|leave|store|keep|place)|(?:is|are|was|were)) (?:my |the )?(?P<en>[\w -]{1,60}?)(?: now| stored| kept)?[?？.\s]*$",
    re.I,
)
_LOCATED = re.compile(
    r"^\s*(?:现在|后来|上次|一直|当时|已经|最后)?(?:被我|我)?(?:放|搁|收|藏|存|留|落|摆|塞|锁|寄|放置)?"
    r"(?:在|到|进|于|回|入|：|:)\s*[^哪何\s，。？、]{1,40}"
    r"|^\s+(?:(?:is|was|were|are|kept|stored|placed|left|put)\s+){0,2}"
    r"(?:in|on|under|inside|at|behind|by|near|beside|into|above|next to)\s+\w+", re.I,
)
_SINGER = re.compile(r"歌手|演唱者|谁(?:演)?唱|哪位(?:唱|演唱)|\b(?:singer|artist|who (?:sang|sings|performed))\b", re.I)
_CREDIT = re.compile(
    r"(?:歌手|演唱者?|艺人|artist|singer)\s*(?:是|为|[:：=])\s*[\w·]+"
    r"|[\w·]{1,40}(?:演唱(?:的)?|唱的)|\b(?:sung by|performed by)\s+\w+",
    re.I,
)
_DIET = re.compile(r"我(?:的|有|有什么|有哪些)?忌口|\bmy dietary restrictions\b|\bwhat (?:food|foods) do I avoid\b", re.I)
_AVOIDS = re.compile(
    r"(?:^|记住|记下|提醒你|用户|[，, ])(?:我|本人|用户)(?:从来|一般|平时)?(?:不吃|忌口|不喝|不能吃|不碰|会避开)"
    r"|\bI (?:avoid|do not eat|don't eat|cannot eat|can't eat)\s+\w+", re.I,
)
_LODGING = re.compile(r"(?:住在?哪|哪家(?:酒店|宾馆|旅馆|民宿)|住宿|where did I stay|which hotel)", re.I)
_STAYED = re.compile(
    r"(?:入住|住在|下榻)(?:了)?[^哪何\s，。？、]+|住的(?:是)?[^，。]{1,24}(?:酒店|宾馆|民宿|旅馆|客栈)"
    r"|\b(?:stayed at|checked into)\s+\w+", re.I,
)
_UNKNOWN = re.compile(
    r"未知|不详|不知道|不清楚|不确定|未记录|没记录|忘了|待定|不是|不在|没有|没放|没住|没去|没订|取消|打算|准备|找不到|记不清|可能|也许|[?？]"
    r"|\b(?:unknown|not|never|unsure|maybe|perhaps|forgot|unconfirmed|cancelled|canceled|didn't|wasn't|isn't|don't|can't)\b", re.I,
)
_STOP = frozenset(
    "我的 我们 记得 之前 以前 可以 帮我 记忆 记录 里面 什么 这个 那个 哪里 哪儿 怎么 哪个 哪些 哪天 是否 "
    "时候 现在 过去 那次 上次 最近 这次 当时 还有 还是 最后 最新 找到 到底 多少 请问 有没有 查查 一下 "
    "that this how was were where when which what who did does are its have has had can could would please tell "
    "find search for from the you and with about last then that there before remember records earlier latest".split()
)


def expresses_uncertainty(text: str) -> bool:
    """A question, negation or explicitly unknown value cannot establish a fact."""
    return bool(_UNKNOWN.search(text))


def is_fact_question(query: str) -> bool:
    return bool(_QUESTION.search(query[:1024]))


def _credit_for_title(text: str, titles: tuple[str, ...]) -> bool:
    """Bind an artist credit to the requested work, not another title nearby."""
    for clause in re.split("[,，]", text):
        if titles and titles[0] not in clause:
            continue
        works = re.findall(r'[《“"]([^》”"]+)[》”"]', clause)
        if len(works) > 1 or (titles and works and titles[0] != works[0]):
            continue
        if _CREDIT.search(clause):
            return True
        title = titles[0] if titles else (works[0] if works else "")
        if not title:
            continue
        left, _, right = clause.partition(title)
        if re.match(r'^[”"]?\s+by\s+\w+', right):
            return True
        if re.search(r"(?<![听看唱放选点买学写播过读])的《$", left):
            name = re.split(r"(?:播放|听到|在放|听了|在听|放了|的是|[\s，。])", left[:-2])[-1]
            if re.fullmatch(r"[\w·]{2,20}", name) and not re.search("昨天|时候|推荐|喜欢|路上|听过", name):
                return True
    return False


SupportLevel = Literal["direct", "unreviewed", "conditional", "contextual", "insufficient"]


def _terms(text: str) -> frozenset[str]:
    from .hybrid_retrieval.answerability import extract_query_tokens

    return frozenset(
        token for token in extract_query_tokens(text)
        if len(token) >= (3 if token.isascii() else 2) and token not in _STOP
    )


def original_sentences(text: str) -> Iterator[tuple[int, int]]:
    """Preserve full sentence boundaries so a quoted fragment cannot hide a negation."""
    start = 0
    for match in re.finditer(r"[。？！!?]+|\.(?=\s|$)|\n+|\Z", text):
        segment = text[start:match.end()]
        if segment.strip():
            yield start + len(segment) - len(segment.lstrip()), start + len(segment.rstrip())
        start = match.end()


def _semantic_candidate(event: dict[str, Any]) -> bool:
    """A reviewed semantic hit can suggest a lead, never prove the missing subject."""
    trace = event.get("retrieval_trace") or {}
    rank = trace.get("vector_rank")
    return isinstance(rank, int) and 1 <= rank <= 20 and bool(trace.get("vector_relevance"))


@dataclass(frozen=True)
class FactSupport:
    """Evaluate a requested subject and field together on an individual record."""

    subject: tuple[str, ...]
    attribute: re.Pattern[str] | None = None
    field: RequestedField | None = None
    event: re.Pattern[str] | None = None
    exact: bool = False
    named_ids: frozenset[str] | None = None
    support_spans: dict[str, list[int]] | None = None

    def assess(
        self, item: dict[str, Any], *, event: dict[str, Any] | None = None,
    ) -> SupportLevel:
        """Check only released text. A retained original may supply ranking signals."""
        projected = "statement" in item
        text = str(item.get("statement" if projected else "content") or "").casefold()
        if not text or item.get("status") in {"conflicted", "contradicted"}:
            return "insufficient"
        original = item.get("kind", "event") in {"event", "source_record"}
        if projected and item.get("evidence_semantics") == "archive_lead":
            return "insufficient"
        event_id = item.get("memory_ref" if projected else "event_id")
        named = self.named_ids is not None and event_id in self.named_ids
        if original and self.named_ids is not None and not named:
            return "insufficient"
        corrected = item.get("correction_status") == "later_corrected" or (
            event is not None and event.get("correction_status") == "later_corrected"
        )
        if corrected and item.get("evidence_semantics") != "historical_record":
            return "contextual"
        if self.attribute is not None:
            return self._specific_support(text)
        semantic = _semantic_candidate((event or {}) if projected else item)
        verified = bool(event and item.get("kind") == "event" and self._verified_sentence(event, text))
        # Quoting an authentic record does not prove the subject or attribute.
        # Only a separately corroborated action and value, or a directional
        # relation, can support an otherwise purely semantic paraphrase.
        if verified and self.field and (self.event or self.field.name in {"above", "below", "origin"}):
            return "direct"

        level: SupportLevel = "conditional" if verified else "insufficient"
        # Route descriptions often put the service, change and explicit point
        # of departure in adjacent parts of one sentence.
        route = self.field and self.field.name == "origin" and not self.exact
        boundary = r"[。！；;\n]|(?<=\.)\s+" if route else r"[。！；;，,\n]|(?<=\.)\s+"
        for clause in re.split(boundary, text):
            if not clause.strip():
                continue
            context = self._subject_text(clause)
            if self.exact:
                matches = int(bool(self.subject and self.subject[0] in context))
            else:
                matches = len(_terms(context).intersection(self.subject))
            # A single generic overlap in a multi-term query cannot identify an event.
            subject = named or (matches >= max(1, len(self.subject) // 2 + 1))
            if not (matches or named or (semantic and not self.exact)):
                continue
            if level == "insufficient":
                level = "contextual"
            if expresses_uncertainty(clause):
                continue
            if self.event and not self.event.search(clause):
                continue
            if self.field and not self.field.value.search(clause):
                continue
            if subject:
                if self.field:
                    # A type match can rank an original without proving who owns
                    # the value. Only downgrade a hit that already passed every check.
                    if projected and original and self.field.literal_only and not (named or verified):
                        return "unreviewed"
                    return "direct"
                level = "conditional"
            elif self.field and semantic:
                level = "conditional"
        return level

    def _subject_text(self, text: str) -> str:
        """A candidate value cannot serve as its own subject, including an address local part."""
        return self.field.subject_text(text) if self.field else text

    def check_detail(self, quote: str, value: str) -> str | None:
        """Retain hard subject, attribution and typed value requirements for semantic matches."""
        text = quote.casefold()
        if self.exact and self.subject[0] not in self._subject_text(text):
            return "possible"
        if self.attribute is not None:
            return None if self._specific_support(text) == "direct" else "context"
        if expresses_uncertainty(text):
            return "context"
        if self.event and not self.event.search(text):
            return "context"
        if self.field:
            if (
                self.field.name in {"color", "identifier", "email"}
                and self.subject and not self.exact and self.named_ids is None
                and not _terms(self._subject_text(text)).intersection(self.subject)
            ):
                return "possible"
            if not self.field.accepts_literal(text, value.casefold()):
                return "context"
        return None

    def _verified_sentence(self, event: dict[str, Any], text: str) -> bool:
        """Only a supporting sentence still visible on this page can establish a paraphrase."""
        if not self.support_spans or event.get("correction_status"):
            return False
        span = self.support_spans.get(str(event.get("event_id") or ""))
        if not isinstance(span, list) or len(span) != 2 or any(type(i) is not int for i in span):
            return False
        content = str(event.get("content") or "")
        start, end = span
        if (start, end) not in original_sentences(content):
            return False
        quote = content[start:end].casefold()
        if not quote or quote not in text or expresses_uncertainty(quote):
            return False
        if self.exact and self.subject[0] not in self._subject_text(quote):
            return False
        if self.event and not self.event.search(quote):
            return False
        return self.field is None or bool(self.field.value.search(quote))

    def _specific_support(self, text: str) -> SupportLevel:
        assert self.attribute is not None
        fragments = re.split(r"[。！；;\n]|(?<=\.)\s+", text)
        candidates = [part for part in fragments if not self.subject or any(key in part for key in self.subject)]
        if not candidates:
            return "insufficient"
        for part in candidates:
            if self.attribute is _AVOIDS:
                if self.attribute.search(part) and not re.search(r"[?？]|不确定|可能|maybe|perhaps|used to", part):
                    return "direct"
                continue
            if expresses_uncertainty(part):
                continue
            if self.attribute is _LOCATED:
                # A place for another object in the same record is not evidence.
                subject = self.subject[0]
                for clause in re.split("[,，]", part):
                    prefix, found, suffix = clause.partition(subject)
                    if found and self.attribute.match(suffix) and not re.search(r"\b(?:his|her|their|another)\s+$|别人的$", prefix):
                        return "direct"
            elif self.attribute is _CREDIT:
                if _credit_for_title(part, self.subject):
                    return "direct"
            elif self.attribute.search(part):
                return "direct"
        return "contextual"


def requested_fact(query: str, trace: dict[str, Any]) -> FactSupport | None:
    """Resolve an evidence requirement without changing source or time restrictions."""
    query = query.strip()[:512]
    if not is_fact_question(query) or requests_conversation(query):
        return None
    named = trace.get("named_fact_subject_event_ids")
    named_ids = frozenset(named) if isinstance(named, list) else None
    if re.search(r"\bwhere (?:was I living|did I live|do I live)\b", query, re.I):
        return FactSupport((), re.compile(r"\b(?:live|lived|living) (?:in|at) \w+", re.I), named_ids=named_ids)
    if _DIET.search(query):
        return FactSupport((), _AVOIDS, named_ids=named_ids)
    if _LODGING.search(query):
        return FactSupport((), _STAYED, named_ids=named_ids)
    event = requested_event(query)
    location = _LOCATION.search(query)
    if not event and location and re.search(r"(?:放|在|搁|藏|存|留|落|丢|收|where )", query, re.I):
        return FactSupport(((location["zh"] or location["en"]).strip().casefold(),), _LOCATED, named_ids=named_ids)
    if _SINGER.search(query):
        title = re.search(r'[《“"]([^》”"]+)[》”"]', query)
        return FactSupport((title[1].casefold(),) if title else (), _CREDIT, named_ids=named_ids)
    shape = trace.get("recall_shape") or {}
    if shape.get("operation") in {"count", "latest_observation"} or shape.get("freshness") == "current":
        return None

    field = requested_field(query)
    if named_ids is not None and field is None:
        field = named_reading_field(query)
    explicit = re.search(r'[《“"]([^》”"]+)[》”"]', query) or re.match(
        r"我的([\w-]{2,20}?)(?:是|在|什么时候|何时|有多|多少|几号)", query,
    )
    description = event.sub(" ", query) if event else query
    if field:
        description = field.question.sub(" ", description)
    terms = (explicit[1].casefold(),) if explicit else tuple(sorted(_terms(description)))
    if not terms and not field:
        return None
    grounding = trace.get("grounding_filter") or {}
    spans = (trace.get("fact_verification") or {}).get("support_spans")
    if grounding.get("applied") is True:
        spans = grounding.get("support_spans")
    return FactSupport(
        terms, field=field, event=event, exact=bool(explicit), named_ids=named_ids,
        support_spans=spans if isinstance(spans, dict) else None,
    )


def fact_parts(query: str) -> list[str]:
    """Separate independently phrased questions before checking completeness."""
    return re.split(
        r"(?:[?？;；]\s*|(?:,?\s+and\s+|，(?:以及|还有)?))(?=(?:where|who|when|how|which|what)\b|"
        r"[^，。！？；]{0,24}(?:在哪|哪里|哪家|谁|多少|几时|什么|几号|几点|哪年|哪天|哪个|哪本|多长|多久|多远))",
        query[:1024], flags=re.I,
    )


def fact_limit(
    query: str, trace: dict[str, Any], findings: list[dict[str, Any]], *,
    events: list[dict[str, Any]], order: bool = False,
) -> FactLimit | None:
    """Separate an unchecked relationship from a known constraint on this page."""
    if not findings:
        return None
    from .fact_guidance import assess_fact_page

    assessment = assess_fact_page(query, trace, findings, events=events, order=order)
    if assessment:
        return assessment.limit
    parts = fact_parts(query)
    if len(parts) > 1 and all(is_fact_question(part) for part in parts):
        if len(parts) > 4 or any(requested_fact(part, trace) is None for part in parts):
            return FactLimit.ATTRIBUTE
        reasons = [fact_limit(part, trace, findings, events=events) for part in parts]
        for reason in reasons:
            if reason and reason is not FactLimit.UNREVIEWED:
                return reason
        return FactLimit.UNREVIEWED if any(reasons) else None
    requirement = requested_fact(query, trace)
    if requirement is None:
        return None
    if requirement.attribute is None and requirement.field is None and any(
        item.get("kind") not in {"event", "source_record"} for item in findings
    ):
        return None
    by_id = {event["event_id"]: event for event in events if event.get("event_id")}
    # A reviewed enumeration answers which plans were mentioned. Its query may
    # contain no literal subject other than the date, expressed relative to now.
    if (
        trace.get("planned_for_day")
        and (trace.get("recall_shape") or {}).get("operation") == "enumerate"
        and (trace.get("grounding_filter") or {}).get("applied") is True
        and requirement.named_ids is None
        and not (requirement.attribute or requirement.field or requirement.exact)
        and all(
            item.get("evidence_semantics") == "stated_plan"
            and item.get("status") not in {"conflicted", "contradicted"}
            and item.get("correction_status") != "later_corrected"
            and by_id.get(item.get("memory_ref"), {}).get("evidence_semantics") == "stated_plan"
            and by_id[item["memory_ref"]].get("content") == item.get("statement")
            for item in findings
        )
    ):
        return None
    # Overlap with a whole user turn (including format and retry instructions)
    # cannot either prove or disprove an open-ended relation. Only the final
    # reader sees the requested task and all the released originals together.
    if requirement.field is None and requirement.attribute is None and not requirement.support_spans:
        if any(
            item.get("status") not in {"conflicted", "contradicted"}
            and item.get("evidence_semantics") != "archive_lead"
            and item.get("correction_status") != "later_corrected"
            and by_id.get(item.get("memory_ref"), {}).get("correction_status") != "later_corrected"
            and (requirement.named_ids is None or item.get("memory_ref") in requirement.named_ids)
            and (not requirement.exact or requirement.subject[0] in str(item.get("statement") or "").casefold())
            for item in findings
        ):
            return FactLimit.UNREVIEWED
        return FactLimit.SUBJECT
    levels = [
        requirement.assess(item, event=by_id.get(item.get("memory_ref")))
        for item in findings
    ]
    # Keep useful originals on the page even when no answer can be certified.
    if order and (requirement.attribute or requirement.field or requirement.support_spans):
        priority = {"direct": 0, "unreviewed": 1}
        if any(level in priority for level in levels):
            findings[:] = [item for _, item in sorted(
                zip(levels, findings, strict=True), key=lambda pair: priority.get(pair[0], 2),
            )]
            for index, item in enumerate(findings):
                if "_rank" in item:
                    item["_rank"] = index
    if "direct" in levels:
        return None
    if "conditional" in levels:
        return FactLimit.CONDITIONAL
    if "unreviewed" in levels:
        return FactLimit.UNREVIEWED
    return FactLimit.ATTRIBUTE if "contextual" in levels else FactLimit.SUBJECT
