import { entityIdentityApi } from '@/api/modules/entityIdentity';
import { memoryFactCases, strawberryAssertion } from './fixtures/memoryFacts';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { toast } from 'sonner';
import { MemoryRouter } from 'react-router';

import { MemoryPendingPage } from '@/pages/memory-pages/MemoryPendingPage';
import { memoryApi } from '@/api/modules/memory';
import { api } from '@/api/client';
import { memoryStoriesApi } from '@/api/modules/memoryStories';
import { dismissNotification, listNotifications, resolveConflict } from '@/api/modules/notifications';

vi.mock('@/api/modules/entityIdentity', () => ({ entityIdentityApi: { reviews: vi.fn().mockResolvedValue({ items: [], total: 0 }), reject: vi.fn(), keep: vi.fn() } }));

vi.mock('sonner', () => ({ toast: { error: vi.fn(), success: vi.fn(), warning: vi.fn() } }));

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, opts?: Record<string, unknown>) => {
      const labels: Record<string, string> = {
        'memory.nav.pending': '待确认',
        'memory.identity.reviewTitle': '实体分类',
        'memory.identity.currentType': '当前：{{type}}',
        'memory.identity.suggestedType': '建议：{{type}}',
        'memory.identity.keepNamedType': '保留“{{type}}”',
        'memory.identity.typePreview': '将“{{name}}”从“{{from}}”改为“{{to}}”。',
        'memory.entityTypes.other': '其他',
        'memory.entityTypes.food': '食物',
        'memory.pending.title': '待确认',
        'memory.pending.subtitle': '需要你判断的记忆线索都在这里。',
        'memory.pending.totalCount': '{{count}} 条',
        'memory.pending.filters.all': '全部',
        'memory.pending.filters.memory': '影响记忆',
        'memory.pending.filters.observations': '总结复核',
        'memory.pending.groups.memory.title': '影响记忆',
        'memory.pending.groups.memory.description': '这些会直接影响 Magi 之后怎么理解你',
        'memory.pending.groups.observations.title': '总结复核',
        'memory.pending.groups.observations.description': '确认这些阶段总结是否说准了',
        'memory.pending.sections.profile': '关于你的判断',
        'memory.pending.sections.summaries': '待确认记忆',
        'memory.pending.sections.conflicts': '偏好冲突',
        'memory.pending.emptyTitle': '现在没有需要处理的内容',
        'memory.pending.emptyBody': 'Magi 有新的判断时会放到这里。',
        'memory.pending.actions.confirm': '确认',
        'memory.pending.actions.confirmReview': '是的',
        'memory.pending.actions.editReview': '修改',
        'memory.pending.actions.confirmJudgment': '是的',
        'memory.pending.actions.reject': '不对',
        'memory.pending.actions.confirmObservation': '说得对',
        'memory.pending.actions.rejectObservation': '不太对',
        'memory.pending.actions.acceptConflict': '采用新记忆',
        'memory.pending.actions.keepExisting': '保留旧记忆',
        'memory.pending.meta.assertion': '关于你的判断',
        'memory.pending.meta.preMaterializationReview': '写入前确认',
        'memory.pending.meta.conflict': '偏好冲突',
        'memory.pending.meta.summary': '总结',
        'memory.pending.assertions.tentativeTitle': '我整理出一个关于你的判断：「{{value}}」',
        'memory.pending.assertions.unknownValue': '这条记忆判断',
        'memory.pending.assertions.tentativeBody': '这个判断对吗？',
        'memory.pending.assertions.conflictTitle': '我发现「{{value}}」这个判断和新的证据有冲突',
        'memory.pending.assertions.conflictBody': '需要你确认它是否还应该影响 Magi 对你的理解。',
        'memory.pending.assertions.conflictPairTitle': '「{{oldValue}}」和「{{newValue}}」这两个判断对不上',
        'memory.pending.assertions.conflictPairBody': '旧判断是「{{oldValue}}」，新证据更支持「{{newValue}}」。请确认旧判断是否还准确。',
        'memory.pending.assertions.uncertainTitle': '我对「{{value}}」这个判断没把握',
        'memory.pending.assertions.uncertainBody': '证据还不够一致，但没有明确的相反判断。请确认它准不准。',
        'memory.pending.assertions.traitBody': '判断类型：{{trait}}',
        'memory.pages.knowledge.readable.assertions.communication_address_preferred': '你希望我称呼你为“{{value}}”。',
        'memory.pending.conflictMeta': '和已有记忆不一致',
        'memory.pending.evidenceCount': '{{count}} 条证据',
        'memory.pending.claimCount': '{{count}} 条来源判断',
        'memory.pending.reviews.title': '你希望 Magi 记住「{{value}}」吗？',
        'memory.pending.reviews.body': '这条内容可能会影响 Magi 之后对你的理解，需要你先确认。',
        'memory.pending.reviews.unknownValue': '这条内容',
        'memory.pending.planBatch.title': '哪些计划现在仍然有效？',
        'memory.pending.planBatch.body': '选择仍然有效的计划。未选择的会继续保留在这里。',
        'memory.pending.planBatch.selectAll': '全选',
        'memory.pending.planBatch.clearSelection': '取消全选',
        'memory.pending.planBatch.confirmSelected': '确认选中的 {{count}} 项',
        'memory.pending.planBatch.selectLabel': '选择计划：{{value}}',
        'memory.pending.reviewEdit.title': '修改后确认',
        'memory.pending.reviewEdit.description': '修改你想让 Magi 记住的内容。',
        'memory.pending.reviewEdit.valueLabel': '记忆内容',
        'memory.pending.reviewEdit.summaryLabel': '补充说明（可选）',
        'memory.pending.reviewEdit.summaryPlaceholder': '用一句话说明这条记忆',
        'memory.pending.reviewEdit.confirm': '确认并写入',
        'common.cancel': '取消',
        'common.close': '关闭',
      };
      let result = labels[key] ?? key;
      if (opts) {
        for (const [name, value] of Object.entries(opts)) {
          result = result.replace(`{{${name}}}`, String(value));
        }
      }
      return result;
    },
    i18n: { language: 'zh-CN' },
  }),
}));

