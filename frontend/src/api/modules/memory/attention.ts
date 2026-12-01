import type { ContextUsageData } from '../messages';

// L0 Working Memory Types
export interface L0Session {
  session_id: string;
  short_session_id?: string;
  display_title?: string;
  display_subtitle?: string | null;
  user_id?: string;
  workspace_path?: string | null;
  message_count?: number | null;
  last_message_preview?: string | null;
  last_user_message_preview?: string | null;
  title_overridden?: boolean | null;
  history_version?: number | null;
  status: string;
  started_at: number;
  last_active_at: number;
  attention_count: number;
  active_attention_count?: number;
  background_attention_count?: number;
}

export interface L0Stats {
  active_sessions: number;
  total_attention_items: number;
  active_attention_items?: number;
  background_attention_items?: number;
  resolved_attention_items?: number;
  superseded_attention_items?: number;
  db_path?: string;
}

export type L0AttentionKind =
  | 'focus'
  | 'situation'
  | 'open_loop'
  | 'active_object'
  | 'constraint'
  | 'consensus';

export type L0AttentionStatus =
  | 'active'
  | 'background'
  | 'resolved'
  | 'superseded';

export type L0AttentionEvidenceMode = 'direct' | 'inferred';

export interface L0AttentionItem {
  item_id: string;
  kind: L0AttentionKind;
  summary: string;
  status: L0AttentionStatus;
  salience: number;
  confidence: number;
  evidence_mode: L0AttentionEvidenceMode;
  source_turn_ids: string[];
  source_event_ids: string[];
  entity_id: string | null;
  task_id: string | null;
  first_seen_at: number;
  last_reinforced_at: number;
  expires_at: number | null;
  supersedes_item_id: string | null;
  metadata: Record<string, unknown>;
}

export interface L0Workbench {
  session: Record<string, unknown> | null;
  attention_items: L0AttentionItem[];
  context_usage?: ContextUsageData | null;
}

export const getL0SessionPrimaryLabel = (session: Pick<L0Session, 'display_title' | 'short_session_id' | 'session_id'>): string =>
  String(session.display_title || session.short_session_id || session.session_id || '').trim();

export const getL0SessionSecondaryLabel = (
  session: Pick<L0Session, 'display_subtitle' | 'session_id' | 'short_session_id'>
): string | null => {
  const subtitle = String(session.display_subtitle || '').trim();
  if (subtitle) {
    return subtitle;
  }
  const shortId = String(session.short_session_id || '').trim();
  const sessionId = String(session.session_id || '').trim();
  if (sessionId && shortId && sessionId !== shortId) {
    return sessionId;
  }
  return null;
};
