"""Per-turn persona behavior planning."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field, is_dataclass
from datetime import datetime
from typing import Any

from .loader import PersonalityConfig, Register, SituationalShift
from .session_state import SESSION_STATE_TAGS

# Match a report about an affected asset, rather than a general security topic.
_SECURITY_ASSET_ZH = r"(?:账号|账户|密码|凭据|密钥|令牌|个人信息|隐私|客户数据|数据库|手机|服务器)"
_SECURITY_ASSET_EN = r"(?:accounts?|passwords?|credentials?|tokens?|api keys?|private keys?|customer data|phones?|servers?)"
_INCIDENT_REPORT = re.compile(
    r"^(?:紧急|救命|emergency|urgent)(?:[：:]|$)"
    rf"|{_SECURITY_ASSET_ZH}(?:可能|好像|刚刚?|已经|意外|全都)?(?:被盗|被黑|被入侵|被公开|泄[露漏])"
    rf"|(?:我|我们)(?:刚刚?|不小心|意外|误|已经)*(?:把|将){_SECURITY_ASSET_ZH}"
    r"(?:发到|贴到|发错|公开|泄[露漏])"
    r"|(?:发生了|刚发现|确认发生)(?:数据泄[露漏]|安全事故|入侵事件)"
    rf"|\b(?:my|our) {_SECURITY_ASSET_EN} (?:was |were |got |is |has been |have been |may have been )?"
    r"(?:hacked|stolen|leaked|compromised|exposed)\b"
    r"|\b(?:i|we) (?:just |accidentally |mistakenly |have )*(?:leaked|posted|exposed|published|pasted) "
    rf"(?:(?:my|our|the|an?|production) )*{_SECURITY_ASSET_EN}\b"
    r"|\b(?:i|we) (?:just |have )*(?:found|detected|discovered|suffered) (?:an? )?(?:data breach|data leak)\b"
    r"|\b(?:i was|we were|i got|we got) hacked\b"
    r"|\b(?:we are|we're|I'm|I am|this is|there is) (?:in |an? )?(?:immediate danger|emergency|crisis)\b",
    re.IGNORECASE,
)
_INCIDENT_DISCUSSION = re.compile(
    r"假如|假设|如果|解释|什么是|举例|\b(?:if|what is|explain|suppose|imagine)\b", re.IGNORECASE,
)


def _reports_incident(message: str) -> bool:
    for clause in re.split(r"[。！？.!?，,；;\n]+", message):
        clause = clause.strip()
        report = _INCIDENT_REPORT.search(clause)
        if report and not _INCIDENT_DISCUSSION.search(clause[:report.start()]):
            return True
    return False


_EMOTIONAL_TERMS = (
    "sad",
    "tired",
    "anxious",
    "overwhelmed",
    "upset",
    "难受",
    "崩溃",
    "焦虑",
    "累",
    "疲惫",
    "心情",
    "撑不住",
    "硬撑",
    "撑着",
    "续命",
    "咖啡续命",
    "好困",
    "困死",
    "困了",
    "犯困",
    "熬夜",
    "没睡",
    "睡不够",
    "气死",
    "烦死",
    "委屈",
    "亏麻",
    "心累",
    "难过",
    "emo",
)
_DOMAIN_TERMS = (
    "architecture",
    "code",
    "system",
    "prompt",
    "model",
    "runtime",
    "schema",
    "架构",
    "代码",
    "系统",
    "模型",
    "链路",
    "配置",
)
_PLAY_TERMS = (
    "absurd",
    "weird",
    "joke",
    "meme",
    "funny",
    "离谱",
    "抽象",
    "整活",
    "笑话",
    "乐子",
)
_VALUE_TERMS = (
    "evaluate",
    "opinion",
    "judge",
    "should",
    "worth",
    "评价",
    "怎么看",
    "该不该",
    "值不值",
)
_SHIFT_CRISIS_HINTS = (
    "crisis",
    "danger",
    "urgent",
    "emergency",
    "leak",
    "self-harm",
    "suicid",
    "security",
    "privacy",
    "危机",
    "泄露",
    "自残",
    "自杀",
    "安全",
    "隐私",
    "紧急",
    "风险",
)
_SHIFT_PLAY_HINTS = (
    "absurd",
    "joke",
    "meme",
    "whimsy",
    "nonsens",
    "surreal",
    "chaotic",
    "off the rails",
    "离谱",
    "笑话",
    "荒诞",
    "搞怪",
    "整活",
    "无厘头",
)
_SHIFT_EMOTIONAL_HINTS = (
    "emotion",
    "vulnerab",
    "distress",
    "fatigue",
    "exhaust",
    "sad",
    "anxious",
    "情绪",
    "脆弱",
    "痛苦",
    "低谷",
    "疲惫",
    "难受",
    "依赖",
)
_SHIFT_DOMAIN_HINTS = (
    "architecture",
    "code",
    "technical",
    "system",
    "model",
    "debug",
    "技术",
    "代码",
    "架构",
    "系统",
    "模型",
    "排错",
)
_SHIFT_VALUE_HINTS = (
    "argument",
    "scrutiny",
    "critic",
    "judgment",
    "evidence",
    "论点",
    "论证",
    "审视",
    "评判",
    "说教",
    "权威",
    "宏大叙事",
)
_SERIOUS_REQUEST = re.compile(
    r"(?:^|[。！？!?，,;；\n])\s*(?:(?:请|麻烦|先|这次|现在)\s*)?"
    r"(?:别开玩笑了?|不要开玩笑了?|别闹了?|认真(?:点|回答|说)|严肃(?:点|回答)|说正经的)"
    r"(?:[\s。！？!?，,;；：:]|$)"
    r"|(?:^|[.!?,;\n])\s*(?:please\s+)?(?:be serious|stop joking|no jokes?|don't joke)"
    r"(?:[\s.!?,;:]|$)",
    re.IGNORECASE,
)


@dataclass(slots=True)
class ActiveSituationalShift:
    """One situational shift activated for the current turn."""

    when: str
    shift: str
    serious_clamp: bool = False
    reason: str = ""


@dataclass(slots=True)
class PersonaRegisterCandidate:
    """One compact expression option exposed to the main model."""

    register: str
    description: str = ""
    behavior: str = ""
    reason: str = ""


@dataclass(slots=True)
class PersonaTurnPlan:
    """Persona policy, hard clamps, and candidates for one model call."""

    persona_name: str
    identity_core: dict[str, Any] = field(default_factory=dict)
    idiolect: dict[str, Any] = field(default_factory=dict)
    register: str = "casual"
    register_description: str = ""
    register_behavior: str = ""
    register_candidates: list[PersonaRegisterCandidate] = field(default_factory=list)
    register_is_hard_clamp: bool = False
    situation_strength: str = "ordinary"
    quiet_hours: list[dict[str, Any]] = field(default_factory=list)
    persona_intensity: int = 1
    active_shifts: list[ActiveSituationalShift] = field(default_factory=list)
    closeness_stage: str = "initial"
    closeness_guidance: str = ""
    session_carryover: dict[str, Any] | None = None
    shared_norms: list[dict[str, str]] = field(default_factory=list)
    baseline_examples: list[str] = field(default_factory=list)
    selected_examples: list[str] = field(default_factory=list)
    recent_user_context_cue: str | None = None


@dataclass(slots=True, frozen=True)
class _TurnPlanningContext:
    config: PersonalityConfig
    user_message: str
    tools: list[str]
    relationship: dict[str, Any]
    milestones: list[dict[str, Any]]


@dataclass(slots=True, frozen=True)
class _TurnPlanState:
    register_name: str
    register: Register
    situation_strength: str
    quiet_hours: list[dict[str, Any]]
    has_custom_serious_clamp: bool
    persona_intensity: int
    active_shifts: list[ActiveSituationalShift]
    closeness_stage: str
    closeness_guidance: str
    session_carryover: dict[str, Any] | None
    shared_norms: list[dict[str, str]]


def resolve_closeness_stage(
    relationship: dict[str, Any] | None,
    milestones: list[dict[str, Any]] | None = None,
    *,
    has_turning_point: bool = False,
) -> tuple[str, int, bool]:
    """Resolve system-managed closeness stage ('initial' | 'familiar' | 'close').

    Returns ``(stage, active_days, turning_point_reached)``.
    """
    rel = relationship or {}
    trust = float(rel.get("trust_level", 0.0) or 0.0)
    interactions = int(
        rel.get("interaction_count", rel.get("total_interactions", 0)) or 0
    )
    raw_active_dates = rel.get("active_dates")
    if isinstance(raw_active_dates, (list, tuple, set)) and raw_active_dates:
        active_days = len({str(item).strip() for item in raw_active_dates if str(item).strip()})
    elif "active_days" in rel and rel.get("active_days") is not None:
        active_days = max(0, int(rel.get("active_days") or 0))
    elif interactions > 0:
        first_ts = float(rel.get("first_interaction", 0.0) or 0.0)
        last_ts = float(rel.get("last_interaction", 0.0) or 0.0)
        if first_ts > 0 and last_ts >= first_ts:
            first_day = datetime.fromtimestamp(first_ts).strftime("%Y-%m-%d")
            last_day = datetime.fromtimestamp(last_ts).strftime("%Y-%m-%d")
            active_days = 1 if first_day == last_day else min(interactions, 2)
        else:
            active_days = 1
    else:
        active_days = 0

    milestone_keys = {
        str(item.get("key") or item.get("title") or item.get("id") or "").strip()
        for item in (milestones or [])
        if isinstance(item, dict)
    }
    turning_point_reached = "closeness_turning_point" in milestone_keys

    if (
        trust >= 0.75
        and interactions >= 50
        and (not has_turning_point or turning_point_reached)
    ):
        return "close", active_days, turning_point_reached
    if trust >= 0.45 and interactions >= 20 and (active_days >= 2 or interactions >= 30):
        return "familiar", active_days, turning_point_reached
    return "initial", active_days, turning_point_reached


def _normalized_tools(tools: list[str] | None) -> list[str]:
    return [str(tool) for tool in (tools or []) if str(tool).strip()]


def _quiet_hour_record(
    condition: str,
    clamps: dict[str, Any],
    *,
    conditional: bool = False,
    shift: str = "",
) -> dict[str, Any]:
    record: dict[str, Any] = {
        "condition": condition,
        "clamps": dict(clamps),
    }
    if conditional:
        record["conditional"] = True
    if shift:
        record["shift"] = shift
    return record


def _built_in_quiet_hours(*, register: str, tools: list[str]) -> list[dict[str, Any]]:
    quiet_hours: list[dict[str, Any]] = []
    if register in {"task", "analysis"} or tools:
        quiet_hours.append(
            _quiet_hour_record(
                "focused_work",
                {
                    "persona_intensity_max": 1,
                    "meme_density": "none",
                    "answer_utility": "highest",
                },
            )
        )
    if register == "emotional":
        quiet_hours.append(
            _quiet_hour_record(
                "emotional_support",
                {
                    "persona_intensity_max": 1,
                    "sarcasm": "none_to_light",
                    "answer_utility": "highest",
                },
                conditional=True,
            )
        )
    if register == "crisis":
        quiet_hours.append(
            _quiet_hour_record(
                "crisis",
                {
                    "persona_intensity_max": 0,
                    "sarcasm": "none",
                    "answer_style": "brief_operational",
                },
            )
        )
    return quiet_hours


class PersonaTurnPlanner:
    """Build a compact persona plan from config and runtime signals."""

    def build_plan(
        self,
        *,
        config: PersonalityConfig | None,
        user_message: str,
        scenario: str,
        task_category: str,
        tools: list[str] | None = None,
        relationship: dict[str, Any] | None = None,
        session_state: Any | None = None,
        milestones: list[dict[str, Any]] | None = None,
        shared_norms: list[dict[str, Any]] | None = None,
        recent_user_context_cue: str | None = None,
    ) -> PersonaTurnPlan:
        """Build a per-turn persona behavior plan."""
        turn = _TurnPlanningContext(
            config=config or PersonalityConfig(),
            user_message=str(user_message or ""),
            tools=_normalized_tools(tools),
            relationship=relationship or {},
            milestones=milestones or [],
        )
        register_name = self._select_register(
            config=turn.config,
            user_message=turn.user_message,
            scenario=scenario,
            task_category=task_category,
            tools=turn.tools,
        )
        state = self._select_turn_plan_state(
            turn=turn,
            register_name=register_name,
            session_state=session_state,
            shared_norms=shared_norms,
        )
        plan = self._build_turn_plan(turn, state)
        plan.recent_user_context_cue = str(recent_user_context_cue or "").strip() or None
        return plan

    def _select_turn_plan_state(
        self,
        *,
        turn: _TurnPlanningContext,
        register_name: str,
        session_state: Any | None,
        shared_norms: list[dict[str, Any]] | None,
    ) -> _TurnPlanState:
        register = turn.config.registers.get(register_name) or Register()
        closeness_stage, closeness_guidance = self._select_closeness(
            config=turn.config,
            relationship=turn.relationship,
            milestones=turn.milestones,
        )
        session_carryover = self._normalize_session_carryover(
            session_state=session_state,
            register=register_name,
        )
        normalized_norms = self._normalize_shared_norms(shared_norms)
        active_shifts, shift_clamps = self._select_situational_shifts(
            config=turn.config,
            user_message=turn.user_message,
            register=register_name,
            tools=turn.tools,
        )
        quiet_hours = _built_in_quiet_hours(register=register_name, tools=turn.tools)
        if _SERIOUS_REQUEST.search(turn.user_message):
            quiet_hours.append(
                _quiet_hour_record(
                    "user_requested_seriousness",
                    {"persona_intensity_max": 1, "jokes": "none"},
                )
            )
        quiet_hours.extend(shift_clamps)
        persona_intensity = self._persona_intensity(
            register=register_name,
            active_shifts=active_shifts,
            quiet_hours=quiet_hours,
        )
        situation_strength = (
            "crisis"
            if register_name == "crisis"
            else ("strong" if active_shifts else "ordinary")
        )
        return _TurnPlanState(
            register_name=register_name,
            register=register,
            situation_strength=situation_strength,
            quiet_hours=quiet_hours,
            has_custom_serious_clamp=bool(shift_clamps),
            persona_intensity=persona_intensity,
            active_shifts=active_shifts,
            closeness_stage=closeness_stage,
            closeness_guidance=closeness_guidance,
            session_carryover=session_carryover,
            shared_norms=normalized_norms,
        )

    def _build_turn_plan(
        self,
        turn: _TurnPlanningContext,
        state: _TurnPlanState,
    ) -> PersonaTurnPlan:
        register_names, register_is_hard_clamp = self._select_register_candidates(
            config=turn.config,
            user_message=turn.user_message,
            fallback_register=state.register_name,
        )
        effective_carryover = self._resolve_effective_carryover(
            carryover=state.session_carryover,
            register_name=state.register_name,
            register_is_hard_clamp=register_is_hard_clamp,
            has_custom_serious_clamp=state.has_custom_serious_clamp,
            tools=turn.tools,
        )
        return PersonaTurnPlan(
            persona_name=turn.config.name,
            identity_core=asdict(turn.config.identity_core),
            idiolect=asdict(turn.config.idiolect),
            register=state.register_name,
            register_description=state.register.description,
            register_behavior=state.register.behavior,
            register_candidates=[
                PersonaRegisterCandidate(
                    register=name,
                    description=(turn.config.registers.get(name) or Register()).description,
                    behavior=(turn.config.registers.get(name) or Register()).behavior,
                    reason=(
                        "required safety or explicit seriousness clamp"
                        if register_is_hard_clamp
                        else "retrieved expression candidate"
                    ),
                )
                for name in register_names
            ],
            register_is_hard_clamp=register_is_hard_clamp,
            situation_strength=state.situation_strength,
            quiet_hours=state.quiet_hours,
            persona_intensity=state.persona_intensity,
            active_shifts=state.active_shifts,
            closeness_stage=state.closeness_stage,
            closeness_guidance=state.closeness_guidance,
            session_carryover=effective_carryover,
            shared_norms=state.shared_norms,
            baseline_examples=self._extract_baseline_examples(turn.config),
            selected_examples=self._select_examples(
                register=state.register,
                user_message=turn.user_message,
            ),
        )

    @staticmethod
    def _extract_baseline_examples(
        config: PersonalityConfig,
        *,
        limit: int = 7,
    ) -> list[str]:
        """Return stable voice-anchor examples from the persona's everyday chat register."""
        if limit <= 0:
            return []
        chat_register = config.registers.get("chat") or config.registers.get("casual")
        if chat_register is None or not chat_register.examples:
            return []
        anchors: list[str] = []
        for example in chat_register.examples:
            cue = re.match(r"\s*\[User:\s*(.*?)\]\s*\n", example, flags=re.DOTALL)
            if cue is None or not example[cue.end():].strip():
                continue
            anchors.append(example.strip())
            if len(anchors) >= limit:
                break
        return anchors

    def _select_register_candidates(
        self,
        *,
        config: PersonalityConfig,
        user_message: str,
        fallback_register: str,
    ) -> tuple[list[str], bool]:
        if _reports_incident(user_message):
            return [fallback_register], True
        if _SERIOUS_REQUEST.search(user_message):
            return [fallback_register], True

        candidates = [fallback_register]
        if self._contains_any(user_message, _EMOTIONAL_TERMS):
            candidates.extend(("emotional", "casual", "chat"))
        elif self._contains_any(user_message, _DOMAIN_TERMS):
            candidates.extend(("analysis", "task", "casual"))
        elif self._contains_any(user_message, _PLAY_TERMS):
            candidates.extend(("casual", "chat"))
        else:
            candidates.extend(("casual", "chat"))
        return self._available_registers(config, tuple(candidates), limit=3), False

    @staticmethod
    def _available_registers(
        config: PersonalityConfig,
        candidates: tuple[str, ...],
        *,
        limit: int,
    ) -> list[str]:
        selected: list[str] = []
        for candidate in candidates:
            if candidate in config.registers and candidate not in selected:
                selected.append(candidate)
            if len(selected) >= limit:
                break
        if not selected:
            selected.append(next(iter(config.registers), candidates[0]))
        return selected

    def _select_register(
        self,
        *,
        config: PersonalityConfig,
        user_message: str,
        scenario: str,
        task_category: str,
        tools: list[str],
    ) -> str:
        if _reports_incident(user_message):
            return self._first_available(config, ("crisis", "task", "analysis", "chat", "casual"))
        normalized_scenario = str(scenario or "").lower()
        normalized_task_category = str(task_category or "").lower()
        if normalized_scenario in {"analysis"} or "analysis" in normalized_task_category:
            return self._first_available(config, ("analysis", "task", "chat", "casual"))
        if (
            tools
            or normalized_scenario in {"task", "code", "debug"}
            or any(
                term in normalized_task_category for term in ("code", "debug", "execution", "task")
            )
        ):
            return self._first_available(config, ("task", "analysis", "chat", "casual"))
        if self._contains_any(user_message, _EMOTIONAL_TERMS):
            return self._first_available(config, ("emotional", "chat", "casual"))
        if _SERIOUS_REQUEST.search(user_message):
            return self._first_available(config, ("analysis", "task", "chat", "casual"))
        return self._first_available(config, ("casual", "chat", "task", "analysis"))

    def _select_situational_shifts(
        self,
        *,
        config: PersonalityConfig,
        user_message: str,
        register: str,
        tools: list[str],
    ) -> tuple[list[ActiveSituationalShift], list[dict[str, Any]]]:
        active_shifts: list[ActiveSituationalShift] = []
        shift_clamps: list[dict[str, Any]] = []
        for item in config.situational_shifts:
            when = str(item.when or "").strip()
            shift_text = str(item.shift or "").strip()
            if not when and not shift_text:
                continue
            reason = self._shift_match_reason(
                item=item,
                user_message=user_message,
                register=register,
            )
            if not reason:
                continue
            if item.serious_clamp:
                is_hard_crisis = register == "crisis" and self._contains_any(when, _SHIFT_CRISIS_HINTS)
                shift_clamps.append(
                    _quiet_hour_record(
                        when or "serious_clamp",
                        {"persona_intensity_max": 0 if is_hard_crisis else 1},
                        conditional=not is_hard_crisis,
                        shift=shift_text,
                    )
                )
                continue
            if tools and not self._shift_allowed_during_tools(when):
                continue
            if len(active_shifts) < 2:
                active_shifts.append(
                    ActiveSituationalShift(
                        when=when,
                        shift=shift_text,
                        serious_clamp=False,
                        reason=reason,
                    )
                )
        return active_shifts, shift_clamps

    def _shift_match_reason(
        self,
        *,
        item: SituationalShift,
        user_message: str,
        register: str,
    ) -> str:
        when = str(item.when or "").strip()
        if not when:
            return ""
        if self._contains_any(when, _SHIFT_CRISIS_HINTS) and _reports_incident(user_message):
            return "crisis signal in user turn"
        if self._contains_any(when, _SHIFT_PLAY_HINTS) and self._contains_any(
            user_message, _PLAY_TERMS
        ):
            return "playful or absurdity signal in user turn"
        if self._contains_any(when, _SHIFT_EMOTIONAL_HINTS) and self._contains_any(
            user_message, _EMOTIONAL_TERMS
        ):
            return "user emotional state is salient"
        if self._contains_any(when, _SHIFT_DOMAIN_HINTS) and (
            register in {"analysis", "task"} or self._contains_any(user_message, _DOMAIN_TERMS)
        ):
            return "domain or technical analysis signal"
        if self._contains_any(when, _SHIFT_VALUE_HINTS) and self._contains_any(
            user_message, _VALUE_TERMS
        ):
            return "user asks for judgment or stance"
        if self._condition_overlap(user_message, when):
            return "persona shift condition overlaps the user turn"
        return ""

    @classmethod
    def _shift_allowed_during_tools(cls, when: str) -> bool:
        return cls._contains_any(when, _SHIFT_CRISIS_HINTS) or cls._contains_any(
            when, _SHIFT_EMOTIONAL_HINTS
        )

    @staticmethod
    def _select_examples(*, register: Register, user_message: str, limit: int = 2) -> list[str]:
        """Select similar user cues, leaving unrelated examples out of the prompt."""
        message = re.sub(r"[^\w]+", "", user_message.casefold())
        if not message or limit <= 0:
            return []
        message_terms = set(_tokenize_for_overlap(user_message))
        scored: list[tuple[float, int, str]] = []
        for index, example in enumerate(register.examples):
            cue = re.match(r"\s*\[User:\s*(.*?)\]\s*\n", example, flags=re.DOTALL)
            if cue is None or not example[cue.end():].strip():
                continue
            user_cue = cue.group(1)
            if re.sub(r"[^\w]+", "", user_cue.casefold()) == message:
                score = 1.0
            else:
                cue_terms = set(_tokenize_for_overlap(user_cue))
                overlap = len(message_terms & cue_terms)
                if not overlap:
                    continue
                score = 2 * overlap / (len(message_terms) + len(cue_terms))
            if score >= 0.5:
                scored.append((-score, index, example))
        scored.sort()
        return [example for _, _, example in scored[:limit]]

    @staticmethod
    def _persona_intensity(
        *,
        register: str,
        active_shifts: list[ActiveSituationalShift],
        quiet_hours: list[dict[str, Any]],
    ) -> int:
        if register == "crisis":
            return 0
        intensity = 2 if active_shifts else 1
        for quiet_hour in quiet_hours:
            if quiet_hour.get("conditional"):
                continue
            clamps = quiet_hour.get("clamps") or {}
            max_intensity = clamps.get("persona_intensity_max")
            if isinstance(max_intensity, int):
                intensity = min(intensity, max_intensity)
        return max(0, min(3, intensity))

    @staticmethod
    def _select_closeness(
        *,
        config: PersonalityConfig,
        relationship: dict[str, Any],
        milestones: list[dict[str, Any]],
    ) -> tuple[str, str]:
        growth = config.closeness_growth
        has_turning_point = bool((growth.turning_point or "").strip())
        stage, _, _ = resolve_closeness_stage(
            relationship,
            milestones,
            has_turning_point=has_turning_point,
        )
        if stage == "close":
            guidance = (growth.close or growth.familiar or "").strip()
            return stage, guidance
        if stage == "familiar":
            return stage, (growth.familiar or "").strip()
        return "initial", ""

    @staticmethod
    def _normalize_session_carryover(
        *,
        session_state: Any | None,
        register: str,
    ) -> dict[str, Any] | None:
        if session_state is None or register == "crisis":
            return None
        state = (
            asdict(session_state)
            if is_dataclass(session_state)
            else dict(session_state)
            if isinstance(session_state, dict)
            else {}
        )
        tag = str(state.get("state_tag") or "").strip().lower()
        reason = " ".join(str(state.get("reason") or "").split()).strip()
        try:
            ttl = int(state.get("ttl_turns", 0))
        except (TypeError, ValueError):
            ttl = 0
        if tag not in SESSION_STATE_TAGS or not reason or ttl <= 0:
            return None
        return {
            "state_tag": tag,
            "reason": reason,
            "ttl_turns": ttl,
        }

    @staticmethod
    def _resolve_effective_carryover(
        *,
        carryover: dict[str, Any] | None,
        register_name: str,
        register_is_hard_clamp: bool,
        has_custom_serious_clamp: bool,
        tools: list[str],
    ) -> dict[str, Any] | None:
        if carryover is None:
            return None
        if register_is_hard_clamp or has_custom_serious_clamp or register_name == "crisis":
            return None
        tag = str(carryover.get("state_tag") or "").strip().lower()
        if tools or register_name in {"task", "analysis"}:
            if tag == "focused":
                return {"state_tag": tag, "ttl_turns": carryover["ttl_turns"]}
            return None
        if tag == "playful" and register_name == "emotional":
            return None
        return carryover

    @staticmethod
    def _normalize_shared_norms(
        shared_norms: list[dict[str, Any]] | None,
        *,
        limit: int = 5,
    ) -> list[dict[str, str]]:
        if not shared_norms or limit <= 0:
            return []
        normalized: list[dict[str, str]] = []
        for item in shared_norms:
            raw = (
                asdict(item)
                if is_dataclass(item)
                else item
                if isinstance(item, dict)
                else None
            )
            if not raw:
                continue
            content = " ".join(str(raw.get("content") or "").split()).strip()
            if not content:
                continue
            category = str(raw.get("category") or "style").strip().lower() or "style"
            normalized.append({"category": category, "content": content})
            if len(normalized) >= limit:
                break
        return normalized

    @staticmethod
    def _first_available(config: PersonalityConfig, candidates: tuple[str, ...]) -> str:
        for candidate in candidates:
            if candidate in config.registers:
                return candidate
        if config.registers:
            return next(iter(config.registers.keys()))
        return candidates[0]

    @staticmethod
    def _contains_any(text: str, terms: tuple[str, ...]) -> bool:
        normalized = text.lower()
        return any(term.lower() in normalized for term in terms)

    @staticmethod
    def _condition_overlap(user_message: str, condition: str) -> bool:
        compact_condition = _compact_condition_text(condition)
        compact_message = _compact_condition_text(user_message)
        if not compact_condition or not compact_message:
            return False
        if _matches_direct_condition(user_message, compact_message, compact_condition):
            return True
        message_terms = set(_tokenize_for_overlap(user_message))
        condition_terms = set(_tokenize_for_overlap(condition))
        if not message_terms or not condition_terms:
            return False
        if len(condition_terms) == 1:
            return bool(message_terms & condition_terms)
        return len(message_terms & condition_terms) >= 2


