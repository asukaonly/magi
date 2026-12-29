import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, fireEvent, act, within } from '@testing-library/react';
import { useRef } from 'react';
import { useChatComposerCommands } from '@/hooks/useChatComposerCommands';
import { ComposerSlashPicker } from '@/components/chat/ComposerSlashPicker';
import { SkillArgsDialog } from '@/components/chat/SkillArgsDialog';
import { ToolArgsDialog } from '@/components/chat/ToolArgsDialog';

vi.mock('@/api/client', () => ({
  apiClient: { get: vi.fn(), post: vi.fn() },
  unwrapGatewayPayload: <T,>(v: any): T => v,
}));

vi.mock('react-i18next', async () => {
  const actual: any = await vi.importActual('react-i18next');
  return {
    ...actual,
    useTranslation: () => ({
      t: (key: string, opts?: any) => (opts?.defaultValue ?? key),
    }),
  };
});

import { apiClient } from '@/api/client';
import { commandsApi, type CommandDescriptor, type CommandParameter } from '@/api/modules/commands';
import examples from '../../../contracts/api/frontend-config-examples.json';

const catalogEntry = ({
  parameters, ...fields
}: Omit<Partial<CommandDescriptor>, 'parameters'> & Pick<CommandDescriptor, 'name'> & {
  parameters?: (Partial<CommandParameter> & Pick<CommandParameter, 'name' | 'type'>)[];
}): CommandDescriptor => ({
  visibility: 'composer', kind: 'tool', execution_owner: 'command_runner',
  description: '', description_key: null, dangerous: false, tags: [], context_mode: null,
  argument_hint: null, reasoning_preference: null, category: '',
  ...fields,
  parameters: (parameters ?? []).map((param) => ({
    description: '', default: null, min_value: null, max_value: null, array_item_type: null,
    enum: null, required: false, ...param,
  })),
});

const TOOL_LIST = [
  catalogEntry({ name: 'echo', kind: 'tool', execution_owner: 'command_runner', visibility: 'composer', description: 'Echo input', category: 'test', dangerous: false, parameters: [{ name: 'text', type: 'string', required: true }] }),
  catalogEntry({ name: 'rm', kind: 'tool', execution_owner: 'command_runner', visibility: 'composer', description: 'Remove a file', category: 'test', dangerous: true, parameters: [{ name: 'path', type: 'string', required: true }] }),
];

const SKILL_LIST = [
  catalogEntry({ name: 'pr-review', kind: 'skill', execution_owner: 'agent_run', visibility: 'composer', description: 'Review a pull request', argument_hint: '<pr_number>', tags: [], category: '', dangerous: false, parameters: [], context_mode: 'inline' }),
  catalogEntry({ name: 'standup', kind: 'skill', execution_owner: 'agent_run', visibility: 'composer', description: 'Daily standup template', tags: [], category: '', dangerous: false, parameters: [], context_mode: 'inline' }),
];

const CLIENT_LIST = [
  catalogEntry({ name: 'clear', kind: 'client', execution_owner: 'client', visibility: 'composer', description: 'Clear this chat and its related memories', category: '', dangerous: true, parameters: [] }),
  catalogEntry({ name: 'new-session', kind: 'client', execution_owner: 'client', visibility: 'composer', description: 'Start a new chat session', category: '', dangerous: false, parameters: [] }),
  catalogEntry({ name: 'cancel', kind: 'control', execution_owner: 'client', visibility: 'composer', description: 'Cancel the current run', category: '', dangerous: false, parameters: [] }),
  catalogEntry({ name: 'help', kind: 'client', execution_owner: 'client', visibility: 'composer', description: 'List available commands', category: '', dangerous: false, parameters: [] }),
  catalogEntry({ name: 'auto', kind: 'control', execution_owner: 'client', visibility: 'composer', description: 'Use automatic reasoning', category: '', dangerous: false, parameters: [], reasoning_preference: 'auto' }),
  catalogEntry({ name: 'fast', kind: 'control', execution_owner: 'client', visibility: 'composer', description: 'Use fast reasoning', category: '', dangerous: false, parameters: [], reasoning_preference: 'fast' }),
  catalogEntry({ name: 'deep', kind: 'control', execution_owner: 'client', visibility: 'composer', description: 'Use deep reasoning', category: '', dangerous: false, parameters: [], reasoning_preference: 'deep' }),
];

