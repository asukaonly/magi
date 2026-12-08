import type { ApiResponse } from '@/api/client';
import type { SystemConfig } from '@/api/modules/config';
import { getRuntimeGeneration, subscribeRuntimeReset } from './config';

export type ConfigRefresh = boolean | Event | symbol;
type ConfigResponse = ApiResponse<SystemConfig>;
const listeners = new Set<() => void>();
let snapshot: SystemConfig | null = null;
let fetchedAt = 0;
let generation = -1;
let latest: Promise<ConfigResponse> | null = null;
let inFlight = false;
let refreshKey: ConfigRefresh = false;
let subscribed = false;

export function clearSystemConfigCache(): void {
  snapshot = null;
  latest = null;
  inFlight = false;
  refreshKey = false;
  fetchedAt = 0;
  generation = -1;
  listeners.forEach(listener => listener());
}

function observeRuntime(): void {
  if (!subscribed) {
    subscribeRuntimeReset(clearSystemConfigCache);
    subscribed = true;
  }
}

export function getCachedSystemConfig(): SystemConfig | null {
  return generation === getRuntimeGeneration() ? snapshot : null;
}

function publish(config: SystemConfig, owner: number): void {
  generation = owner;
  snapshot = config;
  fetchedAt = Date.now();
  listeners.forEach(listener => listener());
}

export function seedSystemConfigCache(config: SystemConfig, owner = getRuntimeGeneration()): void {
  if (owner !== getRuntimeGeneration()) return;
  observeRuntime();
  latest = Promise.resolve({ success: true, message: '', data: config });
  inFlight = false;
  refreshKey = false;
  publish(config, owner);
}

export function subscribeSystemConfigCache(listener: () => void): () => void {
  observeRuntime();
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}

/** A refresh event supersedes earlier requests. Its listeners share one result. */
export function fetchSharedSystemConfig(
  read: () => Promise<ConfigResponse>, refresh: ConfigRefresh = false,
): Promise<ConfigResponse> {
  observeRuntime();
  const owner = getRuntimeGeneration();
  const cached = getCachedSystemConfig();
  if (latest && ((!refresh && inFlight) || (typeof refresh !== 'boolean' && refresh === refreshKey))) {
    return latest;
  }
  if (!refresh && cached && Date.now() - fetchedAt < 2000) {
    return Promise.resolve({ success: true, message: '', data: cached });
  }

  const pending: Promise<ConfigResponse> = read().then(response => {
    if (owner !== getRuntimeGeneration() || !latest) throw new DOMException('Connection changed', 'AbortError');
    if (latest !== pending) return latest;
    if (response.data && response.success !== false) publish(response.data, owner);
    return response;
  }, (error: unknown) => {
    if (owner === getRuntimeGeneration() && latest && latest !== pending) return latest;
    throw error;
  }).finally(() => {
    if (latest === pending) inFlight = false;
  });
  latest = pending;
  refreshKey = refresh;
  inFlight = true;
  return pending;
}
