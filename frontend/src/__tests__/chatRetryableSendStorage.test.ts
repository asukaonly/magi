import { beforeEach, describe, expect, it } from 'vitest';
import { scopedDraftSignature } from '@/domain/chat/record-selection';
import { reasoningDraftSignature } from '@/domain/chat/reasoning';
import { replyFeedbackSignature } from '@/domain/chat/reply-feedback';
import { buildFeedbackOperation } from '@/hooks/chatFeedbackSend';
import {
  CHAT_RETRYABLE_SEND_STORAGE_KEY,
  CHAT_RETRYABLE_SEND_STORAGE_VERSION,
  CHAT_RETRYABLE_SEND_TTL_MS,
  deleteRetryableChatSendForTurn,
  deleteRetryableChatSendsForSession,
  deleteRetryableInlineSkillOperationsForSession,
  deleteRetryableInlineSkillOperationsForTurn,
  INLINE_SKILL_RETRY_STORAGE_KEY,
  loadRetryableInlineSkillOperations,
  loadRetryableChatSends,
  MAX_RETRYABLE_SENDS,
  saveRetryableInlineSkillOperations,
  saveRetryableChatSends,
  type RetryableChatSendOperation,
  type RetryableInlineSkillOperation,
} from '@/hooks/chatRetryableSendStorage';

const NOW_MS = 1_800_000_000_000;

const buildOperation = (
  index = 0,
  createdAtMs = NOW_MS + index,
): RetryableChatSendOperation => {
  const sessionId = `session-${index}`;
  const turnId = `turn-${index}`;
  const attachment = {
    attachment_id: `attachment-${index}`,
    kind: 'text_file',
    original_name: `notes-${index}.txt`,
    mime_type: 'text/plain',
    size_bytes: 12,
    storage_path: `/tmp/notes-${index}.txt`,
    sha256: `sha-${index}`,
    parse_status: 'parsed',
    session_id: sessionId,
    turn_id: turnId,
    character_count: 12,
    truncated: false,
    encoding: 'utf-8',
    page_count: 0,
    extraction_succeeded: true,
    parse_error: null,
  };
  return {
    sessionId,
    turnId,
    createdAtMs,
    draftIdentity: `identity-${index}`,
    draftSignature: `signature-${index}`,
    draftKind: 'normal',
    request: {
      user_id: 'local_user',
      session_id: sessionId,
      message: `message-${index}`,
      attachments: [attachment],
      reply_to_message_id: null,
      workspace_path: null,
      client_turn_id: turnId,
    },
    confirmation: {
      kind: 'turn',
      sessionId,
      turnId,
    },
    pendingTurn: {
      sessionId,
      input: `message-${index}`,
      turnId,
      timestamp: createdAtMs,
      attachments: [attachment],
      replyTo: null,
    },
  };
};

const buildInlineSkillOperation = (
  index = 0,
  createdAtMs = NOW_MS + index,
): RetryableInlineSkillOperation => {
  const sessionId = `skill-session-${index}`;
  const turnId = `skill-turn-${index}`;
  return {
    retryKey: JSON.stringify([
      sessionId,
      null,
      'summarize',
      [`arg-${index}`],
    ]),
    createdAtMs,
    request: {
      user_id: 'local_user',
      session_id: sessionId,
      message: `/summarize arg-${index}\n\nOriginal expanded body ${index}`,
      workspace_path: null,
      client_turn_id: turnId,
    },
    confirmation: {
      kind: 'turn',
      sessionId,
      turnId,
    },
  };
};

