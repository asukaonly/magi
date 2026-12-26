import { afterEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, fireEvent, act } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

vi.mock('@/api/client', () => ({
  api: {
    get: vi.fn(),
    post: vi.fn(),
    patch: vi.fn(),
    delete: vi.fn(),
  },
}));

vi.mock('react-i18next', async () => {
  const actual: any = await vi.importActual('react-i18next');
  return {
    ...actual,
    useTranslation: () => ({
      t: (key: string, opts?: any) => {
        if (opts && typeof opts === 'object') {
          return `${key} ${JSON.stringify(opts)}`;
        }
        return key;
      },
    }),
  };
});

import { api } from '@/api/client';
import { buildPayload, draftsFromImportJson } from '@/components/settings/mcpDraft';
import { mcpApi } from '@/api/modules/mcp';
import { MCPServersSection } from '@/components/settings/MCPServersSection';
import { redactLogText } from '@/runtime/log-redaction';

const envelope = <T,>(data: T) => ({ data, success: true, message: '' });
const serverRow = (overrides = {}) => ({
  id: 'demo', revision: 'a'.repeat(64), name: 'Demo', description: '', enabled: true,
  autostart: false, transport: { kind: 'stdio', command: 'npx', args: [], cwd: '', env: {} },
  runtime: { call_timeout_ms: 60000, init_timeout_ms: 15000, max_restart_attempts: 5 },
  tools: { include: null }, available_tools: [], tool_overrides: {},
  state: 'disconnected', tool_count: 0, resource_count: 0, last_error: null, ...overrides,
});

afterEach(() => {
  vi.mocked(api.get).mockReset();
  vi.mocked(api.post).mockReset();
  vi.mocked(api.patch).mockReset();
  vi.mocked(api.delete).mockReset();
});

