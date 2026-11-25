import { useCallback, useEffect, useRef, useState } from 'react';
import { configApi } from '@/api';
import { APP_EVENTS, subscribeToAppEvent } from '@/constants/events';
import { useCenterRefresh } from '@/hooks/useCenterRefresh';

/** Developer and operator tools require a confirmed developer_mode preference from the active center. */
export function useDeveloperMode(): boolean | null {
  const [developerMode, setDeveloperMode] = useState<boolean | null>(null);
  const revision = useRef(0);
  const refresh = useCallback(async () => {
    const request = ++revision.current;
    setDeveloperMode(null);
    try {
      const response = await configApi.get();
      if (request === revision.current) {
        setDeveloperMode(response.data?.preferences.developer_mode === true);
      }
    } catch {
      if (request === revision.current) setDeveloperMode(false);
    }
  }, []);
  useEffect(() => {
    void refresh();
    const unsubscribe = subscribeToAppEvent(APP_EVENTS.SETTINGS_SAVED, () => {
      void refresh();
    });
    return () => {
      revision.current += 1;
      unsubscribe();
    };
  }, [refresh]);
  useCenterRefresh(refresh, ['config']);
  return developerMode;
}
