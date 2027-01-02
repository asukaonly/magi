import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { createInstance } from 'i18next';
import { I18nextProvider } from 'react-i18next';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { api } from '@/api/client';
import { personaThoughtsApi } from '@/api/modules/personaThoughts';
import { PersonaThoughts } from '@/components/personality/PersonaThoughts';
import { SuggestedChatDraft } from '@/components/chat/SuggestedChatDraft';
import { useChatShellStore } from '@/stores/chat-shell';
import en from '@/i18n/locales/en/app.json';
import zh from '@/i18n/locales/zh-CN/app.json';

const thought = { id: 't1', persona_id: 'p1', created_at: 1700000000, status: 'active',
  kind: 'self_review', topic: 'Maintenance', content: 'I focused on speed.', applicability: 'Engineering decisions',
  citations: [{ event_id: 'e1', quote: 'maintenance' }, { event_id: 'e2', quote: 'speed' }] };
const page = { items: [thought], enabled: true, sharing_enabled: false, last_checked_at: null, last_status: null };
const evidence = [
  { event_id: 'e1', author_type: 'user', content: 'Please consider maintenance.', source: 'chat', occurred_at: 1700000000, session_id: 's1' },
  { event_id: 'e2', author_type: 'assistant', content: 'I focused on speed.', source: 'chat', occurred_at: 1700000001, session_id: 's1' },
];
const listUrl = '/personality/reflections/p1';
const detailUrl = `${listUrl}/t1`;
const copy = zh.personality.thoughts;
const success = (data: unknown) => ({ success: true, message: 'ok', data });

async function renderThoughts(lng = 'zh-CN') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const i18n = createInstance();
  await i18n.init({ lng, defaultNS: 'app', resources: { en: { app: en }, 'zh-CN': { app: zh } } });
  const insert = vi.fn();
  const router = createMemoryRouter([
    { path: '/personality', element: <PersonaThoughts personaId="p1" canDiscuss /> },
    { path: '/chat', element: <SuggestedChatDraft disabled={false} onInsert={insert} /> },
  ], { initialEntries: ['/personality'] });
  render(<QueryClientProvider client={client}>
    <I18nextProvider i18n={i18n}><RouterProvider router={router} /></I18nextProvider>
  </QueryClientProvider>);
  return { router, insert };
}

beforeEach(() => {
  useChatShellStore.setState({ activePanel: 'none', settingsNavigationIntent: null });
  vi.spyOn(api, 'get').mockImplementation(async (url) => {
    if (url === listUrl) return success(page);
    if (url === detailUrl) return success({ thought, evidence });
    throw new Error('Unexpected thought URL');
  });
  vi.spyOn(api, 'delete').mockResolvedValue(success(null));
});
afterEach(() => { vi.restoreAllMocks(); });

it.each(['none', 'settings'] as const)('opens thinking settings in place when the panel is %s', async (activePanel) => {
  useChatShellStore.setState({ activePanel });
  vi.mocked(api.get).mockResolvedValue(success({ ...page, items: [], enabled: false }));
  const { router } = await renderThoughts();
  await screen.findByText(copy.disabled);
  fireEvent.click(screen.getByRole('button', { name: copy.settings }));
  await waitFor(() => expect(useChatShellStore.getState().settingsNavigationIntent).toEqual({ section: 'personalitySettings' }));
  expect(useChatShellStore.getState().activePanel).toBe('settings');
  expect(router.state.location.pathname).toBe('/personality');
  expect(router.state.errors).toBeNull();
});

it.each([
  ['zh-CN', copy.evidence, '你的消息', '人格回复'],
  ['en', en.personality.thoughts.evidence, 'Your message', 'Persona reply'],
])('shows the sender of each source in %s through the client contract', async (language, open, user, assistant) => {
  await renderThoughts(language);
  await screen.findByText(thought.content);
  expect(api.get).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole('button', { name: open }));
  const dialog = within(await screen.findByRole('dialog'));
  await dialog.findByText(evidence[0].content);
  const cards = dialog.getAllByRole('article');
  expect(cards).toHaveLength(2);
  for (const [index, label] of [user, assistant].entries()) {
    const row = evidence[index];
    expect(within(cards[index]).getByText(`${label} · ${new Date(row.occurred_at * 1000).toLocaleString(language)}`)).toBeInTheDocument();
    expect(within(cards[index]).getByText(row.content)).toBeInTheDocument();
  }
  fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' });
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
});

it.each([undefined, 'system'])('rejects missing or invalid evidence authorship (%s)', async (author_type) => {
  vi.mocked(api.get).mockResolvedValue(success({ thought, evidence: [{ ...evidence[0], author_type }, evidence[1]] }));
  await expect(personaThoughtsApi.get('p1', 't1')).rejects.toThrow();
});

it('keeps the journal outside the user’s own prose in an editable draft', async () => {
  const { insert } = await renderThoughts();
  fireEvent.click(await screen.findByRole('button', { name: copy.discuss }));
  const add = await screen.findByRole('button', { name: copy.insertDraft });
  expect(insert).not.toHaveBeenCalled();
  fireEvent.click(add);
  expect(insert).toHaveBeenCalledWith(`${copy.discussPrompt}\n\n> Maintenance\n> I focused on speed.\n\n`);
});

it('removes a suppressed interpretation', async () => {
  await renderThoughts();
  await screen.findByText(thought.content);
  vi.mocked(api.get).mockResolvedValue(success({ ...page, items: [] }));
  fireEvent.click(screen.getByRole('button', { name: copy.dismiss }));
  await waitFor(() => expect(api.delete).toHaveBeenCalledWith(detailUrl));
  await screen.findByText(copy.empty);
});

it('distinguishes a failed read from an empty successful result', async () => {
  vi.mocked(api.get).mockRejectedValue(new Error('Offline'));
  await renderThoughts();
  await screen.findByText(copy.loadFailed);
  expect(screen.queryByText(copy.empty)).not.toBeInTheDocument();
});
