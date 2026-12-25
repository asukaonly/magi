import { centerLocalStorage } from '@/runtime/center-storage';
import { latestAnsweredUserMessage } from "./turn-completion";
import type { ChatTimelineMessage } from "@/domain/chat/state";

export const FIRST_CONTEXT_QUESTION_IDS = [
  "preferred_name",
  "easy_topic",
  "current_interest",
  "repeating_content",
  "recent_feeling",
  "personal_time",
  "reluctant_routine",
] as const;

export type FirstContextQuestionId =
  (typeof FIRST_CONTEXT_QUESTION_IDS)[number];

export interface FirstContextQuestionContext {
  questionId: FirstContextQuestionId;
  questionText: string;
}

export const FIRST_CONTEXT_INTEREST_QUESTION_IDS = [
  "easy_topic",
  "current_interest",
  "repeating_content",
] as const satisfies readonly FirstContextQuestionId[];

export const FIRST_CONTEXT_LIFE_QUESTION_IDS = [
  "recent_feeling",
  "personal_time",
  "reluctant_routine",
] as const satisfies readonly FirstContextQuestionId[];

export const MAX_FIRST_CONTEXT_ANSWERS = 3;
const CONTINUATION_STORAGE_PREFIX = "magi.first-context-continuation";
const SOURCE_HANDOFF_STORAGE_KEY = "magi.first-chat-source-handoff";

export interface FirstChatHandoffSource {
  connectionId?: string | null;
  pluginId: string;
  sourceName: string | null;
  syncedCount: number | null;
}

export interface FirstChatSourceHandoff {
  sessionId?: string;
  kind: "sources" | "history" | "mixed";
  sources: FirstChatHandoffSource[];
  historyPreparedCount: number;
  historyJobId?: string;
  createdAt: number;
}

export type FirstContextContinuationSelection =
  | {
      mode: "active";
      questionId: FirstContextQuestionId;
      seenQuestionIds: FirstContextQuestionId[];
    }
  | { mode: "dismissed" };

export function isFirstContextQuestionId(
  value: unknown,
): value is FirstContextQuestionId {
  return FIRST_CONTEXT_QUESTION_IDS.includes(value as FirstContextQuestionId);
}

export function readFirstContextQuestionId(
  message: ChatTimelineMessage,
): FirstContextQuestionId | null {
  if (message.role !== "user" || message.payload?.interaction_kind !== "first_context_story") {
    return null;
  }
  const firstContext = message.payload.first_context;
  if (!firstContext || typeof firstContext !== "object") {
    return null;
  }
  const questionId = (firstContext as Record<string, unknown>).question_id;
  return isFirstContextQuestionId(questionId) ? questionId : null;
}

export function answeredFirstContextQuestionIds(
  messages: ChatTimelineMessage[],
): FirstContextQuestionId[] {
  const answered = new Set<FirstContextQuestionId>();
  for (const message of messages) {
    const questionId = readFirstContextQuestionId(message);
    if (questionId) {
      answered.add(questionId);
    }
  }
  return [...answered];
}

function stableIndex(seed: string, size: number): number {
  let hash = 2166136261;
  for (let index = 0; index < seed.length; index += 1) {
    hash ^= seed.charCodeAt(index);
    hash = Math.imul(hash, 16777619);
  }
  return (hash >>> 0) % Math.max(1, size);
}

function chooseFromPool(
  pool: readonly FirstContextQuestionId[],
  answered: Set<FirstContextQuestionId>,
  seed: string,
): FirstContextQuestionId | null {
  const available = pool.filter((questionId) => !answered.has(questionId));
  if (available.length === 0) {
    return null;
  }
  return available[stableIndex(seed, available.length)] ?? available[0] ?? null;
}

export function chooseNextFirstContextQuestion(
  sessionId: string,
  answeredQuestionIds: readonly FirstContextQuestionId[],
): FirstContextQuestionId | null {
  const answered = new Set(answeredQuestionIds);
  if (!answered.has("preferred_name")) {
    return "preferred_name";
  }
  const interest = chooseFromPool(
    FIRST_CONTEXT_INTEREST_QUESTION_IDS,
    answered,
    `${sessionId}:interest:${answeredQuestionIds.length}`,
  );
  if (
    interest
    && !answeredQuestionIds.some((questionId) =>
      FIRST_CONTEXT_INTEREST_QUESTION_IDS.includes(
        questionId as (typeof FIRST_CONTEXT_INTEREST_QUESTION_IDS)[number],
      ))
  ) {
    return interest;
  }
  const life = chooseFromPool(
    FIRST_CONTEXT_LIFE_QUESTION_IDS,
    answered,
    `${sessionId}:life:${answeredQuestionIds.length}`,
  );
  if (life) {
    return life;
  }
  return interest;
}

