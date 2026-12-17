// L2 Cognition Types
export interface L2Relation {
  triple_id: string;
  subject_id: string;
  subject_type: string;
  subject_name?: string | null;
  predicate: string;
  object_id: string;
  object_type: string;
  object_name?: string | null;
  confidence: number;
  evidence_event_ids: string[];
  observation_count: number;
  status: string;
  first_observed_at?: number;
  last_observed_at?: number;
  updated_at?: number;
  fact_kind?: string;
  scope?: Record<string, unknown> | null;
}

export interface L2AssertionConflictContext {
  kind?: 'superseded_by_assertion' | string;
  previous_assertion_id?: string | null;
  previous_value?: string | null;
  current_assertion_id?: string | null;
  current_value?: string | null;
  previous_display_text?: string | null;
  current_display_text?: string | null;
}

export interface L2FactDisplay {
  display_text: string;
  display_status: 'complete' | 'partial' | 'unavailable';
  entity_name?: string | null;
  target_entity_name?: string | null;
  natural_summary?: string | null;
  value_options?: string[] | null;
}

export interface L2Assertion extends L2FactDisplay {
  private?: boolean;
  assertion_id: string;
  entity_id: string;
  entity_type: string;
  trait_family?: string | null;
  trait_name: string;
  trait_value: string;
  target_entity_id?: string | null;
  target_entity_type?: string | null;
  temporal_scope?: string | null;
  trait_value_i18n?: 'literal' | 'controlled' | string | null;
  assertion_family_snapshot_bucket?: string | null;
  assertion_family_description?: string | null;
  confidence_score: number;
  evidence_events: string[];
  validation_state: string;
  volatility_index: number;
  source_domain: string;
  inference_depth: string;
  first_inferred_at: number;
  last_validated_at: number;
  user_feedback: string | null;
  user_feedback_at: number | null;
  created_at?: number | null;
  updated_at?: number | null;
  valid_from?: number | null;
  valid_to?: number | null;
  scope?: Record<string, unknown> | null;
  semantic_lineage_key?: string;
  target_window?: Record<string, unknown> | null;
  status?: string | null;
  superseded_by?: string | null;
  superseded_at?: number | null;
  conflict_context?: L2AssertionConflictContext | null;
}

export type L2PendingReviewKind =
  | 'goal_currentness'
  | 'assertion_currentness'
  | 'materialization'
  | 'conflict';

export interface L2PendingReviewProposal extends L2FactDisplay {
  trait_value?: string;
  target_entity_id?: string | null;
  target_entity_type?: string | null;
  temporal_scope?: string | null;
  evidence_events?: string[];
  trait_family?: string;
  trait_name?: string;
  target_window?: Record<string, unknown> | null;
  [key: string]: unknown;
}

export interface L2PendingReview {
  review_id: string;
  subject_id: string;
  kind: L2PendingReviewKind;
  slot_key: string;
  value_fingerprint: string;
  semantic_lineage_key: string;
  claim_ids: string[];
  reason_code: string;
  proposed: L2PendingReviewProposal;
  route_contract_version: number;
  evidence_rule_version: number;
  source_generation: number;
  status: 'pending' | 'confirmed' | 'rejected' | 'closed';
  version: number;
  created_at: number;
  updated_at: number;
  resolved_at?: number | null;
  close_reason?: string | null;
}

export type L2PendingReviewAction = 'confirm' | 'reject' | 'confirm_with_edit';

export interface L2PendingReviewResolution {
  review_id: string;
  status: 'confirmed' | 'rejected';
  version: number;
  assertion_id: string | null;
}

export type MemoryCorrectionTargetKind = 'assertion' | 'edge';
export type MemoryCorrectionKind = 'record_error' | 'situation_changed' | 'scope_refinement';
export type MemoryCorrectionState = 'active' | 'reverted';
export type MemoryCorrectionResolutionReason = 'identity_merge_noop';
export type MemoryCorrectionDerivationState = 'pending' | 'running' | 'completed' | 'failed';
export type MemoryCorrectionContextDimension = 'project' | 'activity' | 'place' | 'person' | 'time';
export type MemoryCorrectionWritableContextDimension = 'project';

export interface MemoryCorrectionContextCondition<
  Dimension extends MemoryCorrectionContextDimension = MemoryCorrectionContextDimension,
