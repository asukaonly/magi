import { useCallback, useEffect, useState, useSyncExternalStore } from 'react';
import { useTranslation } from 'react-i18next';
import { configApi } from '@/api/modules/config';
import PersonalityModern from '@/components/personality/PersonalityModern';
import { personaAuthoringLocale } from '@/components/personality/authoring/personaCreationModel';
import { InlineLoadError } from '@/components/ui/inline-load-error';
import { useCenterRefresh } from '@/hooks/useCenterRefresh';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { fetchSharedSystemConfig, getCachedSystemConfig, subscribeSystemConfigCache } from '@/runtime/config-read-cache';

export function PersonalityPage() {
  const { t } = useTranslation('app');
  const config = useSyncExternalStore(subscribeSystemConfigCache, getCachedSystemConfig);
  const [failed, setFailed] = useState(false);
  const begin = useRequestOwner();
  const load = useCallback(async () => {
    const current = begin('preferences');
    setFailed(false);
    try {
      await fetchSharedSystemConfig(configApi.get, true);
      if (current()) setFailed(!getCachedSystemConfig());
    } catch {
      if (current()) setFailed(true);
    }
  }, [begin]);
  useCenterRefresh(load, ['config']);
  useEffect(() => { if (!config) void load(); }, [config, load]);
  if (!config) {
    return failed
      ? <InlineLoadError message={t('personality.loadFailed')} onRetry={() => void load()} />
      : <div role="status" aria-busy="true">{t('common.loading')}</div>;
  }
  return (
    <div className="h-full overflow-y-auto">
      <PersonalityModern authoringLocale={personaAuthoringLocale(
        config.preferences.communication_language, config.preferences.language,
      )} />
    </div>
  );
}

export default PersonalityPage;
