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

export interface L2Experience {
  experience_id: string;
  annotation_revision: string;
  status?: string;
  title?: string | null;
  experience_type?: string | null;
  intent?: string | null;
  outcome?: string | null;
  magi_interpretation?: string | null;
  time_start?: number | null;
  time_end?: number | null;
  narrative_score?: number | null;
  primary_entity_ids?: string[] | null;
  primary_entities?: L2EpisodeEntityPreview[] | null;
  primary_place_ids?: string[] | null;
  primary_topic_keys?: string[] | null;
  source_episode_count?: number;
  source_event_count?: number;
  parent_experience_id?: string | null;
  merged_into_experience_id?: string | null;
  user_label?: string | null;
  user_note?: string | null;
  user_cover_asset_ref?: string | null;
  user_pinned?: boolean;
  created_at?: number | null;
  updated_at?: number | null;
  last_recomputed_at?: number | null;
  chapters?: ExperienceDraftChapter[] | null;
}

export interface L2ExperienceWithReview extends L2Experience {
  experience_review?: L2EpisodeSummary | null;
  display_title?: string;
  display_description?: string;
  display_source?: 'user_override' | 'generated' | 'fallback' | string;
}

export interface L2ExperienceSeed {
  seed_id: string;
  seed_type?: 'manual' | 'project' | 'repeated_goal' | string;
  status?: 'candidate' | 'accepted' | 'rejected' | 'promoted' | 'stale' | string;
  title?: string | null;
  description?: string | null;
  anchor_entity_ids?: string[] | null;
  anchor_place_ids?: string[] | null;
  anchor_topic_keys?: string[] | null;
  time_start?: number | null;
  time_end?: number | null;
  confidence?: number | null;
  evidence_count?: number;
  display_title?: string;
  display_description?: string;
  display_tags?: string[];
  promoted_experience_id?: string | null;
  created_at?: number | null;
  updated_at?: number | null;
  last_evaluated_at?: number | null;
}

export interface ExperienceSeedPromotionResponse {
  seed_id: string;
  seed?: L2ExperienceSeed | null;
  promoted_experience_id?: string | null;
  experience?: L2ExperienceReviewDetail | null;
}

export interface ExperienceSeedCreatePayload {
  episode_ids?: string[];
  event_ids?: string[];
  title_hint?: string | null;
  promote_now?: boolean;
}

export interface ExperienceDraftEvidence {
  ref_type: 'episode' | 'event' | string;
  ref_id: string;
  title: string;
  summary: string;
  time_start?: number | null;
  time_end?: number | null;
  event_count?: number;
  reason?: string | null;
  restore_chapter?: {
    chapter_id: string;
    chapter_order: number;
    episode_ids: string[];
    event_ids: string[];
    event_count?: number;
  } | null;
}

export interface ExperienceDraftChapter {
  chapter_id: string;
  draft_order?: number;
  title: string;
  summary: string;
  time_start?: number | null;
  time_end?: number | null;
  episode_ids: string[];
  event_ids: string[];
  event_count?: number;
}

export interface ExperienceDraft {
  draft_id: string;
  status: 'editing' | 'completed' | 'discarded' | string;
  query_text: string;
  title: string;
  one_sentence_review: string;
  time_start: number;
  time_end: number;
  chapters: ExperienceDraftChapter[];
  possible_evidence: ExperienceDraftEvidence[];
  excluded_evidence: ExperienceDraftEvidence[];
  user_cover_asset_ref?: string | null;
  created_experience_id?: string | null;
  created_at: number;
  updated_at: number;
}

export interface ExperienceDraftChoice {
  choice_id: string;
  time_start: number;
  time_end: number;
  event_count: number;
  preview: string;
}

export interface ExperienceDraftOrganizeResponse {
  status: 'draft' | 'ambiguous' | 'insufficient';
  draft?: ExperienceDraft | null;
  choices: ExperienceDraftChoice[];
  message?: string | null;
}

export interface ExperienceDraftUpdatePayload {
  expected_updated_at: number;
  title?: string;
  one_sentence_review?: string;
  time_start?: number;
  time_end?: number;
  chapters?: ExperienceDraftChapter[];
  possible_evidence?: ExperienceDraftEvidence[];
  excluded_evidence?: ExperienceDraftEvidence[];
}

export interface L2ExperienceSourceEpisode extends L2EpisodeWithSummary {
  membership_role?: string | null;
  membership_confidence?: number | null;
  membership_added_at?: number | null;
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

export interface L2ExperienceReviewDetail extends L2ExperienceWithReview {
  source_episodes: L2ExperienceSourceEpisode[];
  events: L2EpisodeEventPreview[];
  key_events?: L2EpisodeEventPreview[];
}

export interface EpisodeReconsolidateResult {
  promoted: number;
  standouts: number;
  merged: number;
  invalidated: number;
  summaries_generated: number;
  summary_errors: string[];
  experience_candidates?: number;
  experiences_promoted?: number;
  experience_duplicates?: number;
  experience_rejected?: number;
  experience_summaries_generated?: number;
  experience_summary_errors?: string[];
}

export interface EpisodeAnnotationPayload {
  user_label?: string;
  user_note?: string;
  user_pinned?: boolean;
}

export type ExperienceAnnotationPayload = EpisodeAnnotationPayload & { expected_revision: string };
