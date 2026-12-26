import { z } from 'zod';

import { mcpOverridesSchema } from '@/api/modules/mcp';
import type {
  MCPAvailableTool, MCPServerCreatePayload, MCPServerStatus, MCPTransport, MCPTransportKind,
} from '@/api/modules/mcp';

export type DraftState = {
  revision: string;
  id: string;
  name: string;
  description: string;
  enabled: boolean;
  autostart: boolean;
  transportKind: MCPTransportKind;
  command: string;
  argsText: string;
  cwd: string;
  envText: string;
  url: string;
  headersText: string;
  callTimeoutMs: number;
  initTimeoutMs: number;
  maxRestartAttempts: number;
  toolInclude: string[] | null;
  availableTools: MCPAvailableTool[];
  toolOverridesJson: string;
};

export const EMPTY_DRAFT: DraftState = {
  revision: '',
  id: '',
  name: '',
  description: '',
  enabled: true,
  autostart: false,
  transportKind: 'stdio',
  command: '',
  argsText: '[]',
  cwd: '',
  envText: '',
  url: '',
  headersText: '',
  callTimeoutMs: 60000,
  initTimeoutMs: 15000,
  maxRestartAttempts: 5,
  toolInclude: null,
  availableTools: [],
  toolOverridesJson: '{}',
};

export const draftFromServer = (server: MCPServerStatus): DraftState => {
  const base: DraftState = {
    ...EMPTY_DRAFT,
    id: server.id,
    revision: server.revision,
    name: server.name,
    description: server.description ?? '',
    enabled: server.enabled,
    autostart: server.autostart,
    callTimeoutMs: server.runtime.call_timeout_ms,
    initTimeoutMs: server.runtime.init_timeout_ms,
    maxRestartAttempts: server.runtime.max_restart_attempts,
    toolInclude: server.tools.include,
    availableTools: server.available_tools,
    toolOverridesJson: JSON.stringify(server.tool_overrides, null, 2),
  };
  if (server.transport.kind === 'stdio') {
    return {
      ...base,
      transportKind: 'stdio',
      command: server.transport.command,
      argsText: JSON.stringify(server.transport.args),
      cwd: server.transport.cwd,
      envText: kvToText(server.transport.env),
    };
  }
  return {
    ...base,
    transportKind: 'http',
    url: server.transport.url,
    headersText: kvToText(server.transport.headers),
  };
};

const kvToText = (obj: Record<string, string>): string =>
  Object.entries(obj)
    .map(([k, v]) => `${k}=${v}`)
    .join('\n');

const fields = z.record(z.string().regex(/^[^#=\s]+$/), z.string().regex(/^[^\r\n]*$/));
const argumentsSchema = z.array(z.string());
const targetReference = /\$\{env:[A-Za-z_][A-Za-z0-9_]*\}/;

function parseFields(text: string): Record<string, string> | null {
  const rows = new Map<string, string>();
  for (const line of text.split(/\r?\n/)) {
    if (!line.trim() || line.trimStart().startsWith('#')) continue;
    const separator = line.indexOf('=');
    if (separator < 1) return null;
    const key = line.slice(0, separator).trim();
    if (rows.has(key)) return null;
    rows.set(key, line.slice(separator + 1));
  }
  const parsed = fields.safeParse(Object.fromEntries(rows));
  return parsed.success ? parsed.data : null;
}

type DraftError = 'command' | 'url' | 'tool_overrides' | 'args' | 'fields' | 'target';
type PayloadResult = { payload: MCPServerCreatePayload; error?: never } | { payload: null; error: DraftError };

export const buildPayload = (draft: DraftState): PayloadResult => {
  let transport: MCPTransport;
  if (draft.transportKind === 'stdio') {
    if (!draft.command.trim()) return { payload: null, error: 'command' };
    let args: string[];
    try {
      const raw: unknown = JSON.parse(draft.argsText.trim() || '[]');
      args = argumentsSchema.parse(raw);
    } catch {
      return { payload: null, error: 'args' };
    }
    if ([draft.command, draft.cwd, ...args].some((value) => targetReference.test(value))) {
      return { payload: null, error: 'target' };
    }
    const env = parseFields(draft.envText);
    if (!env) return { payload: null, error: 'fields' };
    transport = { kind: 'stdio', command: draft.command, args, cwd: draft.cwd, env };
  } else {
    if (!draft.url.trim()) return { payload: null, error: 'url' };
    if (targetReference.test(draft.url)) return { payload: null, error: 'target' };
    const headers = parseFields(draft.headersText);
    if (!headers) return { payload: null, error: 'fields' };
    transport = { kind: 'http', url: draft.url.trim(), headers };
  }

  let toolOverrides: MCPServerCreatePayload['tool_overrides'];
  if (draft.toolOverridesJson.trim() && draft.toolOverridesJson.trim() !== '{}') {
    try {
      const parsed: unknown = JSON.parse(draft.toolOverridesJson);
      toolOverrides = mcpOverridesSchema.parse(parsed);
    } catch {
      return { payload: null, error: 'tool_overrides' };
    }
  }

  return {
    payload: {
      server: {
        id: draft.id.trim(),
        name: draft.name.trim() || draft.id.trim(),
        description: draft.description,
        enabled: draft.enabled,
        autostart: draft.autostart,
      },
      transport,
      runtime: {
        call_timeout_ms: draft.callTimeoutMs,
        init_timeout_ms: draft.initTimeoutMs,
        max_restart_attempts: draft.maxRestartAttempts,
      },
      tools: { include: draft.toolInclude },
      tool_overrides: toolOverrides,
    },
  };
};

const importedTransport = z.union([
  z.object({
    command: z.string().trim().min(1), args: argumentsSchema.default([]), cwd: z.string().default(''),
    env: fields.default({}), url: z.never().optional(),
  }),
  z.object({
    url: z.string().trim().min(1), headers: fields.default({}), command: z.never().optional(),
  }),
]);

export const draftsFromImportJson = (raw: unknown): DraftState[] => {
  const map = z.record(z.string(), z.unknown());
  const document = map.safeParse(raw);
  if (!document.success) return [];
  const entries = map.safeParse(document.data.mcpServers ?? document.data.servers ?? document.data);
  if (!entries.success) return [];
  const drafts: DraftState[] = [];
  for (const [id, entry] of Object.entries(entries.data)) {
    const parsed = importedTransport.safeParse(entry);
    if (!id.trim() || !parsed.success) continue;
    const value = parsed.data;
    const draft: DraftState = { ...EMPTY_DRAFT, id, name: id };
    if (value.command !== undefined) {
      draft.command = value.command;
      draft.argsText = JSON.stringify(value.args);
      draft.cwd = value.cwd;
      draft.envText = kvToText(value.env);
    } else {
      draft.transportKind = 'http';
      draft.url = value.url;
      draft.headersText = kvToText(value.headers);
    }
    if (buildPayload(draft).payload) drafts.push(draft);
  }
  return drafts;
};
