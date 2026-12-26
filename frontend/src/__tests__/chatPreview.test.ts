import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { configureApiClient } from '../api/client';
import { DEFAULT_PERSONALITY_CONFIG } from '../api/modules/personas';
import { previewDraft, TrialContextChanged, TrialRelationshipUnavailable, streamChatPreview, type PreviewTurn } from '../api/modules/chatPreview';

describe('chatPreview client', () => {
  beforeEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
    configureApiClient({
      baseUrl: 'http://127.0.0.1:43123/api',
      sessionToken: 'preview-session-token',
    });
  });

  afterEach(() => {
    configureApiClient({ sessionToken: undefined });
  });

  it('paces bubbles even when the desktop transport returns one buffered body', async () => {
    vi.useFakeTimers();
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(
        JSON.stringify({
          segments: [
            { content: 'first reply', delay_ms: 0 },
            { content: 'second reply', delay_ms: 1200 },
          ],
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      ),
    );

    const preview = streamChatPreview({
      seed_slug: 'nova',
      history: [],
      message: { role: 'user', content: 'hi' },
    });

    await expect(preview.next()).resolves.toEqual({ value: 'first reply', done: false });

    const second = preview.next();
    let secondResolved = false;
    void second.then(() => {
      secondResolved = true;
    });
    await vi.advanceTimersByTimeAsync(1199);
    expect(secondResolved).toBe(false);
    await vi.advanceTimersByTimeAsync(1);
    await expect(second).resolves.toEqual({ value: '‖second reply', done: false });
    await expect(preview.next()).resolves.toEqual({ value: undefined, done: true });
  });

  it('throws when the server returns non-200', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response('unknown seed: ghost', { status: 400 }),
    );
    const gen = streamChatPreview({
      seed_slug: 'ghost',
      history: [],
      message: { role: 'user', content: 'hi' },
    });
    await expect(async () => {
      for await (const _ of gen) {
        /* drain */
      }
    }).rejects.toThrow(/unknown seed/);
  });

  it('keeps reactions separate from ordinary emoji bubbles', async () => {
    vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(Response.json({ segments: [], reaction_emoji: '👩🏽‍💻' }))
      .mockResolvedValueOnce(Response.json({ segments: [{ content: '👩🏽‍💻', delay_ms: 0 }] }));
    const request = { seed_slug: 'nova', history: [], message: { role: 'user' as const, content: 'Done' } };
    const reaction = streamChatPreview(request);
    await expect(reaction.next()).resolves.toEqual({ value: { reactionEmoji: '👩🏽‍💻' }, done: false });
    await expect(reaction.next()).resolves.toEqual({ value: undefined, done: true });
    await expect(streamChatPreview(request).next()).resolves.toEqual({ value: '👩🏽‍💻', done: false });
  });

  it.each([
    { segments: [], reaction_emoji: 42 },
    { segments: [{ content: 'hello', delay_ms: 0 }], reaction_emoji: '👋' },
    { segments: [{ content: '', delay_ms: 0 }] },
    { segments: [{ content: 'hi', delay_ms: -1 }] },
  ])('rejects malformed preview delivery %o', async (body) => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(Response.json(body));
    const preview = streamChatPreview({
      seed_slug: 'nova', history: [], message: { role: 'user', content: 'Done' },
    });
    await expect(preview.next()).rejects.toThrow(/Invalid chat preview/);
  });

  it('serializes history in order', async () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify({ segments: [] }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    );
    const history: PreviewTurn[] = [
      { role: 'user', content: 'msg1' },
      { role: 'assistant', content: 'reply1' },
    ];
    for await (const _ of streamChatPreview({
      seed_slug: 'nova',
      history,
      message: { role: 'user', content: 'msg2' },
    })) {
      /* drain */
    }
    expect(fetchSpy).toHaveBeenCalledOnce();
    const body = JSON.parse(fetchSpy.mock.calls[0][1]!.body as string);
    const headers = new Headers(fetchSpy.mock.calls[0][1]!.headers);
    expect(body.history).toEqual(history);
    expect(body.message.content).toBe('msg2');
    expect(headers.get('X-Magi-Session-Token')).toBe('preview-session-token');
  });

  it('requires a signed continuation only for a new current-relationship answer', async () => {
    const receipt = {
      context_key: '0'.repeat(64), input_key: '1'.repeat(64), active_register: 'chat', stage: 'close', unchanged: false,
    };
    const request = {
      persona_override: DEFAULT_PERSONALITY_CONFIG, message: { role: 'user' as const, content: 'Hello' }, history: [],
      trial: { mode: 'current' as const, category: 'chat' as const, persona_id: 'seven',
        presentation_locale: 'zh' as const, expected_updated_at: 19 },
    };
    const send = () => previewDraft(request, new AbortController().signal);
    const signed = { ...receipt, history_key: 'a'.repeat(64) };
    const fetcher = vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(Response.json({ segments: [], trial: signed }))
      .mockResolvedValueOnce(Response.json({ segments: [], trial: receipt }))
      .mockResolvedValueOnce(Response.json({ segments: [], trial: { ...signed, history_key: 'forged' } }))
      .mockResolvedValueOnce(new Response(null, { status: 503 }))
      .mockResolvedValueOnce(Response.json({ segments: [], trial: signed }));
    expect((await send()).receipt).toEqual(signed);
    expect(JSON.parse(String(fetcher.mock.calls[0][1]?.body))).toEqual(request);
    await expect(send()).rejects.toThrow();
    await expect(send()).rejects.toThrow();
    await expect(send()).rejects.toBeInstanceOf(TrialRelationshipUnavailable);
    await expect(previewDraft({
      ...request, trial: { mode: 'close', category: 'chat' },
    }, new AbortController().signal)).rejects.toThrow();
  });

  it('checks trial receipts and separates silence from an unused edit', async () => {
    const keys = { context_key: 'a'.repeat(64), input_key: 'b'.repeat(64) };
    const receipt = { ...keys, active_register: 'chat', stage: 'initial', unchanged: true };
    const request = {
      persona_override: DEFAULT_PERSONALITY_CONFIG, history: [],
      message: { role: 'user' as const, content: 'hi' },
      trial: { mode: 'initial' as const, category: 'chat' as const, compare_with: keys },
    };
    const send = () => previewDraft(request, new AbortController().signal);
    vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(Response.json({ segments: [], trial: receipt }))
      .mockResolvedValueOnce(Response.json({ segments: [], trial: { ...receipt, unchanged: false } }))
      .mockResolvedValueOnce(Response.json({ segments: [], trial: { ...receipt, input_key: 'a'.repeat(64) } }))
      .mockResolvedValueOnce(Response.json({ segments: [], trial: { ...receipt, active_register: 'anything' } }))
      .mockResolvedValueOnce(Response.json({ segments: [], reaction_emoji: '🎉', trial: receipt }))
      .mockResolvedValueOnce(new Response(null, { status: 409 }));
    expect((await send()).receipt.unchanged).toBe(true);
    expect((await send()).receipt.unchanged).toBe(false);
    await expect(send()).rejects.toThrow();
    await expect(send()).rejects.toThrow();
    await expect(send()).rejects.toThrow();
    await expect(send()).rejects.toBeInstanceOf(TrialContextChanged);
  });
});
