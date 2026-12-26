import { act, renderHook, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import type { LanguageCode } from '@/api/modules/config';
import { personasApi } from '@/api/modules/personas';
import { usePersonaPreviews } from '@/components/onboarding/usePersonaPreviews';

function response(name: string) {
  return {
    success: true,
    message: 'ok',
    data: [{ seed_slug: 'qihao', name, description: '', avatar: 'seven.svg', group: '', order: 1 }],
  };
}

afterEach(() => { vi.restoreAllMocks(); });

it('discards a late preview when a newer language choice has finished loading', async () => {
  let finishEnglish!: (result: ReturnType<typeof response>) => void;
  const delayed = new Promise<ReturnType<typeof response>>(resolve => { finishEnglish = resolve; });
  vi.spyOn(personasApi, 'seedPreviews').mockReturnValueOnce(delayed).mockResolvedValueOnce(response('七号'));
  const view = renderHook(({ locale }: { locale: LanguageCode }) => usePersonaPreviews(locale), {
    initialProps: { locale: 'en' as LanguageCode },
  });
  expect(view.result.current.loading).toBe(true);
  view.rerender({ locale: 'zh' });
  await waitFor(() => expect(view.result.current.previews[0]?.name).toBe('七号'));
  await act(async () => {
    finishEnglish(response('Seven'));
    await delayed;
  });
  expect(view.result.current.previews).toEqual(response('七号').data);
  expect(view.result.current.failed).toBe(false);
});