vi.mock('@/api/modules/memory', async () => {
  const actual = await vi.importActual<typeof import('@/api/modules/memory')>('@/api/modules/memory');
  return {
    ...actual,
    memoryApi: {
      getL2Assertions: vi.fn(),
      listPendingReviews: vi.fn(),
      resolvePendingReview: vi.fn(),
      submitAssertionFeedback: vi.fn(),
      applyCorrection: vi.fn(),
    },
  };
});

vi.mock('@/api/modules/memoryStories', () => ({
  memoryStoriesApi: {
    list: vi.fn(),
    review: vi.fn(),
  },
}));

vi.mock('@/api/modules/notifications', () => ({
  dismissNotification: vi.fn(),
  listNotifications: vi.fn(),
  resolveConflict: vi.fn(),
}));

const dashboardPayload = {
  pending_assertions: {
    items: [
      {
        assertion_id: 'assert-1',
        updated_at: 42,
        private: false,
        entity_id: 'user:self',
        entity_type: 'user',
        trait_family: 'preference_profile',
        trait_name: '关注方向',
        trait_value: '本地优先的记忆系统',
        display_text: '用户关注本地优先的记忆系统。', display_status: 'complete' as const,
        confidence_score: 0.52,
        evidence_events: ['evt-1', 'evt-2'],
        validation_state: 'tentative',
        volatility_index: 0.4,
        source_domain: 'conversation',
        inference_depth: 'semantic',
        first_inferred_at: 1710000000,
        last_validated_at: 1710000000,
        user_feedback: null,
        user_feedback_at: null,
        status: 'tentative',
      },
    ],
    total: 1,
    limit: 25,
    offset: 0,
  },
};

const storyPayload = {
  items: [
    {
      summary_id: 'story-1',
      summary_type: 'insight',
      summary_category: 'state_change',
      title: '最近更关注记忆产品',
      content: 'Magi 觉得你这几天更常讨论记忆页面和用户校准。',
      period_start: 1710000000,
      period_end: 1710003600,
      updated_at: 1710003600,
      review_state: 'pending_confirmation',
      insight_key: 'state:memory',
      insight_metadata: {},
      evidence_event_count: 4,
      feed_group: 'memory_update',
      summary_feed_visible: false,
      featured_rank: null,
      display_timestamp: 1710003600,
      preview_text: '最近更关注记忆产品',
      detail_lead_text: 'Magi 觉得你这几天更常讨论记忆页面和用户校准。',
    },
    {
      summary_id: 'story-2',
      summary_type: 'insight',
      summary_category: 'trend_shift',
      title: '趋势观察',
      content: '最近持续关注：Codex、DeepSeek。',
      period_start: 1710000000,
      period_end: 1710003600,
      updated_at: 1710003550,
      review_state: 'pending_confirmation',
      insight_key: 'trend:memory',
      insight_metadata: {},
      evidence_event_count: 6,
      feed_group: 'observations',
      summary_feed_visible: true,
      featured_rank: null,
      display_timestamp: 1710003600,
      preview_text: '趋势观察',
      detail_lead_text: '最近持续关注：Codex、DeepSeek。',
    },
    {
      summary_id: 'story-3',
      summary_type: 'temporal',
      summary_category: 'day',
      title: '普通总结',
      content: '已经处理过的总结。',
      period_start: 1710000000,
      period_end: 1710003600,
      updated_at: 1710003500,
      review_state: 'neutral',
      insight_key: null,
      insight_metadata: {},
      evidence_event_count: 1,
      feed_group: 'periodic',
      summary_feed_visible: true,
      featured_rank: null,
      display_timestamp: 1710003600,
      preview_text: '普通总结',
      detail_lead_text: '已经处理过的总结。',
    },
  ],
  total: 2,
  limit: 50,
  offset: 0,
  stats: {
    highlights: 1,
    periodic: 1,
    observations: 1,
    tasks: 0,
  },
};

const notificationPayload = {
  items: [
    {
      id: 42,
      kind: 'suggestion',
      dedupe_key: 'profile_conflict:preference.affinity:food:opaque',
      title: '有两条记忆需要核对',
      body: '已有记录：用户最近不喜欢草莓。\n待确认候选：用户最近喜欢草莓。',
      payload: {
        conflict_type: 'profile_conflict',
        shadow_id: 'assert-shadow-1',
        authoritative_id: 'assert-old-1',
        authoritative_value: 'dislike',
        inferred_value: 'like',
        trait_name: 'preference.affinity',
        entity_id: 'user:self',
      },
      status: 'unread',
      created_at_ms: 1710000000000,
      read_at_ms: null,
    },
  ],
  total: 1, unread_count: 1,
};


