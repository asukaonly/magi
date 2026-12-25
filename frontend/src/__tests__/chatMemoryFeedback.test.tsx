import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { createInstance } from 'i18next';
import { I18nextProvider } from 'react-i18next';
import { MemoryRouter, useLocation } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { chatMemoryChangesApi, type ChatMemoryChange, type ChatMemoryReceipt } from '@/api/modules/memory/chatChanges';
import { ChatMemoryFeedback } from '@/components/chat/ChatMemoryFeedback';
import { DEFAULT_USER_ID } from '@/constants';
import { APP_EVENTS } from '@/constants/events';
import type { MemoryEvidenceTarget } from '@/domain/memory/evidence';
import { RealtimeContext, type RealtimeMessage } from '@/realtime/provider';
import en from '@/i18n/locales/en/app.json';
import zh from '@/i18n/locales/zh-CN/app.json';

vi.mock('@/api/modules/memory/chatChanges', () => ({ chatMemoryChangesApi: { read: vi.fn(), resolve: vi.fn() } }));
vi.mock('@/components/memory/evidence/MemoryEvidenceButton', () => ({
  MemoryEvidenceButton: ({ target, onChanged }: { target: MemoryEvidenceTarget; onChanged: () => void }) =>
    <button type="button" onClick={onChanged}>{target.recordRef?.kind}/{target.recordRef?.id}/{target.eventIds?.[0]}</button>,
}));

const source = { sessionId: 'session', messageId: 'user' };
const identity = { user_id: DEFAULT_USER_ID, session_id: source.sessionId, message_id: source.messageId };
const proposal: ChatMemoryChange = {
  change_id: 'change', event_id: 'event', version: 'v1', state: 'proposed', kind: 'address',
  text: '', value: 'Asuka', assertion_id: 'name', actions: ['confirm', 'edit', 'dismiss'],
};
const preference: ChatMemoryChange = {
  ...proposal, change_id: 'preference', kind: 'communication', value: null, text: 'Speak softly',
  assertion_id: 'tone', actions: ['confirm', 'reject', 'dismiss'],
};
const applied: ChatMemoryChange = { ...preference, version: 'v2', state: 'applied', actions: ['dismiss'] };
const ready = (...items: ChatMemoryChange[]): ChatMemoryReceipt => ({ status: 'ready', items });
const empty: ChatMemoryReceipt = { status: 'empty', items: [] };
const pending: ChatMemoryReceipt = { status: 'pending', items: [] };
const read = vi.mocked(chatMemoryChangesApi.read);
const resolve = vi.mocked(chatMemoryChangesApi.resolve);
const copy = en.chat.firstContextMemory;

async function advance(ms: number) {
  await act(async () => { await vi.advanceTimersByTimeAsync(ms); });
}

function signal(resource: string) {
  act(() => window.dispatchEvent(new CustomEvent(APP_EVENTS.CENTER_STATE_CHANGED, { detail: { resource } })));
}

function Location() {
  const location = useLocation();
  return <output>{location.pathname}{location.hash}</output>;
}

async function mount(language = 'en', guided = false) {
  const i18n = createInstance();
  await i18n.init({ lng: language, defaultNS: 'app', resources: { en: { app: en }, 'zh-CN': { app: zh } }, interpolation: { escapeValue: false } });
  const listeners = new Set<(message: RealtimeMessage) => void>();
  const realtime = {
    subscribe: (listener: (message: RealtimeMessage) => void) => {
      listeners.add(listener);
      return () => { listeners.delete(listener); };
    },
  };
  const projected = (data: unknown = identity) => act(async () => {
    listeners.forEach((listener) => listener({ event: 'chat_memory_projected', data }));
  });
  const content = (scope = source) => <MemoryRouter><I18nextProvider i18n={i18n}><RealtimeContext.Provider value={realtime}>
    <ChatMemoryFeedback {...scope} questionId={guided ? 'preferred_name' : null} onAsk={vi.fn()} />
    <Location />
  </RealtimeContext.Provider></I18nextProvider></MemoryRouter>;
  let view!: ReturnType<typeof render>;
  await act(async () => { view = render(content()); });
  return { content, projected, ...view };
}