> {
  dimension: Dimension;
  context_id: string;
}

export interface MemoryCorrectionScope<
  Dimension extends MemoryCorrectionContextDimension = MemoryCorrectionContextDimension,
> {
  all_of: MemoryCorrectionContextCondition<Dimension>[];
}

export interface MemoryCorrectionTarget {
  kind: MemoryCorrectionTargetKind;
  id: string;
}

export interface MemoryCorrectionRequest {
  request_id: string;
  target: MemoryCorrectionTarget;
  correction_kind: MemoryCorrectionKind;
  replacement?: Record<string, unknown> | null;
  reason?: string | null;
  effective_at?: number | null;
  scope?: MemoryCorrectionScope<MemoryCorrectionWritableContextDimension> | null;
  source_event_id?: string | null;
  expected_updated_at?: number | null;
}

export interface MemoryCorrectionClaimValue extends Partial<L2FactDisplay> {
  trait_name?: string | null;
  value?: unknown;
  trait_value?: unknown;
  subject_id?: string | null;
  subject_type?: string | null;
  predicate?: string | null;
  object_id?: string | null;
  object_type?: string | null;
  fact_kind?: string | null;
  status?: string | null;
  validation_state?: string | null;
  scope?: MemoryCorrectionScope | null;
}

export interface MemoryCorrectionRecord {
  correction_id: string;
  correction_kind: MemoryCorrectionKind;
  before?: MemoryCorrectionClaimValue | null;
  created_at: number;
  state: MemoryCorrectionState;
  reason?: string | null;
  replacement?: MemoryCorrectionClaimValue | null;
  effective_at?: number | null;
  scope?: MemoryCorrectionScope | null;
  transition_applied_at?: number | null;
  transition_cancelled_at?: number | null;
  target_forgotten?: boolean;
  forget_affected?: boolean;
  content_redacted?: boolean;
  revert_blocked_reason?: 'identity_merge' | 'lineage_collision' | null;
  resolution_reason?: MemoryCorrectionResolutionReason | null;
  can_revert?: boolean;
}

export interface MemoryCorrectionVersion extends Partial<L2FactDisplay> {
  trait_name?: string | null;
  trait_value?: unknown;
  subject_id?: string | null;
  subject_type?: string | null;
  predicate?: string | null;
  object_id?: string | null;
  object_type?: string | null;
  status?: string | null;
  validation_state?: string | null;
  valid_from?: number | null;
  valid_to?: number | null;
  first_inferred_at?: number | null;
  first_observed_at?: number | null;
  created_at?: number | null;
  scope?: MemoryCorrectionScope | null;
}

export interface MemoryCorrectionCommandResponse {
  correction: MemoryCorrectionRecord;
  current_claim?: MemoryCorrectionClaimValue | null;
  subject_revision?: number | null;
  derivation_state: MemoryCorrectionDerivationState;
  created: boolean;
}

export interface MemoryCorrectionHistoryResponse {
  target: MemoryCorrectionTarget;
  versions: MemoryCorrectionVersion[];
  corrections: MemoryCorrectionRecord[];
  context_labels: Record<string, string>;
}

export interface MemoryCorrectionContextOption {
  context_id: string;
  dimension: 'project';
  label: string;
}

export interface MemoryCorrectionContextOptionsResponse {
  items: MemoryCorrectionContextOption[];
}

export interface L2Entity {
  entity_id: string;
  canonical_name: string;
  entity_type: string;
  created_at?: number | null;
  updated_at?: number | null;
  aliases: string[];
}

export interface L2Mention {
  mention_id: number;
  mention_text: string;
  normalized_surface?: string;
  entity_type?: string;
  evidence_event_ids?: string[];
  evidence_text?: string | null;
  resolved_entity_id?: string | null;
  confidence?: number | null;
}

export interface L2Snapshot {
  snapshot_id: string;
  entity_id: string;
  entity_type: string;
  core_traits: Record<string, unknown>;
  preferences: Record<string, unknown>;
  relationship_topology?: Record<string, unknown>;
  current_context?: Record<string, unknown>;
  current_stress_level?: number;
  current_mood?: string | null;
  current_engagement?: number;
  interaction_count?: number;
  last_interaction_at?: number | null;
  last_updated_at?: number;
  emerging_signals?: Array<Record<string, unknown>>;
}
