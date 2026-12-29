/**
 * API modules barrel export.
 */
export { apiClient, api } from './client';
export type { ApiResponse, ApiError, PaginatedResponse } from './client';

export { messagesApi } from './modules/messages';
export type {
  ChatAttachment,
  ChatMessageLabel,
  ChatRunState,
  ChatReplyPreview,
  UserMessageRequest,
  MessageData,
  ConversationHistory,
  ChatHistoryMessage,
  ChatSessionListItem,
  SessionListResponse,
} from './modules/messages';
export type {
  ExecutionTraceSummary,
  ExecutionTraceNode,
  ExecutionTraceContextSection,
  ExecutionTraceContextSent,
  ExecutionTraceSnapshot,
  TaskUsage,
  TraceResponse,
} from './trace-contract';

export { configApi } from './modules/config';
export type {
  SystemConfig,
  UserPreferences,
  LLMConfig,
  PersonalityConfig as RuntimePersonalityConfig,
  MemoryConfig,
  TimelineConfig,
} from './modules/config';

export { personasApi, DEFAULT_PERSONALITY_CONFIG } from './modules/personas';
export type {
  PersonaSummary,
  PersonaDetail,
  SeedPreview,
  PersonalityConfig,
  IdentityCore,
  Idiolect,
  PersonaRegister,
  SituationalShift,
  ClosenessGrowth,
  RelationshipNormCategory,
  PersonaClosenessStage,
  RelationshipNormItem,
  PersonaRelationshipSummary,
  AIGenerateRequest,
} from './modules/personas';

export { skillsApi } from './modules/skills';
export type { SkillItem } from './modules/skills';

export { hooksApi } from './modules/hooks';
export type { HookEntry, HooksListResponse } from './modules/hooks';

export { memoryApi } from './modules/memory';
export { memoryPortabilityApi } from './modules/memoryPortability';
export type {
  CreateMemoryBackupInput,
  CreateMemoryExportInput,
  InspectMemoryRestoreInput,
  MemoryPortabilityOperation,
  MemoryPortabilityOperationKind,
  MemoryPortabilityOperationStatus,
  MemoryPortabilityTimestamp,
  MemoryRestoreCompatibility,
  MemoryRestoreInspection,
  MemoryRestoreInspectionState,
  PasswordRequiredMemoryRestoreInspection,
  ReadyMemoryRestoreInspection,
} from './modules/memoryPortability';
export { historyImportsApi } from './modules/historyImports';
export type {
  HistoryImportDetectedKind,
  HistoryImportJob,
  HistoryImportParticipant,
  HistoryImportRecordPreview,
  HistoryImporterSpec,
  HistoryImporterPreviewInput,
  HistoryImportSourcePreview,
  HistoryImportSourceSummary,
  HistoryImportStatus,
  HistoryImportWarningSummary,
} from './modules/historyImports';
export type {
  MemoryCorrectionCommandResponse,
  MemoryCorrectionHistoryResponse,
  MemoryCorrectionKind,
  MemoryCorrectionRecord,
  MemoryCorrectionRequest,
  MemoryCorrectionTarget,
  MemoryCorrectionTargetKind,
  ModelDownloadStatus,
} from './modules/memory';

export { profileApi } from './modules/profile';
export type { UserProfilePatch, UserProfileProjection } from './modules/profile';

export { sourcesApi } from './modules/sources';
export type {
  SourceAuthorizationResponse,
  SourceStatusItem,
  SourceStatusResponse,
  SourceTodaySummaryEntry,
  SourceTodaySummaryResponse,
} from './modules/sources';

export { timelineApi } from './modules/timeline';
export type {
  TimelineClusterBlock,
  TimelineContextBundle,
  TimelineOverview,
  TimelineRawEvent,
  TimelineReflectionWindow,
  TimelineSourceMixItem,
  TimelineStateChange,
  TimelineStateBand,
  TimelineStateMarker,
  TimelineStateSummary,
  TimelineAnchor,
  TimelineThemeCard,
  TimelineViewportResponse,
} from './modules/timeline';

export { backgroundTasksApi } from './modules/backgroundTasks';
export type {
  BackgroundTaskDTO,
  BackgroundTaskEventDTO,
  BackgroundTaskSpecDTO,
  BackgroundTaskStatus,
  CancelBackgroundTaskResponse,
  DismissBackgroundTaskResponse,
  GetBackgroundTaskResponse,
  ListBackgroundTasksParams,
  ListBackgroundTasksResponse,
  RetryBackgroundTaskResponse,
} from './modules/backgroundTasks';

export { schedulesApi } from './modules/schedules';
export type {
  CancelScheduleActivityResponse,
  ListScheduleActivityResponse,
  ListSchedulesResponse,
  RunScheduleResponse,
  ScheduleActivityDTO,
  ScheduleActivityStatus,
  ScheduleDTO,
  ScheduledExecutionResultDTO,
  ScheduleSettingsLinkDTO,
  ScheduleTargetStateDTO,
  ScheduleTargetType,
  ScheduleTriggerDTO,
  ScheduleTriggerType,
  UpdateScheduleRequest,
  UpdateScheduleResponse,
} from './modules/schedules';

export * as controlApi from './modules/control';
export type {
  AskStateDTO,
  ControlSettingsDTO,
  PendingPermissionDTO,
  PermissionMode,
  PermissionOutcome,
  PermissionRespondInput,
  PermissionRuleDTO,
  PermissionScope,
  PlanStateDTO,
  SessionControlOverrideDTO,
  SessionSettingsBundleDTO,
  SessionSettingsUpdateInput,
} from './modules/control';

export { mcpApi } from './modules/mcp';
export type {
  MCPHttpTransport,
  MCPResource,
  MCPRuntime,
  MCPServerCreatePayload,
  MCPServerLogs,
  MCPServerState,
  MCPServerStatus,
  MCPStdioTransport,
  MCPTransport,
  MCPTransportKind,
} from './modules/mcp';

export { commandsApi } from './modules/commands';
export type {
  CommandDescriptor,
  CommandParameter,
  CommandParameterType,
  RunCommandRequest,
  RunCommandResponse,
  RunSkillAsBackgroundRequest,
  RunSkillAsBackgroundResponse,
  SkillCommandDescriptor,
} from './modules/commands';
