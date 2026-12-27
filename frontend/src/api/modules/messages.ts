import { type LifecycleWire, parseConfirmed } from '../lifecycle-contract';
import { type ClientWire, parseTurnSnapshot, parseSendConfirmation } from '../client-contract';
import { validateClearHistoryResponse, validateDeleteMessageResponse, validateDeleteSessionResponse } from '../generated/lifecycle-validators';
import { parseChatSession, parseConversationHistory, parseSessionList } from '../event-contract';
/**
 * Messages API.
 */
import { api, unwrapGatewayPayload } from '../client';
import { DEFAULT_USER_ID } from '@/constants';
import type { RecordSelection } from '@/domain/chat/record-selection';
import type { ReplyFeedbackScope } from '@/domain/chat/reply-feedback';
import type { RecallFeedbackRequest } from '@/domain/chat/recall-feedback';
import { captureClientEnvironment, type ClientEnvironment } from '../client-environment';
import type { EndpointRef } from './channelEndpoints';

export interface ChatAttachment {
  attachment_id: string;
  kind: string;
  original_name: string;
  mime_type?: string;
  size_bytes?: number;
  storage_path?: string;
  sha256?: string;
  parse_status?: string;
  derived_text_excerpt?: string;
  derived_text_path?: string;
  [key: string]: unknown;
}

export interface OnboardingPrecondition {
  revision: string;
  persona_id: string;
}

export interface UserMessageRequest {
  delivery_targets?: EndpointRef[];
  record_selection?: RecordSelection;
  personal_task_id?: string;
  message: string;
  user_id?: string;
  session_id: string;
  attachments?: ChatAttachment[];
  reply_to_message_id?: string | null;
  workspace_path?: string | null;
  client_turn_id?: string;
  recall_feedback?: RecallFeedbackRequest;
  reply_feedback_scope?: ReplyFeedbackScope;
  interaction_kind?: 'first_context_story';
  onboarding_precondition?: OnboardingPrecondition;
  first_context?: {
    question_id: string;
    question_text: string;
  };
  reasoning_preference?: 'auto' | 'fast' | 'deep';
  run_disposition?: 'message' | 'replace';
  skill_invocation?: {
    name: string;
    arguments: string[];
  };
  metadata?: Record<string, unknown>;
}

interface UserMessageTransportRequest extends UserMessageRequest {
  client_environment: ClientEnvironment;
}

export interface ChatReplyPreview {
  message_id: string;
  role: 'user' | 'assistant';
  message_kind?: string | null;
  content_excerpt: string;
}

export interface ChatMessageLabel {
  kind: string;
  text: string;
  applied_by: string;
  source: string;
  created_at_ms: number;
}

export interface ChatRunState {
  state: string;
  run_id?: string | null;
  run_revision?: number;
  run_disposition?: string | null;
  can_cancel?: boolean;
  can_detach?: boolean;
  error_text?: string | null;
  completed_at_ms?: number | null;
}

// Backend response data shape
export interface MessageData {
  message_id?: string | null;
  user_id: string;
  session_id?: string;
  turn_id?: string | null;
  handled_as?: string | null;
  ask_request_id?: string | null;
  message_length: number;
  attachment_count?: number;
  timestamp: number;
}

export interface ChatHistoryMessage {
  message_id?: string | null;
  message_kind?: string | null;
  persona_id?: string | null;
  role: 'user' | 'assistant';
  content: string;
  timestamp: number;
  turn_id?: string | null;
  kind?: 'user' | 'assistant' | 'status' | null;
  trace_display_mode?: string | null;
  allow_trace_collapse?: boolean;
  trace_summary?: Record<string, unknown> | null;
  trace_available?: boolean;
  run_state?: ChatRunState | null;
  attachments?: ChatAttachment[];
  reply_to?: ChatReplyPreview | null;
  label?: ChatMessageLabel | null;
  payload?: Record<string, unknown> | null;
}

export interface ChatPageMetadata {
  revision: string;
  not_modified: boolean;
  has_more: boolean;
  next_before: string | null;
}

export interface ChatPageQuery {
  limit?: number;
  before?: string;
  known_revision?: string;
  turn_id?: string;
}

export interface ConversationHistory extends ChatPageMetadata {
  user_id: string;
  session_id?: string;
  messages: ChatHistoryMessage[];
  count: number;
  history_version?: number;
  context_usage?: ContextUsageData | null;
}

