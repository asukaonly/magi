import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';
import { experienceApi, type DraftInput } from '@/api/modules/timelineExperiences';
import { useAppNavigate } from '@/hooks/useAppNavigate';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { useTimelineInvalidation } from '@/hooks/useTimelineInvalidation';
import { draftPath, type CalendarReturn } from './navigation';

export function writeError(error: unknown) {
  const status = error && typeof error === 'object' && 'status' in error ? error.status : null;
  if (status === 400 || status === 413 || status === 415 || status === 422) return 'invalid';
  if (status === 409 || status === 428) return 'conflict';
  if (status === 403 || status === 404 || status === 410 || status === 401) return 'unavailable';
  return 'failed';
}

export function useStartDraft(scope = '') {
  const { t } = useTranslation('app');
  const navigate = useAppNavigate();
  const begin = useRequestOwner(scope);
  const [failure, setFailure] = useState<'noMatch' | 'narrow' | 'failed'>();
  const [busy, setBusy] = useState(false);
  const last = useRef<{ input: string; key: string }>();
  useEffect(() => {last.current = undefined; setBusy(false); setFailure(undefined);}, [scope]);
  useTimelineInvalidation(() => { begin('create'); last.current = undefined; setBusy(false); setFailure(undefined); });
  const start = async (input: DraftInput, calendar?: CalendarReturn, fromExperience?: string) => {
    if (busy) return;
    const current = begin('create');
    const serialized = JSON.stringify(input);
    if (last.current?.input !== serialized) last.current = {input: serialized, key: crypto.randomUUID()};
    setFailure(undefined); setBusy(true);
    try {
      const next = await experienceApi.createDraft(input, last.current.key);
      if (current()) navigate(draftPath(next.draft_id), {state: { calendar, fromExperience }});
    } catch (error) {
      if (!current()) return;
      if (input.query_text) {
        const status = error && typeof error === 'object' && 'status' in error ? error.status : null;
        setFailure(status === 404 ? 'noMatch' : status === 400 || status === 422 ? 'narrow' : 'failed');
      } else toast.error(t(`timeline.curate.${writeError(error)}`));
    } finally {
      if (current()) setBusy(false);
    }
  };
  return { busy, start, failure, clearFailure: () => setFailure(undefined) };
}
