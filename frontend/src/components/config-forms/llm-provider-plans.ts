import type { LLMProviderPlanMeta } from '@/api/modules/config';

function normalizeEndpointBaseUrl(value?: string | null): string {
  return String(value || '').trim().replace(/\/+$/, '').toLowerCase();
}

export function getPlanDefaultBaseUrl(
  plan: LLMProviderPlanMeta | undefined,
  fallbackBaseUrl = ''
): string {
  return plan?.default_base_url || plan?.endpoints?.[0]?.base_url || fallbackBaseUrl;
}

export function getPlanEndpointValue(
  plan: LLMProviderPlanMeta | undefined,
  baseUrl?: string | null
): string {
  const normalizedBaseUrl = normalizeEndpointBaseUrl(baseUrl);
  if (!plan?.endpoints?.length || !normalizedBaseUrl) {
    return '';
  }
  return plan.endpoints.find((endpoint) => normalizeEndpointBaseUrl(endpoint.base_url) === normalizedBaseUrl)?.id || '';
}