beforeEach(() => {
  vi.mocked(apiClient.get).mockReset();
  vi.mocked(apiClient.get).mockResolvedValue({
    data: { data: [...CLIENT_LIST, ...TOOL_LIST, ...SKILL_LIST] },
  });
  vi.mocked(apiClient.post).mockReset();
});

afterEach(() => {
  vi.useRealTimers();
});

describe('useChatComposerCommands', () => {
  it('opens picker only when / is at message start', async () => {
    const Harness = ({ value, cursor }: { value: string; cursor: number }) => {
      const ref = useRef<HTMLTextAreaElement>(null);
      const hook = useChatComposerCommands({
        setInputValue: () => undefined,
        textareaRef: ref,
        onPickInternal: () => undefined,
        onPickTool: () => undefined,
        onPickSkill: () => undefined,
      });
      return (
        <div>
          <textarea ref={ref} defaultValue={value} />
          <button
            data-testid="trigger"
            onClick={() => {
              if (ref.current) ref.current.setSelectionRange(cursor, cursor);
              hook.onValueChange(value);
            }}
          />
          <div data-testid="open">{String(hook.state.open)}</div>
          <div data-testid="items">{hook.items.length}</div>
        </div>
      );
    };

    const { rerender } = render(<Harness value="/" cursor={1} />);
    await act(async () => {
      fireEvent.click(screen.getByTestId('trigger'));
    });
    expect(screen.getByTestId('open').textContent).toBe('true');

    rerender(<Harness value="hello /" cursor={7} />);
    await act(async () => {
      fireEvent.click(screen.getByTestId('trigger'));
    });
    expect(screen.getByTestId('open').textContent).toBe('false');
  });

  it('merges internal commands with tool list', async () => {
    const Harness = () => {
      const ref = useRef<HTMLTextAreaElement>(null);
      const hook = useChatComposerCommands({
        setInputValue: () => undefined,
        textareaRef: ref,
        onPickInternal: () => undefined,
        onPickTool: () => undefined,
        onPickSkill: () => undefined,
      });
      return (
        <div>
          <textarea ref={ref} defaultValue="/" />
          <button
            data-testid="open"
            onClick={() => {
              if (ref.current) ref.current.setSelectionRange(1, 1);
              hook.onValueChange('/');
            }}
          />
          <ul data-testid="items">
            {hook.items.map((item) => (
              <li key={`${item.source}|${item.name}`}>{item.source}|{item.name}</li>
            ))}
          </ul>
        </div>
      );
    };
    render(<Harness />);
    await act(async () => {
      fireEvent.click(screen.getByTestId('open'));
    });
    await waitFor(() => {
      const text = screen.getByTestId('items').textContent;
      expect(text).toContain('internal|clear');
      expect(text).toContain('modifier|fast');
      expect(text).toContain('tool|echo');
      expect(text).toContain('tool|rm');
      expect(text).not.toContain('internal|cancel');
    });
  });

  it('marks the clear command as destructive before selection', async () => {
    const Harness = () => {
      const ref = useRef<HTMLTextAreaElement>(null);
      const hook = useChatComposerCommands({
        setInputValue: () => undefined,
        textareaRef: ref,
        onPickInternal: () => undefined,
        onPickTool: () => undefined,
        onPickSkill: () => undefined,
      });
      return (
        <div>
          <textarea ref={ref} defaultValue="/cl" />
          <button
            data-testid="open"
            onClick={() => {
              if (ref.current) ref.current.setSelectionRange(3, 3);
              hook.onValueChange('/cl');
            }}
          />
          <ComposerSlashPicker
            open={hook.state.open}
            query={hook.state.open ? hook.state.query : ''}
            items={hook.items}
            activeIndex={hook.state.open ? hook.state.activeIndex : 0}
            loading={hook.loading}
            error={hook.error}
            onSelect={hook.select}
            onActiveIndexChange={hook.setActiveIndex}
          />
        </div>
      );
    };

    render(<Harness />);
    await act(async () => {
      fireEvent.click(screen.getByTestId('open'));
    });

    const clearOption = await screen.findByRole('option', { name: /\/clear/ });
    expect(clearOption).toHaveTextContent('Clear this chat and its related memories');
    expect(within(clearOption).getByLabelText('chat.commands.dangerous')).toBeInTheDocument();
  });

  it('select on internal command runs handler without discarding the draft', async () => {
    const setInputValue = vi.fn();
    const onPickInternal = vi.fn();
    const Harness = () => {
      const ref = useRef<HTMLTextAreaElement>(null);
      const hook = useChatComposerCommands({
        setInputValue,
        textareaRef: ref,
        onPickInternal,
        onPickTool: () => undefined,
        onPickSkill: () => undefined,
      });
      return (
        <div>
          <textarea ref={ref} defaultValue="/cl Keep this draft" />
          <button
            data-testid="open"
            onClick={() => {
              if (ref.current) ref.current.setSelectionRange(3, 3);
              hook.onValueChange('/cl Keep this draft');
            }}
          />
          <button
            data-testid="select-clear"
            onClick={() => {
              const item = hook.items.find((i) => i.source === 'internal' && i.name === 'clear');
              if (item) hook.select(item);
            }}
          />
        </div>
      );
    };
    render(<Harness />);
    await act(async () => {
      fireEvent.click(screen.getByTestId('open'));
    });
    await waitFor(() => expect(apiClient.get).toHaveBeenCalled());
    await act(async () => {
      fireEvent.click(screen.getByTestId('select-clear'));
    });
    expect(setInputValue).toHaveBeenCalledWith('Keep this draft');
    expect(onPickInternal).toHaveBeenCalledWith('clear');
  });

  it('select on reasoning modifier keeps it visible and preserves the draft', async () => {
    const setInputValue = vi.fn();
    const onPickInternal = vi.fn();
    const Harness = () => {
      const ref = useRef<HTMLTextAreaElement>(null);
      const hook = useChatComposerCommands({
        setInputValue,
        textareaRef: ref,
        onPickInternal,
        onPickTool: () => undefined,
        onPickSkill: () => undefined,
      });
      return (
        <div>
          <textarea
            ref={ref}
            data-testid="modifier-input"
            defaultValue="/fa Keep this draft"
            onKeyDown={(event) => hook.onKeyDown(event)}
          />
          <button
            data-testid="open-fast"
            onClick={() => {
              ref.current?.setSelectionRange(3, 3);
              hook.onValueChange('/fa Keep this draft');
            }}
          />
        </div>
      );
    };

    render(<Harness />);
    fireEvent.click(screen.getByTestId('open-fast'));
    await waitFor(() => expect(apiClient.get).toHaveBeenCalledWith('/commands/'));
    fireEvent.keyDown(screen.getByTestId('modifier-input'), { key: 'Enter' });

    expect(setInputValue).toHaveBeenCalledWith('/fast Keep this draft');
    expect(onPickInternal).not.toHaveBeenCalled();
  });

  it('offers cancel only when the enabled composer has an active run target', async () => {
    const onPickInternal = vi.fn();
    const Harness = () => {
      const ref = useRef<HTMLTextAreaElement>(null);
      const hook = useChatComposerCommands({
        setInputValue: vi.fn(),
        textareaRef: ref,
        allowCancelAction: true,
        onPickInternal,
        onPickTool: () => undefined,
        onPickSkill: () => undefined,
      });
      return (
        <div>
          <textarea ref={ref} defaultValue="/ca" />
          <button
            data-testid="open-cancel"
            onClick={() => {
              ref.current?.setSelectionRange(3, 3);
              hook.onValueChange('/ca');
            }}
          />
          <button
            data-testid="select-cancel"
            onClick={() => {
              const item = hook.items.find((candidate) => (
                candidate.source === 'internal' && candidate.name === 'cancel'
              ));
              if (item) hook.select(item);
            }}
          />
          <div data-testid="cancel-items">
            {hook.items.map((item) => `${item.source}|${item.name}`).join(',')}
          </div>
        </div>
      );
    };

    render(<Harness />);
    fireEvent.click(screen.getByTestId('open-cancel'));
    await waitFor(() => {
      expect(screen.getByTestId('cancel-items')).toHaveTextContent(
        'internal|cancel',
      );
    });
    fireEvent.click(screen.getByTestId('select-cancel'));
    expect(onPickInternal).toHaveBeenCalledWith('cancel');
  });

  it('hides message modifiers when the current composer mode cannot use them', async () => {
    const Harness = () => {
      const ref = useRef<HTMLTextAreaElement>(null);
      const hook = useChatComposerCommands({
        setInputValue: () => undefined,
        textareaRef: ref,
        allowMessageModifiers: false,
        onPickInternal: () => undefined,
        onPickTool: () => undefined,
        onPickSkill: () => undefined,
      });
      return (
        <div>
          <textarea ref={ref} defaultValue="/" />
          <button
            data-testid="open-without-modifiers"
            onClick={() => {
              ref.current?.setSelectionRange(1, 1);
              hook.onValueChange('/');
            }}
          />
          <ul data-testid="items-without-modifiers">
            {hook.items.map((item) => (
              <li key={`${item.source}|${item.name}`}>{item.source}|{item.name}</li>
            ))}
          </ul>
        </div>
      );
    };

    render(<Harness />);
    fireEvent.click(screen.getByTestId('open-without-modifiers'));

    await waitFor(() => {
      expect(screen.getByTestId('items-without-modifiers')).toHaveTextContent(
        'internal|clear',
      );
    });
    expect(screen.getByTestId('items-without-modifiers')).not.toHaveTextContent(
      'modifier|fast',
    );
  });

  it('select on tool command opens dialog via onPickTool', async () => {
    const onPickTool = vi.fn();
    const Harness = () => {
      const ref = useRef<HTMLTextAreaElement>(null);
      const hook = useChatComposerCommands({
        setInputValue: () => undefined,
        textareaRef: ref,
        onPickInternal: () => undefined,
        onPickTool,
        onPickSkill: () => undefined,
      });
      return (
        <div>
          <textarea ref={ref} defaultValue="/echo" />
          <button
            data-testid="open"
            onClick={() => {
              if (ref.current) ref.current.setSelectionRange(5, 5);
              hook.onValueChange('/echo');
            }}
          />
          <button
            data-testid="select-echo"
            onClick={() => {
              const item = hook.items.find((i) => i.source === 'tool' && i.name === 'echo');
              if (item) hook.select(item);
            }}
          />
        </div>
      );
    };
    render(<Harness />);
    await act(async () => {
      fireEvent.click(screen.getByTestId('open'));
    });
    await waitFor(() => expect(apiClient.get).toHaveBeenCalled());
    await act(async () => {
      fireEvent.click(screen.getByTestId('select-echo'));
    });
    expect(onPickTool).toHaveBeenCalledWith(
      expect.objectContaining({ name: 'echo' }),
    );
  });

  it('select on skill command invokes onPickSkill', async () => {
    const onPickSkill = vi.fn();
    const Harness = () => {
      const ref = useRef<HTMLTextAreaElement>(null);
      const hook = useChatComposerCommands({
        setInputValue: () => undefined,
        textareaRef: ref,
        onPickInternal: () => undefined,
        onPickTool: () => undefined,
        onPickSkill,
      });
      return (
        <div>
          <textarea ref={ref} defaultValue="/pr" />
          <button
            data-testid="open"
            onClick={() => {
              if (ref.current) ref.current.setSelectionRange(3, 3);
              hook.onValueChange('/pr');
            }}
          />
          <button
            data-testid="select-skill"
            onClick={() => {
              const item = hook.items.find(
                (i) => i.source === 'skill' && i.name === 'pr-review',
              );
              if (item) hook.select(item);
            }}
          />
        </div>
      );
    };
    render(<Harness />);
    await act(async () => {
      fireEvent.click(screen.getByTestId('open'));
    });
    await waitFor(() => expect(apiClient.get).toHaveBeenCalledWith('/commands/'));
    await act(async () => {
      fireEvent.click(screen.getByTestId('select-skill'));
    });
    expect(onPickSkill).toHaveBeenCalledWith(
      expect.objectContaining({ name: 'pr-review' }),
    );
  });

  it('hides inline skills during a pending ask and keeps background skills', async () => {
    vi.mocked(apiClient.get).mockResolvedValue({
      data: { data: [
        catalogEntry({ name: 'inline-only', kind: 'skill', execution_owner: 'agent_run', description: 'Inline', context_mode: 'inline' }),
        catalogEntry({ name: 'background-only', kind: 'skill', execution_owner: 'background_driver', description: 'Background', context_mode: 'fork' }),
      ] },
    });
    const Harness = () => {
      const ref = useRef<HTMLTextAreaElement>(null);
      const hook = useChatComposerCommands({
        setInputValue: () => undefined,
        textareaRef: ref,
        allowInlineSkills: false,
        onPickInternal: () => undefined,
        onPickTool: () => undefined,
        onPickSkill: () => undefined,
      });
      return (
        <div>
          <textarea ref={ref} defaultValue="/" />
          <button
            data-testid="open-filtered-skills"
            onClick={() => {
              ref.current?.setSelectionRange(1, 1);
              hook.onValueChange('/');
            }}
          />
          <ul data-testid="filtered-skills">
            {hook.items.map((item) => (
              <li key={`${item.source}|${item.name}`}>
                {item.source}|{item.name}
              </li>
            ))}
          </ul>
        </div>
      );
    };

    render(<Harness />);
    fireEvent.click(screen.getByTestId('open-filtered-skills'));

    await waitFor(() => {
      expect(screen.getByTestId('filtered-skills')).toHaveTextContent(
        'skill|background-only',
      );
    });
    expect(screen.getByTestId('filtered-skills')).not.toHaveTextContent(
      'skill|inline-only',
    );
  });
});

