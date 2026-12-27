"""Pydantic schemas for the personality configuration API."""
from __future__ import annotations

from typing import Annotated, Any, Dict, List, Literal, Optional
from urllib.parse import urlsplit

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic.json_schema import SkipJsonSchema

from ...config.models import LLMSettings
from ...personality.authoring import require_persona_minimum
from ...personality.reference_research import (
    PersonaExpressionLevel,
    PersonaFidelityLevel,
    PersonaResearchPreference,
    ReferenceIdentity,
    ReferenceIdentityVerification,
)


class IdentityCoreModel(BaseModel):
    identity_statement: str = Field(default="")
    values_loved: List[str] = Field(default_factory=list)
    values_rejected: List[str] = Field(default_factory=list)
    attention_biases: List[str] = Field(default_factory=list)
    prompt_mode: Literal["freeform"] | SkipJsonSchema[None] = Field(
        default_factory=lambda: None, exclude_if=lambda value: value is None,
    )

    @field_validator("prompt_mode")
    @classmethod
    def validate_prompt_mode(cls, value: Literal["freeform"] | None) -> Literal["freeform"]:
        if value is None:
            raise ValueError("Omit prompt_mode for a structured persona")
        return value


class IdiolectModel(BaseModel):
    sentence_style: str = Field(default="")
    vocab_available: List[str] = Field(default_factory=list)
    vocab_avoided: List[str] = Field(default_factory=list)
    structural_quirks: List[str] = Field(default_factory=list)
    chattiness: float = Field(default=0.5, ge=0.0, le=1.0)


class RegisterModel(BaseModel):
    description: str = Field(default="")
    behavior: str = Field(default="")
    examples: List[str] = Field(default_factory=list)


class SituationalShiftModel(BaseModel):
    when: str = Field(default="")
    shift: str = Field(default="")
    serious_clamp: bool = Field(default=False)


class ClosenessGrowthModel(BaseModel):
    familiar: str = Field(default="")
    close: str = Field(default="")
    turning_point: str = Field(default="")


class BootstrapConfigModel(BaseModel):
    style_instruction: str = Field(default="")
    opening_line: str = Field(default="")
    max_rounds: int = Field(default=3)
    opening_examples: List[str] = Field(default_factory=list)


class PersonalityConfigModel(BaseModel):
    name: str = Field(default="AI Assistant")
    avatar: str = Field(default="")
    description: str = Field(default="")
    appearance_prompt: str = Field(default="")
    identity_core: IdentityCoreModel = Field(default_factory=IdentityCoreModel)
    idiolect: IdiolectModel = Field(default_factory=IdiolectModel)
    registers: Dict[str, RegisterModel] = Field(default_factory=dict)
    situational_shifts: List[SituationalShiftModel] = Field(default_factory=list)
    closeness_growth: ClosenessGrowthModel = Field(default_factory=ClosenessGrowthModel)
    interim_lines: Dict[str, List[str]] = Field(default_factory=dict)
    bootstrap: Optional[BootstrapConfigModel] = Field(default=None)

    @model_validator(mode="after")
    def validate_freeform(self) -> "PersonalityConfigModel":
        if self.identity_core.prompt_mode == "freeform":
            require_persona_minimum(self.model_dump(exclude_unset=True))
        return self


def _require_structured_draft(value: PersonalityConfigModel) -> PersonalityConfigModel:
    if value.identity_core.prompt_mode == "freeform":
        raise ValueError("Freeform personas must be edited directly")
    return value


_StructuredDraft = Annotated[PersonalityConfigModel, AfterValidator(_require_structured_draft)]


PersonaReferenceKind = Literal[
    "fictional_reference",
    "public_person_reference",
    "private_person_reference",
]
PersonaResolutionStatus = Literal["original", "resolved", "ambiguous", "unknown"]


class PersonaReferenceSpellings(BaseModel):
    """Public search spellings that the user can review before lookup."""

    model_config = ConfigDict(str_strip_whitespace=True)
    aliases: list[Annotated[str, Field(min_length=1, max_length=160)]] = Field(default_factory=list, max_length=4)
    work_aliases: list[Annotated[str, Field(min_length=1, max_length=240)]] = Field(default_factory=list, max_length=4)


class PersonaReferenceCandidateModel(PersonaReferenceSpellings):
    candidate_id: str = Field(default="")
    source_kind: PersonaReferenceKind
    name: str = Field(min_length=1, max_length=160)
    work_title: Optional[str] = Field(default=None, max_length=240)
    version: Optional[str] = Field(default=None, max_length=240)
    context: Optional[str] = Field(default=None, max_length=1000)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)


