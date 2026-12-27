import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { memoryApi } from '@/api/modules/memory';
import { manualEntriesApi } from '@/api/modules/manualEntries';
import { memoryArchivesApi, type ArchiveRecord } from '@/api/modules/memoryArchives';
import { MemoryEvidenceRecords } from '@/components/memory/evidence/MemoryEvidenceRecords';
import { MemoryEvidenceButton } from '@/components/memory/evidence/MemoryEvidenceButton';
import { normalizeRecalledMemories } from '@/domain/chat/state.history';
import { APP_EVENTS } from '@/constants/events';

const { translate } = vi.hoisted(() => ({ translate: (key: string) => key }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: translate, i18n: { language: 'en' } }) }));
vi.mock('@/api/modules/memory', () => ({ memoryApi: {
  getL1Events: vi.fn(), getL2Assertions: vi.fn(), getL2Relations: vi.fn(), deleteL1Event: vi.fn(),
} }));
vi.mock('@/api/modules/manualEntries', () => ({ manualEntriesApi: { get: vi.fn(), remove: vi.fn() } }));
vi.mock('@/api/modules/memoryArchives', () => ({ memoryArchivesApi: { getEvents: vi.fn() } }));
vi.mock('@/components/memory/correction/MemoryCorrectionDialog', () => ({
  MemoryCorrectionDialog: ({ open, target }: { open: boolean; target: unknown }) => open ? <div data-testid="correction-target">{JSON.stringify(target)}</div> : null,
}));

const event = (id: string) => ({ event_id: id, content: `Original ${id}`, timestamp: 1700000000, source: 'user_authored', event_type: 'manual' });
const page = (id: string) => ({ items: [event(id)], total: 1, limit: 1, offset: 0 });
const archived = (id: string): ArchiveRecord => ({ record_id: id, layer: 'l1', content: `Archived original ${id}`, source: 'user_authored', event_type: 'manual', occurred_at: 1700000000, period_end: null, archived_at: 1700000100, evidence_event_ids: [id], archived: true });
const archivePage = (items: ArchiveRecord[] = []) => ({ items, total: items.length, limit: 5, offset: 0, partial: false, issues: [] });

beforeEach(() => { vi.clearAllMocks(); vi.mocked(memoryArchivesApi.getEvents).mockReset().mockResolvedValue(archivePage()); });