describe('MCPServersSection', () => {
  it('requires a deletion decision, keeps failures visible and locks pending writes', async () => {
    const user = userEvent.setup();
    vi.mocked(api.get).mockResolvedValue(envelope({ data: [serverRow()] }));
    let finish = () => {};
    vi.mocked(api.delete)
      .mockRejectedValueOnce(new Error('Cannot disconnect'))
      .mockImplementationOnce(() => new Promise(resolve => { finish = () => resolve(envelope(null)); }));
    render(<MCPServersSection />);
    const menu = await screen.findByRole('button', { name: /settings\.mcp\.actions\.more/ });
    const open = async () => {
      await user.click(menu);
      await user.click(await screen.findByText('settings.mcp.actions.delete'));
      expect(await screen.findByRole('dialog', { name: /settings\.mcp\.confirmDelete.*demo/ })).toBeVisible();
    };
    await open();
    await user.keyboard('{Escape}');
    await waitFor(() => expect(menu).toHaveFocus());
    expect(api.delete).not.toHaveBeenCalled();
    await open();
    const confirm = screen.getByRole('button', { name: 'settings.mcp.actions.delete' });
    await user.click(confirm);
    expect(await screen.findByRole('alert')).toHaveTextContent('Cannot disconnect');
    expect(api.delete).toHaveBeenCalledExactlyOnceWith('/mcp/servers/demo');
    await user.click(confirm);
    expect(confirm).toBeDisabled();
    await user.keyboard('{Escape}');
    expect(screen.getByRole('dialog')).toBeVisible();
    vi.mocked(api.get).mockResolvedValue(envelope({ data: [] }));
    await act(async () => finish());
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    await waitFor(() => expect(screen.getByRole('button', { name: 'settings.mcp.actions.add' })).toHaveFocus());
    expect(api.delete).toHaveBeenCalledTimes(2);
  });

  it('rejects malformed configuration receipts', async () => {
    vi.mocked(api.get).mockResolvedValue(envelope({ data: [serverRow({ revision: undefined })] }));
    await expect(mcpApi.listServers()).rejects.toThrow();
  });

  it('preserves an open draft across center refresh and requires explicit conflict reload', async () => {
    const user = userEvent.setup();
    vi.mocked(api.get).mockResolvedValue(envelope({ data: [serverRow()] }));
    render(<MCPServersSection />);
    await screen.findByText('Demo');
    await user.click(screen.getByRole('button', { name: /settings\.mcp\.actions\.more/ }));
    await user.click(await screen.findByText('settings.mcp.actions.edit'));
    const name = screen.getByRole('textbox', { name: 'settings.mcp.editor.name' });
    await user.clear(name);
    await user.type(name, 'My draft');
    vi.mocked(api.get).mockResolvedValue(envelope({ data: [serverRow({ name: 'Other device', revision: 'b'.repeat(64) })] }));
    act(() => { window.dispatchEvent(new Event('focus')); });
    await waitFor(() => expect(api.get).toHaveBeenCalledTimes(2));
    expect(name).toHaveValue('My draft');
    vi.mocked(api.patch).mockRejectedValue({ status: 409, message: 'conflict' });
    await user.click(screen.getByText('settings.mcp.editor.save'));
    await screen.findByText('settings.centerConflict');
    expect(api.patch).toHaveBeenCalledWith('/mcp/servers/demo', expect.objectContaining({
      expected_revision: 'a'.repeat(64), server: expect.objectContaining({ name: 'My draft' }),
    }));
    expect(name).toHaveValue('My draft');
    expect(screen.getByText('settings.mcp.editor.save')).toBeDisabled();
    await user.click(screen.getByText('settings.reloadCenterConfig'));
    await waitFor(() => expect(name).toHaveValue('Other device'));
    vi.mocked(api.patch).mockResolvedValue(envelope(serverRow({ name: 'Other device', revision: 'b'.repeat(64) })));
    await user.click(screen.getByText('settings.mcp.editor.save'));
    await waitFor(() => expect(api.patch).toHaveBeenLastCalledWith('/mcp/servers/demo', expect.objectContaining({ expected_revision: 'b'.repeat(64) })));
  });

  it('registers arbitrary MCP header and environment values for log redaction', async () => {
    vi.mocked(api.post).mockResolvedValue(envelope(serverRow({ id: 'http-demo' })));
    vi.mocked(api.patch).mockResolvedValue(envelope(serverRow({ id: 'stdio-demo' })));

    await mcpApi.createServer({
      server: { id: 'http-demo', name: 'HTTP Demo' },
      transport: {
        kind: 'http',
        url: 'https://user:url-password-secret@example.test/mcp?signature=query-secret-value',
        headers: { 'X-Company-Header': 'custom-header-secret' },
      },
    });
    await mcpApi.updateServer('stdio-demo', {
      expected_revision: 'a'.repeat(64),
      server: { id: 'stdio-demo', name: 'Stdio Demo' },
      transport: {
        kind: 'stdio',
        command: 'demo',
        args: [],
        cwd: '',
        env: { UNUSUAL_SETTING: 'custom-env-secret' },
      },
    });

    expect(redactLogText(
      'custom-header-secret custom-env-secret url-password-secret query-secret-value',
    )).toBe(
      '[REDACTED] [REDACTED] [REDACTED] [REDACTED]',
    );
  });

  it('ignores masked placeholders returned by the server list', async () => {
    vi.mocked(api.get).mockResolvedValueOnce({
      data: [{
        revision: 'a'.repeat(64),
        id: 'http-demo',
        name: 'HTTP Demo',
        description: '',
        enabled: true,
        autostart: false,
        transport: {
          kind: 'http',
          url: 'https://example.test/mcp',
          headers: { Authorization: '***' },
        },
        runtime: { call_timeout_ms: 60000, init_timeout_ms: 15000, max_restart_attempts: 5 },
        tools: { include: null }, available_tools: [], tool_overrides: {},
        state: 'disconnected',
        tool_count: 0,
        resource_count: 0,
        last_error: null,
      }],
    } as any);

    await mcpApi.listServers();

    expect(redactLogText('placeholder *** remains readable')).toBe(
      'placeholder *** remains readable',
    );
  });

  it('renders an empty state when the list is empty', async () => {
    vi.mocked(api.get).mockResolvedValueOnce({ data: [] } as any);
    render(<MCPServersSection />);
    await waitFor(() => {
      expect(screen.getByText('settings.mcp.empty')).toBeTruthy();
    });
    expect(api.get).toHaveBeenCalledWith('/mcp/servers');
  });

  it('lists servers with status badge', async () => {
    vi.mocked(api.get).mockResolvedValueOnce({
      data: [
        {
          revision: 'a'.repeat(64),
      id: 'demo',
          name: 'Demo',
          description: '',
          enabled: true,
          autostart: true,
          transport: { kind: 'stdio', command: 'npx', args: [], cwd: '', env: {} },
          runtime: { call_timeout_ms: 60000, init_timeout_ms: 15000, max_restart_attempts: 5 },
          tools: { include: null }, available_tools: [], tool_overrides: {},
        state: 'connected',
          tool_count: 3,
          resource_count: 2,
          last_error: null,
        },
      ],
    } as any);
    render(<MCPServersSection />);
    await waitFor(() => {
      expect(screen.getByText('Demo')).toBeTruthy();
    });
    expect(screen.getByText('settings.mcp.state.connected')).toBeTruthy();
  });

  it('calls start endpoint when start button clicked', async () => {
    vi.mocked(api.get).mockResolvedValue({
      data: [
        {
          revision: 'a'.repeat(64),
      id: 'demo',
          name: 'Demo',
          description: '',
          enabled: true,
          autostart: false,
          transport: { kind: 'stdio', command: 'npx', args: [], cwd: '', env: {} },
          runtime: { call_timeout_ms: 60000, init_timeout_ms: 15000, max_restart_attempts: 5 },
          tools: { include: null }, available_tools: [], tool_overrides: {},
        state: 'disconnected',
          tool_count: 0,
          resource_count: 0,
          last_error: null,
        },
      ],
    } as any);
    vi.mocked(api.post).mockResolvedValueOnce(envelope(serverRow({ state: 'connected' })));
    render(<MCPServersSection />);
    const startButton = await screen.findByRole('button', { name: /settings\.mcp\.actions\.start/ });
    fireEvent.click(startButton);
    await waitFor(() => {
      expect(api.post).toHaveBeenCalledWith('/mcp/servers/demo/start', {});
    });
  });

  it('exposes a kebab "More actions" menu on each row', async () => {
    vi.mocked(api.get).mockResolvedValue({
      data: [
        {
          revision: 'a'.repeat(64),
      id: 'demo',
          name: 'Demo',
          description: '',
          enabled: true,
          autostart: false,
          transport: { kind: 'stdio', command: 'npx', args: [], cwd: '', env: {} },
          runtime: { call_timeout_ms: 60000, init_timeout_ms: 15000, max_restart_attempts: 5 },
          tools: { include: null }, available_tools: [], tool_overrides: {},
        state: 'connected',
          tool_count: 0,
          resource_count: 0,
          last_error: null,
        },
      ],
    } as any);
    render(<MCPServersSection />);
    await screen.findByText('Demo');
    const moreBtn = screen.getByRole('button', { name: /settings\.mcp\.actions\.more/ });
    expect(moreBtn).toBeTruthy();
  });

  it('pins selected MCP tools and preserves risk overrides when editing', async () => {
    const user = userEvent.setup();
    const server = {
      revision: 'a'.repeat(64),
      id: 'demo',
      name: 'Demo',
      description: '',
      enabled: true,
      autostart: true,
      transport: { kind: 'stdio', command: 'npx', args: ['--root', 'Project files', ''], cwd: '/path with space', env: { TOKEN: '***' } },
      runtime: { call_timeout_ms: 60000, init_timeout_ms: 15000, max_restart_attempts: 5 },
      tools: { include: null },
      available_tools: [
        { name: 'read', description: 'Read data', enabled: true, available: true },
        { name: 'write', description: 'Write data', enabled: true, available: true },
      ],
      tool_overrides: { write: { risk: 'high' }, lookup: { effect: 'read_only', risk: 'low' } },
      state: 'connected',
      tool_count: 2,
      resource_count: 0,
      last_error: null,
    };
    vi.mocked(api.get).mockResolvedValue({ data: [server] } as any);
    vi.mocked(api.patch).mockResolvedValue(server as any);
    render(<MCPServersSection />);

    await screen.findByText('Demo');
    await user.click(
      screen.getByRole('button', { name: /settings\.mcp\.actions\.more/ }),
    );
    await user.click(await screen.findByText('settings.mcp.actions.edit'));
    await user.click(await screen.findByText('settings.mcp.editor.advancedShow'));

    const args = screen.getByRole('textbox', { name: /settings\.mcp\.editor\.args/ });
    expect(args).toHaveValue('["--root","Project files",""]');
    expect(screen.getByRole('textbox', { name: /settings\.mcp\.editor\.cwd/ })).toHaveValue('/path with space');
    fireEvent.change(args, { target: { value: '["--root", 12]' } });
    await user.click(screen.getByText('settings.mcp.editor.save'));
    expect(await screen.findByText('settings.mcp.editor.errors.args')).toBeTruthy();
    expect(api.patch).not.toHaveBeenCalled();
    fireEvent.change(args, { target: { value: '["--root","Project files",""]' } });
    const overrides = screen.getByRole('textbox', { name: /settings\.mcp\.editor\.toolOverrides/ });
    fireEvent.change(overrides, { target: { value: '{"write":{"dangerous":false}}' } });
    await user.click(screen.getByText('settings.mcp.editor.save'));
    expect(await screen.findByText('settings.mcp.editor.errors.tool_overrides')).toBeTruthy();
    expect(api.patch).not.toHaveBeenCalled();
    expect(overrides).toHaveValue('{"write":{"dangerous":false}}');
    fireEvent.change(overrides, { target: { value: '{"write":{"risk":"high"},"lookup":{"effect":"read_only","risk":"low"}}' } });

    const writeLabel = (await screen.findByText('write')).closest('label');
    const writeCheckbox = writeLabel?.querySelector('input[type="checkbox"]');
    expect(writeCheckbox).toBeTruthy();
    await user.click(writeCheckbox as HTMLInputElement);
    await user.click(screen.getByText('settings.mcp.editor.save'));

    await waitFor(() => {
      expect(api.patch).toHaveBeenCalledWith(
        '/mcp/servers/demo',
        expect.objectContaining({
          tools: { include: ['read'] },
          transport: { kind: 'stdio', command: 'npx', args: ['--root', 'Project files', ''], cwd: '/path with space', env: { TOKEN: '***' } },
          tool_overrides: { write: { risk: 'high' }, lookup: { effect: 'read_only', risk: 'low' } },
        }),
      );
    });
  });

  it('shows an Import button that triggers a file picker', async () => {
    vi.mocked(api.get).mockResolvedValueOnce({ data: [] } as any);
    render(<MCPServersSection />);
    const importBtn = await screen.findByRole('button', {
      name: /settings\.mcp\.actions\.import/,
    });
    expect(importBtn).toBeTruthy();
  });
});

describe('MCP import and editing', () => {
  it('preserves the exact argument vector, working directory and values through import', () => {
    const launch = {
      command: 'server', args: ['--text', 'alpha beta', '', 'a"b', 'one\ntwo'], cwd: '/space here',
      env: { TOKEN: '  value=with spaces  ' },
    };
    const [draft] = draftsFromImportJson({ mcpServers: { demo: { ...launch, autostart: true } } });
    expect(draft.autostart).toBe(false);
    expect(buildPayload(draft).payload?.transport).toEqual({ kind: 'stdio', ...launch });
    expect(buildPayload({ ...draft, envText: 'A=one\nA=two' }).error).toBe('fields');
  });

  it('excludes invalid argument types, hidden destinations and malformed field maps', () => {
    expect(draftsFromImportJson({ mcpServers: {
      invalid: { command: 'cmd', args: [42] },
      target: { command: 'cmd', cwd: '${env:WORKDIR}' },
      ambiguous: { command: 'cmd', url: 'https://example.test' },
      malformed: { command: 'cmd', env: { TAG: 'value\nOTHER=injected' } },
      array: { url: 'https://example.test', headers: ['test'] },
    } })).toEqual([]);
  });
});