function mockDecisionPage(data: { pending_assertions: unknown }) {
  vi.mocked(memoryApi.getL2Assertions).mockImplementation(async (params) => (
    params?.pending_group === 'observation'
      ? { items: [], total: 0, limit: 25, offset: 0 }
      : data.pending_assertions
  ) as never);
}

function emptyPersonalQueues() {
  mockDecisionPage({
    pending_assertions: { items: [], total: 0, limit: 25, offset: 0 },
  } as never);
  vi.mocked(memoryStoriesApi.list).mockResolvedValue({
    ...storyPayload,
    items: [], total: 0,
  } as never);
  vi.mocked(listNotifications).mockResolvedValue({
    items: [],
    total: 0, unread_count: 0,
  } as never);
}

const renderPage = () =>
  render(
    <MemoryRouter>
      <MemoryPendingPage />
    </MemoryRouter>
  );

describe('MemoryPendingPage', () => {
  afterEach(() => vi.restoreAllMocks());

  beforeEach(() => {
    vi.mocked(entityIdentityApi.reviews).mockResolvedValue({ items: [], total: 0 });
    vi.clearAllMocks();
    mockDecisionPage(dashboardPayload as never);
    vi.mocked(memoryApi.listPendingReviews).mockResolvedValue({ items: [], total: 0 });
    vi.mocked(memoryApi.resolvePendingReview).mockImplementation(async (id) => {
      const page = await memoryApi.listPendingReviews();
      vi.mocked(memoryApi.listPendingReviews).mockResolvedValue({ items: page.items.filter((item) => item.review_id !== id), total: page.total - 1 });
      return { review_id: id, status: 'confirmed', version: 2, assertion_id: 'assert-review-1' };
    });
    vi.mocked(memoryStoriesApi.list).mockResolvedValue({ ...storyPayload, items: storyPayload.items.filter((item) => item.summary_id === 'story-1'), total: 1 } as never);
    vi.mocked(listNotifications).mockImplementation(async (params) => (
      params?.deferred ? { items: [], total: 0, unread_count: 0 } : notificationPayload
    ) as never);
    vi.mocked(memoryApi.submitAssertionFeedback).mockImplementation(async () => {
      mockDecisionPage({ ...dashboardPayload, pending_assertions: { items: [], total: 0 } } as never);
      return dashboardPayload.pending_assertions.items[0] as never;
    });
    vi.mocked(memoryApi.applyCorrection).mockResolvedValue({
      correction: {
        correction_id: 'correction-1',
        correction_kind: 'record_error',
        created_at: 1710000001,
        state: 'active',
      },
      current_claim: null,
      derivation_state: 'completed',
      created: true,
    });
    vi.mocked(resolveConflict).mockImplementation(async () => {
      vi.mocked(listNotifications).mockResolvedValue({ items: [], total: 0, unread_count: 0 });
    });
    vi.mocked(memoryStoriesApi.review).mockImplementation(async () => {
      vi.mocked(memoryStoriesApi.list).mockResolvedValue({ ...storyPayload, items: [], total: 0 } as never);
      return { ok: true, summary_id: 'story-1', review_state: 'confirmed' };
    });
  });

  it('shows the sole personal category without loading operator classifications', async () => {
    emptyPersonalQueues();
    vi.mocked(memoryStoriesApi.list).mockResolvedValue({ ...storyPayload, items: [storyPayload.items[0]], total: 1 } as never);
    renderPage();
    const section = await screen.findByRole('region', { name: '总结复核' });
    expect(within(section).getByText('1')).toBeInTheDocument();
    expect(screen.queryByTestId('memory-sub-toolbar')).not.toBeInTheDocument();
    expect(screen.queryByRole('region', { name: '实体分类' })).not.toBeInTheDocument();
    expect(entityIdentityApi.reviews).not.toHaveBeenCalled();
  });

  it('returns to all personal categories after clearing the selected story', async () => {
    renderPage();
    await userEvent.click(await screen.findByRole('button', { name: /总结复核/ }));
    await userEvent.click(within(screen.getByTestId('pending-story-story-1')).getByRole('button', { name: '不太对' }));
    expect(await screen.findByRole('heading', { name: '影响记忆' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /全部/ })).toBeNull();
  });

  it('collects pending items into grouped confirmation lanes without the old page header', async () => {
    renderPage();

    expect(await screen.findByRole('heading', { name: '影响记忆' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { level: 1, name: '待确认' })).toBeInTheDocument();
    expect(screen.getByTestId('memory-sub-toolbar')).toContainElement(screen.getByTestId('pending-filter-pills'));
    expect(screen.getByTestId('memory-page-container')).toHaveClass('max-w-[960px]', 'px-4', 'py-4');
    expect(screen.queryByTestId('memory-page-header')).not.toBeInTheDocument();
    expect(screen.getByText('这些会直接影响 Magi 之后怎么理解你')).toBeInTheDocument();
    expect(screen.getByText('用户关注本地优先的记忆系统。')).toBeInTheDocument();
    expect(screen.getByText('这个判断对吗？')).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: '总结复核' })).not.toBeInTheDocument();
    expect(screen.getByTestId('pending-conflict-42')).toHaveTextContent('已有记录：用户最近不喜欢草莓。 待确认候选：用户最近喜欢草莓。');
    await userEvent.click(screen.getByRole('button', { name: /总结复核/ }));
    expect(screen.getByText('最近更关注记忆产品')).toBeInTheDocument();
    expect(screen.queryByText('观察')).not.toBeInTheDocument();
    expect(screen.queryByText('趋势观察')).not.toBeInTheDocument();
    expect(screen.queryByText('最近持续关注：Codex、DeepSeek。')).not.toBeInTheDocument();
    expect(screen.queryByText('普通总结')).not.toBeInTheDocument();
    expect(memoryApi.getL2Assertions).toHaveBeenCalledWith({ pending_group: 'decision', limit: 25, offset: 0 });
    expect(memoryApi.listPendingReviews).toHaveBeenCalledWith(25, 0);
    expect(memoryStoriesApi.list).toHaveBeenCalledWith({ limit: 25, offset: 0, surface: 'all', group: 'memory_update', review_state: 'pending_confirmation' });
    expect(listNotifications).toHaveBeenCalled();
  });

  it.each([
    '已有记录：用户最近不喜欢草莓。\n待确认候选：用户最近喜欢草莓。',
    '已有记录：这条记录缺少完整事实描述。\n待确认候选：用户最近喜欢草莓。',
  ])('renders projected stored conflict facts without exposing resolution values: %s', async (body) => {
    vi.mocked(listNotifications).mockResolvedValue({
      ...notificationPayload,
      items: [{ ...notificationPayload.items[0], body }],
    } as never);
    renderPage();
    const card = await screen.findByTestId('pending-conflict-42');
    expect(card).toHaveTextContent(body.replace('\n', ' '));
    expect(card).not.toHaveTextContent(/\blike\b|\bdislike\b|preference.affinity|food:opaque/);
    expect(within(card).getByText('和已有记忆不一致')).toBeInTheDocument();
    expect(within(card).getByRole('button', { name: '采用新记忆' })).toBeEnabled();
    expect(within(card).getByRole('button', { name: '保留旧记忆' })).toBeEnabled();
  });

  it('edits and confirms a pre-materialization review through the shared lane', async () => {
    const review = {
      review_id: 'review-1',
      subject_id: 'user:self',
      kind: 'goal_currentness',
      slot_key: 'goal-slot:seaside',
      value_fingerprint: 'goal-value:seaside',
      semantic_lineage_key: 'goal-lineage:seaside',
      claim_ids: ['claim-1'],
      reason_code: 'goal_ambiguous_time',
      proposed: {
        trait_value: '秋天去海边',
        natural_summary: '你提到想在秋天去海边，但具体年份还不明确。',
        display_text: '你提到想在秋天去海边，但具体年份还不明确。', display_status: 'complete',
      },
      route_contract_version: 5,
      evidence_rule_version: 2,
      source_generation: 0,
      status: 'pending',
      version: 1,
      created_at: 1710000000,
      updated_at: 1710000000,
    };
    vi.mocked(memoryApi.listPendingReviews).mockResolvedValue({
      items: [review],
      total: 1,
    } as never);
    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByRole('button', { name: /总结复核/ }));

    const card = await screen.findByTestId('pending-review-review-1');
        expect(within(card).getByText('你提到想在秋天去海边，但具体年份还不明确。')).toBeInTheDocument();
    expect(within(card).getByRole('button', { name: '是的' })).toBeInTheDocument();
    expect(within(card).getByRole('button', { name: '不对' })).toBeInTheDocument();

    await user.click(within(card).getByRole('button', { name: '修改' }));
    const input = await screen.findByLabelText('记忆内容');
    await user.clear(input);
    await user.type(input, '明年春天去海边');
    await user.click(screen.getByRole('button', { name: '确认并写入' }));

    await waitFor(() => {
      expect(memoryApi.resolvePendingReview).toHaveBeenCalledWith('review-1', {
        action: 'confirm_with_edit',
        expected_version: 1,
        edit: {
          trait_value: '明年春天去海边',
        },
      });
    });
    expect(screen.queryByTestId('pending-review-review-1')).not.toBeInTheDocument();
  });

  it('batch confirms only the selected current-plan reviews', async () => {
    const reviews = [
      {
        review_id: 'review-plan-1',
        subject_id: 'user:self',
        kind: 'goal_currentness',
        slot_key: 'goal-slot:seaside',
        value_fingerprint: 'goal-value:seaside',
        semantic_lineage_key: 'goal-lineage:seaside',
        claim_ids: ['claim-1'],
        reason_code: 'goal_low_time_confidence',
        proposed: { trait_value: '去海边旅行', display_text: '用户曾计划去海边旅行。', display_status: 'complete' as const },
        route_contract_version: 5,
        evidence_rule_version: 2,
        source_generation: 0,
        status: 'pending',
        version: 1,
        created_at: 1710000000,
        updated_at: 1710000000,
      },
      {
        review_id: 'review-plan-2',
        subject_id: 'user:self',
        kind: 'goal_currentness',
        slot_key: 'goal-slot:lamp',
        value_fingerprint: 'goal-value:lamp',
        semantic_lineage_key: 'goal-lineage:lamp',
        claim_ids: ['claim-2'],
        reason_code: 'goal_low_time_confidence',
        proposed: { trait_value: '更换书桌灯', display_text: '用户曾计划更换书桌灯。', display_status: 'complete' as const },
        route_contract_version: 5,
        evidence_rule_version: 2,
        source_generation: 0,
        status: 'pending',
        version: 3,
        created_at: 1710000001,
        updated_at: 1710000001,
      },
    ];
    vi.mocked(memoryApi.listPendingReviews).mockResolvedValue({ items: reviews, total: 2 } as never);
    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByRole('button', { name: /总结复核/ }));

    expect(await screen.findByText('哪些计划现在仍然有效？')).toBeInTheDocument();
    await user.click(screen.getByRole('checkbox', { name: '选择计划：用户曾计划去海边旅行。' }));
    await user.click(screen.getByRole('button', { name: '确认选中的 1 项' }));

    await waitFor(() => {
      expect(memoryApi.resolvePendingReview).toHaveBeenCalledTimes(1);
    });
    expect(memoryApi.resolvePendingReview).toHaveBeenCalledWith('review-plan-1', {
      action: 'confirm',
      expected_version: 1,
    });
    expect(screen.queryByTestId('pending-review-review-plan-1')).not.toBeInTheDocument();
    expect(screen.getByTestId('pending-review-review-plan-2')).toBeInTheDocument();
  });

  it('keeps failed plan confirmations available after a partial batch result', async () => {
    const reviews = [
      {
        review_id: 'review-plan-ok', subject_id: 'user:self', kind: 'goal_currentness',
        slot_key: 'goal-slot:ok', value_fingerprint: 'goal-value:ok', semantic_lineage_key: 'goal-lineage:ok',
        claim_ids: ['claim-ok'], reason_code: 'goal_low_time_confidence',
        proposed: { trait_value: '整理书架', display_text: '用户计划整理书架。', display_status: 'complete' }, route_contract_version: 5, evidence_rule_version: 2,
        source_generation: 0, status: 'pending', version: 1, created_at: 1710000000, updated_at: 1710000000,
      },
      {
        review_id: 'review-plan-failed', subject_id: 'user:self', kind: 'goal_currentness',
        slot_key: 'goal-slot:failed', value_fingerprint: 'goal-value:failed', semantic_lineage_key: 'goal-lineage:failed',
        claim_ids: ['claim-failed'], reason_code: 'goal_low_time_confidence',
        proposed: { trait_value: '学习摄影', display_text: '用户计划学习摄影。', display_status: 'complete' }, route_contract_version: 5, evidence_rule_version: 2,
        source_generation: 0, status: 'pending', version: 2, created_at: 1710000001, updated_at: 1710000001,
      },
    ];
    vi.mocked(memoryApi.listPendingReviews).mockResolvedValue({ items: reviews, total: 2 } as never);
    vi.mocked(memoryApi.resolvePendingReview).mockImplementation(async (reviewId) => {
      if (reviewId === 'review-plan-failed') throw new Error('stale review');
      vi.mocked(memoryApi.listPendingReviews).mockResolvedValue({ items: reviews.filter((item) => item.review_id !== reviewId), total: 1 } as never);
      return { review_id: reviewId, status: 'confirmed', version: 2, assertion_id: 'assert-ok' };
    });
    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByRole('button', { name: /总结复核/ }));

    await screen.findByText('哪些计划现在仍然有效？');
    await user.click(screen.getByRole('button', { name: '全选' }));
    await user.click(screen.getByRole('button', { name: '确认选中的 2 项' }));

    await waitFor(() => {
      expect(screen.queryByTestId('pending-review-review-plan-ok')).not.toBeInTheDocument();
    });
    expect(screen.getByTestId('pending-review-review-plan-failed')).toBeInTheDocument();
  });

  it('explains conflicted L2 assertions without exposing internal trait identifiers', async () => {
    mockDecisionPage({
      pending_assertions: {
        items: [
          {
            assertion_id: 'assert-conflict',
            entity_id: 'user:self',
            entity_type: 'user',
            trait_family: 'preference_profile',
            trait_name: 'interest.frank_wang-7efea7',
            trait_value: '阿里巴巴集团',
            display_text: '用户关注阿里巴巴集团。', display_status: 'complete',
            confidence_score: 0.35,
            evidence_events: ['evt-1', 'evt-2', 'evt-3', 'evt-4', 'evt-5'],
            validation_state: 'contradicted',
            volatility_index: 0.4,
            source_domain: 'external_activity',
            inference_depth: 'topology_only',
            first_inferred_at: 1710000000,
            last_validated_at: 1710000000,
            user_feedback: null,
            user_feedback_at: null,
            status: 'contradicted',
            conflict_context: {
              kind: 'superseded_by_assertion',
              previous_assertion_id: 'assert-conflict',
              previous_value: '阿里巴巴集团',
              previous_display_text: '用户关注阿里巴巴集团。',
              current_assertion_id: 'assert-current',
              current_value: 'Frank Wang',
              current_display_text: '用户关注 Frank Wang。',
            },
          },
          {
            assertion_id: 'assert-conflict-no-value',
            entity_id: 'user:self',
            entity_type: 'user',
            trait_family: 'preference_profile',
            trait_name: 'interest.frank_wang-7efea7',
            trait_value: '',
            display_text: '完整事实暂不可用', display_status: 'unavailable',
            confidence_score: 0.35,
            evidence_events: ['evt-1'],
            validation_state: 'contradicted',
            volatility_index: 0.4,
            source_domain: 'external_activity',
            inference_depth: 'topology_only',
            first_inferred_at: 1710000000,
            last_validated_at: 1710000000,
            user_feedback: null,
            user_feedback_at: null,
            status: 'contradicted',
          },
        ],
        total: 2,
        limit: 25,
        offset: 0,
      },
    } as never);

    renderPage();

    const card = await screen.findByTestId('pending-assertion-assert-conflict');
    expect(within(card).getByText('「用户关注阿里巴巴集团。」和「用户关注 Frank Wang。」这两个判断对不上')).toBeInTheDocument();
    expect(within(card).getByText('旧判断是「用户关注阿里巴巴集团。」，新证据更支持「用户关注 Frank Wang。」。请确认旧判断是否还准确。')).toBeInTheDocument();
    expect(card.textContent).not.toContain('interest.frank_wang-7efea7');

    const fallbackCard = await screen.findByTestId('pending-assertion-assert-conflict-no-value');
    expect(within(fallbackCard).getByText('完整事实暂不可用')).toBeInTheDocument();
    expect(within(fallbackCard).getByText('证据还不够一致，但没有明确的相反判断。请确认它准不准。')).toBeInTheDocument();
    expect(fallbackCard.textContent).not.toContain('interest.frank_wang-7efea7');
  });

  it('renders communication assertions as address preferences instead of interests', async () => {
    mockDecisionPage({
      pending_assertions: {
        items: [
          {
            assertion_id: 'assert-address',
            entity_id: 'user:self',
            entity_type: 'user',
            trait_family: 'communication_profile',
            trait_name: 'communication.address.preferred',
            trait_value: '子涵',
            display_text: '你希望我称呼你为“子涵”。', display_status: 'complete' as const,
            confidence_score: 0.52,
            evidence_events: ['evt-1'],
            validation_state: 'tentative',
            volatility_index: 0.2,
            source_domain: 'conversation',
            inference_depth: 'semantic',
            first_inferred_at: 1710000000,
            last_validated_at: 1710000000,
            user_feedback: null,
            user_feedback_at: null,
            status: 'tentative',
          },
        ],
        total: 1,
        limit: 25,
        offset: 0,
      },
    } as never);

    renderPage();

    const card = await screen.findByTestId('pending-assertion-assert-address');
    expect(within(card).getByText('你希望我称呼你为“子涵”。')).toBeInTheDocument();
    expect(within(card).getByText('这个判断对吗？')).toBeInTheDocument();
    expect(card.textContent).not.toContain('communication.address.preferred');
    expect(card.textContent).not.toContain('关注「子涵」');
  });

  it('filters the confirmation lanes by decision type', async () => {
    const user = userEvent.setup();
    renderPage();

    expect(await screen.findByTestId('pending-assertion-assert-1')).toBeInTheDocument();
    expect(screen.queryByTestId('pending-story-story-1')).not.toBeInTheDocument();

    const pills = within(screen.getByRole('group', { name: '待确认' }));
    expect(pills.getAllByRole('button')).toHaveLength(2);
    for (const name of [/影响记忆/, /总结复核/]) {
      expect(pills.getByRole('button', { name })).toBeInTheDocument();
    }
    expect(pills.queryByRole('button', { name: /实体分类/ })).not.toBeInTheDocument();
    await user.click(pills.getByRole('button', { name: /总结复核/ }));
    expect(screen.getByRole('heading', { name: '总结复核' })).toBeInTheDocument();

    expect(screen.queryByTestId('pending-assertion-assert-1')).not.toBeInTheDocument();
    expect(screen.getByTestId('pending-story-story-1')).toBeInTheDocument();

  });

  it('routes each pending action to its owning API and removes completed cards', async () => {
    const user = userEvent.setup();
    renderPage();

    const assertionCard = await screen.findByTestId('pending-assertion-assert-1');
    await user.click(within(assertionCard).getByRole('button', { name: '是的' }));
    expect(memoryApi.submitAssertionFeedback).toHaveBeenCalledWith('assert-1', 'confirmed', 42);
    await waitFor(() => {
      expect(screen.queryByTestId('pending-assertion-assert-1')).not.toBeInTheDocument();
    });

    await user.click(screen.getByRole('button', { name: /总结复核/ }));
    const storyCard = screen.getByTestId('pending-story-story-1');
    await user.click(within(storyCard).getByRole('button', { name: '不太对' }));
    expect(memoryStoriesApi.review).toHaveBeenCalledWith('story-1', { review_state: 'rejected' });
    await waitFor(() => {
      expect(screen.queryByTestId('pending-story-story-1')).not.toBeInTheDocument();
    });

    const conflictCard = screen.getByTestId('pending-conflict-42');
    await user.click(within(conflictCard).getByRole('button', { name: '采用新记忆' }));
    expect(resolveConflict).toHaveBeenCalledWith(42, 'confirm');
    await waitFor(() => {
      expect(screen.queryByTestId('pending-conflict-42')).not.toBeInTheDocument();
    });
  });

  it('opens governed correction instead of rejecting an assertion through feedback', async () => {
    const user = userEvent.setup();
    renderPage();

    const assertionCard = await screen.findByTestId('pending-assertion-assert-1');
    await user.click(within(assertionCard).getByRole('button', { name: '不对' }));

    expect(screen.getByRole('dialog')).toBeInTheDocument();
    expect(screen.getByText('memory.correction.title')).toBeInTheDocument();
    expect(memoryApi.submitAssertionFeedback).not.toHaveBeenCalled();

    await user.click(screen.getByRole('button', { name: 'memory.correction.removeSubmit' }));
    await waitFor(() => {
      expect(memoryApi.applyCorrection).toHaveBeenCalledWith(expect.objectContaining({
        target: { kind: 'assertion', id: 'assert-1' },
        correction_kind: 'record_error',
      }));
    });
    expect(vi.mocked(memoryApi.applyCorrection).mock.calls[0][0]).not.toHaveProperty('replacement');
  });

  it('keeps sensitive decisions hidden until explicitly revealed', async () => {
    mockDecisionPage({ pending_assertions: {
      items: [{ ...dashboardPayload.pending_assertions.items[0], private: true }],
      total: 1,
    } });
    renderPage();
    const card = await screen.findByTestId('pending-assertion-assert-1');
    expect(card).not.toHaveTextContent('本地优先');
    expect(within(card).queryByRole('button', { name: '是的' })).not.toBeInTheDocument();
    await userEvent.click(within(card).getByRole('button', { name: 'memory.pending.actions.reveal' }));
    expect(card).toHaveTextContent('本地优先');
    await userEvent.click(within(card).getByRole('button', { name: 'memory.pending.actions.hide' }));
    expect(card).not.toHaveTextContent('本地优先');
  });

  it('defers and restores the exact conflict without changing the profile', async () => {
    let deferred = false;
    vi.mocked(listNotifications).mockImplementation(async (params) => Boolean(params?.deferred) === deferred
      ? { ...notificationPayload, items: [{ ...notificationPayload.items[0], status: deferred ? 'dismissed' : 'read' }] } as never
      : { items: [], total: 0, unread_count: 0 });
    vi.mocked(dismissNotification).mockImplementation(async () => { deferred = true; });
    vi.mocked(resolveConflict).mockImplementation(async () => { deferred = false; });
    renderPage();
    const item = await screen.findByTestId('pending-conflict-42');
    await userEvent.click(within(item).getByRole('button', { name: 'memory.pending.actions.defer' }));
    expect(dismissNotification).toHaveBeenCalledWith(42);
    expect(resolveConflict).not.toHaveBeenCalled();
    await userEvent.click(await screen.findByRole('button', { name: /memory.pending.filters.deferred/ }));
    await userEvent.click(screen.getByRole('button', { name: 'memory.pending.actions.restore' }));
    expect(resolveConflict).toHaveBeenCalledWith(42, 'restore');
    expect(await screen.findByRole('button', { name: '采用新记忆' })).toBeEnabled();
  });

  it('keeps the existing memory when a profile conflict is rejected', async () => {
    const user = userEvent.setup();
    renderPage();

    const conflictCard = await screen.findByTestId('pending-conflict-42');
    await user.click(within(conflictCard).getByRole('button', { name: '保留旧记忆' }));

    expect(resolveConflict).toHaveBeenCalledWith(42, 'reject');
    await waitFor(() => {
      expect(screen.queryByTestId('pending-conflict-42')).not.toBeInTheDocument();
    });
  });

  it('shows a calm empty state when there is nothing to review', async () => {
    emptyPersonalQueues();

    renderPage();

    expect(await screen.findByText('现在没有需要处理的内容')).toBeInTheDocument();
    expect(screen.queryByTestId('memory-sub-toolbar')).not.toBeInTheDocument();
    expect(screen.queryByTestId('pending-filter-pills')).not.toBeInTheDocument();
    expect(screen.getByText('Magi 有新的判断时会放到这里。')).toBeInTheDocument();
  });
  it('keeps loaded sections visible and retries only the failed section', async () => {
    vi.mocked(memoryStoriesApi.list).mockRejectedValueOnce(new Error('unavailable'));
    const user = userEvent.setup();
    renderPage();
    expect(await screen.findByRole('alert')).toHaveTextContent('memory.pending.loadFailed');
    expect(screen.queryByText('现在没有需要处理的内容')).not.toBeInTheDocument();
    expect(screen.getByText('用户关注本地优先的记忆系统。')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'memory.pending.retry' }));
    await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
    await user.click(screen.getByRole('button', { name: /总结复核/ }));
    expect(screen.getByText('最近更关注记忆产品')).toBeInTheDocument();
    expect(memoryStoriesApi.list).toHaveBeenCalledTimes(2);
    expect(memoryApi.getL2Assertions).toHaveBeenCalledTimes(2);
  });

  it('reports a missing host fact contract and retries through the real API validator', async () => {
    const actual = await vi.importActual<typeof import('@/api/modules/memory')>('@/api/modules/memory');
    vi.mocked(memoryApi.getL2Assertions).mockImplementation(async (params) => (
      params?.pending_group === 'decision' ? actual.memoryApi.getL2Assertions(params) :
      { items: [], total: 0, limit: 25, offset: 0 }
    ));
    const getSpy = vi.spyOn(api, 'get')
      .mockResolvedValueOnce({
        success: true, message: 'ok', data: {
          items: [{ assertion_id: strawberryAssertion.assertion_id, trait_value: 'like', natural_summary: '用户喜欢草莓。' }],
          total: 1, limit: 25, offset: 0,
        },
      })
      .mockResolvedValueOnce({
        success: true, message: 'ok', data: {
          items: [{ ...strawberryAssertion, private: false, updated_at: 12 }], total: 1, limit: 25, offset: 0,
        },
      });
    const user = userEvent.setup();
    renderPage();

    expect(await screen.findByText('memory.pending.loadFailed')).toBeInTheDocument();
    expect(screen.queryByTestId(`pending-assertion-${strawberryAssertion.assertion_id}`)).not.toBeInTheDocument();
    expect(screen.queryByText('like')).not.toBeInTheDocument();
    expect(screen.getByTestId('pending-conflict-42')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'memory.pending.retry' }));

    const card = await screen.findByTestId(`pending-assertion-${strawberryAssertion.assertion_id}`);
    expect(within(card).getByText('用户喜欢草莓。')).toBeInTheDocument();
    expect(screen.queryByText('memory.pending.loadFailed')).not.toBeInTheDocument();
    expect(getSpy).toHaveBeenCalledTimes(2);
    expect(memoryStoriesApi.list).toHaveBeenCalledTimes(1);
    expect(memoryApi.listPendingReviews).toHaveBeenCalledTimes(1);
  });

  it('keeps an item available and reports failed confirmation', async () => {
    vi.mocked(memoryApi.submitAssertionFeedback).mockRejectedValueOnce(new Error('offline'));
    const user = userEvent.setup();
    renderPage();
    const card = await screen.findByTestId('pending-assertion-assert-1');
    await user.click(within(card).getByRole('button', { name: '是的' }));
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('memory.pending.actionFailed'));
    expect(card).toBeInTheDocument();
    expect(within(card).getByRole('button', { name: '是的' })).toBeEnabled();
  });

  it('preserves an unsaved edit when saving fails', async () => {
    vi.mocked(memoryApi.listPendingReviews).mockResolvedValue({ items: [{
      review_id: 'review-edit-failed', kind: 'goal_currentness', reason_code: 'goal_ambiguous_time',
      proposed: { trait_value: '原来的计划', display_text: '用户曾表达过这个计划。', display_status: 'complete' }, claim_ids: [], version: 1,
    }], total: 1 } as never);
    vi.mocked(memoryApi.resolvePendingReview).mockRejectedValueOnce(new Error('offline'));
    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByRole('button', { name: /总结复核/ }));
    const card = await screen.findByTestId('pending-review-review-edit-failed');
    await user.click(within(card).getByRole('button', { name: '修改' }));
    const input = await screen.findByLabelText('记忆内容');
    await user.clear(input);
    await user.type(input, '明年春天去海边');
    await user.click(screen.getByRole('button', { name: '确认并写入' }));
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('memory.pending.actionFailed'));
    expect(input).toHaveValue('明年春天去海边');
    expect(screen.getByRole('dialog')).toBeInTheDocument();
  });

  it('loads the next page and refills after confirming without losing the total', async () => {
    let rows = Array.from({ length: 61 }, (_, i) => ({ ...storyPayload.items[0], summary_id: `story-${i}`, title: `Story ${i}` }));
    vi.mocked(memoryStoriesApi.list).mockImplementation(async (params) => ({ items: rows.slice(params?.offset ?? 0, (params?.offset ?? 0) + (params?.limit ?? 25)), total: rows.length, limit: 25, offset: params?.offset ?? 0 } as never));
    vi.mocked(memoryStoriesApi.review).mockImplementation(async (id) => { rows = rows.filter((row) => row.summary_id !== id); return {} as never; });
    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByRole('button', { name: /总结复核/ }));
    expect(await screen.findByText('Story 24')).toBeInTheDocument();
    expect(screen.queryByText('Story 25')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'memory.pending.loadMore' }));
    expect(await screen.findByText('Story 49')).toBeInTheDocument();
    await user.click(within(screen.getByTestId('pending-story-story-0')).getByRole('button', { name: '不太对' }));
    expect(await screen.findByText('Story 50')).toBeInTheDocument();
    expect(screen.queryByText('Story 0')).not.toBeInTheDocument();
  });

});


