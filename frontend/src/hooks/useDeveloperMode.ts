import { useCallback, useEffect, useRef, useState } from 'react';
import { configApi } from '@/api';
import { APP_EVENTS, subscribeToAppEvent } from '@/constants/events';
import { useCenterRefresh } from '@/hooks/useCenterRefresh';
import { getRuntimeGeneration, subscribeRuntimeReset } from '@/runtime/config';

/**
 * Developer and operator tools require a confirmed developer_mode preference
 * from the active center. Same-center refreshes retain the last confirmed
 * value while in flight or across transient read failures; switching centers
 * clears confirmation and waits for the newly connected center.
 */
export function useDeveloperMode(): boolean | null {
  const [developerMode, setDeveloperMode] = useState<boolean | null>(null);
  const revision = useRef(0);
  const confirmed = useRef<{ generation: number; value: boolean } | null>(null);

  const refresh = useCallback(async (options?: { reset?: boolean }) => {
    const request = ++revision.current;
    const generation = getRuntimeGeneration();
    const isSameConfirmedCenter =
      !options?.reset
      && confirmed.current !== null
      && confirmed.current.generation === generation;

    if (!isSameConfirmedCenter) {
      confirmed.current = null;
      setDeveloperMode(null);
    }

    try {
      const response = await configApi.get();
      if (request !== revision.current || generation !== getRuntimeGeneration()) {
        return;
      }
      const nextValue = response.data?.preferences.developer_mode === true;
      confirmed.current = { generation, value: nextValue };
      setDeveloperMode(nextValue);
    } catch {
      if (request !== revision.current || generation !== getRuntimeGeneration()) {
        return;
      }
      // Retain confirmed same-center state across transient refresh errors;
      // only fall back to standard mode when the center was never confirmed.
      if (!isSameConfirmedCenter) {
        setDeveloperMode(false);
      }
    }
  }, []);

  useEffect(() => {
    void refresh({ reset: true });
    const unsubscribeSaved = subscribeToAppEvent(APP_EVENTS.SETTINGS_SAVED, () => {
      void refresh();
    });
    const unsubscribeReset = subscribeRuntimeReset(() => {
      confirmed.current = null;
      setDeveloperMode(null);
      void refresh({ reset: true });
    });
    return () => {
      revision.current += 1;
      unsubscribeSaved();
      unsubscribeReset();
    };
  }, [refresh]);

  useCenterRefresh(refresh, ['config']);
  return developerMode;
}