describe('turn-scoped memory feedback', () => {
  beforeEach(() => {
    vi.resetAllMocks();
    read.mockResolvedValue(ready(proposal));
    resolve.mockResolvedValue(empty);
  });
  afterEach(() => { cleanup(); vi.useRealTimers(); vi.restoreAllMocks(); });

  it.each(['en', 'zh-CN'])('confirms an address only from a verified receipt in %s', async (language) => {
    const local = language === 'en' ? en.chat.firstContextMemory : zh.chat.firstContextMemory;
    const saved = { ...proposal, version: 'v2', state: 'applied', actions: ['dismiss'] } satisfies ChatMemoryChange;
    resolve.mockResolvedValue(ready(saved));
    await mount(language, true);
    expect(await screen.findByText(local.suggestName.replace('{{name}}', 'Asuka'))).toBeVisible();
    const changed = vi.fn();
    window.addEventListener(APP_EVENTS.CENTER_STATE_CHANGED, changed);
    try {
      fireEvent.click(screen.getByRole('button', { name: local.confirm }));
      expect(await screen.findByText(local.savedName.replace('{{name}}', 'Asuka'))).toBeVisible();
      expect(resolve).toHaveBeenCalledWith(source, proposal, { action: 'confirm' });
      expect(changed.mock.calls.map(([event]) => event.detail.resource)).toEqual(['memory', 'profile', 'notifications']);
      expect(document.body.textContent).not.toContain('chat.');
      fireEvent.click(screen.getByRole('button', { name: local.edit }));
      expect(screen.getByText('/memory/portrait#preferred_form_of_address')).toBeVisible();
    } finally {
      window.removeEventListener(APP_EVENTS.CENTER_STATE_CHANGED, changed);
    }
  });

  it('prevents double submits, keeps a failed edit and never invents an acknowledgement', async () => {
    let fail!: () => void;
    resolve.mockImplementationOnce(() => new Promise((_, reject) => { fail = () => reject(new Error('timeout')); }));
    await mount();
    fireEvent.click(await screen.findByRole('button', { name: copy.edit }));
    const field = screen.getByLabelText(copy.name);
    fireEvent.change(field, { target: { value: '  七  ' } });
    const save = screen.getByRole('button', { name: copy.confirm });
    fireEvent.click(save);
    fireEvent.click(save);
    expect(resolve).toHaveBeenCalledTimes(1);
    expect(resolve).toHaveBeenCalledWith(source, proposal, { action: 'edit', value: '七' });
    await act(async () => { fail(); });
    expect(screen.getByRole('alert')).toBeVisible();
    expect(field).toHaveValue('  七  ');
    fireEvent.click(save);
    await waitFor(() => expect(screen.queryByTestId('chat-memory-feedback')).toBeNull());
  });

  it('offers manual entry without guessing a candidate or accepting empty drafts', async () => {
    read.mockResolvedValue(ready({ ...proposal, actions: ['edit', 'dismiss'], value: null }));
    await mount('en', true);
    expect(await screen.findByText(copy.unconfirmed)).toBeVisible();
    fireEvent.click(await screen.findByRole('button', { name: copy.setName }));
    expect(screen.queryByText(copy.unconfirmed)).toBeNull();
    const input = screen.getByLabelText(copy.name);
    expect(input).toHaveValue('');
    expect(screen.getByRole('button', { name: copy.confirm })).toBeDisabled();
    fireEvent.keyDown(input, { key: 'Escape' });
    expect(resolve).not.toHaveBeenCalled();
    expect(screen.queryByLabelText(copy.name)).toBeNull();
  });

  it('prioritizes a proposal, leaves extra changes collapsed and defers without rejecting', async () => {
    read.mockResolvedValue(ready({ ...applied, change_id: 'old', text: 'Applied' }, preference));
    await mount();
    expect(await screen.findByText(/Speak softly/)).toBeVisible();
    expect(screen.queryByText(/Applied/)).toBeNull();
    fireEvent.click(screen.getByRole('button', { expanded: false }));
    expect(screen.getByText(/Applied/)).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: en.chat.memoryChange.later }));
    expect(resolve).toHaveBeenCalledWith(source, preference, { action: 'dismiss' });
    await waitFor(() => expect(screen.queryByTestId('chat-memory-feedback')).toBeNull());
  });

  it('rejects a reviewable preference explicitly and reloads stale conflicts without replay', async () => {
    read.mockResolvedValueOnce(ready(preference)).mockResolvedValue(empty);
    resolve.mockRejectedValueOnce({ status: 409 });
    await mount();
    fireEvent.click(await screen.findByRole('button', { name: en.chat.memoryChange.reject }));
    await waitFor(() => expect(read).toHaveBeenCalledTimes(2));
    expect(resolve).toHaveBeenCalledTimes(1);
    expect(resolve).toHaveBeenCalledWith(source, preference, { action: 'reject' });
    expect(screen.queryByText(/Speak softly/)).toBeNull();
  });

  it('routes a redacted proposal to review instead of allowing a blind confirmation', async () => {
    read.mockResolvedValue(ready({ ...preference, text: '', value: 'redacted' }));
    await mount();
    const review = await screen.findByRole('button', { name: en.chat.memoryChange.review });
    expect(screen.queryByRole('button', { name: copy.confirm })).toBeNull();
    expect(document.body.textContent).not.toContain('redacted');
    fireEvent.click(review);
    expect(screen.getByText('/memory/pending')).toBeVisible();
  });

  it.each(['remember', 'stop', 'change', 'correction', 'profile', 'communication'] as const)(
    'exposes evidence for %s without leaking old values', async (kind) => {
      const original = kind === 'remember';
      read.mockResolvedValueOnce(ready({ ...applied, kind, text: '', value: 'redacted', assertion_id: original ? null : 'tone' }))
        .mockResolvedValue(empty);
      await mount();
      const evidence = await screen.findByText(original ? 'event/event/event' : 'assertion/tone/event');
      expect(document.body.textContent).not.toContain('redacted');
      expect(document.body.textContent).not.toContain('chat.');
      expect(screen.getByText(en.chat.memoryChange[kind === 'profile' ? 'updated' : kind])).toBeVisible();
      fireEvent.click(evidence);
      await waitFor(() => expect(read).toHaveBeenCalledTimes(2));
      expect(screen.queryByTestId('chat-memory-feedback')).toBeNull();
    });

  it('never attaches a late answer to a later message or session', async () => {
    let finish!: (value: ChatMemoryReceipt) => void;
    read.mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; })).mockResolvedValue(empty);
    const { rerender, content } = await mount();
    rerender(content({ ...source, messageId: 'next' }));
    await act(async () => { finish(ready(proposal)); });
    expect(read).toHaveBeenLastCalledWith({ ...source, messageId: 'next' });
    expect(screen.queryByText(/Asuka/)).toBeNull();
  });

  it('quietly bounds pending reads and stops after the turn budget', async () => {
    vi.useFakeTimers();
    read.mockResolvedValue(pending);
    await mount();
    for (const delay of [1_500, 4_000, 10_000, 25_000, 50_000]) await advance(delay);
    signal('memory');
    await advance(300_000);
    expect(read).toHaveBeenCalledTimes(6);
    expect(screen.queryByTestId('chat-memory-feedback')).toBeNull();
  });

  it('reads the exact pending receipt immediately and ignores other identities and settled receipts', async () => {
    vi.useFakeTimers();
    read.mockResolvedValueOnce(pending).mockResolvedValue(ready(proposal));
    const { projected } = await mount();
    for (const key of Object.keys(identity)) await projected({ ...identity, [key]: 'different' });
    expect(read).toHaveBeenCalledTimes(1);
    await projected();
    expect(read).toHaveBeenLastCalledWith(source);
    expect(screen.getByText(/Asuka/)).toBeVisible();
    await projected();
    await advance(5_000);
    expect(read).toHaveBeenCalledTimes(2);
  });

  it('keeps listening after polling stops, including recovery from a missed completion hint', async () => {
    vi.useFakeTimers();
    read.mockResolvedValue(pending);
    const { projected } = await mount();
    for (const delay of [1_500, 4_000, 10_000, 25_000, 50_000]) await advance(delay);
    act(() => window.dispatchEvent(new Event(APP_EVENTS.CENTER_STATE_CHANGED)));
    await advance(0);
    expect(read).toHaveBeenCalledTimes(7);
    read.mockResolvedValue(empty);
    await projected();
    await projected();
    expect(read).toHaveBeenCalledTimes(8);
    expect(screen.queryByTestId('chat-memory-feedback')).toBeNull();
  });

  it('lets a matching hint supersede an in-flight read and rejects both results after clear', async () => {
    let early!: (receipt: ChatMemoryReceipt) => void;
    let late!: (receipt: ChatMemoryReceipt) => void;
    read.mockImplementationOnce(() => new Promise((resolve) => { early = resolve; }))
      .mockImplementationOnce(() => new Promise((resolve) => { late = resolve; }));
    const { projected } = await mount();
    await projected();
    await act(async () => { early(ready(proposal)); });
    expect(screen.queryByText(/Asuka/)).toBeNull();
    act(() => window.dispatchEvent(new Event(APP_EVENTS.MEMORY_CLEAR_STARTED)));
    await projected();
    await act(async () => { late(ready(proposal)); });
    expect(screen.queryByText(/Asuka/)).toBeNull();
    expect(read).toHaveBeenCalledTimes(2);
  });

  it('defers hidden hints to visibility and discards a previous session’s deferred work', async () => {
    read.mockResolvedValue(pending);
    const { projected, content, rerender } = await mount();
    const visibility = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden');
    await projected();
    expect(read).toHaveBeenCalledTimes(1);
    await act(async () => { rerender(content({ ...source, sessionId: 'new' })); });
    visibility.mockReturnValue('visible');
    await act(async () => { document.dispatchEvent(new Event('visibilitychange')); });
    expect(read).toHaveBeenCalledTimes(2);
    visibility.mockReturnValue('hidden');
    await projected({ ...identity, session_id: 'new' });
    expect(read).toHaveBeenCalledTimes(2);
    visibility.mockReturnValue('visible');
    await act(async () => { document.dispatchEvent(new Event('visibilitychange')); });
    expect(read).toHaveBeenCalledTimes(3);
    expect(read).toHaveBeenLastCalledWith({ ...source, sessionId: 'new' });
  });

  it('keeps the original retry deadlines through early hints and a late resource change', async () => {
    vi.useFakeTimers();
    read.mockResolvedValue(pending);
    await mount();
    for (const resource of ['memory', 'profile', 'messages', 'notifications', 'memory', 'profile']) {
      signal(resource);
      await advance(1_500);
      await advance(500);
    }
    expect(read.mock.calls.length).toBeGreaterThan(6);
    await advance(3_500);
    await advance(25_000);
    await advance(49_000);
    signal('memory');
    await advance(999);
    expect(screen.queryByText(/Asuka/)).toBeNull();
    read.mockResolvedValue(ready(proposal));
    await advance(1);
    expect(screen.getByText(/Asuka/)).toBeVisible();
  });

  it('invalidates a late final read without extending the retry budget', async () => {
    vi.useFakeTimers();
    read.mockResolvedValue(pending);
    await mount();
    for (const delay of [1_500, 4_000, 10_000, 25_000]) await advance(delay);
    let finish!: (receipt: ChatMemoryReceipt) => void;
    read.mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }));
    await advance(50_000);
    signal('profile');
    await act(async () => { finish(ready(proposal)); });
    await advance(300_000);
    expect(screen.queryByText(/Asuka/)).toBeNull();
    expect(read).toHaveBeenCalledTimes(6);
  });

  it('keeps failures distinct from an empty result and retries only on demand', async () => {
    read.mockResolvedValueOnce({ status: 'failed', items: [] }).mockResolvedValue(empty);
    await mount();
    expect(await screen.findByText(en.chat.memoryChange.failed)).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: copy.refresh }));
    await waitFor(() => expect(read).toHaveBeenCalledTimes(2));
    expect(screen.queryByTestId('chat-memory-feedback')).toBeNull();
  });

  it('retires a proposal immediately on an external change and waits for a fresh server revision', async () => {
    let finish!: (value: ChatMemoryReceipt) => void;
    read.mockResolvedValueOnce(ready(proposal)).mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }));
    await mount();
    const button = await screen.findByRole('button', { name: copy.confirm });
    act(() => window.dispatchEvent(new CustomEvent(APP_EVENTS.CENTER_STATE_CHANGED, { detail: { resource: 'profile' } })));
    expect(screen.queryByText(/Asuka/)).toBeNull();
    fireEvent.click(button);
    expect(resolve).not.toHaveBeenCalled();
    await waitFor(() => expect(read).toHaveBeenCalledTimes(2));
    expect(screen.queryByRole('button', { name: copy.confirm })).toBeNull();
    const current = { ...proposal, value: 'Nana', version: 'v2' };
    await act(async () => { finish(ready(current)); });
    fireEvent.click(screen.getByRole('button', { name: copy.confirm }));
    expect(resolve).toHaveBeenCalledWith(source, current, { action: 'confirm' });
    await waitFor(() => expect(screen.queryByText(/Nana/)).toBeNull());
  });

  it('drops a stale first read when its evidence is withdrawn before the receipt arrives', async () => {
    let finish!: (value: ChatMemoryReceipt) => void;
    read.mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; })).mockResolvedValue(empty);
    await mount();
    act(() => window.dispatchEvent(new CustomEvent(APP_EVENTS.CENTER_STATE_CHANGED, { detail: { resource: 'memory' } })));
    await act(async () => { finish(ready(proposal)); });
    expect(screen.queryByText(/Asuka/)).toBeNull();
    await waitFor(() => expect(read).toHaveBeenCalledTimes(2));
    expect(screen.queryByText(/Asuka/)).toBeNull();
  });

  it('refreshes after review elsewhere and suppresses late snapshots during a clear', async () => {
    let finish!: (value: ChatMemoryReceipt) => void;
    read.mockResolvedValueOnce(ready(proposal)).mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }));
    await mount();
    await screen.findByText(/Asuka/);
    act(() => window.dispatchEvent(new CustomEvent(APP_EVENTS.CENTER_STATE_CHANGED, { detail: { resource: 'memory' } })));
    await waitFor(() => expect(read).toHaveBeenCalledTimes(2));
    act(() => window.dispatchEvent(new Event(APP_EVENTS.MEMORY_CLEAR_STARTED)));
    await act(async () => { finish(ready(proposal)); });
    expect(screen.queryByTestId('chat-memory-feedback')).toBeNull();
  });
});