export interface ContextUsageData {
  turn_id: string;
  used_tokens: number;
  window_size: number;
  input_capacity: number;
  threshold: number;
  measurement: 'actual' | 'estimated';
  model_provider?: string | null;
  model_id?: string | null;
  updated_at_ms: number;
}

export interface ChatSessionListItem {
  session_id: string;
  title: string;
  last_message_preview: string;
  last_user_message_preview?: string;
  title_overridden?: boolean;
  last_timestamp: number;
  message_count: number;
  workspace_path?: string | null;
  history_version?: number;
}

export interface SessionListResponse extends ChatPageMetadata {
  user_id: string;
  sessions: ChatSessionListItem[];
  count: number;
}

export interface CancelRunData {
  user_id: string;
  session_id: string;
  run_id?: string;
  revision?: number;
  status?: string;
  cancel_reason?: string | null;
  cancel_requested_by?: string | null;
  cancel_anchor_turn_id?: string | null;
}

export interface DetachRunData {
  user_id: string;
  session_id: string;
  run_id?: string;
  revision?: number;
  status?: string;
  detach_reason?: string | null;
  detach_requested_by?: string | null;
  detach_anchor_turn_id?: string | null;
}

export interface ExecutionPlanStepSummary {
  subtask_id?: string | null;
  label: string;
  status: string;
}

export interface ExecutionPlanSummary {
  planner?: string | null;
  parallel_mode: string;
  total_steps: number;
  remaining_steps: number;
  steps: ExecutionPlanStepSummary[];
}

export interface ExecutionTraceSummary {
  turn_id: string;
  mode: string;
  status: string;
  headline: string;
  active_steps: number;
  completed_steps: number;
  failed_steps: number;
  duration_seconds: number;
  trace_available: boolean;
  plan_summary?: ExecutionPlanSummary | null;
  continued_from_turn_id?: string | null;
  continued_from_trace_id?: string | null;
  superseded_by_turn_id?: string | null;
  supersession_reason?: string | null;
  total_input_tokens?: number;
  total_output_tokens?: number;
  total_reasoning_tokens?: number;
  runtime_metrics?: RuntimeMetricsSummary;
}

export interface RuntimeMetricsSummary {
  runtime_latency_ms?: number;
  first_action_latency_ms?: number | null;
  model_calls?: number;
  model_calls_without_usage?: number;
  tool_calls?: number;
  tool_failures?: number;
  tool_recovery_expansions?: number;
  validation_attempts?: number;
  validation_failures?: number;
  repair_iterations?: number;
  reasoning_escalations?: number;
  child_fanout?: number;
  child_cancellations?: number;
  completion_gate_checks?: number;
  completion_gate_rejections?: number;
}

export interface ExecutionTraceNode {
  id: string;
  kind: string;
  label: string;
  status: string;
  started_at?: number | null;
  ended_at?: number | null;
  result_preview?: string;
  error?: string | null;
  metadata?: Record<string, unknown>;
  children: ExecutionTraceNode[];
}

export interface ExecutionTraceContextSection {
  title: string;
  preview: string;
  char_count: number;
}

export interface ExecutionTraceContextSent {
  provider: string;
  model: string;
  is_local_provider: boolean;
  redacted: boolean;
  excluded_local_only_count: number;
  recent_life_brief_items: string[];
  recalled_memory_items: string[];
  system_prompt_sections: ExecutionTraceContextSection[];
  working_context_sections: ExecutionTraceContextSection[];
  message_count: number;
  captured_at?: number | null;
}

export interface ExecutionTraceSnapshot {
  turn_id: string;
  user_id: string;
  session_id: string;
  status: string;
  mode: string;
  started_at?: number | null;
  ended_at?: number | null;
  continued_from_turn_id?: string | null;
  continued_from_trace_id?: string | null;
  superseded_by_turn_id?: string | null;
  supersession_reason?: string | null;
  summary: ExecutionTraceSummary;
  root: ExecutionTraceNode;
  context_sent?: ExecutionTraceContextSent | null;
}