describe('shared memory evidence', () => {
  it('reads and shows a direct original only once with its governed action', async () => {
    vi.mocked(memoryApi.getL1Events).mockResolvedValue(page('record') as never);
    render(<MemoryEvidenceButton target={{ title: 'Cached title', recordRef: { kind: 'event', id: 'record' } }} />);
    await userEvent.click(screen.getByRole('button', { name: 'memory.evidence.open' }));
    expect(await screen.findByRole('button', { name: 'memory.evidence.forgetSource' })).toBeInTheDocument();
    expect(screen.getAllByText('Original record')).toHaveLength(1);
    expect(screen.queryByText('Cached title')).not.toBeInTheDocument();
    expect(memoryApi.getL1Events).toHaveBeenCalledTimes(1);
  });

  it('resolves missing active evidence to governed historical originals without active mutation controls', async () => {
    vi.mocked(memoryApi.getL1Events).mockResolvedValue({ items: [], total: 0, limit: 1, offset: 0 });
    vi.mocked(memoryArchivesApi.getEvents).mockResolvedValue(archivePage([archived('source')]));
    render(<MemoryEvidenceRecords eventIds={['source']} />);
    expect(await screen.findByText('Archived original source')).toBeInTheDocument();
    expect(screen.getByText('memory.recall.history.original')).toBeInTheDocument();
    expect(screen.getByText('memory.recall.history.archivedAt')).toBeInTheDocument();
    expect(memoryArchivesApi.getEvents).toHaveBeenCalledWith(['source']);
    expect(screen.queryByRole('button', { name: 'memory.evidence.forgetSource' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'memory.evidence.correct' })).not.toBeInTheDocument();
  });

  it('keeps both-missing evidence distinct from an archive read failure', async () => {
    vi.mocked(memoryApi.getL1Events).mockResolvedValue({ items: [], total: 0, limit: 1, offset: 0 });
    render(<MemoryEvidenceRecords eventIds={['missing']} />);
    expect(await screen.findByText('memory.evidence.unavailable')).toBeInTheDocument();
    expect(screen.queryByText('memory.evidence.loadFailed')).not.toBeInTheDocument();
    expect(memoryArchivesApi.getEvents).toHaveBeenCalledWith(['missing']);
  });

  it('does not hide active read failures by falling back to archives', async () => {
    vi.mocked(memoryApi.getL1Events).mockRejectedValue(new Error('Offline'));
    render(<MemoryEvidenceRecords eventIds={['source']} />);
    expect(await screen.findByText('memory.evidence.loadFailed')).toBeInTheDocument();
    expect(memoryArchivesApi.getEvents).not.toHaveBeenCalled();
  });

  it('reports incomplete archive evidence as a retryable failure rather than missing', async () => {
    vi.mocked(memoryApi.getL1Events).mockResolvedValue({ items: [], total: 0, limit: 1, offset: 0 });
    vi.mocked(memoryArchivesApi.getEvents).mockResolvedValue({ ...archivePage(), partial: true, issues: [{ code: 'archive_unreadable', count: 1 }] });
    render(<MemoryEvidenceRecords eventIds={['source']} />);
    expect(await screen.findByText('memory.recall.history.partial')).toBeInTheDocument();
    expect(screen.getByText('memory.evidence.loadFailed')).toBeInTheDocument();
    expect(screen.queryByText('memory.evidence.unavailable')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'common.retry' })).toBeInTheDocument();
  });

  it('ignores a late archive response after evidence selection changes', async () => {
    let resolveOld: (value: ReturnType<typeof archivePage>) => void = () => undefined;
    vi.mocked(memoryApi.getL1Events).mockImplementation(async (params) => params?.event_id === 'new' ? page('new') as never : { items: [], total: 0, limit: 1, offset: 0 });
    vi.mocked(memoryArchivesApi.getEvents).mockImplementationOnce(() => new Promise((resolve) => { resolveOld = resolve; }));
    const view = render(<MemoryEvidenceRecords eventIds={['old']} />);
    await waitFor(() => expect(memoryArchivesApi.getEvents).toHaveBeenCalledWith(['old']));
    view.rerender(<MemoryEvidenceRecords eventIds={['new']} />);
    await screen.findByText('Original new');
    await act(async () => { resolveOld(archivePage([archived('old')])); });
    expect(screen.queryByText('Archived original old')).not.toBeInTheDocument();
  });

  it('invalidates archived evidence already in flight when governance changes', async () => {
    let resolveOld: (value: ReturnType<typeof archivePage>) => void = () => undefined;
    vi.mocked(memoryApi.getL1Events).mockResolvedValue({ items: [], total: 0, limit: 1, offset: 0 });
    vi.mocked(memoryArchivesApi.getEvents).mockImplementationOnce(() => new Promise((resolve) => { resolveOld = resolve; }));
    render(<MemoryEvidenceButton target={{ title: 'Historical summary', eventIds: ['old'] }} />);
    await userEvent.click(screen.getByRole('button', { name: 'memory.evidence.open' }));
    await waitFor(() => expect(memoryArchivesApi.getEvents).toHaveBeenCalledWith(['old']));
    act(() => window.dispatchEvent(new CustomEvent(APP_EVENTS.CENTER_STATE_CHANGED, { detail: { resource: 'memory' } })));
    await act(async () => { resolveOld(archivePage([archived('old')])); });
    expect(screen.queryByText('Archived original old')).not.toBeInTheDocument();
    expect(await screen.findByText('memory.evidence.unavailable')).toBeInTheDocument();
    expect(memoryArchivesApi.getEvents).toHaveBeenCalledTimes(2);
  });

  it.each(['assertion', 'relationship', 'event'] as const)('does not expose a cached %s title after its governed read returns missing', async (kind) => {
    const empty = { items: [], total: 0, limit: 1, offset: 0 };
    vi.mocked(memoryApi.getL2Assertions).mockResolvedValue(empty);
    vi.mocked(memoryApi.getL2Relations).mockResolvedValue(empty);
    vi.mocked(memoryApi.getL1Events).mockResolvedValue(empty);
    render(<MemoryEvidenceButton target={{ title: 'Forgotten cached content', recordRef: { kind, id: 'forgotten' }, eventIds: ['stale-source'] }} />);
    await userEvent.click(screen.getByRole('button', { name: 'memory.evidence.open' }));
    expect(await screen.findByText('memory.evidence.recordUnavailable')).toBeInTheDocument();
    expect(screen.queryByText('Forgotten cached content')).not.toBeInTheDocument();
    expect(screen.queryByText('memory.evidence.correct')).not.toBeInTheDocument();
    expect(memoryApi.getL1Events).not.toHaveBeenCalledWith({ event_id: 'stale-source', limit: 1 });
  });

  it('does not display a cached conclusion while its governed read is loading or failed', async () => {
    vi.mocked(memoryApi.getL2Assertions).mockRejectedValue(new Error('Offline'));
    render(<MemoryEvidenceButton target={{ title: 'Unverified cached content', recordRef: { kind: 'assertion', id: 'fact' } }} />);
    await userEvent.click(screen.getByRole('button', { name: 'memory.evidence.open' }));
    expect(await screen.findByText('memory.evidence.loadFailed')).toBeInTheDocument();
    expect(screen.queryByText('Unverified cached content')).not.toBeInTheDocument();
  });

  it('invalidates an in-flight detail immediately when memory governance changes', async () => {
    let resolveOld: (value: unknown) => void = () => undefined;
    vi.mocked(memoryApi.getL2Assertions)
      .mockImplementationOnce(() => new Promise((resolve) => { resolveOld = resolve; }) as never)
      .mockResolvedValue({ items: [], total: 0, limit: 1, offset: 0 });
    render(<MemoryEvidenceButton target={{ title: 'Old cached content', recordRef: { kind: 'assertion', id: 'fact' } }} />);
    await userEvent.click(screen.getByRole('button', { name: 'memory.evidence.open' }));
    act(() => window.dispatchEvent(new CustomEvent(APP_EVENTS.CENTER_STATE_CHANGED, { detail: { resource: 'memory' } })));
    await act(async () => resolveOld({ items: [{ assertion_id: 'fact', display_text: 'Late forgotten fact', display_status: 'complete', evidence_events: [] }], total: 1, limit: 1, offset: 0 }));
    expect(screen.queryByText('Late forgotten fact')).not.toBeInTheDocument();
    expect(await screen.findByText('memory.evidence.recordUnavailable')).toBeInTheDocument();
    expect(memoryApi.getL2Assertions).toHaveBeenCalledTimes(2);
  });

  it('loads true sources only on demand and opens correction with the stored value', async () => {
    vi.mocked(memoryApi.getL2Assertions).mockResolvedValue({ items: [{
      assertion_id: 'fact', trait_name: 'preference.affinity', trait_value: 'like', display_text: 'You like jazz.', display_status: 'complete', evidence_events: ['source'], updated_at: 123, value_options: ['like', 'dislike'], status: 'active',
    }], total: 1, limit: 1, offset: 0 } as never);
    vi.mocked(memoryApi.getL1Events).mockResolvedValue(page('source') as never);
    render(<MemoryEvidenceButton target={{ title: 'Old display', recordRef: { kind: 'assertion', id: 'fact' } }} />);
    expect(memoryApi.getL2Assertions).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole('button', { name: 'memory.evidence.open' }));
    expect(await screen.findByText('Original source')).toBeInTheDocument();
    expect(screen.getByText('You like jazz.')).toBeInTheDocument();
    expect(memoryApi.getL2Assertions).toHaveBeenCalledWith({ assertion_id: 'fact', include_inactive: true, limit: 1 });
    await userEvent.click(screen.getByRole('button', { name: 'memory.evidence.correct' }));
    const target = JSON.parse(screen.getByTestId('correction-target').textContent || '{}');
    expect(target).toMatchObject({ id: 'fact', editableValue: 'like', displaySentence: 'You like jazz.', expectedUpdatedAt: 123 });
  });

  it('distinguishes missing sources from failures and paginates all references', async () => {
    vi.mocked(memoryApi.getL1Events).mockImplementation(async (params) => {
      if (params?.event_id === '2') throw new Error('Offline');
      if (params?.event_id === '3') return { items: [], total: 0, offset: 0, limit: 1 };
      return page(params?.event_id || '') as never;
    });
    render(<MemoryEvidenceRecords eventIds={['1', '2', '3', '4', '5', '6']} />);
    expect(await screen.findByText('Original 1')).toBeInTheDocument();
    expect(screen.getByText('memory.evidence.loadFailed')).toBeInTheDocument();
    expect(screen.getByText('memory.evidence.unavailable')).toBeInTheDocument();
    expect(memoryApi.getL1Events).toHaveBeenCalledTimes(5);
    expect(memoryArchivesApi.getEvents).toHaveBeenCalledWith(['3']);
    await userEvent.click(screen.getByRole('button', { name: 'memory.evidence.next' }));
    expect(await screen.findByText('Original 6')).toBeInTheDocument();
    expect(screen.queryByText('Original 1')).not.toBeInTheDocument();
    expect(memoryArchivesApi.getEvents).toHaveBeenCalledTimes(1);
  });

  it('requires explicit source-forgetting confirmation and keeps evidence on failure', async () => {
    vi.mocked(memoryApi.getL1Events).mockResolvedValue(page('source') as never);
    vi.mocked(memoryApi.deleteL1Event).mockRejectedValueOnce(new Error('Offline')).mockResolvedValueOnce({} as never);
    const onChanged = vi.fn();
    render(<MemoryEvidenceRecords eventIds={['source']} onChanged={onChanged} />);
    await screen.findByText('Original source');
    await userEvent.click(screen.getByRole('button', { name: 'memory.evidence.forgetSource' }));
    expect(memoryApi.deleteL1Event).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole('button', { name: 'memory.evidence.confirmForget' }));
    expect(await screen.findByText('memory.evidence.forgetFailed')).toBeInTheDocument();
    expect(screen.getByText('Original source')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'memory.evidence.confirmForget' }));
    await waitFor(() => expect(onChanged).toHaveBeenCalledOnce());
    expect(screen.queryByText('Original source')).not.toBeInTheDocument();
    expect(memoryApi.deleteL1Event).toHaveBeenLastCalledWith('source');
  });

  it('does not show an old request after the selected evidence changes', async () => {
    let resolveOld: (value: unknown) => void = () => undefined;
    vi.mocked(memoryApi.getL1Events).mockImplementation((params) => params?.event_id === 'old'
      ? new Promise((resolve) => { resolveOld = resolve; }) as never
      : Promise.resolve(page('new')) as never);
    const view = render(<MemoryEvidenceRecords eventIds={['old']} />);
    view.rerender(<MemoryEvidenceRecords eventIds={['new']} />);
    await screen.findByText('Original new');
    await act(async () => { resolveOld(page('old')); });
    expect(screen.queryByText('Original old')).not.toBeInTheDocument();
  });

  it('deletes a manual source through its owning entry workflow after verifying its identity', async () => {
    vi.mocked(memoryApi.getL1Events).mockResolvedValue({ ...page('source'), items: [{ ...event('source'), source: 'manual_entry', source_item_id: 'entry' }] } as never);
    vi.mocked(manualEntriesApi.get).mockResolvedValue({ entry_id: 'entry', l1_event_id: 'source', deleted_at: null, revision: 'a'.repeat(64), body: 'Current manual entry' } as never);
    vi.mocked(manualEntriesApi.remove).mockResolvedValue(undefined);
    render(<MemoryEvidenceRecords eventIds={['source']} />);
    await screen.findByText('Original source');
    await userEvent.click(screen.getByRole('button', { name: 'memory.evidence.forgetSource' }));
    expect(await screen.findByText('Current manual entry')).toBeInTheDocument();
    expect(manualEntriesApi.get).toHaveBeenCalledWith('entry');
    expect(manualEntriesApi.remove).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole('button', { name: 'memory.governance.destructiveConfirm.confirmManualEntry' }));
    await waitFor(() => expect(manualEntriesApi.remove).toHaveBeenCalledWith('entry'));
    expect(memoryApi.deleteL1Event).not.toHaveBeenCalled();
  });

  it('does not offer a permanently failing delete for a manual source without its owner', async () => {
    vi.mocked(memoryApi.getL1Events).mockResolvedValue({ ...page('source'), items: [{ ...event('source'), source: 'manual_entry', source_item_id: null }] } as never);
    render(<MemoryEvidenceRecords eventIds={['source']} />);
    expect(await screen.findByText('memory.evidence.ownerUnavailable')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'memory.evidence.forgetSource' })).not.toBeInTheDocument();
  });

  it('explains that forgetting chat-derived memory retains the original chat message', async () => {
    vi.mocked(memoryApi.getL1Events).mockResolvedValue({ ...page('source'), items: [{ ...event('source'), source: 'chat' }] } as never);
    render(<MemoryEvidenceRecords eventIds={['source']} />);
    await screen.findByText('Original source');
    await userEvent.click(screen.getByRole('button', { name: 'memory.governance.destructiveConfirm.confirmChatEvent' }));
    expect(screen.getByText('memory.governance.destructiveConfirm.chatEventDescription')).toBeInTheDocument();
    expect(screen.queryByText('memory.evidence.forgetConfirm')).not.toBeInTheDocument();
  });

  it('reconciles silently on focus and ignores equivalent parent target objects without flashing loading', async () => {
    let resolveRefresh: (value: unknown) => void = () => undefined;
    vi.mocked(memoryApi.getL2Assertions)
      .mockResolvedValueOnce({ items: [{
        assertion_id: 'fact', trait_name: 'preference.affinity', trait_value: 'like', display_text: 'You like jazz.', display_status: 'complete', evidence_events: ['source'], updated_at: 123, value_options: ['like', 'dislike'], status: 'tentative',
      }], total: 1, limit: 1, offset: 0 } as never)
      .mockImplementationOnce(() => new Promise((resolve) => { resolveRefresh = resolve; }) as never);
    vi.mocked(memoryApi.getL1Events).mockResolvedValue(page('source') as never);

    const view = render(<MemoryEvidenceButton target={{ title: 'Jazz', recordRef: { kind: 'assertion', id: 'fact' } }} />);
    await userEvent.click(screen.getByRole('button', { name: 'memory.evidence.open' }));
    expect(await screen.findByText('You like jazz.')).toBeInTheDocument();
    expect(await screen.findByText('Original source')).toBeInTheDocument();
    expect(memoryApi.getL2Assertions).toHaveBeenCalledTimes(1);

    // Parent rerender with a brand-new object literal of the same scope must not refetch or clear.
    view.rerender(<MemoryEvidenceButton target={{ title: 'Jazz', recordRef: { kind: 'assertion', id: 'fact' } }} />);
    expect(memoryApi.getL2Assertions).toHaveBeenCalledTimes(1);
    expect(screen.getByText('You like jazz.')).toBeInTheDocument();

    // Window focus triggers silent background reconciliation without clearing visible evidence.
    act(() => { window.dispatchEvent(new Event('focus')); });
    await waitFor(() => expect(memoryApi.getL2Assertions).toHaveBeenCalledTimes(2));
    expect(screen.getByText('You like jazz.')).toBeInTheDocument();
    expect(screen.getByText('Original source')).toBeInTheDocument();
    expect(screen.queryByRole('status')).not.toBeInTheDocument();

    await act(async () => {
      resolveRefresh({ items: [{
        assertion_id: 'fact', trait_name: 'preference.affinity', trait_value: 'like', display_text: 'You really like jazz.', display_status: 'complete', evidence_events: ['source'], updated_at: 124, value_options: ['like', 'dislike'], status: 'confirmed',
      }], total: 1, limit: 1, offset: 0 });
    });
    expect(await screen.findByText('You really like jazz.')).toBeInTheDocument();
  });

  it('never invents a source reference from legacy feedback refs or invalid data', () => {
    const normalized = normalizeRecalledMemories([
      { statement: 'Legacy', feedback_ref: 'assertion:old' },
      { statement: 'Invalid', record_ref: { kind: 'procedure', id: 'p' }, evidence_event_ids: [1, 'event'] },
      { statement: 'Current', record_ref: { kind: 'assertion', id: 'a' }, evidence_event_ids: ['s', 's'] },
    ]);
    expect(normalized?.[0].recordRef).toBeUndefined();
    expect(normalized?.[1].recordRef).toBeUndefined();
    expect(normalized?.[1].evidenceEventIds).toEqual(['event']);
    expect(normalized?.[2].recordRef).toEqual({ kind: 'assertion', id: 'a' });
    expect(normalized?.[2].evidenceEventIds).toEqual(['s']);
  });
});

it('restores the local evidence trigger after a keyboard dismissal', async () => {
  const user = userEvent.setup();
  render(<MemoryEvidenceButton target={{ title: 'Photo', eventIds: [] }} label="View originals" />);
  const trigger = screen.getByRole('button', { name: 'View originals' });
  trigger.focus();
  await user.keyboard('{Enter}');
  expect(await screen.findByRole('dialog')).toBeVisible();
  await user.keyboard('{Escape}');
  await waitFor(() => expect(trigger).toHaveFocus());
});
