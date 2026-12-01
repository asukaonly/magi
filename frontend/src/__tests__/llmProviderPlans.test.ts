import { describe, expect, it } from 'vitest';
import type { LLMProviderPlanMeta } from '@/api/modules/config';
import { getPlanDefaultBaseUrl, getPlanEndpointValue } from '@/components/config-forms/llm-provider-plans';

const plan: LLMProviderPlanMeta = {
  id: 'regional',
  endpoints: [
    { id: 'east', label: 'East', base_url: 'https://east.example/v1/' },
    { id: 'west', label: 'West', base_url: 'https://west.example/v1' },
  ],
};

describe('provider plan endpoints', () => {
  it('prefers the explicit plan endpoint, then its first region, then the provider default', () => {
    const fallback = 'https://fallback.example';
    expect(getPlanDefaultBaseUrl({ ...plan, default_base_url: 'https://plan.example' }, fallback)).toBe('https://plan.example');
    expect(getPlanDefaultBaseUrl(plan, fallback)).toBe(plan.endpoints?.[0].base_url);
    expect(getPlanDefaultBaseUrl(undefined, fallback)).toBe(fallback);
  });

  it('matches a saved endpoint across casing and trailing slashes and preserves a custom selection', () => {
    expect(getPlanEndpointValue(plan, '  https://EAST.example/v1// ')).toBe('east');
    expect(getPlanEndpointValue(plan, 'https://west.example/v1/')).toBe('west');
    expect(getPlanEndpointValue(plan, 'https://other.example/v1')).toBe('');
    expect(getPlanEndpointValue(undefined, '')).toBe('');
  });
});
