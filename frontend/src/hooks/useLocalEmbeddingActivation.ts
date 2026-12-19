import { useCallback, useEffect, useRef, useState } from 'react';

import { localEmbeddingApi, RECOMMENDED_LOCAL_EMBEDDING_MODEL_ID } from '@/api/modules/local-embedding';
import { memoryApi, type EmbeddingVectorStatus } from '@/api/modules/memory';
import { useRequestOwner } from './useRequestOwner';

type ActivationState = 'idle' | 'downloading' | 'ready' | 'failed' | 'unconfirmed';

/** A completed download alone does not prove that the center activated the model. */
export function useLocalEmbeddingActivation(onVerifiedStatus?: (status: EmbeddingVectorStatus) => void) {
  const [state, setState] = useState<ActivationState>('idle');
  const [percent, setPercent] = useState<number | null>(null);
  const begin = useRequestOwner();
  const timer = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(timer.current), []);

  const activate = useCallback(async () => {
    const current = begin('local-embedding');
    window.clearTimeout(timer.current);
    setState('downloading');
    setPercent(null);
    const model = RECOMMENDED_LOCAL_EMBEDDING_MODEL_ID;
    const check = async (start: boolean) => {
      let result;
      try {
        result = start
          ? await localEmbeddingApi.downloadModel(model, undefined, { autoEnable: true })
          : await localEmbeddingApi.getDownloadStatus(model);
      } catch {
        if (current()) setState('unconfirmed');
        return;
      }
      if (!current()) return;
      if (result.status === 'completed') {
        try {
          const status = await memoryApi.getEmbeddingVectorStatus();
          if (!current()) return;
          onVerifiedStatus?.(status);
          const identity = status.active_identities.l1;
          const activated = status.configuration.mode === 'local' && status.configuration.l1_enabled
            && identity?.mode === 'local' && identity.identity_known;
          setState(activated ? 'ready' : 'unconfirmed');
        } catch {
          if (current()) setState('unconfirmed');
        }
      } else if (result.status === 'downloading') {
        const total = result.download?.total_bytes ?? 0;
        const done = result.download?.downloaded_bytes ?? 0;
        if (total > 0) setPercent(Math.min(100, Math.round((done / total) * 100)));
        timer.current = window.setTimeout(() => { void check(false); }, 1500);
      } else {
        setState('failed');
      }
    };
    await check(true);
  }, [begin, onVerifiedStatus]);

  return { state, percent, activate };
}
