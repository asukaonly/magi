import { apiClient } from '../client';
import { ApiContractError } from '../config-contract';
import type { components } from '../generated/config-types';
import {
  validateCommandRunResult,
  validateListCommandsResponse,
  validateRunSkillAsBackgroundResponse,
} from '../generated/config-validators';

type Wire = components['schemas'];
export type CommandDescriptor = Wire['CommandDescriptor'];
export type CommandParameter = Wire['ToolParameter'];
export type CommandParameterType = Wire['ParameterType'];
export type RunCommandResponse = Wire['CommandRunResult'];
export type RunSkillAsBackgroundResponse = Wire['RunSkillAsBackgroundResponse'];

export interface RunCommandRequest {
  idempotency_key: string;
  user_id?: string;
  session_id: string;
  tool_name: string;
  arguments: Record<string, unknown>;
  invocation_text: string;
  workspace_path?: string | null;
}

export const commandsApi = {
  list: async (): Promise<CommandDescriptor[]> => {
    const { data } = await apiClient.get<unknown>('/commands/');
    if (!validateListCommandsResponse(data)) throw new ApiContractError('commands');
    return data.data;
  },

  run: async (request: RunCommandRequest): Promise<RunCommandResponse> => {
    const { data } = await apiClient.post<unknown>('/commands/run', request);
    if (!validateCommandRunResult(data)) throw new ApiContractError('command result');
    return data;
  },

  runSkillAsBackground: async (
    request: RunSkillAsBackgroundRequest,
  ): Promise<RunSkillAsBackgroundResponse> => {
    const { data } = await apiClient.post<unknown>('/commands/run-skill-as-background', request);
    if (!validateRunSkillAsBackgroundResponse(data)) throw new ApiContractError('background skill');
    return data;
  },
};

export interface SkillCommandDescriptor {
  name: string;
  description: string;
  description_key?: string | null;
  kind?: 'skill';
  execution_owner?: 'agent_run' | 'background_driver';
  category?: string | null;
  dangerous?: false;
  parameters?: CommandParameter[];
  visibility?: string;
  context_mode?: 'inline' | 'fork' | null;
  argument_hint?: string | null;
  tags: string[];
}

export interface RunSkillAsBackgroundRequest {
  user_id?: string;
  session_id: string;
  skill_name: string;
  arguments?: string[];
  workspace_path?: string | null;
  origin_turn_id?: string | null;
  timeout_seconds?: number | null;
  max_iterations?: number;
}

export default commandsApi;