export function chooseAlternativeFirstContextQuestion(
  currentQuestionId: FirstContextQuestionId,
  sessionId: string,
  answeredQuestionIds: readonly FirstContextQuestionId[],
  seenQuestionIds: readonly FirstContextQuestionId[] = [],
): FirstContextQuestionId {
  const answered = new Set(answeredQuestionIds);
  const seen = new Set(seenQuestionIds);
  const pool = FIRST_CONTEXT_INTEREST_QUESTION_IDS.includes(
    currentQuestionId as (typeof FIRST_CONTEXT_INTEREST_QUESTION_IDS)[number],
  )
    ? FIRST_CONTEXT_INTEREST_QUESTION_IDS
    : FIRST_CONTEXT_LIFE_QUESTION_IDS.includes(
        currentQuestionId as (typeof FIRST_CONTEXT_LIFE_QUESTION_IDS)[number],
      )
      ? FIRST_CONTEXT_LIFE_QUESTION_IDS
      : FIRST_CONTEXT_QUESTION_IDS.filter(
          (questionId) => questionId !== "preferred_name",
        );
  const eligible = pool.filter(
    (questionId) => questionId !== currentQuestionId && !answered.has(questionId),
  );
  const unseen = eligible.filter((questionId) => !seen.has(questionId));
  const alternatives = unseen.length > 0 ? unseen : eligible;
  if (alternatives.length === 0) {
    return currentQuestionId;
  }
  return (
    alternatives[
      stableIndex(
        `${sessionId}:alternative:${currentQuestionId}:${seenQuestionIds.length}`,
        alternatives.length,
      )
    ] ?? alternatives[0]
  );
}

/** A receipt belongs to the final reply to the most recent user turn. */
export function latestFirstContextReply(
  messages: ChatTimelineMessage[],
  waitingForReply: boolean,
) {
  const answer = latestAnsweredUserMessage(messages, waitingForReply);
  if (!answer) return null;
  const questionId = readFirstContextQuestionId(answer);
  return questionId ? { questionId, messageId: answer.messageId || answer.id } : null;
}

export function canOfferFirstContextContinuation(
  messages: ChatTimelineMessage[],
  waitingForReply: boolean,
): boolean {
  return latestFirstContextReply(messages, waitingForReply) !== null
    && answeredFirstContextQuestionIds(messages).length < MAX_FIRST_CONTEXT_ANSWERS;
}

function continuationStorageKey(sessionId: string): string {
  return `${CONTINUATION_STORAGE_PREFIX}:${sessionId}`;
}

export function clearFirstContextContinuationSelections(): boolean {
  if (typeof window === "undefined") {
    return true;
  }
  try {
    const keys: string[] = [];
    for (let index = 0; index < centerLocalStorage().length; index += 1) {
      const key = centerLocalStorage().key(index);
      if (key?.startsWith(`${CONTINUATION_STORAGE_PREFIX}:`)) {
        keys.push(key);
      }
    }
    for (const key of keys) {
      centerLocalStorage().removeItem(key);
    }
    const handoffCleared = clearFirstChatSourceHandoff();
    for (let index = 0; index < centerLocalStorage().length; index += 1) {
      if (centerLocalStorage().key(index)?.startsWith(`${CONTINUATION_STORAGE_PREFIX}:`)) {
        return false;
      }
    }
    return handoffCleared;
  } catch {
    return false;
  }
}

function normalizeHandoffSource(raw: unknown): FirstChatHandoffSource | null {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
    return null;
  }
  const candidate = raw as Record<string, unknown>;
  const pluginId = typeof candidate.pluginId === "string" ? candidate.pluginId.trim() : "";
  if (!pluginId) {
    return null;
  }
  const sourceName =
    typeof candidate.sourceName === "string" && candidate.sourceName.trim()
      ? candidate.sourceName.trim()
      : null;
  const syncedCount =
    typeof candidate.syncedCount === "number" && Number.isFinite(candidate.syncedCount)
      ? Math.max(0, Math.floor(candidate.syncedCount))
      : null;
  if (candidate.connectionId != null) {
    if (typeof candidate.connectionId !== "string" || !candidate.connectionId.trim()) return null;
    return { pluginId, sourceName, syncedCount, connectionId: candidate.connectionId.trim() };
  }
  return { pluginId, sourceName, syncedCount };
}