describe('chat retryable send storage', () => {
  beforeEach(() => {
    window.sessionStorage.clear();
  });

  it('retains explicit output targets and an empty override across reloads', () => {
    const selected = buildOperation();
    selected.request.delivery_targets = [{
      connection_id: 'phone', contribution_id: 'telegram', target_id: 'owner',
      thread_id: 'topic', device_id: null,
    }];
    const originOnly = buildOperation(1);
    originOnly.request.delivery_targets = [];
    saveRetryableChatSends(
      new Map([[selected.sessionId, selected], [originOnly.sessionId, originOnly]]),
      window.sessionStorage, NOW_MS + 10,
    );
    const loaded = loadRetryableChatSends(NOW_MS + 10, window.sessionStorage);
    expect(loaded.get(selected.sessionId)?.request.delivery_targets).toEqual(selected.request.delivery_targets);
    expect(loaded.get(originOnly.sessionId)?.request.delivery_targets).toEqual([]);
  });

  it('restores the exact saved-record scope and rejects missing or changed bounds and external delivery', () => {
    const entry = buildOperation();
    const records = {
      include_chat: false,
      sources: [{ connection_id: 'team', source_name: 'notes', connection_revision: 0 }],
      start: 100, end: 200,
    };
    entry.draftSignature = scopedDraftSignature(records, entry.draftSignature);
    entry.request.record_selection = records;
    entry.request.delivery_targets = [];
    const storage = window.sessionStorage;
    saveRetryableChatSends(new Map([[entry.sessionId, entry]]), storage, NOW_MS);
    expect(loadRetryableChatSends(NOW_MS, storage).get(entry.sessionId)?.request.record_selection).toEqual(records);
    for (const change of [
      { record_selection: undefined },
      { record_selection: { ...records, end: 201 } },
      { record_selection: { ...records, sources: [] } },
      { record_selection: { ...records, live: true } },
      { skill_invocation: { name: 'run', arguments: [] } },
      { delivery_targets: undefined },
      { delivery_targets: [{ connection_id: 'chat', contribution_id: 'sms', target_id: 'other' }] },
    ]) {
      storage.setItem(CHAT_RETRYABLE_SEND_STORAGE_KEY, JSON.stringify({
        version: CHAT_RETRYABLE_SEND_STORAGE_VERSION,
        operations: [{ ...entry, request: { ...entry.request, ...change } }],
      }));
      expect(loadRetryableChatSends(NOW_MS, storage).size).toBe(0);
    }
  });

  it('rejects corrupted feedback retries instead of changing scope, target or interaction kind', () => {
    const message = 'Please keep this short.';
    const draftSignature = replyFeedbackSignature(message, 'bubble-2', 'turn');
    const entry = buildFeedbackOperation({
      sessionId: 'session', draftIdentity: 'draft', draftSignature, message,
      draft: {
        kind: 'reply_feedback', targetMessageId: 'bubble-2',
        targetMessageExcerpt: 'Original answer', scope: 'turn', customText: message,
      },
    });
    const { request, pendingTurn } = entry;
    const variants = [
      { ...entry, request: { ...request, reply_to_message_id: 'bubble-1' } },
      { ...entry, request: { ...request, reply_feedback_scope: 'invalid' } },
      { ...entry, request: { ...request, reply_feedback_scope: 'user' },
        pendingTurn: { ...pendingTurn, payload: { reply_feedback_scope: 'user' } } },
      { ...entry, request: { ...request, recall_feedback: {
        kind: 'answer_evidence_mismatch', target_message_id: 'bubble-2',
      } } },
      { ...entry, request: { ...request, delivery_targets: undefined } },
      { ...entry, draftKind: 'normal' },
      { ...entry, pendingTurn: undefined },
    ];
    for (const operation of variants) {
      window.sessionStorage.setItem(CHAT_RETRYABLE_SEND_STORAGE_KEY, JSON.stringify({
        version: CHAT_RETRYABLE_SEND_STORAGE_VERSION, operations: [operation],
      }));
      expect(loadRetryableChatSends(entry.createdAtMs, window.sessionStorage).size).toBe(0);
    }
  });

  it('round-trips complete JSON attachment metadata', () => {
    const operation = buildOperation();
    operation.request.run_disposition = 'replace';
    saveRetryableChatSends(
      new Map([[operation.sessionId, operation]]),
      window.sessionStorage,
      NOW_MS,
    );

    const loaded = loadRetryableChatSends(NOW_MS, window.sessionStorage);

    expect(loaded.get(operation.sessionId)?.request.attachments).toEqual(
      operation.request.attachments,
    );
    expect(
      loaded.get(operation.sessionId)?.pendingTurn?.attachments,
    ).toEqual(operation.pendingTurn?.attachments);
    expect(loaded.get(operation.sessionId)?.request.run_disposition).toBe('replace');
    expect(JSON.parse(
      window.sessionStorage.getItem(CHAT_RETRYABLE_SEND_STORAGE_KEY) || '{}',
    )).toMatchObject({
      version: CHAT_RETRYABLE_SEND_STORAGE_VERSION,
    });
  });

  it('round-trips a first-context answer with its question', () => {
    const operation = buildOperation();
    operation.draftKind = 'first_context';
    operation.request.attachments = [];
    operation.pendingTurn!.attachments = [];
    operation.request.interaction_kind = 'first_context_story';
    operation.request.first_context = {
      question_id: 'current_interest',
      question_text: '最近有什么东西，是你愿意主动花时间了解的？',
    };
    operation.pendingTurn!.payload = {
      interaction_kind: 'first_context_story',
      first_context: operation.request.first_context,
    };

    saveRetryableChatSends(
      new Map([[operation.sessionId, operation]]),
      window.sessionStorage,
      NOW_MS,
    );

    expect(
      loadRetryableChatSends(NOW_MS, window.sessionStorage).get(
        operation.sessionId,
      ),
    ).toEqual(operation);
  });

  it('round-trips an explicit reasoning preference with the pending transcript', () => {
    const operation = buildOperation();
    operation.request.reasoning_preference = 'fast';
    operation.pendingTurn!.payload = { reasoning_preference: 'fast' };

    saveRetryableChatSends(
      new Map([[operation.sessionId, operation]]),
      window.sessionStorage,
      NOW_MS,
    );

    expect(
      loadRetryableChatSends(NOW_MS, window.sessionStorage).get(
        operation.sessionId,
      ),
    ).toEqual(operation);
  });

  it('binds a retry to the submitted model and exact level without exposing the model in history', () => {
    const operation = buildOperation();
    const choice = { model_key: 'a'.repeat(64), effort: 'xhigh' as const };
    operation.request.fixed_reasoning = choice;
    operation.pendingTurn!.payload = { reasoning_effort: 'xhigh' };
    operation.draftSignature = reasoningDraftSignature(choice, operation.draftSignature);
    const roundTrip = () => {
      saveRetryableChatSends(new Map([[operation.sessionId, operation]]), window.sessionStorage, NOW_MS);
      return loadRetryableChatSends(NOW_MS, window.sessionStorage).get(operation.sessionId);
    };
    expect(roundTrip()).toEqual(operation);
    operation.request.fixed_reasoning = { ...choice, model_key: 'b'.repeat(64) };
    expect(roundTrip()).toBeUndefined();
    operation.request.fixed_reasoning = choice;
    operation.request.reasoning_preference = 'deep';
    expect(roundTrip()).toBeUndefined();
    delete operation.request.reasoning_preference;
    operation.pendingTurn!.payload = { reasoning_effort: 'high' };
    expect(roundTrip()).toBeUndefined();
    delete operation.request.fixed_reasoning;
    delete operation.pendingTurn!.payload;
    expect(roundTrip()).toBeUndefined();
  });

  it('rejects non-JSON attachment values instead of persisting File objects', () => {
    const operation = buildOperation();
    (operation.request.attachments?.[0] as Record<string, unknown>).file = (
      new File(['secret'], 'secret.txt', { type: 'text/plain' })
    );

    saveRetryableChatSends(
      new Map([[operation.sessionId, operation]]),
      window.sessionStorage,
      NOW_MS,
    );

    expect(window.sessionStorage.getItem(
      CHAT_RETRYABLE_SEND_STORAGE_KEY,
    )).toBeNull();
  });

  it('removes expired operations', () => {
    const operation = buildOperation(0, NOW_MS - CHAT_RETRYABLE_SEND_TTL_MS - 1);
    window.sessionStorage.setItem(
      CHAT_RETRYABLE_SEND_STORAGE_KEY,
      JSON.stringify({
        version: CHAT_RETRYABLE_SEND_STORAGE_VERSION,
        operations: [operation],
      }),
    );

    expect(loadRetryableChatSends(
      NOW_MS,
      window.sessionStorage,
    )).toEqual(new Map());
    expect(window.sessionStorage.getItem(
      CHAT_RETRYABLE_SEND_STORAGE_KEY,
    )).toBeNull();
  });

  it('clears malformed or schema-incompatible data without throwing', () => {
    window.sessionStorage.setItem(
      CHAT_RETRYABLE_SEND_STORAGE_KEY,
      '{broken',
    );
    expect(() => loadRetryableChatSends(
      NOW_MS,
      window.sessionStorage,
    )).not.toThrow();
    expect(window.sessionStorage.getItem(
      CHAT_RETRYABLE_SEND_STORAGE_KEY,
    )).toBeNull();

    window.sessionStorage.setItem(
      CHAT_RETRYABLE_SEND_STORAGE_KEY,
      JSON.stringify({
        version: CHAT_RETRYABLE_SEND_STORAGE_VERSION,
        operations: [{ sessionId: 'missing-fields' }],
      }),
    );
    expect(loadRetryableChatSends(
      NOW_MS,
      window.sessionStorage,
    )).toEqual(new Map());
    expect(window.sessionStorage.getItem(
      CHAT_RETRYABLE_SEND_STORAGE_KEY,
    )).toBeNull();

    const validOperation = buildOperation();
    window.sessionStorage.setItem(
      CHAT_RETRYABLE_SEND_STORAGE_KEY,
      JSON.stringify({
        version: CHAT_RETRYABLE_SEND_STORAGE_VERSION,
        operations: [
          { sessionId: 'missing-fields' },
          validOperation,
        ],
      }),
    );
    const salvaged = loadRetryableChatSends(
      NOW_MS,
      window.sessionStorage,
    );
    expect(salvaged.get(validOperation.sessionId)).toEqual(validOperation);
  });

  it('keeps only the newest bounded set of operations', () => {
    const operations = new Map(
      Array.from(
        { length: MAX_RETRYABLE_SENDS + 4 },
        (_, index) => {
          const operation = buildOperation(index);
          return [operation.sessionId, operation] as const;
        },
      ),
    );

    saveRetryableChatSends(
      operations,
      window.sessionStorage,
      NOW_MS + MAX_RETRYABLE_SENDS + 4,
    );
    const loaded = loadRetryableChatSends(
      NOW_MS + MAX_RETRYABLE_SENDS + 4,
      window.sessionStorage,
    );

    expect(loaded.size).toBe(MAX_RETRYABLE_SENDS);
    expect(loaded.has('session-0')).toBe(false);
    expect(loaded.has(`session-${MAX_RETRYABLE_SENDS + 3}`)).toBe(true);
  });

  it('persists bounded inline skill requests and clears expired data', () => {
    const operations = new Map(
      Array.from(
        { length: MAX_RETRYABLE_SENDS + 2 },
        (_, index) => {
          const operation = buildInlineSkillOperation(index);
          return [operation.retryKey, operation] as const;
        },
      ),
    );
    saveRetryableInlineSkillOperations(
      operations,
      window.sessionStorage,
      NOW_MS + MAX_RETRYABLE_SENDS + 2,
    );

    const loaded = loadRetryableInlineSkillOperations(
      NOW_MS + MAX_RETRYABLE_SENDS + 2,
      window.sessionStorage,
    );
    expect(loaded.size).toBe(MAX_RETRYABLE_SENDS);
    const newest = buildInlineSkillOperation(MAX_RETRYABLE_SENDS + 1);
    expect(loaded.get(newest.retryKey)?.request).toEqual(newest.request);

    const expired = buildInlineSkillOperation(
      99,
      NOW_MS - CHAT_RETRYABLE_SEND_TTL_MS - 1,
    );
    window.sessionStorage.setItem(
      INLINE_SKILL_RETRY_STORAGE_KEY,
      JSON.stringify({
        version: CHAT_RETRYABLE_SEND_STORAGE_VERSION,
        operations: [expired],
      }),
    );
    expect(loadRetryableInlineSkillOperations(
      NOW_MS,
      window.sessionStorage,
    )).toEqual(new Map());
    expect(window.sessionStorage.getItem(
      INLINE_SKILL_RETRY_STORAGE_KEY,
    )).toBeNull();
  });

  it('clears malformed inline skill retry data without throwing', () => {
    window.sessionStorage.setItem(
      INLINE_SKILL_RETRY_STORAGE_KEY,
      JSON.stringify({
        version: CHAT_RETRYABLE_SEND_STORAGE_VERSION,
        operations: [{ retryKey: 'missing-fields' }],
      }),
    );

    expect(() => loadRetryableInlineSkillOperations(
      NOW_MS,
      window.sessionStorage,
    )).not.toThrow();
    expect(window.sessionStorage.getItem(
      INLINE_SKILL_RETRY_STORAGE_KEY,
    )).toBeNull();
  });

  it('keeps composer and inline skill retries independently', () => {
    const composerOperation = buildOperation();
    const inlineOperation = buildInlineSkillOperation();

    saveRetryableChatSends(
      new Map([[composerOperation.sessionId, composerOperation]]),
      window.sessionStorage,
      NOW_MS,
    );
    saveRetryableInlineSkillOperations(
      new Map([[inlineOperation.retryKey, inlineOperation]]),
      window.sessionStorage,
      NOW_MS,
    );

    expect(loadRetryableChatSends(
      NOW_MS,
      window.sessionStorage,
    ).get(composerOperation.sessionId)).toEqual(composerOperation);
    expect(loadRetryableInlineSkillOperations(
      NOW_MS,
      window.sessionStorage,
    ).get(inlineOperation.retryKey)).toEqual(inlineOperation);
  });

  it('deletes only the exact composer retry turn', () => {
    const first = buildOperation(1);
    const second = buildOperation(2);
    const operations = new Map([
      [first.sessionId, first],
      [second.sessionId, second],
    ]);

    expect(deleteRetryableChatSendForTurn(
      operations,
      first.sessionId,
      'different-turn',
    )).toBeNull();
    expect(operations.get(first.sessionId)).toBe(first);

    expect(deleteRetryableChatSendForTurn(
      operations,
      first.sessionId,
      first.turnId,
    )).toBe(first);
    expect(operations.has(first.sessionId)).toBe(false);
    expect(operations.get(second.sessionId)).toBe(second);
  });

  it('deletes composer retries only for the confirmed session', () => {
    const first = buildOperation(1);
    const second = buildOperation(2);
    const operations = new Map([
      [first.sessionId, first],
      [second.sessionId, second],
    ]);

    expect(deleteRetryableChatSendsForSession(
      operations,
      first.sessionId,
    )).toBe(first);
    expect(operations.has(first.sessionId)).toBe(false);
    expect(operations.get(second.sessionId)).toBe(second);
  });

  it('deletes exact inline retries without touching another turn', () => {
    const first = buildInlineSkillOperation(1);
    const sameTurn = {
      ...buildInlineSkillOperation(2),
      retryKey: JSON.stringify([
        first.request.session_id,
        null,
        'other-skill',
        [],
      ]),
      request: {
        ...buildInlineSkillOperation(2).request,
        session_id: first.request.session_id,
        client_turn_id: first.confirmation.turnId,
      },
      confirmation: {
        ...buildInlineSkillOperation(2).confirmation,
        sessionId: first.confirmation.sessionId,
        turnId: first.confirmation.turnId,
      },
    };
    const other = buildInlineSkillOperation(3);
    const operations = new Map([
      [first.retryKey, first],
      [sameTurn.retryKey, sameTurn],
      [other.retryKey, other],
    ]);

    expect(deleteRetryableInlineSkillOperationsForTurn(
      operations,
      String(first.request.session_id),
      'different-turn',
    )).toEqual([]);
    expect(deleteRetryableInlineSkillOperationsForTurn(
      operations,
      String(first.request.session_id),
      first.confirmation.turnId,
    )).toHaveLength(2);
    expect(operations.get(other.retryKey)).toBe(other);
  });

  it('deletes inline retries only for the confirmed session', () => {
    const first = buildInlineSkillOperation(1);
    const second = buildInlineSkillOperation(2);
    const operations = new Map([
      [first.retryKey, first],
      [second.retryKey, second],
    ]);

    expect(deleteRetryableInlineSkillOperationsForSession(
      operations,
      String(first.request.session_id),
    )).toEqual([first]);
    expect(operations.has(first.retryKey)).toBe(false);
    expect(operations.get(second.retryKey)).toBe(second);
  });
});
