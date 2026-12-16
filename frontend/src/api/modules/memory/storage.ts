import { api, unwrapGatewayPayload } from '@/api/client';
import { ApiContractError } from '@/api/config-contract';
import { validateHistoryCacheUsage, validateMemoryStorageReport } from '@/api/generated/lifecycle-validators';
import type { LifecycleWire } from '@/api/lifecycle-contract';

export type StorageReport = LifecycleWire<'MemoryStorageReport'>;
export type HistoryCache = LifecycleWire<'HistoryCacheUsage'>;

export async function getStorageReport(inspectPages: boolean, signal: AbortSignal): Promise<StorageReport> {
  const payload = await api.get<unknown>('/memory/storage', { params: { inspect_pages: inspectPages }, signal });
  if (payload.success === false) throw new ApiContractError('Storage inspection failed');
  const value = unwrapGatewayPayload(payload);
  if (!validateMemoryStorageReport(value) || value.inspected !== inspectPages ||
      value.cache.used_bytes > value.cache.budget_bytes ||
      (!inspectPages && (value.disk.active_pages || value.disk.archive_pages || value.disk.semantic))) {
    throw new ApiContractError('Invalid memory storage report');
  }
  const counts = value.disk.semantic;
  if (counts && counts.estimated_vector_bytes !== null) {
    const { active_chunk_floor, archived_chunks, dimension } = counts;
    if (active_chunk_floor === null || archived_chunks === null || dimension === null ||
        counts.estimated_vector_bytes !== (active_chunk_floor + archived_chunks) * dimension * 4) {
      throw new ApiContractError('Inconsistent vector size estimate');
    }
  }
  return value;
}

export async function clearHistoryCache(): Promise<HistoryCache> {
  const payload = await api.delete<unknown>('/memory/history-cache');
  if (payload.success === false) throw new ApiContractError('Cache release failed');
  const value = unwrapGatewayPayload(payload);
  if (!validateHistoryCacheUsage(value) || value.used_bytes !== 0) {
    throw new ApiContractError('History cache release was not confirmed');
  }
  return value;
}