class PersonaIntentResolutionModel(BaseModel):
    status: PersonaResolutionStatus
    candidates: List[PersonaReferenceCandidateModel] = Field(default_factory=list, max_length=4)
    selected_candidate_id: Optional[str] = None
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    requires_confirmation: bool = False
    reference_focus: str = Field(default="", max_length=500)
    explicit_constraints: List[str] = Field(default_factory=list)


class PersonaReferenceModel(PersonaReferenceSpellings):
    source_kind: PersonaReferenceKind
    name: str = Field(min_length=1, max_length=160)
    work_title: Optional[str] = Field(default=None, max_length=240)
    version: Optional[str] = Field(default=None, max_length=240)
    context: Optional[str] = Field(default=None, max_length=1000)
    user_confirmed: bool = Field(strict=True)

    @model_validator(mode="after")
    def _validate_spellings(self) -> "PersonaReferenceModel":
        if self.work_aliases and not self.work_title:
            raise ValueError("Work aliases require a selected work")
        if self.source_kind == "private_person_reference" and (self.aliases or self.work_aliases):
            raise ValueError("Private references cannot include public search spellings")
        return self


class PersonaResearchOptionsModel(BaseModel):
    preference: PersonaResearchPreference = "auto"
    force_refresh: bool = False
    reference_urls: List[str] = Field(default_factory=list, max_length=4)
    identity_confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    identity_ambiguous: bool = False
    identity_verified: bool = False
    reference_modified: bool = False
    verification_fingerprint: Optional[str] = Field(default=None, max_length=160)

    @field_validator("reference_urls")
    @classmethod
    def _validate_reference_urls(cls, values: List[str]) -> List[str]:
        normalized: List[str] = []
        for value in values:
            url = str(value).strip()
            if not url.startswith(("https://", "http://")):
                raise ValueError("reference_urls must use http or https")
            if len(url) > 2000:
                raise ValueError("reference_urls cannot exceed 2000 characters")
            parsed = urlsplit(url)
            if (
                not parsed.hostname
                or parsed.username is not None
                or parsed.password is not None
                or "\\" in parsed.netloc
                or any(char.isspace() for char in url)
            ):
                raise ValueError("Reference links must identify a web page without credentials")
            # Validate a supplied port before the URL reaches the fetcher.
            if parsed.port == 0:
                raise ValueError("Reference links require a valid port")
            if url not in normalized:
                normalized.append(url)
        return normalized


