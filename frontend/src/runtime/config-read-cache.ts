import type { ApiResponse } from '@/api/client';
import type { SystemConfig } from '@/api/modules/config';
import { getRuntimeGeneration, subscribeRuntimeReset } from './config';

type ConfigResponse = ApiResponse<SystemConfig>;
const listeners = new Set<() => void>();
let snapshot: SystemConfig | null = null;
let fetchedAt = 0;
let generation = -1;
let flight: Promise<ConfigResponse> | null = null;
let subscribed = false;

export function clearSystemConfigCache(): void {
  snapshot = null;
  flight = null;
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

export function seedSystemConfigCache(config: SystemConfig, owner = getRuntimeGeneration()): void {
  if (owner !== getRuntimeGeneration()) return;
  observeRuntime();
  generation = owner;
  snapshot = config;
  fetchedAt = Date.now();
  flight = null;
  listeners.forEach(listener => listener());
}

export function subscribeSystemConfigCache(listener: () => void): () => void {
  observeRuntime();
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}

export function fetchSharedSystemConfig(read: () => Promise<ConfigResponse>, force = false): Promise<ConfigResponse> {
  observeRuntime();
  const owner = getRuntimeGeneration();
  const cached = getCachedSystemConfig();
  if (flight) return flight;
  if (!force && cached && Date.now() - fetchedAt < 2000) {
    return Promise.resolve({ success: true, message: '', data: cached });
  }
  const pending = read().then(response => {
    if (owner !== getRuntimeGeneration()) throw new DOMException('Connection changed', 'AbortError');
    if (flight !== pending && snapshot) return { success: true, message: '', data: snapshot };
    if (flight === pending && response.data && response.success !== false) seedSystemConfigCache(response.data, owner);
    return response;
  }).finally(() => {
    if (flight === pending) flight = null;
  });
  flight = pending;
  return pending;
}
