import { afterEach, describe, expect, it, vi } from 'vitest';
import { api } from '@/api/client';
import { chatMemoryChangesApi, type ChatMemoryChange } from '@/api/modules/memory/chatChanges';

const source = { sessionId: 'session', messageId: 'user' };
const item: ChatMemoryChange = {
  change_id: 'ref/1', event_id: 'event', version: 'v1', state: 'proposed', kind: 'address',
  text: 'Asuka', value: 'Asuka', assertion_id: 'assertion', actions: ['confirm', 'edit', 'dismiss'],
};

describe('chat memory receipts', () => {
  afterEach(() => { vi.restoreAllMocks(); });

  it('binds a read to a persisted user message and an edit to the displayed revision', async () => {
    const get = vi.spyOn(api, 'get').mockResolvedValue({ success: true, message: 'ok', data: { status: 'ready', items: [item] } });
    const post = vi.spyOn(api, 'post').mockResolvedValue({ success: true, message: 'ok', data: { status: 'empty', items: [] } });
    const result = await chatMemoryChangesApi.read(source);
    const identity = { session_id: 'session', message_id: 'user' };
    expect(get).toHaveBeenCalledWith('/memory/l2/chat-changes', { params: identity });
    expect(await chatMemoryChangesApi.resolve(source, result.items[0], { action: 'edit', value: '小舟' }))
      .toEqual({ status: 'empty', items: [] });
    expect(post).toHaveBeenCalledWith('/memory/l2/chat-changes/ref%2F1/resolve', {
      ...identity, expected_version: 'v1', action: 'edit', value: '小舟',
    });
  });

  it.each([
    { status: 'ready', items: [{ ...item, version: '' }] },
    { status: 'ready', items: [{ ...item, state: 'applied' }] },
    { status: 'ready', items: [{ ...item, event_id: null }] },
    { status: 'ready', items: [{ ...item, actions: ['overwrite'] }] },
    { status: 'ready', items: [{ ...item, value: null }] },
    { status: 'pending', items: [item] },
    { status: 'ready', items: [item, item] },
    { status: 'ready', items: [] },
  ])('rejects malformed or inconsistent response %#', async (data) => {
    vi.spyOn(api, 'get').mockResolvedValue({ success: true, message: 'ok', data });
    await expect(chatMemoryChangesApi.read(source)).rejects.toThrow();
  });

  it('does not dispatch actions absent from the receipt or accept a malformed update', async () => {
    const post = vi.spyOn(api, 'post').mockResolvedValue({ success: true, message: 'ok', data: { status: 'ready' } });
    await expect(chatMemoryChangesApi.resolve(source, item, { action: 'reject' })).rejects.toThrow();
    expect(post).not.toHaveBeenCalled();
    await expect(chatMemoryChangesApi.resolve(source, item, { action: 'confirm' })).rejects.toThrow();
  });
});
