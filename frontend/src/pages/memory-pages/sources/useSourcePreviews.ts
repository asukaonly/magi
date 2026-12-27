import { useCallback, useMemo, useState, useSyncExternalStore } from 'react';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';
import { z } from 'zod';
import type { L1Event } from '@/api/modules/memory';
import type { SourceStatusItem } from '@/api/modules/sources';
import { centerLocalStorage, centerStorageKey } from '@/runtime/center-storage';
import { getRuntimeConfig } from '@/runtime/config';

const permissions = z.array(z.strictObject({
  connection: z.string().min(1), plugin: z.string().min(1), revision: z.number().int(),
}));
type Grant = z.infer<typeof permissions>[number];
const listeners = new Set<() => void>();
function subscribe(listener: () => void) {
  listeners.add(listener);
  window.addEventListener('storage', listener);
  return () => {
    listeners.delete(listener);
    window.removeEventListener('storage', listener);
  };
}
function read(key: string) {
  try { return centerLocalStorage().getItem(key); }
  catch { return null; }
}
function decode(value: string | null): Grant[] {
  try { return value ? permissions.parse(JSON.parse(value)) : []; }
  catch { return []; }
}

export function useSourcePreviews(source: string, connection: string | null, connections: SourceStatusItem[], events: L1Event[]) {
  const { t } = useTranslation('app');
  const profile = getRuntimeConfig().profileId ?? '';
  const key = 'memory.sourcePreviews.' + JSON.stringify([profile, source]);
  const scope = centerStorageKey(key);
  const snapshot = useSyncExternalStore(subscribe, () => read(key));
  const grants = useMemo(() => decode(snapshot), [snapshot]);
  const [failures, setFailures] = useState(() => new Set<string>());
  const fail = useCallback((ref: string) => setFailures(current =>
    current.has(ref) ? current : new Set(current).add(ref)), []);
  const retry = () => setFailures(new Set());
  const requested = new Set(events.map(row => row.presentation?.image?.connection_id).filter(id => !!id));
  const ids = new Set([...requested, ...grants.map(item => item.connection)]);
  const accounts = new Map<string, SourceStatusItem>();
  const labels = new Map<string, string>();
  for (const item of connections) {
    if (item.source_name !== source || (connection !== null && item.connection_id !== connection)) continue;
    const duplicates = connections.filter(other => other.connection_display_name === item.connection_display_name);
    const name = item.connection_display_name || item.connection_id;
    labels.set(item.connection_id, duplicates.length > 1 ? name + ' · ' + item.connection_id : name);
    if (connections.filter(other => other.connection_id === item.connection_id).length !== 1 ||
      !item.enabled || item.activation_required || item.available === false ||
      item.status === 'disabled' || item.status === 'setup_required') continue;
    accounts.set(item.connection_id, item);
  }
  const allowed = new Set<string>();
  const controls = Array.from(ids).flatMap(id => {
    if (!id || (connection !== null && id !== connection)) return [];
    const account = accounts.get(id);
    const grant = grants.find(item => item.connection === id);
    const current = grant && account && grant.plugin === account.plugin_id && grant.revision === account.connection_revision;
    if (current) allowed.add(id);
    if (!grant && !requested.has(id)) return [];
    const toggle = (enable: boolean) => {
      if (centerStorageKey(key) !== scope || (getRuntimeConfig().profileId ?? '') !== profile || (enable && !account)) return;
      const next = decode(read(key)).filter(item => item.connection !== id);
      if (account && enable) next.push({ connection: id, plugin: account.plugin_id, revision: account.connection_revision });
      try {
        if (next.length) centerLocalStorage().setItem(key, JSON.stringify(permissions.parse(next)));
        else centerLocalStorage().removeItem(key);
      } catch {
        try { centerLocalStorage().removeItem(key); } catch { /* Storage unavailable. */ }
        toast.error(t('memory.sourcesPage.detail.previewSaveFailed'));
      }
      retry();
      listeners.forEach(listener => listener());
    };
    return [{ id, name: labels.get(id) || id, enabled: !!current, unavailable: !account, saved: !!grant, toggle }];
  });
  return { controls, labels, fail, retry, failures, allowed };
}
