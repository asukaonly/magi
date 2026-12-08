import { useCallback, useEffect, useRef, useState } from 'react';
import { configApi } from '@/api';
import { APP_EVENTS, subscribeToAppEvent } from '@/constants/events';
import { useCenterRefresh } from '@/hooks/useCenterRefresh';
import { getRuntimeGeneration, subscribeRuntimeReset } from '@/runtime/config';

import { fetchSharedSystemConfig, getCachedSystemConfig, subscribeSystemConfigCache, type ConfigRefresh } from '@/runtime/config-read-cache';

/**
 * Developer and operator tools require a confirmed developer_mode preference
 * from the active center. Same-center refreshes retain the last confirmed
 * value while in flight or across transient read failures; switching centers
 * clears confirmation and waits for the newly connected center.
 */
export function useDeveloperMode(): boolean | null {
  const readConfirmed = () => getCachedSystemConfig()?.preferences.developer_mode ?? null;
  const [developerMode, setDeveloperMode] = useState<boolean | null>(readConfirmed);
  const revision = useRef(0);

  const refresh = useCallback(async (cause: ConfigRefresh = false) => {
    const request = ++revision.current;
    const generation = getRuntimeGeneration();
    try {
      await fetchSharedSystemConfig(configApi.get, cause);
    } finally {
      if (generation === getRuntimeGeneration() && request === revision.current) {
        setDeveloperMode(getCachedSystemConfig()?.preferences.developer_mode ?? false);
      }
    }
  }, []);

  useEffect(() => {
    const reload = (event?: Event) => { void refresh(event).catch(() => undefined); };
    const unsubscribeCache = subscribeSystemConfigCache(() => {
      setDeveloperMode(getCachedSystemConfig()?.preferences.developer_mode ?? null);
    });
    if (!getCachedSystemConfig()) reload();
    const unsubscribeSaved = subscribeToAppEvent(APP_EVENTS.SETTINGS_SAVED, reload);
    const unsubscribeReset = subscribeRuntimeReset(reload);
    return () => {
      revision.current += 1;
      unsubscribeCache();
      unsubscribeSaved();
      unsubscribeReset();
    };
  }, [refresh]);

  useCenterRefresh(refresh, ['config']);
  return developerMode;
}