describe('ComposerSlashPicker', () => {
  it('renders nothing when closed', () => {
    const { container } = render(
      <ComposerSlashPicker
        open={false}
        query=""
        items={[]}
        activeIndex={0}
        loading={false}
        error={null}
        onSelect={() => undefined}
        onActiveIndexChange={() => undefined}
      />,
    );
    expect(container.firstChild).toBeNull();
  });

  it('renders internal vs tool items differently', () => {
    render(
      <ComposerSlashPicker
        open
        query=""
        items={[
          { source: 'internal', name: 'clear', description: 'clear', action: 'clear' },
          {
            source: 'modifier',
            name: 'fast',
            description: 'fast',
            preference: 'fast',
            descriptor: catalogEntry({ name: 'fast', description: 'fast', kind: 'control', execution_owner: 'client', reasoning_preference: 'fast' }),
          },
          {
            source: 'tool',
            name: 'echo',
            description: 'echo',
            dangerous: false,
            descriptor: catalogEntry({ name: 'echo', description: 'echo', category: 'test' }),
          },
        ]}
        activeIndex={0}
        loading={false}
        error={null}
        onSelect={() => undefined}
        onActiveIndexChange={() => undefined}
      />,
    );
    expect(screen.getByText('/clear')).toHaveClass('text-foreground');
    expect(screen.getByText('/fast')).toHaveClass('text-foreground');
    expect(screen.getByText('/echo')).toHaveClass('text-foreground');
  });
});

