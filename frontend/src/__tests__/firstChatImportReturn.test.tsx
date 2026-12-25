import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import type { HistoryImportJob } from '@/api/modules/historyImports';
import { APP_EVENTS } from '@/constants/events';
import { loadFirstChatSourceHandoff, clearFirstContextContinuationSelections } from '@/domain/chat/first-context';
import { normalizeHistoryMessages } from '@/domain/chat/state';
import { firstChatImportOrigin, useFirstChatImportReturn } from '@/hooks/useFirstChatImportReturn';
import { useConversationStore } from '@/stores/conversation-store';
import examples from '../../../contracts/api/frontend-lifecycle-examples.json';

const sessionId = 'first-chat';
const draft: HistoryImportJob = { ...examples.importJob, detected_kind: 'document', status: 'preview_ready', sources: [] };
const imported: HistoryImportJob = { ...draft, status: 'ready', imported_count: 1, quick_ready: true };
const seed = () => {
  const chat = useConversationStore.getState();
  chat.setCurrentSessionId(sessionId);
  chat.receiveHistory(sessionId, normalizeHistoryMessages([
    { message_id: 'first-turn', message_kind: 'user_text', role: 'user', kind: 'user', content: 'My name',
      timestamp: 1000, turn_id: 'turn', payload: { interaction_kind: 'first_context_story', first_context: { question_id: 'preferred_name' } } },
    { message_id: 'reply', message_kind: 'assistant_final', role: 'assistant', kind: 'assistant',
      timestamp: 1100, turn_id: 'turn', content: 'Hello' },
  ]));
};

function SourceFlow() {
  const { onEditorChange, onRemoved, returnToChat } = useFirstChatImportReturn();
  const location = useLocation();
  return <>
    <span>{location.state ? 'pending' : 'consumed'}</span>
    <button onClick={() => onEditorChange?.(draft)}>preview</button>
    <button onClick={() => onEditorChange?.(imported)}>ready</button>
    <button onClick={() => onEditorChange?.({ ...imported, job_id: 'other' })}>other</button>
    <button onClick={() => onEditorChange?.(null)}>cancel</button>
    <button onClick={() => onRemoved(draft.job_id)}>delete</button>
    {returnToChat && <button onClick={returnToChat}>return</button>}
  </>;
}

function mount(guided = true) {
  const state = guided ? { firstChatImport: firstChatImportOrigin() } : null;
  render(<MemoryRouter initialEntries={[{ pathname: '/memory/sources', state }]}>
    <Routes>
      <Route path="/memory/sources" element={<SourceFlow />} />
      <Route path="/chat" element={<div>back to chat</div>} />
    </Routes>
  </MemoryRouter>);
}
const click = (name: string) => fireEvent.click(screen.getByText(name));

describe('first chat return after a manual import', () => {
  beforeEach(seed);
  afterEach(() => {
    cleanup();
    clearFirstContextContinuationSelections();
    useConversationStore.setState({ currentSessionId: null, messagesBySession: {} });
  });

  it('binds only the editor job to the original session without copying source text', () => {
    mount();
    expect(screen.getByText('consumed')).toBeInTheDocument();
    click('ready');
    click('preview');
    click('other');
    expect(loadFirstChatSourceHandoff()).toBeNull();
    click('ready');
    expect(loadFirstChatSourceHandoff()).toEqual({
      sessionId, historyJobId: draft.job_id, historyPreparedCount: 1, kind: 'history', sources: [],
      createdAt: expect.any(Number),
    });
    click('return');
    expect(screen.getByText('back to chat')).toBeVisible();
  });

  it.each(['ordinary', 'cancel', 'clear', 'session', 'next turn', 'delete'])('retires the return path after %s', reason => {
    mount(reason !== 'ordinary');
    click('preview');
    if (reason === 'cancel') click('cancel');
    if (reason === 'clear') act(() => { window.dispatchEvent(new Event(APP_EVENTS.MEMORY_CLEAR_STARTED)); });
    if (reason === 'session') act(() => useConversationStore.getState().setCurrentSessionId('other'));
    if (reason === 'next turn') act(() => {
      useConversationStore.getState().receiveHistory(sessionId, normalizeHistoryMessages([
        { message_id: 'second-turn', message_kind: 'user_text', role: 'user', kind: 'user', content: 'Anything else?',
          timestamp: 1200, turn_id: 'second' },
      ]));
    });
    click('ready');
    if (reason === 'delete') click('delete');
    expect(loadFirstChatSourceHandoff()).toBeNull();
    expect(screen.queryByText('return')).toBeNull();
  });
});