export function clearFirstChatSourceHandoff(): boolean {
  if (typeof window === "undefined") {
    return true;
  }
  try {
    centerLocalStorage().removeItem(SOURCE_HANDOFF_STORAGE_KEY);
    return centerLocalStorage().getItem(SOURCE_HANDOFF_STORAGE_KEY) === null;
  } catch {
    return false;
  }
}

export function loadFirstChatSourceHandoff(): FirstChatSourceHandoff | null {
  if (typeof window === "undefined") {
    return null;
  }
  try {
    const raw = centerLocalStorage().getItem(SOURCE_HANDOFF_STORAGE_KEY);
    if (!raw) {
      return null;
    }
    const parsed: unknown = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      return null;
    }
    const record = parsed as Record<string, unknown>;
    if (record.version !== 1) {
      return null;
    }
    const kind = record.kind;
    if (kind !== "sources" && kind !== "history" && kind !== "mixed") {
      return null;
    }
    const sources = Array.isArray(record.sources)
      ? record.sources
          .map(normalizeHandoffSource)
          .filter((item): item is FirstChatHandoffSource => item !== null)
      : [];
    const historyPreparedCount =
      typeof record.historyPreparedCount === "number" &&
      Number.isFinite(record.historyPreparedCount)
        ? Math.max(0, Math.floor(record.historyPreparedCount))
        : 0;
    const createdAt =
      typeof record.createdAt === "number" && Number.isFinite(record.createdAt)
        ? record.createdAt
        : Date.now();
    if (sources.length === 0 && historyPreparedCount === 0) {
      return null;
    }
    const historyJobId = typeof record.historyJobId === "string" ? record.historyJobId.trim() : "";
    if (historyPreparedCount > 0 && !historyJobId) return null;
    if (record.sessionId != null && (typeof record.sessionId !== "string" || !record.sessionId.trim())) return null;
    return {
      ...(historyPreparedCount > 0 ? { historyJobId } : {}),
      ...(typeof record.sessionId === "string" ? { sessionId: record.sessionId.trim() } : {}),
      kind,
      sources,
      historyPreparedCount,
      createdAt,
    };
  } catch {
    return null;
  }
}

export function saveFirstChatSourceHandoff(
  handoff: FirstChatSourceHandoff | null,
): void {
  if (typeof window === "undefined") {
    return;
  }
  try {
    if (!handoff || (handoff.sources.length === 0 && handoff.historyPreparedCount <= 0)) {
      centerLocalStorage().removeItem(SOURCE_HANDOFF_STORAGE_KEY);
      return;
    }
    centerLocalStorage().setItem(
      SOURCE_HANDOFF_STORAGE_KEY,
      JSON.stringify({ version: 1, ...handoff }),
    );
  } catch {
    // Storage failures should not block onboarding completion or chat.
  }
}

export function loadFirstContextContinuationSelection(
  sessionId: string | null,
): FirstContextContinuationSelection | null {
  const normalizedSessionId = String(sessionId || "").trim();
  if (!normalizedSessionId || typeof window === "undefined") {
    return null;
  }
  try {
    const raw = centerLocalStorage().getItem(
      continuationStorageKey(normalizedSessionId),
    );
    if (!raw) {
      return null;
    }
    const parsed = JSON.parse(raw) as Record<string, unknown>;
    if (parsed.version !== 1) {
      return null;
    }
    if (parsed.mode === "dismissed") {
      return { mode: "dismissed" };
    }
    if (parsed.mode === "active" && isFirstContextQuestionId(parsed.questionId)) {
      const seenQuestionIds = Array.isArray(parsed.seenQuestionIds)
        ? parsed.seenQuestionIds.filter(isFirstContextQuestionId)
        : [];
      return {
        mode: "active",
        questionId: parsed.questionId,
        seenQuestionIds: seenQuestionIds.includes(parsed.questionId)
          ? seenQuestionIds
          : [...seenQuestionIds, parsed.questionId],
      };
    }
  } catch {
    return null;
  }
  return null;
}

export function saveFirstContextContinuationSelection(
  sessionId: string | null,
  selection: FirstContextContinuationSelection | null,
): void {
  const normalizedSessionId = String(sessionId || "").trim();
  if (!normalizedSessionId || typeof window === "undefined") {
    return;
  }
  try {
    const key = continuationStorageKey(normalizedSessionId);
    if (!selection) {
      centerLocalStorage().removeItem(key);
      return;
    }
    centerLocalStorage().setItem(
      key,
      JSON.stringify({ version: 1, ...selection }),
    );
  } catch {
    // Storage failures should not block chat.
  }
}
