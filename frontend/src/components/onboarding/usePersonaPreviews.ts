import { useEffect, useState } from 'react';
import type { LanguageCode } from '@/api/modules/config';
import { personasApi, type SeedPreview } from '@/api/modules/personas';

interface PreviewResult {
  locale: LanguageCode;
  previews: SeedPreview[];
  failed: boolean;
}

/** A language switch must never expose the previous locale as a valid new selection. */
export function usePersonaPreviews(locale: LanguageCode) {
  const [result, setResult] = useState<PreviewResult>();
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let cancelled = false;
    const load = async () => {
      try {
        const { data, success } = await personasApi.seedPreviews(locale);
        if (!success || !Array.isArray(data) || !data.length) {
          throw new Error('Persona previews are unavailable');
        }
        if (!cancelled) setResult({ locale, previews: data, failed: false });
      } catch {
        if (!cancelled) setResult({ locale, previews: [], failed: true });
      }
    };
    void load();
    return () => { cancelled = true; };
  }, [locale, attempt]);

  const current = result?.locale === locale ? result : undefined;
  return {
    previews: current?.previews ?? [],
    loading: !current,
    failed: current?.failed ?? false,
    retry: () => {
      setResult(undefined);
      setAttempt(value => value + 1);
    },
  };
}
