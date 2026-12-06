import { describe, it, expect, vi, beforeEach } from 'vitest';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import { useEffect, type ImgHTMLAttributes } from 'react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes, useNavigate } from 'react-router';

import {
  MemoryEpisodesPage,
  MemoryExperienceDetailPage,
  MemoryExperienceDraftPage,
} from '@/pages/memory-pages/MemoryEpisodesPage';
import { memoryApi } from '@/api/modules/memory';
import type {
  ExperienceDraft,
  ExperienceDraftChapter,
  ExperienceDraftEvidence,
  L2ExperienceReviewDetail,
  L2ExperienceSeed,
  L2ExperienceWithReview,
} from '@/api/modules/memory';

const centerReads = vi.hoisted(() => new Set<() => Promise<void>>());
vi.mock('@/hooks/useCenterRefresh', () => ({ useCenterRefresh: (read: () => Promise<void>) => {
  useEffect(() => { centerReads.add(read); return () => { centerReads.delete(read); }; }, [read]);
} }));

const refreshCenter = async () => { await act(async () => { await Promise.all([...centerReads].map(read => read())); }); };

vi.mock('react-i18next', async () => {
  const labels: Record<string, string> = {
    'memory.episodes.title': 'Experiences',
    'memory.episodes.subtitle': 'Recently formed and updated experiences from remembered events.',
    'memory.episodes.sections.list': 'Recently updated experiences',
    'memory.episodes.sections.all': 'All experiences',
    'memory.episodes.sections.detail': 'Experience review',
    'memory.episodes.sections.recap': 'A short recap',
    'memory.episodes.sections.whatHappened': 'Event trail',
    'memory.episodes.editError.reload': 'Discard draft and reload',
    'memory.episodes.sections.sourceEpisodes': 'Source chapters',
    'memory.episodes.sections.featured': 'Worth revisiting',
    'memory.episodes.sections.entities': 'Entities',
    'memory.episodes.sections.relatedObjects': 'Related details',
    'memory.episodes.sections.places': 'Places',
    'memory.episodes.sections.topics': 'Topics',
    'memory.episodes.sections.keywords': 'Keywords',
    'memory.episodes.sortNote': 'Pinned first · Recently updated',
    'memory.episodes.pending.title': 'To organize',
    'memory.episodes.pending.subtitle': 'Magi thinks these fragments may belong together. You decide whether to turn them into an experience.',
    'memory.episodes.pending.count': '{{count}} signals',
    'memory.episodes.pending.clearSignal': 'Clear signal',
    'memory.episodes.pending.fallbackTitle': 'Possible experience',
    'memory.episodes.pending.fallbackDescription': 'These fragments keep returning around {{tags}} in a nearby window, so Magi thinks they may become an experience.',
    'memory.episodes.pending.fallbackDescriptionGeneric': 'These fragments keep returning in a nearby window, so Magi thinks they may become an experience.',
    'memory.episodes.pending.evidenceCount': '{{count}} fragments',
    'memory.episodes.pending.actions.promote': 'Make experience',
    'memory.episodes.pending.actions.reject': 'Not one',
    'memory.episodes.create.title': 'Which experience do you want to organize?',
    'memory.episodes.create.description': 'Tell Magi roughly when it happened or what took place.',
    'memory.episodes.create.close': 'Close experience organizer',
    'memory.episodes.create.promptLabel': 'What experience do you want to organize?',
    'memory.episodes.create.promptPlaceholder': 'For example: May 1 to May 10, 2026 · Japan trip',
    'memory.episodes.create.promptHint': 'An approximate time, place, or event will make the right memories easier to find.',
    'memory.episodes.create.examples.travel': 'Last month\'s Japan trip',
    'memory.episodes.create.examples.project': 'The project I have been working on',
    'memory.episodes.create.examples.decision': 'That important decision',
    'memory.episodes.create.organizing': 'Finding the memories that belong together...',
    'memory.episodes.create.organize': 'Start organizing',
    'memory.episodes.create.insufficient': 'No closely related records were found. Try adding an approximate date or what happened.',
    'memory.episodes.create.error': 'Could not create the experience.',
    'memory.episodes.create.noPromotion': 'The selected chapters were saved for review.',
    'memory.episodes.create.sourceCount': '{{count}} source chapters',
    'memory.episodes.create.selectedCount': '{{count}} selected',
    'memory.episodes.draft.title': 'Organize experience',
    'memory.episodes.draft.autosaved': 'Saved',
    'memory.episodes.draft.coverFailed': 'The cover could not be saved. Try again.',
    'memory.episodes.draft.createFailed': 'Could not create this experience. Try again.',
    'memory.episodes.draft.back': 'Back to experiences',
    'memory.episodes.draft.queryContext': 'Based on your description: {{query}}',
    'memory.episodes.draft.previewEyebrow': 'Experience preview',
    'memory.episodes.draft.adjustPreview': 'Adjust title and recap',
    'memory.episodes.draft.finishEditing': 'Done editing',
    'memory.episodes.draft.recap': 'One-sentence recap',
    'memory.episodes.draft.startDate': 'Start date',
    'memory.episodes.draft.endDate': 'End date',
    'memory.episodes.draft.segments': 'Choose what belongs in this experience',
    'memory.episodes.draft.segmentsHint': 'Uncheck unrelated memories. Open any segment to review what happened.',
    'memory.episodes.draft.selectedCount': '{{count}} selected',
    'memory.episodes.draft.segmentCount': 'Memory segments: {{count}}',
    'memory.episodes.draft.sourceCount': 'Sources: {{count}}',
    'memory.episodes.draft.eventCount': 'Events: {{count}}',
    'memory.episodes.draft.possible': 'Possibly related',
    'memory.episodes.draft.possibleHint': '{{count}} more may belong',
    'memory.episodes.draft.viewContent': 'View content',
    'memory.episodes.draft.hideContent': 'Hide content',
    'memory.episodes.draft.contentLoading': 'Loading segment content...',
    'memory.episodes.draft.contentEmpty': 'No readable event content is available for this segment.',
    'memory.episodes.draft.contentFailed': 'Could not load this segment. Try again.',
    'memory.episodes.draft.retryContent': 'Try again',
    'memory.episodes.draft.noSegmentsSelected': 'No memory segments are selected.',
    'memory.episodes.draft.createSummary': 'Memory segments to use: {{count}}',
    'memory.episodes.draft.create': 'Create experience',
    'memory.episodes.draft.chapterTitle': 'Chapter title',
    'memory.episodes.draft.chapterSummary': 'Chapter summary',
    'memory.episodes.draft.removeChapter': 'Remove chapter',
    'memory.episodes.searchLabel': 'Search experiences',
    'memory.episodes.searchPlaceholder': 'Search experiences, places, topics',
    'memory.episodes.filterPinned': 'Filter',
    'memory.episodes.filterPinnedActive': 'Pinned only',
    'memory.episodes.featuredLabel': 'Featured recap',
    'memory.episodes.unknownMonth': 'Undated',
    'memory.episodes.count': '{{count}} active',
    'memory.episodes.eventCount': '{{count}} events',
    'memory.episodes.episodeCount': '{{count}} source episodes',
    'memory.episodes.sourceEpisodeFallback': 'Source chapter {{index}}',
    'memory.episodes.emptyEyebrow': 'Your experiences',
    'memory.episodes.emptyTitle': 'No complete experiences yet',
    'memory.episodes.emptyBody': 'Experiences will take shape as conversations and activity accumulate. You can also tell Magi about a time or event, and it will find the related memories for you.',
    'memory.episodes.detailEmptyTitle': 'Choose an experience',
    'memory.episodes.detailEmptyBody': 'Open one from the list to inspect its events and impressions.',
    'memory.episodes.noRecap': 'No recap yet.',
    'memory.episodes.noEvents': 'No event memberships found.',
    'memory.episodes.noSourceEpisodes': 'No source episodes found.',
    'memory.episodes.noSearchResults': 'No experiences match those filters.',
    'memory.episodes.detailNotFound': 'Experience not found.',
    'memory.episodes.eventPreviewUnavailable': 'Event preview unavailable',
    'memory.episodes.noTags': 'None yet',
    'memory.episodes.coverAlt': '{{title}} cover',
    'memory.episodes.coverPending': 'Cover pending',
    'memory.episodes.coverHint': 'Use a related image or choose one later.',
    'memory.episodes.coverSelected': 'Selected {{name}}',
    'memory.episodes.actions.changeCover': 'Change cover',
    'memory.episodes.actions.changeCoverFile': 'Choose cover file',
    'memory.episodes.awaitingLabel': 'Waiting for Magi to draft a title...',
    'memory.episodes.fields.title': 'Title',
    'memory.episodes.fields.description': 'Recap',
    'memory.episodes.fields.pinned': 'Pinned',
    'memory.episodes.actions.open': 'Open experience',
    'memory.episodes.actions.backToList': 'Back to experiences',
    'memory.episodes.actions.createExperience': 'Organize an experience',
    'memory.episodes.actions.createExperienceSubmit': 'Create experience',
    'memory.episodes.actions.rename': 'Rename',
    'memory.episodes.actions.editDescription': 'Edit recap',
    'memory.episodes.actions.regenerateDescription': 'Regenerate recap',
    'memory.episodes.actions.hide': 'Hide',
    'memory.episodes.actions.confirmRegenerate': 'Regenerate now',
    'memory.episodes.actions.confirmHide': 'Hide experience',
    'memory.episodes.actions.reconsolidate': 'Build experiences now',
    'memory.episodes.actions.reconsolidating': 'Building...',
    'memory.episodes.reconsolidateResult': '{{promoted}} promoted · {{standouts}} standout · {{summaries}} summaries',
    'memory.episodes.dialogs.renameTitle': 'Rename experience',
    'memory.episodes.dialogs.renameDescription': 'Update the title shown for this experience.',
    'memory.episodes.dialogs.editDescriptionTitle': 'Edit recap',
    'memory.episodes.dialogs.editDescriptionDescription': 'Update the recap shown on this experience.',
    'memory.episodes.dialogs.regenerateTitle': 'Replace current recap?',
    'memory.episodes.dialogs.regenerateDescription': 'A new recap will be written for this experience.',
    'memory.episodes.dialogs.hideTitle': 'Hide this experience?',
    'memory.episodes.dialogs.hideDescription': 'It will leave the main experience shelf but keep the underlying memories.',
    'memory.episodes.filters.activity': 'Activity',
    'memory.episodes.eventRole.member': 'Member',
    'memory.sources.chat': 'Chat',
    'common.save': 'Save',
    'common.cancel': 'Cancel',
    'common.loading': 'Loading...',
    'common.saving': 'Saving...',
  };
  const translation = {
      t: (key: string, opts?: Record<string, unknown>) => {
        let result = labels[key] ?? String(opts?.defaultValue ?? key);
        if (opts) {
          for (const [name, value] of Object.entries(opts)) {
            result = result.replace(`{{${name}}}`, String(value));
          }
        }
        return result;
      },
      i18n: { language: 'en' },
  };
  return { useTranslation: () => translation };
});

