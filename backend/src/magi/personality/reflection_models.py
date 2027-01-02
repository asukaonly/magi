"""Grounded persona thoughts, separate from facts and relationship milestones."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

JOURNAL_WINDOW_SIZE = 24
MAX_QUOTE_CHARS = 500
MAX_CITATION_CHARS = 2_500


class ReflectionCitation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event_id: str = Field(min_length=1, max_length=200)
    quote: str = Field(min_length=1, max_length=MAX_QUOTE_CHARS)


class ReflectionText(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["perspective", "self_review", "open_question"]
    topic: str = Field(min_length=1, max_length=120)
    content: str = Field(min_length=1, max_length=1200)
    applicability: str = Field(min_length=1, max_length=400)


class ReflectionSource(BaseModel):
    """Select a complete message by its request-local reference."""

    model_config = ConfigDict(extra="forbid")
    event_id: str = Field(min_length=1)


class ReflectionExcerpt(ReflectionSource):
    excerpt: str


class ReflectionProposal(ReflectionText):
    sources: list[ReflectionExcerpt | ReflectionSource] = Field(min_length=1, max_length=JOURNAL_WINDOW_SIZE)


class ReflectionDraft(ReflectionText):
    citations: list[ReflectionCitation] = Field(min_length=1, max_length=JOURNAL_WINDOW_SIZE)


class ReflectionBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    thoughts: list[ReflectionProposal] = Field(max_length=3)


class ReflectionVerdict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    covered: bool
    attributed: bool


class ReflectionReview(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    reviews: list[ReflectionVerdict] = Field(min_length=1, max_length=3)


class PersonaReflection(ReflectionDraft):
    id: str
    persona_id: str
    created_at: float
    status: Literal["active", "dismissed", "stale"]


class ReflectionPage(BaseModel):
    items: list[PersonaReflection]
    enabled: bool
    sharing_enabled: bool
    last_checked_at: float | None = None
    last_status: str | None = None


class ReflectionEvidenceDetail(BaseModel):
    event_id: str
    source: Literal["chat"]
    author_type: Literal["user", "assistant"]
    content: str
    occurred_at: float
    session_id: str | None = None


class ReflectionDetail(BaseModel):
    thought: PersonaReflection
    evidence: list[ReflectionEvidenceDetail]


class ReflectionShare(BaseModel):
    thought: PersonaReflection | None = None
