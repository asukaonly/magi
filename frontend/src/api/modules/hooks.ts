import { apiClient } from '../client';
import { ApiContractError } from '../config-contract';
import type { components } from '../generated/config-types';
import { validateHooksListResponse } from '../generated/config-validators';

export type HookEntry = components['schemas']['HookDescription'];
export type HooksListResponse = components['schemas']['HooksListResponse'];

export const hooksApi = {
  async list(): Promise<HooksListResponse> {
    const { data } = await apiClient.get<unknown>('/hooks');
    if (!validateHooksListResponse(data) || data.total !== data.entries.length) {
      throw new ApiContractError('hooks');
    }
    return data;
  },
};