vi.mock('@/api/modules/memory', () => ({
  memoryApi: {
    listExperiences: vi.fn(),
    listExperienceSeeds: vi.fn(),
    promoteExperienceSeed: vi.fn(),
    rejectExperienceSeed: vi.fn(),
    createExperienceSeed: vi.fn(),
    listExperienceDrafts: vi.fn(),
    organizeExperienceDraft: vi.fn(),
    getExperienceDraft: vi.fn(),
    updateExperienceDraft: vi.fn(),
    uploadExperienceDraftCover: vi.fn(),
    createExperienceFromDraft: vi.fn(),
    getEpisode: vi.fn(),
    getL1Events: vi.fn(),
    getExperience: vi.fn(),
    annotateExperience: vi.fn(),
    uploadExperienceCover: vi.fn(),
    regenerateExperienceReview: vi.fn(),
    hideExperience: vi.fn(),
    reconsolidateEpisodes: vi.fn(),
  },
}));

vi.mock('@/components/media/ProtectedImage', () => {
  const ProtectedImage = ({
    eager,
    onProtectedAccessError,
    ...imageProps
  }: ImgHTMLAttributes<HTMLImageElement> & {
    eager?: boolean;
    onProtectedAccessError?: () => void;
  }) => {
    void eager;
    void onProtectedAccessError;
    return <img {...imageProps} />;
  };
  return { ProtectedImage, default: ProtectedImage };
});

const activeExperiences: L2ExperienceWithReview[] = [
  {
    experience_id: 'exp-1',
    annotation_revision: 'a'.repeat(64),
    experience_type: 'activity',
    status: 'active',
    user_pinned: true,
    user_label: 'Launch week',
    user_note: 'Keep this as the product kickoff.',
    title: 'Launch cluster',
    magi_interpretation: 'Magi noticed a focused launch thread.',
    experience_review: {
      summary_id: 'sum-1',
      content: 'Generated Japan recap',
      label: 'Japan launch trip',
      updated_at: 1700100000,
      is_fallback: false,
    },
    display_title: 'Launch week',
    display_description: 'Keep this as the product kickoff.',
    display_source: 'user_override',
    intent: 'Turn a vague launch idea into a concrete plan.',
    time_start: 1700000000,
    time_end: 1700100000,
    updated_at: 1700100000,
    source_episode_count: 2,
    source_event_count: 3,
    primary_entity_ids: ['person:asuka'],
    primary_entities: [{ id: 'person:asuka', name: 'Asuka', type: 'person' }],
    primary_place_ids: ['place:studio'],
    primary_topic_keys: ['topic:launch'],
  },
  {
    experience_id: 'exp-2',
    annotation_revision: 'a'.repeat(64),
    experience_type: 'activity',
    status: 'active',
    user_pinned: false,
    user_label: null,
    user_note: null,
    title: 'Research loop',
    magi_interpretation: 'Researching competitor onboarding.',
    experience_review: {
      summary_id: 'sum-2',
      content: 'Generated research recap',
      label: 'Generated research loop',
      updated_at: 1700300000,
      is_fallback: false,
    },
    display_title: 'Generated research loop',
    display_description: 'Generated research recap',
    display_source: 'generated',
    time_start: 1700200000,
    time_end: 1700300000,
    updated_at: 1700300000,
    source_episode_count: 1,
    source_event_count: 2,
    primary_entity_ids: [],
    primary_place_ids: [],
    primary_topic_keys: ['topic:onboarding'],
  },
  {
    experience_id: 'exp-3',
    annotation_revision: 'a'.repeat(64),
    experience_type: 'activity',
    status: 'active',
    user_pinned: false,
    user_label: 'Earlier browsing',
    user_note: null,
    title: 'Earlier browsing',
    magi_interpretation: 'A quieter earlier reading session.',
    experience_review: {
      summary_id: 'sum-3',
      content: 'Generated earlier recap',
      label: 'Earlier browsing',
      updated_at: 1700150000,
      is_fallback: false,
    },
    display_title: 'Earlier browsing',
    display_description: 'Generated earlier recap',
    display_source: 'generated',
    time_start: 1700120000,
    time_end: 1700150000,
    updated_at: 1700150000,
    source_episode_count: 1,
    source_event_count: 4,
    primary_entity_ids: [],
    primary_place_ids: [],
    primary_topic_keys: ['topic:archive'],
  },
];

const pendingSeeds: L2ExperienceSeed[] = [
  {
    seed_id: 'seed-1',
    seed_type: 'project',
    status: 'candidate',
    display_title: 'Possible Japan trip planning',
    display_description: 'These fragments cluster around trains, maps, and lodging.',
    display_tags: ['Japan', 'trains'],
    anchor_entity_ids: ['place:japan'],
    anchor_topic_keys: ['topic:travel'],
    time_start: 1700000000,
    time_end: 1700100000,
    confidence: 0.78,
    evidence_count: 4,
  },
  {
    seed_id: 'seed-2',
    seed_type: 'repeated_goal',
    status: 'candidate',
    title: 'Possible model debugging',
    description: 'Magi noticed repeated debugging around the same module.',
    anchor_entity_ids: ['project:craftworld'],
    anchor_topic_keys: ['topic:debugging'],
    time_start: 1700200000,
    time_end: 1700300000,
    confidence: 0.7,
    evidence_count: 3,
  },
];

const experienceDetail: L2ExperienceReviewDetail = {
  ...activeExperiences[0],
  user_note: null,
  display_title: 'Launch week',
  display_description: 'Generated Japan recap',
  display_source: 'generated',
  source_episodes: [
    {
      episode_id: 'ep-1',
      episode_type: 'activity',
      status: 'active',
      label: 'Planning thread',
      summary: 'Product launch planning.',
      representative_asset_ref: 'manual-entry-asset://cover.jpg',
      time_start: 1700000000,
      time_end: 1700050000,
      source_event_count: 2,
      primary_entity_ids: [],
      primary_place_ids: [],
      primary_topic_keys: ['topic:launch'],
      membership_role: 'core',
      membership_confidence: 0.9,
      membership_added_at: 1700100000,
    },
    {
      episode_id: '2054f7ae-f6f2-4d9e-9c29-7af8760ffbbd',
      episode_type: 'activity',
      status: 'active',
      label: null,
      summary: null,
      time_start: 1700060000,
      time_end: 1700063000,
      source_event_count: 1,
      primary_entity_ids: [],
      primary_place_ids: [],
      primary_topic_keys: [],
      membership_role: 'member',
      membership_confidence: 0.8,
      membership_added_at: 1700100000,
    },
  ],
  events: [
    {
      episode_id: 'ep-1',
      event_id: 'evt-1',
      membership_role: 'member',
      membership_confidence: 0.92,
      added_at: 1700100000,
      timestamp: 1700100000,
      event_type: 'UserMessage',
      source: 'chat',
      content_preview: 'Visited Kyoto station',
    },
    {
      episode_id: '2054f7ae-f6f2-4d9e-9c29-7af8760ffbbd',
      event_id: 'evt-3',
      membership_role: 'member',
      membership_confidence: 0.76,
      added_at: 1700100400,
      timestamp: 1700100400,
      event_type: 'BrowserEvent',
      source: 'chrome',
      content_preview: 'Compared launch copy drafts',
    },
    {
      episode_id: 'ep-1',
      event_id: 'evt-2',
      membership_role: 'member',
      membership_confidence: 0.8,
      added_at: 1700100300,
      timestamp: 1700100300,
      event_type: 'UserMessage',
      source: 'chat',
      content_preview: 'Booked the Shinkansen tickets',
    },
  ],
  key_events: [],
};

const renderPage = () =>
  render(
    <MemoryRouter initialEntries={['/memory/episodes']}>
      <Routes>
        <Route path="/memory/episodes" element={<MemoryEpisodesPage />} />
        <Route path="/memory/episode-drafts/:draftId" element={<MemoryExperienceDraftPage />} />
        <Route path="/memory/episodes/:experienceId" element={<MemoryExperienceDetailPage />} />
      </Routes>
    </MemoryRouter>
  );

const renderDetailPage = (experienceId = 'exp-1') =>
  render(
    <MemoryRouter initialEntries={[`/memory/episodes/${experienceId}`]}>
      <Routes>
        <Route path="/memory/episodes" element={<MemoryEpisodesPage />} />
        <Route path="/memory/episodes/:experienceId" element={<MemoryExperienceDetailPage />} />
      </Routes>
    </MemoryRouter>
  );

const renderDraftPage = (draftId = 'draft-japan') =>
  render(
    <MemoryRouter initialEntries={[`/memory/episode-drafts/${draftId}`]}>
      <Routes>
        <Route path="/memory/episode-drafts/:draftId" element={<MemoryExperienceDraftPage />} />
        <Route path="/memory/episodes/:experienceId" element={<MemoryExperienceDetailPage />} />
      </Routes>
    </MemoryRouter>
  );

const getExperienceCoverImage = (): HTMLImageElement => {
  const image = screen
    .getByTestId('experience-cover-hero')
    .querySelector<HTMLImageElement>('img');
  if (!image) {
    throw new Error('Expected the experience cover image to exist');
  }
  return image;
};

const DraftSwitchControl = () => {
  const navigate = useNavigate();
  return (
    <button type="button" onClick={() => navigate('/memory/episode-drafts/draft-new')}>
      Open new draft
    </button>
  );
};

const renderSwitchableDraftPage = () =>
  render(
    <MemoryRouter initialEntries={['/memory/episode-drafts/draft-old']}>
      <DraftSwitchControl />
      <Routes>
        <Route path="/memory/episode-drafts/:draftId" element={<MemoryExperienceDraftPage />} />
        <Route path="/memory/episodes/:experienceId" element={<MemoryExperienceDetailPage />} />
      </Routes>
    </MemoryRouter>
  );

const defaultDraftChapter: ExperienceDraftChapter = {
  chapter_id: 'chapter-1',
  draft_order: 0,
  title: '出发前，把路线定下来',
  summary: '比较新干线车票和住宿，把第一段行程安排清楚。',
  time_start: 1777564800,
  time_end: 1777651200,
  episode_ids: ['ep-create-1'],
  event_ids: [],
  event_count: 2,
};

const makeExperienceDraft = (overrides: Partial<ExperienceDraft> = {}): ExperienceDraft => ({
  draft_id: 'draft-japan',
  status: 'editing',
  query_text: '2026年5月1日到10日 日本旅行',
  title: '2026年5月 日本旅行',
  one_sentence_review: '从东京走到京都、奈良和大阪的一段旅行。',
  time_start: 1777564800,
  time_end: 1778428799,
  chapters: [defaultDraftChapter],
  possible_evidence: [],
  excluded_evidence: [],
  created_experience_id: null,
  created_at: 1778500000,
  updated_at: 1778500000,
  ...overrides,
});

const createDeferred = <T,>() => {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((resolvePromise, rejectPromise) => {
    resolve = resolvePromise;
    reject = rejectPromise;
  });
  return { promise, resolve, reject };
};

const openLaunchExperience = async (user: ReturnType<typeof userEvent.setup>) => {
  await user.click(await screen.findByRole('button', { name: /Open experience: Launch week/ }));
};

const openDraftEditor = async (user: ReturnType<typeof userEvent.setup>) => {
  await user.click(await screen.findByRole('button', { name: 'Adjust title and recap' }));
};

