import { afterEach, describe, expect, expectTypeOf, it, vi } from 'vitest';

import { api } from '@/api/client';
import { memoryPortraitSelfApi } from '@/api/modules/memoryPortraitSelf';
import {
  memoryApi,
  type MemoryCorrectionContextDimension,
  type MemoryCorrectionRecord,
  type MemoryCorrectionRequest,
} from '@/api/modules/memory';

const MAGI_CONTEXT_ID = `ctx_project_${'a'.repeat(64)}`;

describe('memoryApi endpoints', () => {
  it('accepts only consistent projection flush receipts', async () => {
    const response = (data: unknown) => ({ success: true, message: 'ok', data });
    const post = vi.spyOn(api, 'post');
    for (const batch_count of [0, 2]) {
      const data = { queued: batch_count > 0, batch_count };
      post.mockResolvedValueOnce(response(data));
      expect(await memoryApi.flushL2ProjectionJobs()).toEqual(data);
      expect(post).toHaveBeenLastCalledWith('/memory/l2/projection-flush');
    }
    for (const invalid of [
      { queued: true }, { queued: true, batch_count: 0 }, { queued: false, batch_count: 7 },
      { queued: true, batch_count: '1' }, { queued: false, batch_count: -1 },
    ]) {
      post.mockResolvedValueOnce(response(invalid));
      await expect(memoryApi.flushL2ProjectionJobs()).rejects.toThrow();
    }
  });

  it('rejects ambiguous vector activation settings', async () => {
    const configuration = { mode: 'off', l1_enabled: true, remote_model: 'text-embedding-3-small' };
    const get = vi.spyOn(api, 'get').mockResolvedValue({ success: true, message: 'ok', data: { configuration } });
    expect((await memoryApi.getEmbeddingVectorStatus()).configuration).toEqual(configuration);
    get.mockResolvedValueOnce({ success: true, message: 'ok', data: { configuration: { ...configuration, mode: 'auto' } } });
    await expect(memoryApi.getEmbeddingVectorStatus()).rejects.toThrow();
  });

  it('sends exact governed assertion and relationship identifiers as list filters', async () => {
    const get = vi.spyOn(api, 'get').mockResolvedValue({
      success: true, message: 'ok', data: { items: [], total: 0, limit: 1, offset: 0 },
    });
    const assertionParams = { assertion_id: 'assertion:exact', include_inactive: true, limit: 1 };
    const relationParams = { triple_id: 'relation:exact', include_inactive: true, limit: 1 };
    await memoryApi.getL2Assertions(assertionParams);
    expect(get).toHaveBeenLastCalledWith('/memory/l2/assertions', { params: assertionParams });
    await memoryApi.getL2Relations(relationParams);
    expect(get).toHaveBeenLastCalledWith('/memory/l2/relations', { params: relationParams });
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('allows only project scopes in writes while retaining all stored dimensions', () => {
    type WritableScope = NonNullable<MemoryCorrectionRequest['scope']>;
    type StoredScope = NonNullable<MemoryCorrectionRecord['scope']>;

    expectTypeOf<WritableScope['all_of'][number]['dimension']>().toEqualTypeOf<'project'>();
    expectTypeOf<StoredScope['all_of'][number]['dimension']>()
      .toEqualTypeOf<MemoryCorrectionContextDimension>();
  });

  it('loads an episode detail by id', async () => {
    const getSpy = vi.spyOn(api, 'get').mockResolvedValue({
      success: true,
      message: 'ok',
      data: { episode_id: 'ep-1', events: [], inferred: [] },
    });

    await memoryApi.getEpisode('ep-1');

    expect(getSpy).toHaveBeenCalledWith('/memory/l2/episodes/ep-1');
  });

  it('loads the memory dashboard read model', async () => {
    const getSpy = vi.spyOn(api, 'get').mockResolvedValue({
      success: true,
      message: 'ok',
      data: {
        statistics: {
          l0: { active_sessions: 0, total_attention_items: 0 },
          l1: { event_count: 0 },
          l2: { relation_count: 0, assertion_count: 0 },
          l3: { summary_count: 0 },
          l4: { skill_count: 0, open_circuit_breakers: 0 },
          attention: { pending_assertions: 0, open_circuit_breakers: 0 },
        },
        source_counts: [],
        attention: { pending_assertions: 0, open_circuit_breakers: 0 },
        pending_assertions: { items: [], total: 0, limit: 8, offset: 0 },
        processing_backlog: { post_turn: null },
      },
    });

    await memoryApi.getDashboard({ pending_limit: 8 });

    expect(getSpy).toHaveBeenCalledWith('/memory/dashboard', { params: { pending_limit: 8 } });
  });

  it('posts a governed correction without reshaping its concurrency fields', async () => {
    const payload = {
      request_id: 'request-1',
      target: { kind: 'assertion' as const, id: 'assertion-1' },
      correction_kind: 'scope_refinement' as const,
      replacement: { value: '直白' },
      scope: { all_of: [{ dimension: 'project' as const, context_id: MAGI_CONTEXT_ID }] },
      expected_updated_at: 1719301200,
    };
    const response = {
      correction: {
        correction_id: 'correction-1',
        request_id: 'request-1',
        actor_id: 'user:self',
        target_kind: 'assertion' as const,
        target_id: 'assertion-1',
        slot_key: 'slot-1',
        claim_fingerprint: 'claim-1',
        correction_kind: 'scope_refinement' as const,
        before: { trait_value: '直白', display_text: '用户偏好直白的回答。', display_status: 'complete' as const },
        replacement: { value: '直白', display_text: '用户偏好直白的回答。', display_status: 'complete' as const },
        scope: { all_of: [{ dimension: 'project', context_id: MAGI_CONTEXT_ID }] },
        created_at: 1719301300,
        state: 'active' as const,
      },
      current_claim: { trait_value: '直白', display_text: '用户偏好直白的回答。', display_status: 'complete' as const },
      derivation_state: 'completed' as const,
      created: true,
    };
    const postSpy = vi.spyOn(api, 'post').mockResolvedValue({
      success: true,
      message: 'ok',
      data: response,
    });

    await expect(memoryApi.applyCorrection(payload)).resolves.toEqual(response);

    expect(postSpy).toHaveBeenCalledWith('/memory/l2/corrections', payload);
  });

  it('loads correction history with both target coordinates', async () => {
    const response = {
      target: { kind: 'edge' as const, id: 'edge-1' },
      versions: [],
      corrections: [],
      context_labels: {},
    };
    const getSpy = vi.spyOn(api, 'get').mockResolvedValue({
      success: true,
      message: 'ok',
      data: response,
    });

    await expect(memoryApi.getCorrectionHistory('edge', 'edge-1')).resolves.toEqual(response);

    expect(getSpy).toHaveBeenCalledWith('/memory/l2/corrections', {
      params: { target_kind: 'edge', target_id: 'edge-1' },
    });
  });

  it('loads workspace-bound project options for correction scopes', async () => {
    const response = {
      items: [{
        context_id: MAGI_CONTEXT_ID,
        dimension: 'project' as const,
        label: 'Magi',
      }],
    };
    const getSpy = vi.spyOn(api, 'get').mockResolvedValue({
      success: true,
      message: 'ok',
      data: response,
    });

    await expect(memoryApi.getCorrectionContextOptions()).resolves.toEqual(response);

    expect(getSpy).toHaveBeenCalledWith('/memory/l2/context-options');
  });

  it('encodes a correction id before posting a revert request', async () => {
    const response = {
      correction: {
        correction_id: 'correction/with space',
        request_id: 'revert-1',
        actor_id: 'user:self',
        target_kind: 'assertion' as const,
        target_id: 'assertion-1',
        slot_key: 'slot-1',
        claim_fingerprint: 'claim-1',
        correction_kind: 'record_error' as const,
        before: { trait_value: '直白', display_text: '用户偏好直白的回答。', display_status: 'complete' as const },
        created_at: 1719301300,
        state: 'reverted' as const,
      },
      current_claim: { trait_value: '直白', display_text: '用户偏好直白的回答。', display_status: 'complete' as const },
      derivation_state: 'completed' as const,
      created: false,
    };
    const postSpy = vi.spyOn(api, 'post').mockResolvedValue({
      success: true,
      message: 'ok',
      data: response,
    });

    await expect(memoryApi.revertCorrection('correction/with space', 'revert-1', 'assertion')).resolves.toEqual(response);

    expect(postSpy).toHaveBeenCalledWith(
      '/memory/l2/corrections/correction%2Fwith%20space/revert',
      { request_id: 'revert-1' }
    );
  });
});


describe('memory fact display response boundaries', () => {
  afterEach(() => vi.restoreAllMocks());

  const response = (data: unknown) => ({ success: true, message: 'ok', data });

  const fact = {
    assertion_id: 'assert-strawberry',
    entity_id: 'user:self',
    trait_name: 'preference.affinity',
    trait_value: 'like',
    target_entity_id: 'entity-strawberry',
    display_text: '用户喜欢草莓。', display_status: 'complete' as const,
    natural_summary: '用户喜欢草莓。',
    entity_name: '用户',
    target_entity_name: '草莓',
    value_options: ['like', 'dislike'],
  };

  const invalidFields = [
    { display_text: undefined },
    { display_text: '' },
    { display_text: '   ' },
    { display_status: undefined },
    { display_status: 'tentative' },
    { display_text: undefined, display_status: undefined },
    { display_text: { value: 'like' } },
    { natural_summary: ['用户喜欢草莓。'] },
    { entity_name: 42 },
    { target_entity_name: { entity_id: 'entity-strawberry' } },
    { value_options: 'like' },
    { value_options: ['like', 42] },
  ];

  it.each(invalidFields)('rejects malformed display fields in assertion lists: %j', async (invalid) => {
    vi.spyOn(api, 'get').mockResolvedValue(response({ items: [{ ...fact, ...invalid }], total: 1, limit: 10, offset: 0 }));
    await expect(memoryApi.getL2Assertions()).rejects.toThrow();
  });

  it.each(invalidFields)('rejects malformed display fields in dashboard assertions: %j', async (invalid) => {
    vi.spyOn(api, 'get').mockResolvedValue(response({ pending_assertions: { items: [{ ...fact, ...invalid }] }, processing_backlog: { post_turn: null } }));
    await expect(memoryApi.getDashboard()).rejects.toThrow();
  });

  it('preserves explicit extraction retry selections and validates receipts', async () => {
    const post = vi.spyOn(api, 'post').mockResolvedValue(response({ queued_count: 2, remaining_count: 241 }));
    expect(await memoryApi.retryFailedL2Extractions({ limit: 4, event_ids: ['event-1', 'event-2'] }))
      .toEqual({ queued_count: 2, remaining_count: 241 });
    expect(post).toHaveBeenLastCalledWith('/memory/l2/retry-failed', { limit: 4, event_ids: ['event-1', 'event-2'] });
    await memoryApi.retryFailedL2Extractions();
    expect(post).toHaveBeenLastCalledWith('/memory/l2/retry-failed', { limit: 100 });
    post.mockResolvedValue(response({ queued_count: -1, remaining_count: 241 }));
    await expect(memoryApi.retryFailedL2Extractions({ event_ids: ['event-1'] })).rejects.toThrow();
  });

  it('validates failure reasons, group counts, and the complete total', async () => {
    const group = { source: 'chat', reason: 'auth', retry_allowed: true, count: 2, last_failed_at: 123, error: 'Access denied' };
    const payload = { total: 2, other_count: 0, retryable_count: 2, groups: [group] };
    const get = vi.spyOn(api, 'get').mockResolvedValue(response(payload));
    expect(await memoryApi.getL2Failures()).toEqual(payload);
    expect(get).toHaveBeenCalledWith('/memory/l2/failures');
    for (const invalid of [{ ...payload, total: 3 }, { ...payload, other_count: -1 }, { ...payload, groups: [{ ...group, reason: 'made_up' }] }, { ...payload, groups: [{ ...group, count: '2' }] }]) {
      get.mockResolvedValue(response(invalid));
      await expect(memoryApi.getL2Failures()).rejects.toThrow();
    }
  });

  it('validates failure records and sends the exact reviewed version when ignoring', async () => {
    const record = { event_id: 'event-1', source: 'notes', reason: 'content_filter', retry_allowed: true, status: 'failed', attempt_count: 1, last_failed_at: 10, updated_at: 20, content: 'Original', content_truncated: false, recorded_at: 1, error: null };
    const get = vi.spyOn(api, 'get').mockResolvedValue(response({ items: [record], total: 1, offset: 0, limit: 20 }));
    const result = await memoryApi.getL2FailureRecords({ status: 'failed', reason: 'content_filter' });
    expect(result.items).toEqual([record]);
    const post = vi.spyOn(api, 'post').mockResolvedValue(response({ changed_count: 1, unchanged_count: 0 }));
    await memoryApi.setL2FailureDisposition('ignore', result.items);
    expect(post).toHaveBeenCalledWith('/memory/l2/failures/disposition', { action: 'ignore', selections: [{ event_id: 'event-1', expected_updated_at: 20 }] });
    for (const invalid of [{ status: 'completed' }, { retry_allowed: 'false' }, { content: 5 }, { updated_at: null }]) {
      get.mockResolvedValue(response({ items: [{ ...record, ...invalid }], total: 1, offset: 0, limit: 20 }));
      await expect(memoryApi.getL2FailureRecords({})).rejects.toThrow();
    }
  });

  it('validates post-turn status and bounded retry receipts', async () => {
    const get = vi.spyOn(api, 'get');
    const postTurn = { pending: 1, claimed: 2, failed: 3, error_kinds: ['RuntimeError'] };
    const dashboard = (value: unknown) => response({ pending_assertions: { items: [] }, processing_backlog: { post_turn: value } });
    get.mockResolvedValue(dashboard(postTurn));
    expect((await memoryApi.getDashboard()).processing_backlog.post_turn).toEqual(postTurn);
    for (const invalid of [undefined, {}, { ...postTurn, failed: -1 }, { ...postTurn, pending: '1' }, { ...postTurn, error_kinds: [4] }]) {
      get.mockResolvedValue(dashboard(invalid));
      await expect(memoryApi.getDashboard()).rejects.toThrow();
    }
    const post = vi.spyOn(api, 'post').mockResolvedValue(response({ queued_count: 100, remaining_count: 2 }));
    expect(await memoryApi.retryFailedPostTurn()).toEqual({ queued_count: 100, remaining_count: 2 });
    expect(post).toHaveBeenCalledWith('/memory/post-turn/retry-failed', { limit: 100 });
    post.mockResolvedValue(response({ queued_count: '100', remaining_count: 2 }));
    await expect(memoryApi.retryFailedPostTurn()).rejects.toThrow();
  });

  it.each(invalidFields)('rejects malformed display fields in pending proposals: %j', async (invalid) => {
    vi.spyOn(api, 'get').mockResolvedValue(response({ items: [{ review_id: 'review-strawberry', proposed: { ...fact, ...invalid } }], total: 1 }));
    await expect(memoryApi.listPendingReviews()).rejects.toThrow();
  });

  it.each(invalidFields)('rejects malformed display fields after confirmation: %j', async (invalid) => {
    vi.spyOn(api, 'patch').mockResolvedValue(response({ ...fact, ...invalid }));
    await expect(memoryApi.submitAssertionFeedback('assert-strawberry', 'confirmed')).rejects.toThrow();
  });

  it('narrows previews to readable event data and honors the requested dialogue scope', async () => {
    const original = { event_id: 'song', content: 'Humming on the ferry' };
    const chat = { event_id: 'question', content: 'What was that song?', conversation_only: true };
    const post = vi.spyOn(api, 'post').mockResolvedValue(response({
      l1_events: [{ ...original, assertion_id: 'unrelated' }, chat],
      l2_assertions: [{ assertion_id: 'unrelated' }],
      trace: { diagnostics: 'not for display' },
    }));
    const { signal } = new AbortController();
    await expect(memoryApi.previewSearch('ferry', { signal, include_conversation: false }))
      .resolves.toEqual({ l1_events: [original] });
    expect(post).toHaveBeenCalledWith('/memory/search/preview', {
      query: 'ferry', limit: 20, include_conversation: false,
    }, { signal, timeout: 5_000 });
    await expect(memoryApi.previewSearch('ferry', { signal, include_conversation: true }))
      .resolves.toEqual({ l1_events: [original, chat] });
  });

  it.each([
    { content: 'missing id' },
    { event_id: 'bad', content: ' ' },
    { event_id: 'gone', content: 'withdrawn', deleted_at: 123 },
    { event_id: 'bad', content: 'untrusted flag', conversation_only: 1 },
  ])('rejects malformed or deleted preview rows: %j', async row => {
    vi.spyOn(api, 'post').mockResolvedValue(response({ l1_events: [row] }));
    await expect(memoryApi.previewSearch('ferry', {
      signal: new AbortController().signal, include_conversation: false,
    })).rejects.toThrow();
  });

  it.each([
    { model_budget: { degraded: 'false' } },
    { recall_issues: ['skipped'] },
    { recall_issues: 'expansion_incomplete' },
    { grounding_filter: { applied: 0 } },
    { assertion_semantic_incomplete: 'false' },
  ])('rejects malformed search coverage: %j', async trace => {
    vi.spyOn(api, 'post').mockResolvedValue(response({ trace }));
    await expect(memoryApi.search('ferry')).rejects.toThrow();
  });

  it.each(['experience_recall', 'cross_session', 'temporal_compare', 'activity_summary'] as const)(
    'passes the requested %s retrieval mode to search',
    async query_mode => {
      const post = vi.spyOn(api, 'post').mockResolvedValue(response({ trace: {} }));
      await memoryApi.search('trip', { query_mode });
      expect(post).toHaveBeenCalledWith('/memory/search', { query: 'trip', query_mode, limit: 20 }, expect.anything());
    },
  );

  it('preserves typed coverage issues alongside the diagnostic trace', async () => {
    const trace = {
      recall_issues: ['expansion_incomplete', 'relevance_unverified', 'vector_unavailable', 'retrieval_incomplete'],
      grounding_filter: { applied: false, degraded_reason: 'llm_timeout' },
      model_budget: { degraded: true, attempts: 2 },
    };
    vi.spyOn(api, 'post').mockResolvedValue(response({ trace }));
    await expect(memoryApi.search('ferry')).resolves.toEqual({ trace });
  });

  it('sends a continuation outside the URL and rejects invalid archive coverage', async () => {
    const post = vi.spyOn(api, 'post').mockResolvedValue(response({ trace: { archive_coverage: {
      status: 'complete', reason: 'range', scanned_files: 0, total_candidate_files: 0,
      scanned_rows: 0, errors: 0, oldest_scanned_ts: null, budget_exhausted: false,
      next_cursor: '../bad',
    } } }));
    const options = { include_conversation: true, archive_cursor: 'A'.repeat(32) };
    const { signal } = new AbortController();
    await expect(memoryApi.search('ferry', { ...options, signal })).rejects.toThrow();
    expect(post).toHaveBeenCalledWith('/memory/search', { ...options, query: 'ferry', limit: 20 }, { signal, timeout: 90_000 });
  });

  it.each(invalidFields)('rejects incomplete fact contracts in search results: %j', async (invalid) => {
    vi.spyOn(api, 'post').mockResolvedValue(response({ l2_assertions: [{ ...fact, ...invalid }] }));
    await expect(memoryApi.search('草莓')).rejects.toThrow();
  });

  it('requires privacy and version fields for pending decisions and sends the displayed version', async () => {
    const get = vi.spyOn(api, 'get').mockResolvedValue(response({ items: [fact], total: 1 }));
    await expect(memoryApi.getL2Assertions({ pending_group: 'decision' })).rejects.toThrow();
    get.mockResolvedValue(response({ items: [{ ...fact, private: true, updated_at: 42.1 }], total: 1 }));
    const result = await memoryApi.getL2Assertions({ pending_group: 'decision' });
    expect(result.items[0].private).toBe(true);
    const patch = vi.spyOn(api, 'patch').mockResolvedValue(response(fact));
    await memoryApi.submitAssertionFeedback('a', 'confirmed', 42.1);
    expect(patch).toHaveBeenCalledWith('/memory/l2/assertions/a/feedback', {
      feedback: 'confirmed', expected_updated_at: 42.1,
    });
  });

  it('retains complete facts and their independent semantic correction values', async () => {
    const list = { items: [fact], total: 1, limit: 10, offset: 0 };
    vi.spyOn(api, 'get').mockResolvedValue({ success: true, message: 'ok', data: list });
    const result = await memoryApi.getL2Assertions();
    expect(result).toEqual(list);
    expect(result.items[0].trait_value).toBe('like');
    expect(result.items[0].display_text).toBe('用户喜欢草莓。');
    expect(result.items[0].target_entity_name).toBe('草莓');
    expect(result.items[0].value_options).toEqual(['like', 'dislike']);
  });

  it.each([
    ['partial', '用户喜欢尚未解析的对象。'],
    ['unavailable', '完整事实暂不可用'],
  ] as const)('preserves explicit %s host presentation without filling missing names or summaries', async (display_status, display_text) => {
    const unresolved = { ...fact, display_text, display_status, entity_name: null, target_entity_name: null, natural_summary: null, value_options: null };
    vi.spyOn(api, 'patch').mockResolvedValue(response(unresolved));
    expect(await memoryApi.submitAssertionFeedback('assert-strawberry', 'confirmed')).toEqual(unresolved);
  });

  it('rejects malformed conflict comparison display fields', async () => {
    vi.spyOn(api, 'patch').mockResolvedValue(response({ ...fact, conflict_context: { previous_display_text: 42 } }));
    await expect(memoryApi.submitAssertionFeedback('assert-strawberry', 'confirmed')).rejects.toThrow();
  });
});


describe('correction and portrait display response boundaries', () => {
  afterEach(() => vi.restoreAllMocks());
  const response = (data: unknown) => ({ success: true, message: 'ok', data });
  const request: MemoryCorrectionRequest = {
    request_id: 'correct-strawberry', target: { kind: 'assertion', id: 'strawberry' },
    correction_kind: 'record_error', replacement: { value: 'dislike' },
  };

  it.each([
    { current_claim: { display_text: 42 } },
    { correction: { before: { display_text: ['用户喜欢草莓。'] } } },
    { correction: { replacement: { value_options: 'like' } } },
  ])('rejects invalid comparison text or semantic choices in command responses: %j', async (invalid) => {
    vi.spyOn(api, 'post').mockResolvedValue(response({ correction: {}, ...invalid }));
    await expect(memoryApi.applyCorrection(request)).rejects.toThrow();
    await expect(memoryApi.revertCorrection('correction-1', 'revert-1', 'assertion')).rejects.toThrow();
  });

  it.each([
    { versions: [{ display_text: false }] },
    { corrections: [{ before: { target_entity_name: [] } }] },
    { corrections: [{ replacement: { value_options: ['like', {}] } }] },
  ])('rejects invalid presentation fields in correction history: %j', async (invalid) => {
    vi.spyOn(api, 'get').mockResolvedValue(response({ versions: [], corrections: [], ...invalid }));
    await expect(memoryApi.getCorrectionHistory('assertion', 'strawberry')).rejects.toThrow();
  });

  it('preserves host correction text, semantic values, and options independently', async () => {
    const payload = {
      correction: {
        before: { trait_value: 'like', display_text: '用户喜欢草莓。', display_status: 'complete' as const },
        replacement: { value: 'dislike', display_text: '用户不喜欢草莓。', display_status: 'complete' as const, value_options: ['like', 'dislike'] },
      },
      current_claim: { trait_value: 'dislike', display_text: '用户不喜欢草莓。', display_status: 'complete' as const, value_options: ['like', 'dislike'] },
    };
    vi.spyOn(api, 'post').mockResolvedValue(response(payload));
    expect(await memoryApi.applyCorrection(request)).toEqual(payload);
  });

  it.each(['world', 'review', 'recent'] as const)('validates portrait correction fields in %s items', async (group) => {
    const view = { world: { groups: [] as Array<{ items: unknown[] }> }, review: { items: [] as unknown[] }, recent: { items: [] as unknown[] } };
    const item = { assertion_id: 'assert-strawberry', display_status: 'complete', correction_value: 'like', correction_trait_name: 'preference.affinity', correction_value_options: { 0: 'like' } };
    if (group === 'world') view.world.groups.push({ items: [item] });
    else view[group].items.push(item);
    vi.spyOn(api, 'get').mockResolvedValue(response({ self_view: view }));
    await expect(memoryPortraitSelfApi.get('local_user')).rejects.toThrow();
  });

  it('preserves portrait natural text separately from nullable correction metadata', async () => {
    const item = { assertion_id: 'assert-strawberry', display_status: 'complete', text: '用户喜欢草莓。', correction_value: 'like', correction_trait_name: 'preference.affinity', correction_value_options: ['like', 'dislike'] };
    const payload = { self_view: { world: { groups: [{ items: [item] }] }, review: { items: [] }, recent: { items: [] } } };
    vi.spyOn(api, 'get').mockResolvedValue(response(payload));
    expect(await memoryPortraitSelfApi.get('local_user')).toEqual(payload);
  });

  it.each([
    { display_status: undefined },
    { display_status: 'tentative' },
    { correction_value: undefined },
    { correction_trait_name: '' },
    { correction_value_options: undefined },
  ])('rejects assertion-backed portrait items with incomplete display metadata: %j', async (invalid) => {
    const item = {
      assertion_id: 'assert-strawberry', display_status: 'complete', text: '用户喜欢草莓。',
      correction_value: 'like', correction_trait_name: 'preference.affinity', correction_value_options: ['like', 'dislike'],
      ...invalid,
    };
    const payload = { self_view: { world: { groups: [{ items: [item] }] }, review: { items: [] }, recent: { items: [] } } };
    vi.spyOn(api, 'get').mockResolvedValue(response(payload));
    await expect(memoryPortraitSelfApi.get('local_user')).rejects.toThrow();
  });
});