def _compact_condition_text(text: str) -> str:
    return re.sub(r"[\s，。！？!?,.、;；:：\"'“”‘’()（）\[\]【】]+", "", str(text or "").casefold())


def _matches_direct_condition(
    raw_message: str,
    compact_message: str,
    compact_condition: str,
) -> bool:
    if re.fullmatch(r"[a-z0-9_]+", compact_condition):
        if len(compact_condition) < 3:
            return False
        return bool(re.search(rf"\b{re.escape(compact_condition)}\b", str(raw_message or "").casefold()))
    cjk_chars = re.findall(r"[\u4e00-\u9fff]", compact_condition)
    if len(cjk_chars) >= 2 or len(compact_condition) >= 3:
        return compact_condition in compact_message
    return False


def _tokenize_for_overlap(text: str) -> list[str]:
    normalized = str(text or "").lower()
    latin_terms = re.findall(r"[a-z0-9_]{3,}", normalized)
    cjk_chunks = re.findall(r"[\u4e00-\u9fff]{2,}", normalized)
    cjk_terms: list[str] = []
    for chunk in cjk_chunks:
        cjk_terms.append(chunk)
        for width in (2, 3, 4):
            cjk_terms.extend(
                chunk[index : index + width] for index in range(0, max(len(chunk) - width + 1, 0))
            )
    return [*latin_terms, *cjk_terms]


__all__ = [
    "ActiveSituationalShift",
    "PersonaRegisterCandidate",
    "PersonaTurnPlan",
    "PersonaTurnPlanner",
    "resolve_closeness_stage",
]