beforeEach(() => {
  vi.clearAllMocks();
  URL.createObjectURL = vi.fn(() => 'blob:local-cover');
  URL.revokeObjectURL = vi.fn();
  vi.mocked(memoryApi.listExperiences).mockResolvedValue({
    items: [activeExperiences[1], activeExperiences[2], activeExperiences[0]],
    total: 3,
    limit: 100,
    offset: 0,
  } as never);
  vi.mocked(memoryApi.listExperienceSeeds).mockResolvedValue({
    items: pendingSeeds,
    total: 2,
    limit: 6,
    offset: 0,
  } as never);
  vi.mocked(memoryApi.promoteExperienceSeed).mockResolvedValue({
    seed_id: 'seed-1',
    promoted_experience_id: 'exp-promoted',
    experience: null,
  } as never);
  vi.mocked(memoryApi.rejectExperienceSeed).mockResolvedValue({
    seed_id: 'seed-1',
    seed: { ...pendingSeeds[0], status: 'rejected' },
  } as never);
  vi.mocked(memoryApi.createExperienceSeed).mockResolvedValue({
    seed_id: 'seed-manual',
    promoted_experience_id: 'exp-manual',
    experience: null,
  } as never);
  vi.mocked(memoryApi.listExperienceDrafts).mockResolvedValue({
    items: [], total: 0, limit: 20, offset: 0,
  } as never);
  const draft = makeExperienceDraft();
  vi.mocked(memoryApi.organizeExperienceDraft).mockResolvedValue({
    status: 'draft', draft, choices: [], message: null,
  } as never);
  vi.mocked(memoryApi.getExperienceDraft).mockResolvedValue(draft as never);
  vi.mocked(memoryApi.updateExperienceDraft).mockResolvedValue(draft as never);
  vi.mocked(memoryApi.createExperienceFromDraft).mockResolvedValue({
    draft_id: 'draft-japan', experience_id: 'exp-manual', experience: null,
  } as never);
  vi.mocked(memoryApi.getEpisode).mockResolvedValue({
    episode_id: 'ep-create-1',
    episode_type: 'activity',
    status: 'active',
    time_start: 1777564800,
    time_end: 1777651200,
    source_event_count: 2,
    primary_entity_ids: [],
    primary_place_ids: [],
    primary_topic_keys: [],
    inferred: [],
    events: [
      {
        episode_id: 'ep-create-1',
        event_id: 'evt-route-search',
        membership_role: 'member',
        membership_confidence: 0.92,
        added_at: 1777566600,
        timestamp: 1777566600,
        event_type: 'BrowserEvent',
        source: 'chrome',
        content_preview: 'Compared Shinkansen routes and Kyoto lodging.',
      },
      {
        episode_id: 'ep-create-1',
        event_id: 'evt-route-note',
        membership_role: 'member',
        membership_confidence: 0.88,
        added_at: 1777570200,
        timestamp: 1777570200,
        event_type: 'UserMessage',
        source: 'chat',
        content_preview: 'Saved the route that leaves enough time for Nara.',
      },
    ],
  } as never);
  vi.mocked(memoryApi.getL1Events).mockResolvedValue({
    items: [], total: 0, limit: 1, offset: 0,
  } as never);
  let currentExperienceDetail = experienceDetail;
  vi.mocked(memoryApi.getExperience).mockImplementation(async () => currentExperienceDetail);
  vi.mocked(memoryApi.annotateExperience).mockResolvedValue(experienceDetail);
  vi.mocked(memoryApi.uploadExperienceCover).mockImplementation(async () => {
    currentExperienceDetail = {
      ...currentExperienceDetail,
      user_cover_asset_ref: 'manual-entry-asset://uploaded-cover.jpg',
    };
    return currentExperienceDetail;
  });
  vi.mocked(memoryApi.regenerateExperienceReview).mockResolvedValue(experienceDetail);
  vi.mocked(memoryApi.hideExperience).mockResolvedValue({
    ...experienceDetail,
    status: 'hidden',
  });
  vi.mocked(memoryApi.reconsolidateEpisodes).mockResolvedValue({
    promoted: 1,
    standouts: 1,
    merged: 0,
    invalidated: 0,
    summaries_generated: 1,
    summary_errors: [],
  } as never);
});