type ClearHistoryResponse = LifecycleWire<'ClearHistoryResponse'>;
type CreateSessionResponse = {
  success: boolean;
  user_id: string;
  session_id: string | null;
  workspace_path?: string | null;
};
type RenameSessionResponse = { success: boolean; user_id: string; session: { session_id: string; title: string } };
type UpdateSessionWorkspaceResponse = { success: boolean; user_id: string; session: ChatSessionListItem };
type RecentWorkspacesResponse = { paths: string[] };
type DeleteMessageResponse = LifecycleWire<'DeleteMessageResponse'>;
type DeleteSessionResponse = LifecycleWire<'DeleteSessionResponse'>;
type TraceResponse = {
  success: boolean;
  user_id: string;
  session_id: string;
  turn_id: string;
  trace: ExecutionTraceSnapshot | null;
};

export const messagesApi = {
  getTurnSnapshot: async (sessionId: string, turnId: string): Promise<ClientWire<'TurnSnapshot'>> => {
    const response = await api.get<unknown>(`/messages/session/${encodeURIComponent(sessionId)}/turn/${encodeURIComponent(turnId)}`);
    return parseTurnSnapshot(response, sessionId, turnId);
  },

  confirmSend: async (request: ClientWire<'SendConfirmationRequest'>): Promise<ClientWire<'SendConfirmation'>> => {
    const response = await api.post<unknown>('/messages/confirmation', request);
    return parseSendConfirmation(response, request);
  },
  /** Send user message */
  sendMessage: async (request: UserMessageRequest): Promise<{ success: boolean; message: string; data?: MessageData }> => {
    const payload: UserMessageTransportRequest = {
      ...request,
      client_environment: captureClientEnvironment(),
    };
    const response = await api.post<MessageData>('/messages/send', payload);
    return response;
  },

  /** Get conversation history */
  getHistory: async (userId: string = DEFAULT_USER_ID, sessionId: string, page: ChatPageQuery = {}): Promise<ConversationHistory> => {
    const response = await api.get<unknown>('/messages/history', {
      params: { user_id: userId, session_id: sessionId, ...page },
    });
    return parseConversationHistory(response);
  },

  /** Clear conversation history */
  clearHistory: async (
    userId: string = DEFAULT_USER_ID,
    sessionId: string
  ): Promise<ClearHistoryResponse> => {
    const response = await api.post<unknown>('/messages/history/clear', null, {
      params: { user_id: userId, session_id: sessionId },
    });
    return parseConfirmed(response, validateClearHistoryResponse, { user_id: userId, session_id: sessionId });
  },

  getSession: async (userId: string, sessionId: string): Promise<ChatSessionListItem> => {
    const response = await api.get<unknown>(`/messages/session/${encodeURIComponent(sessionId)}`, {
      params: { user_id: userId },
    });
    const session = parseChatSession(response);
    if (session.session_id !== sessionId) throw new Error('Session response identity mismatch');
    return session;
  },

  createNewSession: async (
    userId: string = DEFAULT_USER_ID,
    idempotencyKey?: string,
  ): Promise<CreateSessionResponse> => {
    const response = await api.post<CreateSessionResponse>('/messages/session/new', null, {
      params: {
        user_id: userId,
        idempotency_key: idempotencyKey,
      },
    });
    return unwrapGatewayPayload(response);
  },

  renameSession: async (
    userId: string = DEFAULT_USER_ID,
    sessionId: string,
    title: string
  ): Promise<RenameSessionResponse> => {
    const response = await api.patch<RenameSessionResponse>(
      `/messages/session/${encodeURIComponent(sessionId)}`,
      {
        user_id: userId,
        title,
      }
    );
    return unwrapGatewayPayload(response);
  },

  updateSessionWorkspace: async (
    userId: string = DEFAULT_USER_ID,
    sessionId: string,
    workspacePath: string | null,
  ): Promise<UpdateSessionWorkspaceResponse> => {
    const response = await api.patch<UpdateSessionWorkspaceResponse>(
      `/messages/session/${encodeURIComponent(sessionId)}/workspace`,
      {
        user_id: userId,
        workspace_path: workspacePath,
      }
    );
    return unwrapGatewayPayload(response);
  },

  getRecentWorkspaces: async (): Promise<RecentWorkspacesResponse> => {
    const response = await api.get<RecentWorkspacesResponse>('/messages/workspaces/recent');
    return unwrapGatewayPayload(response);
  },

  rememberWorkspace: async (path: string): Promise<RecentWorkspacesResponse> => {
    const response = await api.post<RecentWorkspacesResponse>('/messages/workspaces/recent', { path });
    return unwrapGatewayPayload(response);
  },

  cancelRun: async (
    userId: string = DEFAULT_USER_ID,
    sessionId: string,
    options: {
      reason?: string;
      turnId?: string;
      requestedBy?: string;
    } = {},
  ): Promise<{ success: boolean; message: string; data?: CancelRunData }> => {
    const response = await api.post<CancelRunData>(
      `/messages/session/${encodeURIComponent(sessionId)}/cancel-run`,
      {
        user_id: userId,
        reason: options.reason || 'user_cancel',
        turn_id: options.turnId || null,
        requested_by: options.requestedBy || 'user',
      }
    );
    return response;
  },

  detachRun: async (
    userId: string = DEFAULT_USER_ID,
    sessionId: string,
    options: {
      reason?: string;
      turnId?: string;
      requestedBy?: string;
    } = {},
  ): Promise<{ success: boolean; message: string; data?: DetachRunData }> => {
    const response = await api.post<DetachRunData>(
      `/messages/session/${encodeURIComponent(sessionId)}/detach-run`,
      {
        user_id: userId,
        reason: options.reason || 'user_detach',
        turn_id: options.turnId || null,
        requested_by: options.requestedBy || 'user',
      }
    );
    return response;
  },

  labelMessage: async (
    userId: string = DEFAULT_USER_ID,
    sessionId: string,
    messageId: string,
    label: Omit<ChatMessageLabel, 'created_at_ms'> & { created_at_ms?: number },
  ): Promise<{ success: boolean; message?: string; data?: { message_id: string; label: ChatMessageLabel } }> => {
    const response = await api.post<{ message_id: string; label: ChatMessageLabel }>(
      `/messages/session/${encodeURIComponent(sessionId)}/message/${encodeURIComponent(messageId)}/label`,
      {
        user_id: userId,
        ...label,
      }
    );
    return response;
  },

  deleteMessage: async (
    userId: string = DEFAULT_USER_ID,
    sessionId: string,
    messageId: string,
  ): Promise<DeleteMessageResponse> => {
    const response = await api.delete<unknown>(
      `/messages/session/${encodeURIComponent(sessionId)}/message/${encodeURIComponent(messageId)}`,
      {
        params: { user_id: userId },
      }
    );
    return parseConfirmed(response, validateDeleteMessageResponse, { user_id: userId, session_id: sessionId, deleted_message_id: messageId });
  },

  uploadAttachment: async (
    userId: string = DEFAULT_USER_ID,
    sessionId: string,
    turnId: string,
    file: File,
  ): Promise<ChatAttachment> => {
    const formData = new FormData();
    formData.append('user_id', userId);
    formData.append('turn_id', turnId);
    formData.append('file', file);
    const response = await api.post<{ attachment: ChatAttachment }>(
      `/messages/session/${encodeURIComponent(sessionId)}/attachments`,
      formData,
      {
        headers: { 'Content-Type': 'multipart/form-data' },
      }
    );
    return unwrapGatewayPayload<{ attachment: ChatAttachment }>(response).attachment;
  },

  deleteSession: async (
    userId: string = DEFAULT_USER_ID,
    sessionId: string
  ): Promise<DeleteSessionResponse> => {
    const response = await api.delete<unknown>(
      `/messages/session/${encodeURIComponent(sessionId)}`,
      {
        params: { user_id: userId },
      }
    );
    return parseConfirmed(response, validateDeleteSessionResponse, { user_id: userId, deleted_session_id: sessionId });
  },

  listSessions: async (
    userId: string = DEFAULT_USER_ID,
    limit: number = 50,
    page: Pick<ChatPageQuery, 'before' | 'known_revision'> = {},
  ): Promise<SessionListResponse> => {
    const response = await api.get<unknown>('/messages/sessions', {
      params: { user_id: userId, limit, ...page },
    });
    return parseSessionList(response);
  },

  getTrace: async (
    userId: string = DEFAULT_USER_ID,
    sessionId: string,
    turnId: string
  ): Promise<TraceResponse> => {
    const response = await api.get<TraceResponse>('/messages/trace', {
      params: { user_id: userId, session_id: sessionId, turn_id: turnId },
    });
    return unwrapGatewayPayload(response);
  },
};
