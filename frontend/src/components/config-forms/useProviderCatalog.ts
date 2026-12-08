import { subscribeCenterRefresh } from '@/realtime/center-refresh';
import { useEffect, useRef, useState, useSyncExternalStore } from 'react';
import { configApi, type LLMConfig, type LLMCustomProviderTemplateData, type LLMProviderRegistry } from '@/api/modules/config';
import { APP_EVENTS } from '@/constants/events';
import { getRuntimeGeneration } from '@/runtime/config';
import { createCenterSnapshots } from '@/runtime/center-snapshots';
import { buildRegistryFromCatalog } from './llm-form-state';

type Providers = LLMConfig['providers'];
type CatalogSnapshot = { registry: LLMProviderRegistry; template: LLMCustomProviderTemplateData };
const snapshots = createCenterSnapshots<CatalogSnapshot>();
const templates = createCenterSnapshots<Promise<LLMCustomProviderTemplateData>>(1);
const listeners = new Set<() => void>();
let pluginRevision = 0;
let observing = false;
let unsubscribe: (() => void) | undefined;

function invalidateCatalogs() {
  pluginRevision++;
  snapshots.clear();
  listeners.forEach(notify => notify());
}

export function catalogRelevantProviderSignature(providers: Providers): string {
  return JSON.stringify(Object.entries(providers).map(([id, provider]) => [
    id, provider.enabled, provider.provider_type, provider.provider_plan, provider.api_format, provider.custom_models,
    provider.custom_default_model, provider.model_metadata_overrides,
    (['chat', 'embedding', 'image_generation', 'asr', 'tts'] as const).map(service => provider.services[service].enabled),
  ]));
}

function subscribe(listener: () => void) {
  if (!observing) {
    observing = true;
    const invalidateWhileIdle = () => {
      if (!listeners.size) invalidateCatalogs();
    };
    window.addEventListener('focus', invalidateWhileIdle);
    window.addEventListener('online', invalidateWhileIdle);
    document.addEventListener('visibilitychange', () => {
      if (document.visibilityState === 'visible') invalidateWhileIdle();
    });
    window.addEventListener(APP_EVENTS.CENTER_STATE_CHANGED, event => {
      const detail: unknown = event instanceof CustomEvent ? event.detail : null;
      if (detail && typeof detail === 'object' && 'resource' in detail && detail.resource !== 'plugins') return;
      invalidateWhileIdle();
    });
  }
  if (!listeners.size) unsubscribe = subscribeCenterRefresh(invalidateCatalogs, ['plugins']);
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
    if (!listeners.size) { unsubscribe?.(); unsubscribe = undefined; }
  };
}

function loadTemplate(owner: number) {
  const existing = templates.get('custom');
  if (existing) return existing;
  const pending = configApi.getLLMCustomProviderTemplate().catch((error: unknown) => {
    if (templates.get('custom') === pending) templates.clear();
    throw error;
  });
  templates.set('custom', pending, owner);
  return pending;
}

export function useProviderCatalog(providers: Providers) {
  const key = catalogRelevantProviderSignature(providers);
  const revision = useSyncExternalStore(subscribe, () => pluginRevision);
  const [snapshot, setSnapshot] = useState(() => snapshots.get(key));
  const [loading, setLoading] = useState(!snapshot);
  const [loadFailed, setLoadFailed] = useState(false);
  const hasSnapshot = useRef(!!snapshot);
  const currentProviders = useRef(providers);
  currentProviders.current = providers;

  useEffect(() => {
    const cached = snapshots.get(key);
    if (cached) {
      hasSnapshot.current = true;
      setSnapshot(cached);
      setLoadFailed(false);
      setLoading(false);
      return;
    }
    const owner = getRuntimeGeneration();
    let active = true;
    const current = () => active && getRuntimeGeneration() === owner && revision === pluginRevision;
    const load = async () => {
      try {
        const [catalog, template] = await Promise.all([
          configApi.resolveLLMProviderCatalog({ providers: currentProviders.current }),
          loadTemplate(owner),
        ]);
        if (!current()) return;
        const next = { registry: buildRegistryFromCatalog(catalog, template), template };
        snapshots.set(key, next, owner);
        hasSnapshot.current = true;
        setSnapshot(next);
        setLoadFailed(false);
      } catch {
        if (current() && !hasSnapshot.current) setLoadFailed(true);
      } finally {
        if (current()) setLoading(false);
      }
    };
    const timer = hasSnapshot.current ? window.setTimeout(() => { void load(); }, 250) : undefined;
    if (timer === undefined) void load();
    return () => { active = false; window.clearTimeout(timer); };
  }, [key, revision]);
  return { registry: snapshot?.registry, template: snapshot?.template, loading, loadFailed };
}
