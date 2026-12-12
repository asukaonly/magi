"""Check whether a visible record supports a requested fact, independently of rank."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from .evidence.recall import requests_conversation

_QUESTION = re.compile(r"[?？]|哪里|在哪|放哪|多少|是谁|哪位|什么|几号|几时|谁唱|哪家|\b(?:who|what|which|where|when|how many)\b", re.I)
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


@dataclass(frozen=True)
class FactSupport:
    subject: tuple[str, ...]
    attribute: re.Pattern[str] | None = None

    def rejection(self, item: dict[str, Any]) -> str | None:
        text = str(item.get("statement") or "").casefold()
        fragments = re.split(r"[。！；;\n]|(?<=\.)\s+", text)
        candidates = [part for part in fragments if not self.subject or any(key in part for key in self.subject)]
        if not candidates:
            return "unconfirmed_fact_subject"
        for part in candidates:
            if self.attribute is _AVOIDS:
                if self.attribute.search(part) and not re.search(r"[?？]|不确定|可能|maybe|perhaps|used to", part):
                    return None
                continue
            if _UNKNOWN.search(part):
                continue
            if self.attribute is None:
                return None
            if self.attribute is _LOCATED:
                # A place for another object in the same record is not evidence.
                subject = self.subject[0]
                for clause in re.split("[,，]", part):
                    prefix, found, suffix = clause.partition(subject)
                    if found and self.attribute.match(suffix) and not re.search(r"\b(?:his|her|their|another)\s+$|别人的$", prefix):
                        return None
            elif self.attribute is _CREDIT:
                if _credit_for_title(part, self.subject):
                    return None
            elif self.attribute.search(part):
                return None
        return "unconfirmed_fact_attribute"


def requested_fact(query: str, trace: dict[str, Any]) -> FactSupport | None:
    """Use specific field tests before falling back to a weak lexical noise check."""
    query = query.strip()[:512]
    if not is_fact_question(query) or requests_conversation(query):
        return None
    if re.search(r"\bwhere (?:was I living|did I live|do I live)\b", query, re.I):
        return FactSupport((), re.compile(r"\b(?:live|lived|living) (?:in|at) \w+", re.I))
    if _DIET.search(query):
        return FactSupport((), _AVOIDS)
    if _LODGING.search(query):
        return FactSupport((), _STAYED)
    location = _LOCATION.search(query)
    if location and re.search(r"(?:放|在|搁|藏|存|留|落|丢|收|where )", query, re.I):
        return FactSupport(((location["zh"] or location["en"]).strip().casefold(),), _LOCATED)
    if _SINGER.search(query):
        title = re.search(r'[《“"]([^》”"]+)[》”"]', query)
        return FactSupport((title[1].casefold(),) if title else (), _CREDIT)
    if (trace.get("grounding_filter") or {}).get("applied") or "named_fact_subject_event_ids" in trace:
        return None
    shape = trace.get("recall_shape") or {}
    if shape.get("operation") in {"count", "latest_observation"} or shape.get("freshness") == "current":
        return None
    from .hybrid_retrieval.fts_utils import tokenize_for_fts

    owned = re.match(r"我的([\w-]{2,20}?)(?:是|在|什么时候|何时|有多|多少|几号)", query)
    if owned:
        return FactSupport((owned[1].casefold(),))
    terms = tuple(term for term in tokenize_for_fts(query.casefold()).split()
                  if len(term) >= (3 if term.isascii() else 2) and term.isalnum() and term not in _STOP)
    return FactSupport(terms) if terms else None


def unsupported_fact(
    query: str, trace: dict[str, Any], findings: list[dict[str, Any]], *, order: bool = False,
) -> str | None:
    """Evaluate the current release only. Never combine subject and field across records."""
    if not findings:
        return None
    requirement = requested_fact(query, trace)
    if requirement is None:
        return None
    if requirement.attribute is None and any(item.get("kind") not in {"event", "source_record"} for item in findings):
        return None
    reasons = [requirement.rejection(item) for item in findings]
    if None in reasons:
        if order:
            findings[:] = [item for _, item in sorted(zip(reasons, findings), key=lambda pair: pair[0] is not None)]
            for index, item in enumerate(findings):
                if "_rank" in item:
                    item["_rank"] = index
        return None
    return "unconfirmed_fact_attribute" if "unconfirmed_fact_attribute" in reasons else "unconfirmed_fact_subject"