class PersonaGenerationIntentModel(BaseModel):
    source_kind: Literal[
        "original",
        "fictional_reference",
        "public_person_reference",
        "private_person_reference",
    ]
    reference: Optional[PersonaReferenceModel] = None
    reference_focus: str = Field(default="", max_length=500)
    description_only: bool = Field(default=False, strict=True)
    fidelity_level: PersonaFidelityLevel
    expression_level: PersonaExpressionLevel
    research: PersonaResearchOptionsModel
    explicit_constraints: List[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_source_and_research(self) -> "PersonaGenerationIntentModel":
        if self.description_only and (
            self.source_kind not in {"public_person_reference", "fictional_reference"}
            or self.research.preference != "disabled"
            or self.research.identity_verified
            or self.research.verification_fingerprint
        ):
            raise ValueError("Description-only adaptation cannot use a lookup or a verification receipt")
        if self.source_kind == "original":
            if self.reference is not None or self.reference_focus.strip():
                raise ValueError("original personas cannot include a reference")
            if (
                self.research.preference != "disabled"
                or self.research.reference_urls
                or self.research.force_refresh
            ):
                raise ValueError("original personas cannot use reference research")
            return self
        if self.reference is None:
            raise ValueError("referenced personas require a confirmed reference")
        if self.reference.source_kind != self.source_kind:
            raise ValueError("reference source_kind must match intent source_kind")
        if not self.reference.user_confirmed:
            raise ValueError("referenced personas require user confirmation")
        if self.research.identity_ambiguous:
            raise ValueError("Choose a single reference before generating a persona")
        if self.source_kind == "public_person_reference" and self.fidelity_level == "natural":
            raise ValueError("Choose an independent persona or verified public style for a public figure")
        if self.research.preference == "disabled":
            if self.fidelity_level == "faithful":
                raise ValueError("Faithful reference generation requires public-source verification")
            if self.research.reference_urls or self.research.force_refresh:
                raise ValueError("Disabled research cannot include URLs or request a refresh")
        if self.source_kind == "private_person_reference":
            if self.fidelity_level != "traits":
                raise ValueError("private-person references support traits fidelity only")
            if (
                self.research.preference != "disabled"
                or self.research.reference_urls
                or self.research.force_refresh
            ):
                raise ValueError("private-person references cannot use web research")
        return self


class PersonaIntentResolveRequest(BaseModel):
    description: str = Field(min_length=1, max_length=2000)
    target_language: str = Field(default="English")
    llm_override: Optional[LLMSettings] = Field(None, description="Optional unsaved LLM configuration override")


class PersonaIntentResolutionResponse(BaseModel):
    success: bool
    message: str
    data: PersonaIntentResolutionModel


class PersonaIdentityVerifyRequest(BaseModel):
    description: str = Field(min_length=1, max_length=2000)
    reference: PersonaReferenceModel
    target_language: str = Field(default="English")
    reference_urls: List[str] = Field(default_factory=list, max_length=4)
    llm_override: Optional[LLMSettings] = Field(None, description="Optional unsaved LLM configuration override")

    @model_validator(mode="after")
    def _validate_public_reference(self) -> "PersonaIdentityVerifyRequest":
        if not self.reference.user_confirmed:
            raise ValueError("Identity verification requires a confirmed reference")
        if self.reference.source_kind == "private_person_reference":
            raise ValueError("private-person references cannot use identity verification")
        validated = PersonaResearchOptionsModel(reference_urls=self.reference_urls)
        self.reference_urls = validated.reference_urls
        return self


class PersonaIdentityVerifyResponse(BaseModel):
    success: bool
    message: str
    data: ReferenceIdentityVerification


class AIGenerateRequest(BaseModel):
    description: str = Field(..., description="One-sentence description of AI personality")
    target_language: str = Field(default="English", description="Concrete target language, such as Chinese, English, or Japanese")
    current_config: Optional[_StructuredDraft] = Field(None, description="Current configuration (optional)")
    llm_override: Optional[LLMSettings] = Field(None, description="Optional unsaved LLM configuration override")
    draft_id: Optional[str] = Field(default=None, description="Stable client draft identifier")
    request_id: Optional[str] = Field(default=None, description="Idempotency key for starting a generation job")
    intent: Optional[PersonaGenerationIntentModel] = Field(
        default=None,
        description="User-confirmed generation intent from the lightweight resolver",
    )


class AdjustmentHistoryItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=1000)


class AdjustmentSample(BaseModel):
    """A short-lived example from an isolated preview, never a memory source."""

    model_config = ConfigDict(extra="forbid")
    history: list[AdjustmentHistoryItem] = Field(default_factory=list, max_length=4)
    question: str = Field(min_length=1, max_length=2000)
    reply: str = Field(max_length=3200)


class AdjustmentTarget(BaseModel):
    model_config = ConfigDict(extra="forbid")
    active_register: Literal["chat", "casual", "analysis", "task", "emotional", "crisis"] | None = None
    sample: AdjustmentSample | None = None


class PersonaAdjustmentRequest(BaseModel):
    current_config: _StructuredDraft
    instruction: str = Field(min_length=1, max_length=2000, pattern=r"\S")
    target: AdjustmentTarget | None = None
    scope: Literal["auto", "voice", "expression", "behavior"] = "auto"
    target_language: str = Field(default="English")
    intent: Optional[PersonaGenerationIntentModel] = None
    llm_override: Optional[LLMSettings] = Field(None, description="Optional unsaved LLM configuration override")
    public_reference: ReferenceIdentity | None = None

    @model_validator(mode="after")
    def validate_public_reference(self) -> "PersonaAdjustmentRequest":
        if self.public_reference is not None:
            if self.intent is not None or self.public_reference.source_kind != "public_person_reference":
                raise ValueError("Only a saved public reference without a generation intent is accepted")
        return self


class PersonalityResponse(BaseModel):
    success: bool
    message: str
    data: Optional[Dict[str, Any]] = None
    stages: Optional[List[Dict[str, Any]]] = None
    reference_dossier: Optional[Dict[str, Any]] = None


class BootstrapInitRequest(BaseModel):
    session_id: str = Field(..., description="Chat session to inject the opening into")
    user_id: str = Field(default="default_user")


class PersonalityDiff(BaseModel):
    field: str = Field(..., description="Field path")
    field_label: str = Field(..., description="Field display label")
    old_value: Any = Field(None, description="Old value")
    new_value: Any = Field(None, description="New value")


class PersonalityCompareResponse(BaseModel):
    success: bool
    message: str
    from_personality: str
    to_personality: str
    diffs: List[PersonalityDiff]
    from_config: Optional[PersonalityConfigModel] = None
    to_config: Optional[PersonalityConfigModel] = None