describe('ToolArgsDialog', () => {
  it('keeps the same submission across a lost reply, with a new key for changed arguments or a new dialog', async () => {
    const onClose = vi.fn();
    const onRun = vi.fn().mockRejectedValueOnce(new Error('Lost reply')).mockRejectedValue({ status: 409 });
    const dialog = (open: boolean) => (
      <ToolArgsDialog open={open} descriptor={TOOL_LIST[0]} onClose={onClose} onRun={onRun} />
    );
    const { rerender } = render(dialog(true));
    const submit = async (text: string, expected: string) => {
      fireEvent.change(screen.getByRole('textbox'), { target: { value: text } });
      fireEvent.click(screen.getByRole('button', { name: 'Run' }));
      await screen.findByText(expected);
      return onRun.mock.calls[onRun.mock.calls.length - 1][3];
    };

    const key = await submit('value', 'Lost reply');
    expect(key).toMatch(/^[A-Za-z0-9_-]+$/);
    expect(await submit('value', 'chat.commands.conflict')).toBe(key);
    expect(await submit('changed', 'chat.commands.conflict')).not.toBe(key);
    expect(await submit('value', 'chat.commands.conflict')).toBe(key);
    rerender(dialog(false));
    rerender(dialog(true));
    expect(await submit('value', 'chat.commands.conflict')).not.toBe(key);
    expect(onClose).not.toHaveBeenCalled();
  });

  it('prevents duplicate clicks and ignores completion after switching dialogs', async () => {
    let release!: () => void;
    const onRun = vi.fn(() => new Promise<void>((resolve) => { release = resolve; }));
    const onClose = vi.fn();
    const { rerender } = render(<ToolArgsDialog open descriptor={TOOL_LIST[0]} onClose={onClose} onRun={onRun} />);
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'one' } });
    const submit = screen.getByRole('button', { name: 'Run' });
    fireEvent.click(submit);
    fireEvent.click(submit);
    expect(onRun).toHaveBeenCalledTimes(1);
    rerender(<ToolArgsDialog open descriptor={TOOL_LIST[1]} onClose={onClose} onRun={onRun} />);
    await act(async () => { release(); });
    expect(onClose).not.toHaveBeenCalled();
    expect(screen.getByText('/rm')).toBeTruthy();
  });

  it('consumes the three public command responses and rejects missing or malformed wire fields', async () => {
    const get = vi.mocked(apiClient.get);
    const post = vi.mocked(apiClient.post);
    get.mockResolvedValueOnce({ data: examples.commands }).mockResolvedValueOnce({ data: { data: [{}] } });
    await expect(commandsApi.list()).resolves.toEqual(examples.commands.data);
    await expect(commandsApi.list()).rejects.toMatchObject({ code: 'INVALID_API_RESPONSE' });
    const run = { session_id: 's', idempotency_key: 'key', tool_name: 'echo', arguments: {}, invocation_text: '/echo' };
    const skill = { session_id: 's', skill_name: 'demo' };
    post.mockResolvedValueOnce({ data: examples.commandResult })
      .mockResolvedValueOnce({ data: { ...examples.commandResult, success: 'yes' } })
      .mockResolvedValueOnce({ data: examples.backgroundSkill })
      .mockResolvedValueOnce({ data: { task_id: 'id' } });
    await expect(commandsApi.run(run)).resolves.toEqual(examples.commandResult);
    expect(post).toHaveBeenCalledWith('/commands/run', run);
    await expect(commandsApi.run(run)).rejects.toMatchObject({ code: 'INVALID_API_RESPONSE' });
    await expect(commandsApi.runSkillAsBackground(skill)).resolves.toEqual(examples.backgroundSkill);
    await expect(commandsApi.runSkillAsBackground(skill)).rejects.toMatchObject({ code: 'INVALID_API_RESPONSE' });
  });


  it('renders form with required marker for required parameters', () => {
    render(
      <ToolArgsDialog
        open
        descriptor={catalogEntry({
          name: 'echo',
          description: 'Echo input',
          category: 'test',
          dangerous: false,
          parameters: [
            { name: 'text', type: 'string', required: true, description: 'the message' },
          ],
        })}
        onClose={() => undefined}
        onRun={async () => undefined}
      />,
    );
    expect(screen.getByText('text')).toBeTruthy();
    expect(screen.getByText('(string)')).toBeTruthy();
    expect(screen.getByText('the message')).toBeTruthy();
  });

  it('blocks submit when required field missing', async () => {
    const onRun = vi.fn(async () => undefined);
    render(
      <ToolArgsDialog
        open
        descriptor={catalogEntry({
          name: 'echo',
          description: '',
          category: 'test',
          dangerous: false,
          parameters: [{ name: 'text', type: 'string', required: true }],
        })}
        onClose={() => undefined}
        onRun={onRun}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Run' }));
    expect(onRun).not.toHaveBeenCalled();
  });

  it('runs with coerced args when valid', async () => {
    const onRun = vi.fn(async () => undefined);
    const onClose = vi.fn();
    render(
      <ToolArgsDialog
        open
        descriptor={catalogEntry({
          name: 'echo',
          description: '',
          category: 'test',
          dangerous: false,
          parameters: [
            { name: 'text', type: 'string', required: true },
            { name: 'count', type: 'integer' },
          ],
        })}
        onClose={onClose}
        onRun={onRun}
      />,
    );
    const inputs = screen.getAllByRole('textbox');
    fireEvent.change(inputs[0], { target: { value: 'hi' } });
    const numberInputs = document.querySelectorAll('input[type="number"]');
    fireEvent.change(numberInputs[0], { target: { value: '3' } });
    fireEvent.click(screen.getByRole('button', { name: 'Run' }));
    await waitFor(() => expect(onRun).toHaveBeenCalled());
    const [, args, invText] = onRun.mock.calls[0] as unknown as [unknown, Record<string, unknown>, string];
    expect(args).toEqual({ text: 'hi', count: 3 });
    expect(invText).toBe('/echo text=hi count=3');
  });

  it('shows dangerous notice', () => {
    render(
      <ToolArgsDialog
        open
        descriptor={catalogEntry({
          name: 'rm',
          description: 'remove',
          category: 'test',
          dangerous: true,
          parameters: [],
        })}
        onClose={() => undefined}
        onRun={async () => undefined}
      />,
    );
    expect(screen.getByText(/dangerous tool/i)).toBeTruthy();
  });
  it('renders fork badge for skills with context_mode=fork', () => {
    render(
      <ComposerSlashPicker
        open
        query=""
        items={[
          {
            source: 'skill',
            name: 'deep-scan',
            description: 'Audit',
            argumentHint: undefined,
            contextMode: 'fork',
            descriptor: {
              name: 'deep-scan',
              description: 'Audit',
              tags: [],
              context_mode: 'fork',
            },
          },
        ]}
        activeIndex={0}
        loading={false}
        error={null}
        onSelect={() => undefined}
        onActiveIndexChange={() => undefined}
      />,
    );
    expect(screen.getByText('fork')).toBeTruthy();
  });
});

