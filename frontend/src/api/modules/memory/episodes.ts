export interface L2Episode {
  episode_id: string;
  episode_type?: string;
  status?: string;
  time_start?: number;
  time_end?: number;
  label?: string | null;
  summary?: string | null;
  dominant_mode?: string | null;
  source_event_count?: number;
  confidence?: number | null;
  parent_episode_id?: string | null;
  slice_narrative?: string | null;
  slice_sensory_detail?: string | null;
  magi_standout?: boolean | null;
  standout_score?: number | null;
  standout_reason?: string | null;
  representative_asset_ref?: string | null;
  user_label?: string | null;
  user_note?: string | null;
  user_pinned?: boolean;
  primary_entity_ids?: string[] | null;
  primary_entities?: L2EpisodeEntityPreview[] | null;
  primary_place_ids?: string[] | null;
  primary_topic_keys?: string[] | null;
  continuity_signals?: string[] | null;
  formation_method?: string | null;
  created_at?: number | null;
  updated_at?: number | null;
}

export interface L2EpisodeEntityPreview {
  id: string;
  name: string;
  type?: string | null;
}

export interface L2EpisodeSummary {
  summary_id: string;
  content: string;
  label: string;
  updated_at: number | null;
  is_fallback: boolean;
}

export interface L2EpisodeWithSummary extends L2Episode {
  episode_summary?: L2EpisodeSummary | null;
  display_title?: string;
  display_description?: string;
  display_source?: 'user_override' | 'generated' | 'fallback' | string;
}

export interface L2EpisodeEvent {
  episode_id: string;
  event_id: string;
  membership_role: string;
  membership_confidence: number;
  added_at: number | null;
}

export interface L2EpisodeEventPreview extends L2EpisodeEvent {
  timestamp?: number | null;
  event_type?: string | null;
  source?: string | null;
  content_preview?: string | null;
  candidate_score?: number;
  candidate_reasons?: string[];
}

export interface L2EpisodeInference {
  assertion_id: string;
  entity_id: string;
  entity_type: string;
  trait_family?: string | null;
  trait_name: string;
  trait_value: string;
  confidence_score: number;
  natural_summary: string;
  validation_state?: string | null;
  user_feedback: 'confirmed' | 'rejected' | string | null;
  evidence_events: string[];
}

export interface L2EpisodeDetail extends L2Episode {
  events: L2EpisodeEvent[];
  inferred: L2EpisodeInference[];
}

export interface L2EpisodeReviewDetail extends Omit<L2EpisodeDetail, 'events'> {
  episode_summary?: L2EpisodeSummary | null;
  display_title?: string;
  display_description?: string;
  display_source?: 'user_override' | 'generated' | 'fallback' | string;
  events: L2EpisodeEventPreview[];
}

export interface EpisodeReconsolidateResult {
  promoted: number;
  standouts: number;
  merged: number;
  invalidated: number;
  summaries_generated: number;
  summary_errors: string[];
}

export interface EpisodeAnnotationPayload {
  user_label?: string;
  user_note?: string;
  user_pinned?: boolean;
}
