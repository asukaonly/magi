import { useCallback, useEffect, useRef, useState } from 'react';
import { memoryApi, type MemoryDashboard } from '@/api/modules/memory';
import { sourcesApi, type SourceStatusResponse, type SourceTodaySummaryResponse } from '@/api/modules/sources';
import { useTimelineMediaRevision } from '@/components/media/timelineMediaAccess';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { useTimelineInvalidation } from '@/hooks/useTimelineInvalidation';
import { sourceMediaAccountSchema } from '@/lib/sourceIdentity';

interface DetailSnapshot {
  source: string;
  dashboard: MemoryDashboard;
  status: SourceStatusResponse;
  today: SourceTodaySummaryResponse;
  revision: number;
}

/** A stale snapshot can name accounts for revocation but must never authorize new reads or deletions. */
export function useSourceDetailMetadata(source: string) {
  const own = useRequestOwner(source);
  const [snapshot, setSnapshot] = useState<DetailSnapshot>();
  const [phase, setPhase] = useState<'invalid' | 'ready' | 'failed'>('invalid');
  const revision = useTimelineMediaRevision();
  const revisionRef = useRef(revision);
  revisionRef.current = revision;

  const refresh = useCallback(async () => {
    const current = own('metadata');
    if (!current()) return;
    const started = revisionRef.current;
    try {
      const [dashboard, status, today] = await Promise.all([
        memoryApi.getDashboard({ pending_limit: 8 }),
        sourcesApi.getStatus(),
        sourcesApi.getTodaySummary(),
      ]);
      if (!current()) return;
      sourceMediaAccountSchema.array().parse(status.sources);
      setSnapshot({ source, dashboard, status, today, revision: started });
      setPhase('ready');
    } catch {
      if (current()) setPhase('failed');
    }
  }, [own, source]);

  useEffect(() => { void refresh(); }, [refresh]);
  useTimelineInvalidation(reason => {
    own('metadata');
    setPhase('invalid');
    if (reason === 'reset') setSnapshot(undefined);
  }, { includePlugins: true, includeChat: source === 'chat' });

  const data = snapshot?.source === source ? snapshot : undefined;
  return {
    dashboard: data?.dashboard,
    sourceStatus: data?.status ?? null,
    todaySummary: data?.today ?? null,
    ready: !!data,
    failed: phase === 'failed',
    verified: phase === 'ready' && revision >= 0 && data?.revision === revision,
    refresh,
  };
}