describe('MemoryEpisodesPage', () => {
  it('pauses autosave on conflict and preserves the draft until explicit reload', async () => {
    const user = userEvent.setup();
    renderDraftPage();
    await openDraftEditor(user);
    const title = await screen.findByLabelText('Title');
    vi.mocked(memoryApi.updateExperienceDraft).mockRejectedValue({ status: 409 });
    await user.clear(title);
    await user.type(title, 'My draft');
    await waitFor(() => expect(memoryApi.updateExperienceDraft).toHaveBeenCalledTimes(1));
    expect(vi.mocked(memoryApi.updateExperienceDraft).mock.calls[0][1].expected_updated_at).toBe(1778500000);
    const latest = makeExperienceDraft({ title: 'Other device', updated_at: 1778500001 });
    vi.mocked(memoryApi.getExperienceDraft).mockResolvedValue(latest);
    await refreshCenter();
    expect(title).toHaveValue('My draft');
    await user.type(title, ' continued');
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 600)); });
    expect(memoryApi.updateExperienceDraft).toHaveBeenCalledTimes(1);
    await user.click(screen.getByRole('button', { name: 'memory.episodes.draft.reload' }));
    await waitFor(() => expect(title).toHaveValue('Other device'));
    expect(memoryApi.updateExperienceDraft).toHaveBeenCalledTimes(1);
  });

  it('serializes cover and text writes against their latest confirmed versions', async () => {
    const firstSave = createDeferred<ExperienceDraft>();
    const coverSave = createDeferred<ExperienceDraft>();
    vi.mocked(memoryApi.updateExperienceDraft).mockImplementationOnce(() => firstSave.promise)
      .mockResolvedValue(makeExperienceDraft({ title: 'Latest text', updated_at: 1778500003 }));
    vi.mocked(memoryApi.uploadExperienceDraftCover).mockImplementationOnce(() => coverSave.promise);
    const user = userEvent.setup();
    renderDraftPage();
    await openDraftEditor(user);
    const title = await screen.findByLabelText('Title');
    await user.clear(title);
    await user.type(title, 'First text');
    await waitFor(() => expect(memoryApi.updateExperienceDraft).toHaveBeenCalledTimes(1));
    const cover = new File(['image'], 'cover.png', { type: 'image/png' });
    await user.upload(screen.getByLabelText('Choose cover file'), cover);
    expect(memoryApi.uploadExperienceDraftCover).not.toHaveBeenCalled();
    await act(async () => { firstSave.resolve(makeExperienceDraft({ title: 'First text', updated_at: 1778500001 })); });
    await waitFor(() => expect(memoryApi.uploadExperienceDraftCover).toHaveBeenCalledWith('draft-japan', cover, 1778500001));
    await user.clear(title);
    await user.type(title, 'Latest text');
    await act(async () => { coverSave.resolve(makeExperienceDraft({ user_cover_asset_ref: 'manual-entry-asset://cover.png', updated_at: 1778500002 })); });
    await waitFor(() => expect(memoryApi.updateExperienceDraft).toHaveBeenCalledTimes(2));
    expect(vi.mocked(memoryApi.updateExperienceDraft).mock.calls[1][1]).toMatchObject({ title: 'Latest text', expected_updated_at: 1778500002 });
    expect(title).toHaveValue('Latest text');
  });

  it('ignores an old draft read after its own autosave receipt', async () => {
    const user = userEvent.setup();
    renderDraftPage();
    await openDraftEditor(user);
    const title = await screen.findByLabelText('Title');
    const oldRead = createDeferred<ExperienceDraft>();
    vi.mocked(memoryApi.getExperienceDraft).mockImplementationOnce(() => oldRead.promise);
    let pending = Promise.resolve();
    act(() => { pending = Promise.all([...centerReads].map(read => read())).then(() => {}); });
    vi.mocked(memoryApi.updateExperienceDraft).mockResolvedValue(makeExperienceDraft({ title: 'Saved here', updated_at: 1778500001 }));
    await user.clear(title);
    await user.type(title, 'Saved here');
    await waitFor(() => expect(memoryApi.updateExperienceDraft).toHaveBeenCalledTimes(1));
    await act(async () => { oldRead.resolve(makeExperienceDraft()); await pending; });
    expect(title).toHaveValue('Saved here');
    await user.click(screen.getByRole('button', { name: 'Create experience' }));
    await waitFor(() => expect(memoryApi.createExperienceFromDraft).toHaveBeenCalledWith('draft-japan', 1778500001));
  });

  it('lists experiences as a focused review index without management controls', async () => {
    renderPage();

    expect((await screen.findAllByText('Launch week')).length).toBeGreaterThan(0);
    expect(screen.queryByText('Recently formed and updated experiences from remembered events.')).not.toBeInTheDocument();
    expect(screen.getByText('Generated research loop')).toBeInTheDocument();
    expect(screen.getByTestId('memory-sub-toolbar')).toContainElement(screen.getByRole('button', { name: 'Organize an experience' }));
    expect(screen.getByText('Pinned first · Recently updated')).toBeInTheDocument();
    expect(screen.getByText('All experiences')).toBeInTheDocument();
    expect(screen.getByText('November 2023')).toBeInTheDocument();
    expect(screen.getByText('Worth revisiting')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Build experiences now' })).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Search experiences')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Filter' })).not.toBeInTheDocument();
    expect(screen.getByText('To organize')).toBeInTheDocument();
    expect(screen.getByText('Possible Japan trip planning')).toBeInTheDocument();
    expect(screen.getByText('These fragments cluster around trains, maps, and lodging.')).toBeInTheDocument();

    const experienceButtons = screen.getAllByRole('button', { name: /Open experience:/ });
    expect(experienceButtons.map((button) => button.getAttribute('aria-label'))).toEqual([
      'Open experience: Launch week',
      'Open experience: Generated research loop',
      'Open experience: Earlier browsing',
    ]);
    expect(memoryApi.listExperiences).toHaveBeenCalledWith({ status: 'active', limit: 100, offset: 0 });
    expect(memoryApi.listExperienceSeeds).toHaveBeenCalledWith({ status: 'candidate', limit: 6, offset: 0 });
    expect(memoryApi.getExperience).not.toHaveBeenCalled();
    expect(screen.queryByText('Visited Kyoto station')).not.toBeInTheDocument();
  });

  it('opens experience details on a dedicated page', async () => {
    const user = userEvent.setup();
    renderPage();

    await openLaunchExperience(user);
    expect(await screen.findByRole('button', { name: 'Back to experiences' })).toBeInTheDocument();
    expect(getExperienceCoverImage().getAttribute('src')).toContain(
      'manual-entry-asset%3A%2F%2Fcover.jpg'
    );
    expect(screen.getByRole('button', { name: 'Change cover' })).toBeInTheDocument();
    expect(await screen.findByText('Generated Japan recap')).toBeInTheDocument();
    expect(screen.getAllByText('Worth revisiting').length).toBeGreaterThan(0);
  });

  it('renders the recap, source episodes, and readable event previews on the detail page', async () => {
    renderDetailPage();

    expect(await screen.findByText('Generated Japan recap')).toBeInTheDocument();
    expect(screen.getByText('A short recap')).toBeInTheDocument();
    expect(screen.getByText('Source chapters')).toBeInTheDocument();
    expect(screen.getByText('Planning thread')).toBeInTheDocument();

    const events = screen.getByTestId('episode-event-stream');
    expect(within(events).getByText('Visited Kyoto station')).toBeInTheDocument();
    expect(within(events).getByText('Booked the Shinkansen tickets')).toBeInTheDocument();
    expect(within(events).queryByText('evt-1')).not.toBeInTheDocument();
    const sourceEpisodes = screen.getByTestId('experience-source-episodes');
    expect(within(sourceEpisodes).getAllByText('Compared launch copy drafts').length).toBeGreaterThan(0);
    expect(within(sourceEpisodes).queryByText('Source chapter 2')).not.toBeInTheDocument();
    expect(screen.queryByText('2054f7ae-f6f2-4d9e-9c29-7af8760ffbbd')).not.toBeInTheDocument();

    expect(screen.getAllByText('Asuka').length).toBeGreaterThan(0);
    expect(screen.queryByText('person:asuka')).not.toBeInTheDocument();
    expect(screen.getAllByText('studio').length).toBeGreaterThan(0);
    expect(screen.getAllByText('launch').length).toBeGreaterThan(0);
  });

  it('uploads a selected cover and reuses the persisted asset after returning', async () => {
    const user = userEvent.setup();
    renderDetailPage();

    await screen.findByText('Generated Japan recap');
    expect(screen.queryByText('Change cover')).toBeInTheDocument();
    expect(screen.queryByText('The cover slot is ready.')).not.toBeInTheDocument();

    const coverFile = new File(['cover'], 'new-cover.png', { type: 'image/png' });
    await user.upload(screen.getByLabelText('Choose cover file'), coverFile);

    expect(URL.createObjectURL).toHaveBeenCalledWith(coverFile);
    await waitFor(() => {
      expect(memoryApi.uploadExperienceCover).toHaveBeenCalledWith('exp-1', coverFile, 'a'.repeat(64));
    });
    expect(getExperienceCoverImage().getAttribute('src')).toContain(
      encodeURIComponent('manual-entry-asset://uploaded-cover.jpg')
    );
    expect(screen.queryByText('Selected new-cover.png')).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Back to experiences' }));
    await openLaunchExperience(user);
    expect(getExperienceCoverImage().getAttribute('src')).toContain(
      encodeURIComponent('manual-entry-asset://uploaded-cover.jpg')
    );
  });

  it('marks pinned experiences as worth revisiting without forcing a featured hero', async () => {
    renderPage();

    expect((await screen.findAllByText('Launch week')).length).toBeGreaterThan(0);
    expect(screen.getByText('Worth revisiting')).toBeInTheDocument();
    expect(screen.queryByText('Featured recap')).not.toBeInTheDocument();
  });

  it('compresses mechanical activity dumps into a one-sentence recap', async () => {
    vi.mocked(memoryApi.getExperience).mockResolvedValueOnce({
      ...experienceDetail,
      display_description: 'Chrome browsed A - Google Search (visited 2 times); Chrome browsed B - Google Search (visited 3 times); Chrome browsed C - Google Search (visited 2 times)',
      experience_review: {
        summary_id: 'sum-mechanical',
        content: 'Chrome browsed A - Google Search (visited 2 times); Chrome browsed B - Google Search (visited 3 times); Chrome browsed C - Google Search (visited 2 times)',
        label: 'Launch week',
        updated_at: 1700100000,
        is_fallback: false,
      },
    });
    renderDetailPage();

    expect(await screen.findByText('This experience centers on Launch week.')).toBeInTheDocument();
    expect(screen.queryByText(/Chrome browsed A/)).not.toBeInTheDocument();
  });

  it('turns the empty state into a focused experience-organizing entry point', async () => {
    const user = userEvent.setup();
    vi.mocked(memoryApi.listExperiences).mockResolvedValueOnce({
      items: [],
      total: 0,
      limit: 100,
      offset: 0,
    } as never);
    vi.mocked(memoryApi.listExperienceSeeds).mockResolvedValueOnce({
      items: [],
      total: 0,
      limit: 6,
      offset: 0,
    } as never);
    renderPage();

    expect(await screen.findByText('No complete experiences yet')).toBeInTheDocument();
    expect(screen.getByText('Your experiences')).toBeInTheDocument();
    expect(screen.getByText('Experiences will take shape as conversations and activity accumulate. You can also tell Magi about a time or event, and it will find the related memories for you.')).toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: 'Organize an experience' })).toHaveLength(1);
    expect(screen.queryByRole('button', { name: 'Build experiences now' })).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Organize an experience' }));
    expect(screen.getByRole('heading', { name: 'Which experience do you want to organize?' })).toBeInTheDocument();
    expect(screen.getByText('An approximate time, place, or event will make the right memories easier to find.')).toBeInTheDocument();
    const prompt = screen.getByLabelText('What experience do you want to organize?');
    expect(prompt).toHaveValue('');
    expect(screen.getByRole('button', { name: 'Start organizing' })).toBeDisabled();

    await user.click(screen.getByRole('button', { name: "Last month's Japan trip" }));
    expect(prompt).toHaveValue("Last month's Japan trip");
    expect(screen.getByRole('button', { name: 'Start organizing' })).toBeEnabled();

    await user.click(screen.getByRole('button', { name: 'Close experience organizer' }));
    expect(screen.queryByRole('heading', { name: 'Which experience do you want to organize?' })).not.toBeInTheDocument();
  });

  it('promotes a pending signal into an experience and refreshes the list', async () => {
    const user = userEvent.setup();
    vi.mocked(memoryApi.listExperienceSeeds)
      .mockResolvedValueOnce({
        items: pendingSeeds,
        total: 2,
        limit: 6,
        offset: 0,
      } as never)
      .mockResolvedValueOnce({
        items: [pendingSeeds[1]],
        total: 1,
        limit: 6,
        offset: 0,
      } as never);
    renderPage();

    await screen.findByText('Possible Japan trip planning');
    await user.click(screen.getAllByRole('button', { name: 'Make experience' })[0]);

    await waitFor(() => {
      expect(memoryApi.promoteExperienceSeed).toHaveBeenCalledWith('seed-1');
    });
    expect(memoryApi.listExperiences).toHaveBeenCalledTimes(2);
  });

  it('organizes a natural-language request into a resumable draft page', async () => {
    const user = userEvent.setup();
    renderPage();

    await screen.findByText('Launch week');
    await user.click(screen.getByRole('button', { name: 'Organize an experience' }));
    await user.type(
      screen.getByLabelText('What experience do you want to organize?'),
      '2026年5月1日到10日 日本旅行',
    );
    await user.click(screen.getByRole('button', { name: 'Start organizing' }));

    await waitFor(() => {
      expect(memoryApi.organizeExperienceDraft).toHaveBeenCalledWith({
        query_text: '2026年5月1日到10日 日本旅行',
      });
    });
    expect(await screen.findByRole('link', { name: 'Back to experiences' })).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Organize experience' })).not.toBeInTheDocument();
    expect(screen.getByRole('heading', { name: '2026年5月 日本旅行' })).toBeInTheDocument();
    expect(screen.getByRole('checkbox', { name: '出发前，把路线定下来' })).toBeChecked();
    expect(screen.getByText('比较新干线车票和住宿，把第一段行程安排清楚。')).toBeInTheDocument();
    expect(screen.queryByLabelText('Title')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Chapter title')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Chapter summary')).not.toBeInTheDocument();
  });

  it('starts with a read-only preview and reveals editing controls only on request', async () => {
    const user = userEvent.setup();
    renderDraftPage();

    expect(await screen.findByText('Based on your description: 2026年5月1日到10日 日本旅行')).toBeInTheDocument();
    expect(screen.getByText('Experience preview')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: '2026年5月 日本旅行' })).toBeInTheDocument();
    expect(screen.getByText('Memory segments: 1')).toBeInTheDocument();
    expect(screen.getByText('从东京走到京都、奈良和大阪的一段旅行。')).toBeInTheDocument();
    expect(screen.queryByLabelText('Title')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Start date')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('One-sentence recap')).not.toBeInTheDocument();

    await openDraftEditor(user);

    expect(screen.getByLabelText('Title')).toHaveValue('2026年5月 日本旅行');
    expect(screen.getByLabelText('Start date')).toBeInTheDocument();
    expect(screen.getByLabelText('End date')).toBeInTheDocument();
    expect(screen.getByLabelText('One-sentence recap')).toHaveValue('从东京走到京都、奈良和大阪的一段旅行。');
  });

  it('uses the shared experience hero without a workspace-style draft title bar', async () => {
    vi.mocked(memoryApi.getExperienceDraft).mockResolvedValueOnce(makeExperienceDraft({
      user_cover_asset_ref: 'manual-entry-asset://draft-cover.jpg',
    } as never) as never);

    renderDraftPage();

    const backButtons = await screen.findAllByRole('link', { name: 'Back to experiences' });
    expect(backButtons).toHaveLength(1);
    expect(screen.queryByRole('heading', { name: 'Organize experience' })).not.toBeInTheDocument();
    expect(screen.queryByText('Saved')).not.toBeInTheDocument();
    const hero = screen.getByTestId('experience-cover-hero');
    expect(hero).toContainElement(backButtons[0]);
    expect(hero).toContainElement(screen.getByRole('heading', { name: '2026年5月 日本旅行' }));
    expect(getExperienceCoverImage().getAttribute('src')).toContain(
      encodeURIComponent('manual-entry-asset://draft-cover.jpg'),
    );
    expect(within(hero).getByRole('button', { name: 'Change cover' })).toBeInTheDocument();
    expect(within(hero).getByRole('button', { name: 'Adjust title and recap' })).toBeInTheDocument();
  });

  it('uploads a draft cover and keeps the persisted asset in the shared hero', async () => {
    const updatedDraft = makeExperienceDraft({
      user_cover_asset_ref: 'manual-entry-asset://persisted-draft-cover.jpg',
    } as never);
    const draftApi = memoryApi as typeof memoryApi & {
      uploadExperienceDraftCover: ReturnType<typeof vi.fn>;
    };
    vi.mocked(draftApi.uploadExperienceDraftCover).mockResolvedValueOnce(updatedDraft);
    const user = userEvent.setup();
    renderDraftPage();

    const coverFile = new File(['cover'], 'draft-cover.png', { type: 'image/png' });
    await user.upload(await screen.findByLabelText('Choose cover file'), coverFile);

    expect(URL.createObjectURL).toHaveBeenCalledWith(coverFile);
    await waitFor(() => {
      expect(draftApi.uploadExperienceDraftCover).toHaveBeenCalledWith('draft-japan', coverFile, 1778500000);
    });
    expect(getExperienceCoverImage().getAttribute('src')).toContain(
      encodeURIComponent('manual-entry-asset://persisted-draft-cover.jpg'),
    );
  });

  it('shows chapter event metadata without loading episode content', async () => {
    vi.mocked(memoryApi.getExperienceDraft).mockResolvedValueOnce(makeExperienceDraft({
      chapters: [{
        ...defaultDraftChapter,
        episode_ids: ['ep-create-1', 'ep-create-2'],
        event_ids: ['evt-direct'],
        event_count: 4,
      }],
    }) as never);

    renderDraftPage();

    expect(await screen.findByText('Events: 4')).toBeInTheDocument();
    expect(memoryApi.getEpisode).not.toHaveBeenCalled();
  });

  it('does not present a partial direct count as the total when episode membership is unknown', async () => {
    vi.mocked(memoryApi.getExperienceDraft).mockResolvedValueOnce(makeExperienceDraft({
      chapters: [{
        ...defaultDraftChapter,
        episode_ids: ['ep-unknown'],
        event_ids: ['evt-direct'],
        event_count: undefined,
      }],
    }) as never);

    renderDraftPage();

    expect(await screen.findByText('Sources: 1')).toBeInTheDocument();
    expect(screen.queryByText('Events: 1')).not.toBeInTheDocument();
  });

  it('clears a stale count after shared-source dedupe and merges the hydrated count only', async () => {
    const chapterA: ExperienceDraftChapter = {
      ...defaultDraftChapter,
      chapter_id: 'chapter-a',
      title: 'Shared source owner',
      episode_ids: ['ep-shared'],
      event_count: 2,
    };
    const chapterB: ExperienceDraftChapter = {
      ...defaultDraftChapter,
      chapter_id: 'chapter-b',
      draft_order: 1,
      title: 'Filtered segment',
      episode_ids: ['ep-shared', 'ep-unique'],
      event_count: 5,
    };
    const saveResponse = createDeferred<ExperienceDraft>();
    vi.mocked(memoryApi.getExperienceDraft).mockResolvedValueOnce(makeExperienceDraft({
      chapters: [chapterA, chapterB],
    }) as never);
    vi.mocked(memoryApi.updateExperienceDraft).mockReturnValueOnce(saveResponse.promise);
    const user = userEvent.setup();
    renderDraftPage();

    await waitFor(() => expect(memoryApi.updateExperienceDraft).toHaveBeenCalledTimes(1), { timeout: 1500 });
    const firstPayload = vi.mocked(memoryApi.updateExperienceDraft).mock.calls[0][1];
    const filteredChapter = firstPayload.chapters?.find((chapter) => chapter.chapter_id === 'chapter-b');
    expect(filteredChapter?.episode_ids).toEqual(['ep-unique']);
    expect(filteredChapter).not.toHaveProperty('event_count');

    await openDraftEditor(user);
    const titleInput = screen.getByLabelText('Title');
    await user.type(titleInput, ' updated');
    const editedTitle = (titleInput as HTMLInputElement).value;
    await act(async () => {
      saveResponse.resolve(makeExperienceDraft({
        title: 'stale server title',
        chapters: (firstPayload.chapters ?? []).map((chapter) => (
          chapter.chapter_id === 'chapter-b' ? { ...chapter, event_count: 1 } : chapter
        )),
        possible_evidence: firstPayload.possible_evidence ?? [],
        excluded_evidence: firstPayload.excluded_evidence ?? [],
      }));
      await saveResponse.promise;
    });

    const filteredCard = screen.getByText('Filtered segment').closest('article');
    expect(filteredCard).not.toBeNull();
    expect(await within(filteredCard as HTMLElement).findByText('Events: 1')).toBeInTheDocument();
    expect(titleInput).toHaveValue(editedTitle);
    await waitFor(() => expect(memoryApi.updateExperienceDraft).toHaveBeenCalledTimes(2), { timeout: 1500 });
    const latestPayload = vi.mocked(memoryApi.updateExperienceDraft).mock.calls[1][1];
    expect(latestPayload.title).toBe(editedTitle);
    expect(latestPayload.chapters?.find((chapter) => chapter.chapter_id === 'chapter-b')?.event_count).toBe(1);
  });

  it('invalidates the original count when only part of a segment can be restored', async () => {
    const restoreChapter = {
      chapter_id: 'chapter-partial',
      chapter_order: 10,
      episode_ids: ['ep-shared', 'ep-free'],
      event_ids: [],
      event_count: 5,
    };
    const possibleEvidence: ExperienceDraftEvidence[] = restoreChapter.episode_ids.map((refId) => ({
      ref_type: 'episode',
      ref_id: refId,
      title: 'Partially restorable segment',
      summary: 'Only one source remains available.',
      event_count: 5,
      restore_chapter: restoreChapter,
    }));
    const initialDraft = makeExperienceDraft({
      chapters: [{
        ...defaultDraftChapter,
        chapter_id: 'chapter-owner',
        title: 'Already selected',
        episode_ids: ['ep-shared'],
      }],
      possible_evidence: possibleEvidence,
    });
    vi.mocked(memoryApi.getExperienceDraft).mockResolvedValueOnce(initialDraft as never);
    vi.mocked(memoryApi.updateExperienceDraft).mockImplementation(async (_draftId, payload) => ({
      ...initialDraft,
      ...payload,
      chapters: (payload.chapters ?? []).map((chapter) => (
        chapter.chapter_id === 'chapter-partial' ? { ...chapter, event_count: 1 } : chapter
      )),
    }) as never);
    const user = userEvent.setup();
    renderDraftPage();

    await user.click(await screen.findByText(/Possibly related \(/));
    await user.click(screen.getByRole('checkbox', { name: 'Partially restorable segment' }));

    await waitFor(() => expect(memoryApi.updateExperienceDraft).toHaveBeenCalled(), { timeout: 1500 });
    const updateCalls = vi.mocked(memoryApi.updateExperienceDraft).mock.calls;
    const payload = updateCalls[updateCalls.length - 1]?.[1];
    const restored = payload?.chapters?.find((chapter) => chapter.chapter_id === 'chapter-partial');
    expect(restored?.episode_ids).toEqual(['ep-free']);
    expect(restored).not.toHaveProperty('event_count');
    const restoredCard = screen.getByText('Partially restorable segment').closest('article');
    expect(restoredCard).not.toBeNull();
    expect(await within(restoredCard as HTMLElement).findByText('Events: 1')).toBeInTheDocument();
  });

  it('loads and wraps a direct-event-only segment on demand with a friendly source label', async () => {
    const longContent = `Direct event ${'x'.repeat(180)}`;
    vi.mocked(memoryApi.getExperienceDraft).mockResolvedValueOnce(makeExperienceDraft({
      chapters: [{
        ...defaultDraftChapter,
        episode_ids: [],
        event_ids: ['evt-direct'],
        event_count: 1,
      }],
    }) as never);
    vi.mocked(memoryApi.getL1Events).mockResolvedValueOnce({
      items: [{
        event_id: 'evt-direct',
        event_type: 'UserMessage',
        source: 'chat',
        timestamp: 1777566600,
        content: longContent,
      }],
      total: 1,
      limit: 1,
      offset: 0,
    } as never);
    const user = userEvent.setup();
    renderDraftPage();

    const viewButton = await screen.findByRole('button', { name: 'View content' });
    expect(memoryApi.getEpisode).not.toHaveBeenCalled();
    expect(memoryApi.getL1Events).not.toHaveBeenCalled();
    await user.click(viewButton);

    expect(memoryApi.getL1Events).toHaveBeenCalledWith({ event_id: 'evt-direct', limit: 1 });
    expect(memoryApi.getEpisode).not.toHaveBeenCalled();
    expect(await screen.findByText(longContent)).toHaveClass('wrap-break-word');
    expect(screen.getByText('Chat')).toHaveClass('wrap-break-word');
    expect(screen.getByText('Events: 1')).toBeInTheDocument();
  });

  it('merges direct and episode events without showing duplicates', async () => {
    vi.mocked(memoryApi.getExperienceDraft).mockResolvedValueOnce(makeExperienceDraft({
      chapters: [{
        ...defaultDraftChapter,
        event_ids: ['evt-route-search', 'evt-direct'],
        event_count: 3,
      }],
    }) as never);
    vi.mocked(memoryApi.getL1Events).mockImplementation(async ({ event_id } = {}) => ({
      items: event_id ? [{
        event_id,
        event_type: 'BrowserEvent',
        source: 'chat',
        timestamp: 1777566600,
        content: event_id === 'evt-direct'
          ? 'A direct note outside the episode.'
          : 'Compared Shinkansen routes and Kyoto lodging.',
      }] : [],
      total: event_id ? 1 : 0,
      limit: 1,
      offset: 0,
    }) as never);
    const user = userEvent.setup();
    renderDraftPage();

    await user.click(await screen.findByRole('button', { name: 'View content' }));

    expect(await screen.findByText('A direct note outside the episode.')).toBeInTheDocument();
    expect(screen.getAllByText('Compared Shinkansen routes and Kyoto lodging.')).toHaveLength(1);
    expect(screen.getByRole('list').querySelectorAll('li')).toHaveLength(3);
    expect(screen.getByText('Events: 3')).toBeInTheDocument();
  });

  it('merges duplicate event fields and keeps the readable direct copy', async () => {
    vi.mocked(memoryApi.getExperienceDraft).mockResolvedValueOnce(makeExperienceDraft({
      chapters: [{
        ...defaultDraftChapter,
        event_ids: ['evt-merge'],
        event_count: 1,
      }],
    }) as never);
    vi.mocked(memoryApi.getEpisode).mockResolvedValueOnce({
      events: [{
        episode_id: 'ep-create-1',
        event_id: 'evt-merge',
        membership_role: 'member',
        membership_confidence: 0.9,
        added_at: 1777566600,
        timestamp: null,
        source: null,
        content_preview: '',
      }],
    } as never);
    vi.mocked(memoryApi.getL1Events).mockResolvedValueOnce({
      items: [{
        event_id: 'evt-merge',
        event_type: 'UserMessage',
        source: 'chat',
        timestamp: 1777566600,
        content: 'Complete direct event content.',
      }],
      total: 1,
      limit: 1,
      offset: 0,
    } as never);
    const user = userEvent.setup();
    renderDraftPage();

    await user.click(await screen.findByRole('button', { name: 'View content' }));

    expect(await screen.findByText('Complete direct event content.')).toBeInTheDocument();
    expect(screen.getByText('Chat')).toBeInTheDocument();
    expect(screen.getByRole('list').querySelectorAll('li')).toHaveLength(1);
  });

  it('bounds concurrent direct-event detail requests for a large segment', async () => {
    const eventIds = Array.from({ length: 24 }, (_, index) => `evt-large-${index}`);
    vi.mocked(memoryApi.getExperienceDraft).mockResolvedValueOnce(makeExperienceDraft({
      chapters: [{
        ...defaultDraftChapter,
        episode_ids: [],
        event_ids: eventIds,
        event_count: eventIds.length,
      }],
    }) as never);
    let activeRequests = 0;
    let maxActiveRequests = 0;
    vi.mocked(memoryApi.getL1Events).mockImplementation(async ({ event_id } = {}) => {
      activeRequests += 1;
      maxActiveRequests = Math.max(maxActiveRequests, activeRequests);
      await new Promise((resolve) => window.setTimeout(resolve, 10));
      activeRequests -= 1;
      return {
        items: event_id ? [{
          event_id,
          event_type: 'UserMessage',
          source: 'chat',
          timestamp: 1777566600,
          content: `Large direct content ${event_id}`,
        }] : [],
        total: event_id ? 1 : 0,
        limit: 1,
        offset: 0,
      } as never;
    });
    const user = userEvent.setup();
    renderDraftPage();

    await user.click(await screen.findByRole('button', { name: 'View content' }));

    expect(await screen.findByText('Large direct content evt-large-23')).toBeInTheDocument();
    expect(memoryApi.getL1Events).toHaveBeenCalledTimes(eventIds.length);
    expect(maxActiveRequests).toBeGreaterThan(1);
    expect(maxActiveRequests).toBeLessThanOrEqual(6);
  });

  it('loads readable episode content once after the selected segment opens', async () => {
    const contentRequest = createDeferred<Awaited<ReturnType<typeof memoryApi.getEpisode>>>();
    vi.mocked(memoryApi.getEpisode).mockReturnValueOnce(contentRequest.promise);
    const user = userEvent.setup();
    renderDraftPage();

    const viewButton = await screen.findByRole('button', { name: 'View content' });
    expect(memoryApi.getEpisode).not.toHaveBeenCalled();
    expect(screen.queryByText('Loading segment content...')).not.toBeInTheDocument();
    await user.click(viewButton);

    expect(memoryApi.getEpisode).toHaveBeenCalledWith('ep-create-1');
    expect(memoryApi.getEpisode).toHaveBeenCalledTimes(1);
    expect(screen.getByText('Loading segment content...')).toBeInTheDocument();
    await act(async () => {
      contentRequest.resolve({
        episode_id: 'ep-create-1',
        episode_type: 'activity',
        status: 'active',
        time_start: 1777564800,
        time_end: 1777651200,
        source_event_count: 1,
        primary_entity_ids: [],
        primary_place_ids: [],
        primary_topic_keys: [],
        inferred: [],
        events: [{
          episode_id: 'ep-create-1',
          event_id: 'evt-route-search',
          membership_role: 'member',
          membership_confidence: 0.92,
          added_at: 1777566600,
          timestamp: 1777566600,
          event_type: 'BrowserEvent',
          source: 'chrome',
          content_preview: 'Compared Shinkansen routes and Kyoto lodging.',
        }],
      } as never);
      await contentRequest.promise;
    });

    expect(await screen.findByText('Compared Shinkansen routes and Kyoto lodging.')).toBeInTheDocument();
    expect(screen.getByText('chrome')).toBeInTheDocument();
    expect(screen.queryByText('ep-create-1')).not.toBeInTheDocument();
    expect(memoryApi.getEpisode).toHaveBeenCalledTimes(1);

    await user.click(screen.getByRole('button', { name: 'Hide content' }));
    expect(screen.queryByText('Compared Shinkansen routes and Kyoto lodging.')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'View content' }));
    expect(screen.getByText('Compared Shinkansen routes and Kyoto lodging.')).toBeInTheDocument();
    expect(memoryApi.getEpisode).toHaveBeenCalledTimes(1);
  });

  it('shows empty and failure states without exposing evidence identifiers', async () => {
    vi.mocked(memoryApi.getExperienceDraft).mockResolvedValueOnce(makeExperienceDraft({
      chapters: [
        { ...defaultDraftChapter, chapter_id: 'empty', title: '空内容', episode_ids: ['ep-empty'] },
        { ...defaultDraftChapter, chapter_id: 'failed', title: '读取失败', episode_ids: ['ep-failed'], draft_order: 1 },
      ],
    }) as never);
    vi.mocked(memoryApi.getEpisode)
      .mockResolvedValueOnce({ events: [] } as never)
      .mockRejectedValueOnce(new Error('network failed'));
    const user = userEvent.setup();
    renderDraftPage();

    const viewButtons = await screen.findAllByRole('button', { name: 'View content' });
    expect(memoryApi.getEpisode).not.toHaveBeenCalled();
    expect(screen.queryByText('No readable event content is available for this segment.')).not.toBeInTheDocument();
    expect(screen.queryByText('Could not load this segment. Try again.')).not.toBeInTheDocument();
    await user.click(viewButtons[0]);
    expect(await screen.findByText('No readable event content is available for this segment.')).toBeInTheDocument();
    expect(memoryApi.getEpisode).toHaveBeenCalledTimes(1);

    await user.click(viewButtons[1]);
    expect(await screen.findByText('Could not load this segment. Try again.')).toBeInTheDocument();
    expect(memoryApi.getEpisode).toHaveBeenCalledTimes(2);
    expect(screen.queryByText('ep-empty')).not.toBeInTheDocument();
    expect(screen.queryByText('ep-failed')).not.toBeInTheDocument();
  });

  it('isolates late saves when switching to another draft', async () => {
    const newDraftLoad = createDeferred<ExperienceDraft>();
    const oldSave = createDeferred<ExperienceDraft>();
    const oldDraft = makeExperienceDraft({ draft_id: 'draft-old', title: 'Old draft' });
    const newDraft = makeExperienceDraft({ draft_id: 'draft-new', title: 'New draft' });
    vi.mocked(memoryApi.getExperienceDraft).mockImplementation(async (draftId) => {
      if (draftId === 'draft-old') return oldDraft;
      return newDraftLoad.promise;
    });
    vi.mocked(memoryApi.updateExperienceDraft).mockImplementation(async (draftId, payload) => {
      if (draftId === 'draft-old') return oldSave.promise;
      return { ...newDraft, ...payload } as ExperienceDraft;
    });
    const user = userEvent.setup();
    renderSwitchableDraftPage();

    await openDraftEditor(user);
    await user.type(screen.getByLabelText('Title'), ' stale save');
    await waitFor(() => {
      expect(vi.mocked(memoryApi.updateExperienceDraft).mock.calls.filter(([id]) => id === 'draft-old')).toHaveLength(1);
    }, { timeout: 1500 });

    await user.click(screen.getByRole('button', { name: 'Open new draft' }));
    expect(screen.queryByDisplayValue(/Old draft/)).not.toBeInTheDocument();
    expect(screen.getByText('Loading...')).toBeInTheDocument();

    await act(async () => {
      newDraftLoad.resolve(newDraft);
      await newDraftLoad.promise;
    });
    await openDraftEditor(user);
    const newTitleInput = screen.getByLabelText('Title');
    await user.type(newTitleInput, '!');
    await waitFor(() => {
      expect(vi.mocked(memoryApi.updateExperienceDraft).mock.calls.filter(([id]) => id === 'draft-new')).toHaveLength(1);
    }, { timeout: 1500 });

    await act(async () => {
      oldSave.resolve({ ...oldDraft, title: 'Late old response' });
      await oldSave.promise;
    });
    expect(newTitleInput).toHaveValue('New draft!');

    await user.type(newTitleInput, '?');
    await waitFor(() => {
      expect(vi.mocked(memoryApi.updateExperienceDraft).mock.calls.filter(([id]) => id === 'draft-new')).toHaveLength(2);
    }, { timeout: 1500 });
    expect(newTitleInput).toHaveValue('New draft!?');
  });

  it('shows friendly create failure feedback and allows retry', async () => {
    vi.mocked(memoryApi.createExperienceFromDraft)
      .mockRejectedValueOnce(new Error('internal database detail'))
      .mockResolvedValueOnce({
        draft_id: 'draft-japan', experience_id: 'exp-manual', experience: null,
      } as never);
    const user = userEvent.setup();
    renderDraftPage();

    await user.click(await screen.findByRole('button', { name: 'Create experience' }));

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Could not create this experience. Try again.');
    expect(screen.queryByText('internal database detail')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Create experience' })).toBeEnabled();

    await user.click(screen.getByRole('button', { name: 'Create experience' }));
    await waitFor(() => expect(memoryApi.createExperienceFromDraft).toHaveBeenCalledTimes(2));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('does not expose internal model reasoning when evidence is insufficient', async () => {
    const internalReason = "The seed title '2026年7月台风' is not supported by the evidence.";
    vi.mocked(memoryApi.organizeExperienceDraft).mockResolvedValueOnce({
      status: 'insufficient',
      draft: null,
      choices: [],
      message: internalReason,
    });
    const user = userEvent.setup();
    renderPage();

    await screen.findByText('Launch week');
    await user.click(screen.getByRole('button', { name: 'Organize an experience' }));
    await user.type(
      screen.getByLabelText('What experience do you want to organize?'),
      '2026年7月台风',
    );
    await user.click(screen.getByRole('button', { name: 'Start organizing' }));

    const notice = await screen.findByRole('status');
    expect(notice).toHaveTextContent('No closely related records were found. Try adding an approximate date or what happened.');
    expect(notice).not.toHaveClass('text-destructive');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.queryByText(internalReason)).not.toBeInTheDocument();
  });

  it('keeps a real organize failure distinct from an insufficient-evidence notice', async () => {
    vi.mocked(memoryApi.organizeExperienceDraft).mockRejectedValueOnce(new Error('network detail'));
    const user = userEvent.setup();
    renderPage();

    await screen.findByText('Launch week');
    await user.click(screen.getByRole('button', { name: 'Organize an experience' }));
    await user.type(
      screen.getByLabelText('What experience do you want to organize?'),
      '2026年7月台风',
    );
    await user.click(screen.getByRole('button', { name: 'Start organizing' }));

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Could not create the experience.');
    expect(alert).toHaveClass('text-destructive');
    expect(screen.queryByText('network detail')).not.toBeInTheDocument();
  });

  it('round-trips a multi-source chapter in place and moves keyboard focus with an announcement', async () => {
    const beforeChapter: ExperienceDraftChapter = {
      ...defaultDraftChapter,
      chapter_id: 'chapter-before',
      draft_order: 10,
      title: '抵达东京',
      episode_ids: ['ep-before'],
    };
    const targetChapter: ExperienceDraftChapter = {
      ...defaultDraftChapter,
      chapter_id: 'chapter-target',
      draft_order: 20,
      title: '把路线定下来',
      episode_ids: ['ep-route-1', 'ep-route-2'],
      event_ids: ['evt-route-1'],
      event_count: 7,
    };
    const afterChapter: ExperienceDraftChapter = {
      ...defaultDraftChapter,
      chapter_id: 'chapter-after',
      draft_order: 30,
      title: '前往京都',
      episode_ids: ['ep-after'],
    };
    vi.mocked(memoryApi.getExperienceDraft).mockResolvedValueOnce(makeExperienceDraft({
      chapters: [beforeChapter, targetChapter, afterChapter],
    }) as never);
    const user = userEvent.setup();
    renderDraftPage();

    const includedCheckbox = await screen.findByRole('checkbox', { name: '把路线定下来' });
    includedCheckbox.focus();
    await user.keyboard(' ');

    const possibleSummary = screen.getByText(/Possibly related \(/);
    expect(possibleSummary.closest('details')).toHaveAttribute('open');
    const possibleCheckbox = screen.getByRole('checkbox', { name: '把路线定下来' });
    await waitFor(() => expect(possibleCheckbox).toHaveFocus());
    expect(possibleCheckbox).not.toBeChecked();
    expect(screen.getByRole('status')).toHaveTextContent('Possibly related: 把路线定下来');

    await waitFor(() => {
      expect(memoryApi.updateExperienceDraft).toHaveBeenCalledWith(
        'draft-japan',
        expect.objectContaining({
          chapters: [beforeChapter, afterChapter],
          possible_evidence: expect.arrayContaining([
            expect.objectContaining({
              ref_type: 'episode',
              ref_id: 'ep-route-1',
              event_count: 7,
              restore_chapter: {
                chapter_id: 'chapter-target',
                chapter_order: 20,
                episode_ids: ['ep-route-1', 'ep-route-2'],
                event_ids: ['evt-route-1'],
                event_count: 7,
              },
            }),
            expect.objectContaining({ ref_type: 'episode', ref_id: 'ep-route-2' }),
            expect.objectContaining({ ref_type: 'event', ref_id: 'evt-route-1' }),
          ]),
        }),
      );
    }, { timeout: 1500 });

    await user.keyboard(' ');

    const restoredCheckbox = await screen.findByRole('checkbox', { name: '把路线定下来' });
    await waitFor(() => expect(restoredCheckbox).toHaveFocus());
    expect(restoredCheckbox).toBeChecked();
    expect(screen.getByRole('status')).toHaveTextContent('Choose what belongs in this experience: 把路线定下来');
    await waitFor(() => expect(memoryApi.updateExperienceDraft).toHaveBeenCalledTimes(2), { timeout: 1500 });
    const calls = vi.mocked(memoryApi.updateExperienceDraft).mock.calls;
    expect(calls[calls.length - 1][1]).toEqual(expect.objectContaining({
      chapters: [beforeChapter, targetChapter, afterChapter],
      possible_evidence: [],
    }));
  });

  it('preserves stable chapter order after multiple moves, autosave, reload, and reverse restoration', async () => {
    const chapterA = { ...defaultDraftChapter, chapter_id: 'chapter-a', title: '第一段', episode_ids: ['ep-a'], draft_order: 10 };
    const chapterB = { ...defaultDraftChapter, chapter_id: 'chapter-b', title: '第二段', episode_ids: ['ep-b'], draft_order: 20 };
    const chapterC = { ...defaultDraftChapter, chapter_id: 'chapter-c', title: '第三段', episode_ids: ['ep-c'], draft_order: 30 };
    vi.mocked(memoryApi.getExperienceDraft).mockResolvedValueOnce(makeExperienceDraft({
      chapters: [chapterA, chapterB, chapterC],
    }) as never);
    const user = userEvent.setup();
    const firstRender = renderDraftPage();

    await user.click(await screen.findByRole('checkbox', { name: '第一段' }));
    await waitFor(() => expect(memoryApi.updateExperienceDraft).toHaveBeenCalledTimes(1), { timeout: 1500 });
    await user.click(screen.getByRole('checkbox', { name: '第三段' }));
    await waitFor(() => expect(memoryApi.updateExperienceDraft).toHaveBeenCalledTimes(2), { timeout: 1500 });

    const firstSessionCalls = vi.mocked(memoryApi.updateExperienceDraft).mock.calls;
    const persisted = firstSessionCalls[firstSessionCalls.length - 1][1];
    expect(persisted.chapters).toEqual([chapterB]);
    expect(persisted.possible_evidence).toEqual(expect.arrayContaining([
      expect.objectContaining({
        ref_id: 'ep-a',
        restore_chapter: expect.objectContaining({ chapter_id: 'chapter-a', chapter_order: 10 }),
      }),
      expect.objectContaining({
        ref_id: 'ep-c',
        restore_chapter: expect.objectContaining({ chapter_id: 'chapter-c', chapter_order: 30 }),
      }),
    ]));

    firstRender.unmount();
    vi.mocked(memoryApi.updateExperienceDraft).mockClear();
    vi.mocked(memoryApi.getExperienceDraft).mockResolvedValueOnce(makeExperienceDraft({
      chapters: persisted.chapters ?? [],
      possible_evidence: persisted.possible_evidence ?? [],
      excluded_evidence: persisted.excluded_evidence ?? [],
    }) as never);
    renderDraftPage();

    await user.click(await screen.findByText(/Possibly related \(/));
    await user.click(screen.getByRole('checkbox', { name: '第三段' }));
    await waitFor(() => expect(memoryApi.updateExperienceDraft).toHaveBeenCalledTimes(1), { timeout: 1500 });
    await user.click(screen.getByRole('checkbox', { name: '第一段' }));
    await waitFor(() => expect(memoryApi.updateExperienceDraft).toHaveBeenCalledTimes(2), { timeout: 1500 });

    const secondSessionCalls = vi.mocked(memoryApi.updateExperienceDraft).mock.calls;
    expect(secondSessionCalls[secondSessionCalls.length - 1][1].chapters).toEqual([
      chapterA,
      chapterB,
      chapterC,
    ]);
  });

  it('deduplicates episode and event references across selected chapters on load', async () => {
    const ownerChapter = {
      ...defaultDraftChapter,
      chapter_id: 'chapter-owner',
      title: '先出现的章节',
      episode_ids: ['shared-episode'],
      event_ids: ['shared-event'],
      draft_order: 10,
    };
    const duplicateChapter = {
      ...defaultDraftChapter,
      chapter_id: 'chapter-duplicate',
      title: '后出现的章节',
      episode_ids: ['shared-episode', 'unique-episode'],
      event_ids: ['shared-event', 'unique-event'],
      draft_order: 20,
    };
    vi.mocked(memoryApi.getExperienceDraft).mockResolvedValueOnce(makeExperienceDraft({
      chapters: [ownerChapter, duplicateChapter],
    }) as never);

    renderDraftPage();

    await screen.findByRole('checkbox', { name: '先出现的章节' });
    await waitFor(() => {
      expect(memoryApi.updateExperienceDraft).toHaveBeenCalledWith(
        'draft-japan',
        expect.objectContaining({
          chapters: [
            ownerChapter,
            expect.objectContaining({
              chapter_id: 'chapter-duplicate',
              episode_ids: ['unique-episode'],
              event_ids: ['unique-event'],
              draft_order: 20,
            }),
          ],
        }),
      );
    }, { timeout: 1500 });
  });

  it('drops a later chapter emptied by deduplication before creation while preserving direct event evidence', async () => {
    const ownerChapter = {
      ...defaultDraftChapter,
      chapter_id: 'chapter-owner',
      title: '保留的章节',
      episode_ids: ['shared-episode'],
      event_ids: ['shared-event'],
      draft_order: 10,
    };
    const emptyDuplicateChapter = {
      ...defaultDraftChapter,
      chapter_id: 'chapter-empty-duplicate',
      title: '完全重复的章节',
      episode_ids: ['shared-episode'],
      event_ids: ['shared-event'],
      draft_order: 20,
    };
    const directEventChapter = {
      ...defaultDraftChapter,
      chapter_id: 'chapter-direct-event',
      title: '独立事件章节',
      episode_ids: [],
      event_ids: ['direct-event'],
      draft_order: 30,
    };
    vi.mocked(memoryApi.getExperienceDraft).mockResolvedValueOnce(makeExperienceDraft({
      chapters: [ownerChapter, emptyDuplicateChapter, directEventChapter],
    }) as never);
    const user = userEvent.setup();
    renderDraftPage();

    await screen.findByRole('checkbox', { name: '保留的章节' });
    expect(screen.queryByRole('checkbox', { name: '完全重复的章节' })).not.toBeInTheDocument();
    expect(screen.getByRole('checkbox', { name: '独立事件章节' })).toBeChecked();

    await user.click(screen.getByRole('button', { name: 'Create experience' }));

    await waitFor(() => {
      expect(memoryApi.updateExperienceDraft).toHaveBeenCalledWith(
        'draft-japan',
        expect.objectContaining({ chapters: [ownerChapter, directEventChapter] }),
      );
      expect(memoryApi.createExperienceFromDraft).toHaveBeenCalledWith('draft-japan', 1778500000);
    }, { timeout: 1500 });
  });

  it('restores a grouped chapter only from currently available unowned evidence rows', async () => {
    const ownerChapter = {
      ...defaultDraftChapter,
      chapter_id: 'chapter-owner',
      title: '已有章节',
      episode_ids: ['shared-episode'],
      draft_order: 10,
    };
    const restoreChapter = {
      chapter_id: 'chapter-restored',
      chapter_order: 20,
      episode_ids: ['shared-episode', 'free-episode'],
      event_ids: [],
    };
    vi.mocked(memoryApi.getExperienceDraft).mockResolvedValueOnce(makeExperienceDraft({
      chapters: [ownerChapter],
      possible_evidence: [
        {
          ref_type: 'episode',
          ref_id: 'shared-episode',
          title: '待恢复章节',
          summary: '包含一个已经被占用的来源。',
          restore_chapter: restoreChapter,
        },
        {
          ref_type: 'episode',
          ref_id: 'free-episode',
          title: '待恢复章节',
          summary: '包含一个仍可使用的来源。',
          restore_chapter: restoreChapter,
        },
      ] as never,
    }) as never);
    const user = userEvent.setup();
    renderDraftPage();

    await screen.findByRole('checkbox', { name: '已有章节' });
    await waitFor(() => expect(memoryApi.updateExperienceDraft).toHaveBeenCalledTimes(1), { timeout: 1500 });
    vi.mocked(memoryApi.updateExperienceDraft).mockClear();

    await user.click(screen.getByText(/Possibly related \(/));
    await user.click(screen.getByRole('checkbox', { name: '待恢复章节' }));

    await waitFor(() => {
      expect(memoryApi.updateExperienceDraft).toHaveBeenCalledWith(
        'draft-japan',
        expect.objectContaining({
          chapters: [
            ownerChapter,
            expect.objectContaining({
              chapter_id: 'chapter-restored',
              episode_ids: ['free-episode'],
              event_ids: [],
              draft_order: 20,
            }),
          ],
          possible_evidence: [],
        }),
      );
    }, { timeout: 1500 });
  });

  it('restores possible evidence through the disclosure keyboard flow and moves focus to the chapter', async () => {
    vi.mocked(memoryApi.getExperienceDraft).mockResolvedValueOnce(makeExperienceDraft({
      chapters: [],
      possible_evidence: [{
        ref_type: 'episode',
        ref_id: 'ep-create-1',
        title: '出发前，把路线定下来',
        summary: '比较新干线车票和住宿，把第一段行程安排清楚。',
        time_start: 1777564800,
        time_end: 1777651200,
      }],
    }) as never);
    const user = userEvent.setup();
    renderDraftPage();

    const possibleSummaryText = await screen.findByText(/Possibly related \(/);
    const possibleSummary = possibleSummaryText.closest('summary');
    expect(possibleSummary).not.toBeNull();
    possibleSummary?.focus();
    await user.keyboard('{Enter}');
    expect(possibleSummary?.closest('details')).toHaveAttribute('open');
    await user.keyboard('{Tab}');

    const evidenceCheckbox = screen.getByRole('checkbox', { name: '出发前，把路线定下来' });
    expect(evidenceCheckbox).toHaveFocus();
    expect(evidenceCheckbox).not.toBeChecked();
    expect(screen.getByRole('button', { name: 'Create experience' })).toBeDisabled();

    await user.keyboard(' ');

    const chapterCheckbox = await screen.findByRole('checkbox', { name: '出发前，把路线定下来' });
    await waitFor(() => expect(chapterCheckbox).toHaveFocus());
    expect(chapterCheckbox).toBeChecked();
    expect(screen.getByRole('status')).toHaveTextContent('Choose what belongs in this experience: 出发前，把路线定下来');
    await waitFor(() => {
      expect(memoryApi.updateExperienceDraft).toHaveBeenCalledWith(
        'draft-japan',
        expect.objectContaining({
          chapters: [{
            chapter_id: expect.any(String),
            draft_order: 0,
            title: '出发前，把路线定下来',
            summary: '比较新干线车票和住宿，把第一段行程安排清楚。',
            time_start: 1777564800,
            time_end: 1777651200,
            episode_ids: ['ep-create-1'],
            event_ids: [],
          }],
          possible_evidence: [],
        }),
      );
    }, { timeout: 1500 });
  });

  it('keeps selected, possible, and excluded references exclusive while preserving reference types', async () => {
    const possibleEvent: ExperienceDraftEvidence = {
      ref_type: 'event',
      ref_id: 'shared-id',
      title: '同名事件',
      summary: '事件来源应该保留。',
    };
    const possibleEpisode: ExperienceDraftEvidence = {
      ref_type: 'episode',
      ref_id: 'possible-only',
      title: '待选章节',
      summary: '只应出现在待选集合。',
    };
    const excludedEvent: ExperienceDraftEvidence = {
      ref_type: 'event',
      ref_id: 'excluded-only',
      title: '排除事件',
      summary: '只应出现在排除集合。',
    };
    vi.mocked(memoryApi.getExperienceDraft).mockResolvedValueOnce(makeExperienceDraft({
      chapters: [{ ...defaultDraftChapter, episode_ids: ['shared-id'] }],
      possible_evidence: [
        { ...possibleEvent, ref_type: 'episode', title: '重复章节来源' },
        possibleEvent,
        { ...possibleEvent },
        possibleEpisode,
      ],
      excluded_evidence: [
        { ...possibleEvent, ref_type: 'episode', title: '已选但仍被排除' },
        { ...possibleEvent },
        { ...possibleEpisode },
        excludedEvent,
        { ...excludedEvent },
      ],
    }) as never);

    renderDraftPage();

    await screen.findByRole('checkbox', { name: '出发前，把路线定下来' });
    await waitFor(() => {
      expect(memoryApi.updateExperienceDraft).toHaveBeenCalledWith(
        'draft-japan',
        expect.objectContaining({
          possible_evidence: [possibleEvent, possibleEpisode],
          excluded_evidence: [excludedEvent],
        }),
      );
    }, { timeout: 1500 });
  });

  it('waits for the in-flight save and the latest save before creating', async () => {
    const firstSave = createDeferred<ExperienceDraft>();
    const latestSave = createDeferred<ExperienceDraft>();
    const laterChapter: ExperienceDraftChapter = {
      ...defaultDraftChapter,
      chapter_id: 'chapter-later',
      draft_order: 1,
      title: '前往京都',
      episode_ids: ['ep-later'],
    };
    vi.mocked(memoryApi.getExperienceDraft).mockResolvedValueOnce(makeExperienceDraft({
      chapters: [defaultDraftChapter, laterChapter],
    }) as never);
    vi.mocked(memoryApi.updateExperienceDraft)
      .mockReset()
      .mockImplementationOnce(() => firstSave.promise)
      .mockImplementationOnce(() => latestSave.promise);
    const user = userEvent.setup();
    renderDraftPage();

    await openDraftEditor(user);
    const title = await screen.findByLabelText('Title');
    await user.clear(title);
    await user.type(title, '第一次保存');
    await waitFor(() => expect(memoryApi.updateExperienceDraft).toHaveBeenCalledTimes(1), { timeout: 1500 });

    await user.click(screen.getByRole('checkbox', { name: '前往京都' }));
    await user.click(screen.getByRole('button', { name: 'Create experience' }));

    expect(memoryApi.updateExperienceDraft).toHaveBeenCalledTimes(1);
    expect(memoryApi.createExperienceFromDraft).not.toHaveBeenCalled();

    await act(async () => {
      firstSave.resolve(makeExperienceDraft());
      await Promise.resolve();
    });
    await waitFor(() => expect(memoryApi.updateExperienceDraft).toHaveBeenCalledTimes(2));
    expect(vi.mocked(memoryApi.updateExperienceDraft).mock.calls[1][1]).toEqual(
      expect.objectContaining({
        chapters: [defaultDraftChapter],
        possible_evidence: [expect.objectContaining({
          ref_type: 'episode',
          ref_id: 'ep-later',
          restore_chapter: expect.objectContaining({ chapter_id: 'chapter-later' }),
        })],
      }),
    );
    expect(memoryApi.createExperienceFromDraft).not.toHaveBeenCalled();

    await act(async () => {
      latestSave.resolve(makeExperienceDraft());
      await Promise.resolve();
    });
    await waitFor(() => {
      expect(memoryApi.createExperienceFromDraft).toHaveBeenCalledWith('draft-japan', 1778500000);
    });
  });

  it('saves draft edits before creating the experience', async () => {
    const user = userEvent.setup();
    renderDraftPage();

    await openDraftEditor(user);
    const title = await screen.findByLabelText('Title');
    await user.clear(title);
    await user.type(title, '十天日本旅行');
    await user.click(screen.getByRole('button', { name: 'Create experience' }));

    await waitFor(() => {
      expect(memoryApi.updateExperienceDraft).toHaveBeenCalledWith(
        'draft-japan',
        expect.objectContaining({
          title: '十天日本旅行',
          chapters: [expect.objectContaining({
            summary: '比较新干线车票和住宿，把第一段行程安排清楚。',
          })],
        }),
      );
      expect(memoryApi.createExperienceFromDraft).toHaveBeenCalledWith('draft-japan', 1778500000);
    });
  });

  it('keeps local draft edits after autosave returns', async () => {
    const user = userEvent.setup();
    renderDraftPage();

    await openDraftEditor(user);
    const title = await screen.findByLabelText('Title');
    await user.clear(title);
    await user.type(title, '十天日本旅行');

    await waitFor(() => {
      expect(memoryApi.updateExperienceDraft).toHaveBeenCalled();
    }, { timeout: 1500 });
    expect(title).toHaveValue('十天日本旅行');
  });

  it('dismisses a pending signal from the home page', async () => {
    const user = userEvent.setup();
    renderPage();

    await screen.findByText('Possible Japan trip planning');
    await user.click(screen.getAllByRole('button', { name: 'Not one' })[0]);

    await waitFor(() => {
      expect(memoryApi.rejectExperienceSeed).toHaveBeenCalledWith('seed-1');
    });
    await waitFor(() => {
      expect(screen.queryByText('Possible Japan trip planning')).not.toBeInTheDocument();
    });
  });

  it('preserves an open annotation baseline across center refresh and a conflict', async () => {
    const user = userEvent.setup();
    vi.mocked(memoryApi.annotateExperience).mockRejectedValue({ status: 409 });
    renderDetailPage();
    await screen.findByText('Generated Japan recap');
    await user.click(screen.getByRole('button', { name: 'Rename' }));
    await user.clear(screen.getByLabelText('Title'));
    await user.type(screen.getByLabelText('Title'), 'My local title');
    vi.mocked(memoryApi.getExperience).mockResolvedValue({ ...experienceDetail, annotation_revision: 'b'.repeat(64), user_label: 'Other device', display_title: 'Other device' });
    await refreshCenter();
    expect(screen.getByLabelText('Title')).toHaveValue('My local title');
    await user.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(memoryApi.annotateExperience).toHaveBeenCalledWith('exp-1', { expected_revision: 'a'.repeat(64), user_label: 'My local title' }));
    expect(screen.getByLabelText('Title')).toHaveValue('My local title');
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();
    await user.click(screen.getByRole('button', { name: 'Discard draft and reload' }));
    await waitFor(() => expect(screen.queryByLabelText('Title')).not.toBeInTheDocument());
    await user.click(screen.getByRole('button', { name: 'Rename' }));
    await user.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(memoryApi.annotateExperience).toHaveBeenLastCalledWith('exp-1', { expected_revision: 'b'.repeat(64), user_label: 'Other device' }));
  });

  it('renames the selected experience through the annotation API', async () => {
    const user = userEvent.setup();
    vi.mocked(memoryApi.annotateExperience).mockResolvedValue({
      ...experienceDetail,
      user_label: 'Launch sprint',
      display_title: 'Launch sprint',
    } as never);
    renderDetailPage();

    await screen.findByText('Generated Japan recap');
    await user.click(screen.getByRole('button', { name: 'Rename' }));
    await user.clear(screen.getByLabelText('Title'));
    await user.type(screen.getByLabelText('Title'), 'Launch sprint');
    await user.click(screen.getByRole('button', { name: 'Save' }));

    await waitFor(() => {
      expect(memoryApi.annotateExperience).toHaveBeenCalledWith('exp-1', {
        expected_revision: 'a'.repeat(64),
        user_label: 'Launch sprint',
      });
    });
  });

  it('edits the selected recap through the annotation API', async () => {
    const user = userEvent.setup();
    vi.mocked(memoryApi.annotateExperience).mockResolvedValue({
      ...experienceDetail,
      user_note: 'This was more about launch prep than execution.',
      display_description: 'This was more about launch prep than execution.',
    } as never);
    renderDetailPage();

    await screen.findByText('Generated Japan recap');
    await user.click(screen.getByRole('button', { name: 'Edit recap' }));
    await user.clear(screen.getByLabelText('Recap'));
    await user.type(screen.getByLabelText('Recap'), 'This was more about launch prep than execution.');
    await user.click(screen.getByRole('button', { name: 'Save' }));

    await waitFor(() => {
      expect(memoryApi.annotateExperience).toHaveBeenCalledWith('exp-1', {
        expected_revision: 'a'.repeat(64),
        user_note: 'This was more about launch prep than execution.',
      });
    });
  });

  it('shows structured review JSON as an editable recap', async () => {
    const user = userEvent.setup();
    const structuredReview = JSON.stringify({
      label: '调试 Tauri 与跑基准测试',
      content: '这段时间主要在调试本地热重载，并穿插跑基准测试。',
      key_topics: ['dev-tauri-hot.sh'],
    }, null, 2);
    vi.mocked(memoryApi.getExperience).mockResolvedValue({
      ...experienceDetail,
      user_note: null,
      display_description: structuredReview,
      experience_review: {
        summary_id: 'sum-structured',
        content: structuredReview,
        label: '调试 Tauri 与跑基准测试',
        updated_at: 1700100000,
        is_fallback: false,
      },
    });
    renderDetailPage();

    expect(await screen.findByText('这段时间主要在调试本地热重载，并穿插跑基准测试。')).toBeInTheDocument();
    expect(screen.queryByText(/key_topics/)).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Edit recap' }));

    expect(screen.getByLabelText('Recap')).toHaveValue('这段时间主要在调试本地热重载，并穿插跑基准测试。');
  });

  it('confirms before regenerating over a user-edited recap', async () => {
    const user = userEvent.setup();
    vi.mocked(memoryApi.getExperience).mockResolvedValue({
      ...experienceDetail,
      user_note: 'Manual recap',
      display_description: 'Manual recap',
      display_source: 'user_override',
    });
    vi.mocked(memoryApi.regenerateExperienceReview).mockResolvedValue({
      ...experienceDetail,
      display_description: 'Fresh generated recap',
      experience_review: {
        summary_id: 'sum-new',
        content: 'Fresh generated recap',
        label: 'Fresh generated title',
        updated_at: 1700200000,
        is_fallback: false,
      },
    });
    renderDetailPage();

    await screen.findByText('Manual recap');
    await user.click(screen.getByRole('button', { name: 'Regenerate recap' }));
    expect(screen.getByText('Replace current recap?')).toBeInTheDocument();
    expect(memoryApi.regenerateExperienceReview).not.toHaveBeenCalled();
    await user.click(screen.getByRole('button', { name: 'Regenerate now' }));

    await waitFor(() => {
      expect(memoryApi.regenerateExperienceReview).toHaveBeenCalledWith('exp-1');
    });
    expect((await screen.findAllByText('Fresh generated recap')).length).toBeGreaterThan(0);
  });

  it('hides the selected experience after confirmation', async () => {
    const user = userEvent.setup();
    renderDetailPage();

    await screen.findByText('Generated Japan recap');
    await user.click(screen.getByRole('button', { name: 'Hide' }));
    expect(screen.getByText('Hide this experience?')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Hide experience' }));

    await waitFor(() => {
      expect(memoryApi.hideExperience).toHaveBeenCalledWith('exp-1');
    });
    expect(await screen.findByText('All experiences')).toBeInTheDocument();
  });

  it('does not display slash-separated fallback labels as experience titles', async () => {
    vi.mocked(memoryApi.listExperiences).mockResolvedValueOnce({
      items: [{
        ...activeExperiences[1],
        display_title: 'gt new horizons / claude code / disc',
        title: 'Untitled experience / Untitled experience',
        magi_interpretation: 'Magi grouped related episode evidence into a narratable memory.',
        experience_review: {
          ...activeExperiences[1].experience_review!,
          label: 'gt new horizons / claude code / disc',
          is_fallback: true,
        },
      }],
      total: 1,
      limit: 100,
      offset: 0,
    } as never);

    renderPage();

    expect(await screen.findByText('Activity around onboarding')).toBeInTheDocument();
    expect(screen.queryByText('gt new horizons / claude code / disc')).not.toBeInTheDocument();
  });
});
