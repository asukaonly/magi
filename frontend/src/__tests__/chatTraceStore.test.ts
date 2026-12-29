import { afterEach, describe, expect, it } from 'vitest';
import { useChatTraceStore } from '@/stores/chat-trace';

describe('chat trace selection', () => {
  afterEach(() => useChatTraceStore.getState().reset());

  it('cannot close a newer selection, including a reopened turn', () => {
    const store = useChatTraceStore.getState();
    const target = { sessionId: 's', turnId: 'a' };
    store.openDrawer(target);
    const first = useChatTraceStore.getState().selection;
    if (!first) throw new Error('Expected a selection.');
    store.openDrawer(target);
    store.closeDrawer(first);
    expect(useChatTraceStore.getState().selection).toEqual(target);
    store.openDrawer({ ...target, sessionId: 'other' });
    store.closeDrawer(first);
    expect(useChatTraceStore.getState().selection?.sessionId).toBe('other');
    store.reset();
    expect(useChatTraceStore.getState().selection).toBeNull();
  });
});