describe('SkillArgsDialog', () => {
  it('renders argument hint and forwards args text on submit', async () => {
    const onSubmit = vi.fn(async () => ({ kind: 'accepted' as const }));
    render(
      <SkillArgsDialog
        open
        descriptor={{
          name: 'pr-review',
          description: 'Review a pull request',
          argument_hint: '<pr_number>',
          tags: [],
        }}
        onClose={() => undefined}
        onSubmit={onSubmit}
      />,
    );
    expect(screen.getByText(/pr-review/)).toBeTruthy();
    expect(screen.getByText('<pr_number>')).toBeTruthy();
    const input = screen.getByRole('textbox');
    fireEvent.change(input, { target: { value: '123' } });
    fireEvent.click(screen.getByRole('button', { name: 'Send' }));
    await waitFor(() => expect(onSubmit).toHaveBeenCalled());
    const [desc, argsText] = onSubmit.mock.calls[0] as unknown as [{ name: string }, string];
    expect(desc.name).toBe('pr-review');
    expect(argsText).toBe('123');
  });

  it('Enter key submits the dialog', async () => {
    const onSubmit = vi.fn(async () => ({ kind: 'accepted' as const }));
    render(
      <SkillArgsDialog
        open
        descriptor={{
          name: 'pr-review',
          description: '',
          argument_hint: '<pr>',
          tags: [],
        }}
        onClose={() => undefined}
        onSubmit={onSubmit}
      />,
    );
    const input = screen.getByRole('textbox');
    fireEvent.change(input, { target: { value: '99' } });
    fireEvent.keyDown(input, { key: 'Enter' });
    await waitFor(() => expect(onSubmit).toHaveBeenCalled());
  });

  it('shows fork notice when descriptor.context_mode is fork', () => {
    render(
      <SkillArgsDialog
        open
        descriptor={{
          name: 'deep-scan',
          description: 'Audit',
          argument_hint: '<glob>',
          tags: [],
          context_mode: 'fork',
        }}
        onClose={() => undefined}
        onSubmit={async () => ({ kind: 'accepted' })}
      />,
    );
    expect(screen.getByText(/background task/i)).toBeTruthy();
  });

  it('keeps the arguments and dialog open when the skill was not sent', async () => {
    const onClose = vi.fn();
    render(
      <SkillArgsDialog
        open
        descriptor={{
          name: 'pr-review',
          description: 'Review a pull request',
          argument_hint: '<pr_number>',
          tags: [],
        }}
        onClose={onClose}
        onSubmit={async () => ({
          kind: 'not_sent',
          message: 'Please try again',
        })}
      />,
    );

    const input = screen.getByRole('textbox');
    fireEvent.change(input, { target: { value: '123' } });
    fireEvent.click(screen.getByRole('button', { name: 'Send' }));

    expect(await screen.findByText('Please try again')).toBeInTheDocument();
    expect(input).toHaveValue('123');
    expect(onClose).not.toHaveBeenCalled();
    expect(screen.getByRole('dialog')).toBeInTheDocument();
  });
});