describe('pending complete fact presentation', () => {
  it.each(memoryFactCases)('renders the $name stored assertion as a complete fact', async ({ assertion, expected }) => {
    mockDecisionPage({ pending_assertions: { items: [assertion], total: 1, limit: 25, offset: 0 } } as never);
    renderPage();
    const card = await screen.findByTestId(`pending-assertion-${assertion.assertion_id}`);
    expect(within(card).getByText(expected)).toBeInTheDocument();
    expect(within(card).getByText('这个判断对吗？')).toBeInTheDocument();
    expect(card).not.toHaveTextContent(/\blike\b|\bdislike\b|preference.affinity|ent_private_missing/);
  });

  it('keeps multiple same-value candidates distinct and confirms each owning review', async () => {
    const user = userEvent.setup();
    const items = [strawberryAssertion, memoryFactCases[5].assertion].map((assertion, index) => ({
      review_id: `candidate-${index}`, subject_id: assertion.entity_id, kind: 'materialization',
      claim_ids: [`claim-${index}`], proposed: assertion, status: 'pending', version: 1,
    }));
    vi.mocked(memoryApi.listPendingReviews).mockResolvedValue({ items, total: 2 } as never);
    renderPage();
    await user.click(await screen.findByRole('button', { name: /总结复核/ }));
    const first = await screen.findByTestId('pending-review-candidate-0');
    const second = await screen.findByTestId('pending-review-candidate-1');
    expect(within(first).getByText('用户喜欢草莓。')).toBeInTheDocument();
    expect(within(second).getByText('用户喜欢蓝莓。')).toBeInTheDocument();
    expect(first).not.toHaveTextContent(/\blike\b/);
    await user.click(within(first).getByRole('button', { name: '是的' }));
    expect(memoryApi.resolvePendingReview).toHaveBeenCalledWith('candidate-0', { action: 'confirm', expected_version: 1 });
  });
});
