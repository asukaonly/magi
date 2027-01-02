import { buildConfigWithVision, defineChatPageSuite, toastErrorMock, toastWarningMock } from '@/test/chatPageHarness';
import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import { messagesApi } from '@/api';
import { configApi, type ReasoningOptions, type SystemConfig } from '@/api/modules/config';
import { ChatPage } from '@/pages/Chat';
import { seedSystemConfigCache } from '@/runtime/config-read-cache';

const levels: ReasoningOptions = {
  model_key: 'a'.repeat(64),
  efforts: ['low', 'medium', 'high', 'xhigh'],
};

function setModel(options: ReasoningOptions | null) {
  const config = buildConfigWithVision(true).data;
  const data: SystemConfig = {
    ...config,
    llm: { ...config.llm, core_reasoning: options },
    preferences: { ...config.preferences, allow_interjection: true },
  };
  vi.mocked(configApi.get).mockResolvedValue({ success: true, message: '', data });
  act(() => seedSystemConfigCache(data));
}

const trigger = () => screen.getByRole('button', { name: 'chat.reasoning.controlLabel' });
const composer = () => screen.getByPlaceholderText('chat.inputPlaceholder');

async function chooseXHigh(user: ReturnType<typeof userEvent.setup>) {
  await user.click(trigger());
  await user.keyboard('{End}{ArrowRight}');
  await user.click(await screen.findByRole('menuitemradio', { name: 'chat.reasoning.effort.xhigh' }));
  await waitFor(() => expect(trigger()).toHaveTextContent('chat.reasoning.effort.xhigh'));
}

defineChatPageSuite('ChatPage reasoning', () => {
  it('sends the exact level once, leaves the transcript labeled and resets for the next send', async () => {
    const user = userEvent.setup();
    setModel(levels);
    render(<ChatPage />);
    await user.type(composer(), '/deep Audit the design');
    await chooseXHigh(user);
    expect(composer()).toHaveValue('Audit the design');
    await user.click(screen.getByRole('button', { name: 'chat.send' }));
    await waitFor(() => expect(composer()).toHaveValue(''));
    const first = vi.mocked(messagesApi.sendMessage).mock.calls[0][0];
    expect(first).toMatchObject({
      message: 'Audit the design',
      fixed_reasoning: { model_key: levels.model_key, effort: 'xhigh' },
    });
    expect(first).not.toHaveProperty('reasoning_preference');
    expect(trigger()).not.toHaveTextContent('chat.reasoning.effort.xhigh');
    expect(await screen.findByTitle('chat.reasoning.fixedValue')).toHaveTextContent('chat.reasoning.effort.xhigh');
    await user.type(composer(), 'Continue');
    await user.click(screen.getByRole('button', { name: 'chat.send' }));
    await waitFor(() => expect(messagesApi.sendMessage).toHaveBeenCalledTimes(2));
    const second = vi.mocked(messagesApi.sendMessage).mock.calls[1][0];
    expect(second.message).toBe('Continue');
    expect(second).not.toHaveProperty('fixed_reasoning');
    expect(second).not.toHaveProperty('reasoning_preference');
  });

  it('refreshes on a server-side model change and waits for a new send without losing the draft', async () => {
    const user = userEvent.setup();
    setModel(levels);
    render(<ChatPage />);
    await user.type(composer(), 'Keep my draft');
    await chooseXHigh(user);
    const { data } = buildConfigWithVision(true);
    vi.mocked(configApi.get).mockResolvedValue({
      success: true, message: '',
      data: { ...data, llm: { ...data.llm, core_reasoning: null } },
    });
    vi.mocked(messagesApi.sendMessage).mockRejectedValueOnce({
      kind: 'http', status: 409, message: 'Level unavailable',
    });
    await user.click(screen.getByRole('button', { name: 'chat.send' }));
    await waitFor(() => expect(toastErrorMock).toHaveBeenCalledWith('Level unavailable'));
    await waitFor(() => expect(trigger()).not.toHaveTextContent('chat.reasoning.effort.xhigh'), { timeout: 3500 });
    expect(composer()).toHaveValue('Keep my draft');
    expect(messagesApi.sendMessage).toHaveBeenCalledOnce();
  });

  it('invalidates a draft choice on model change and updates the open menu from config', async () => {
    const user = userEvent.setup();
    setModel(levels);
    render(<ChatPage />);
    await user.type(composer(), 'Keep my text');
    await chooseXHigh(user);
    setModel({ model_key: 'b'.repeat(64), efforts: ['low', 'medium', 'high'] });
    expect(composer()).toHaveValue('Keep my text');
    expect(trigger()).not.toHaveTextContent('chat.reasoning.effort.xhigh');
    expect(toastWarningMock).toHaveBeenCalledWith('chat.reasoning.modelChanged');
    await user.click(trigger());
    await user.click(screen.getByRole('menuitem', { name: 'chat.reasoning.fixed' }));
    expect(await screen.findAllByRole('menuitemradio')).toHaveLength(3);
    expect(screen.queryByText('chat.reasoning.effort.xhigh')).not.toBeInTheDocument();
    setModel({ model_key: 'c'.repeat(64), efforts: ['off', 'on'] });
    expect(screen.getAllByRole('menuitemradio').map(item => item.textContent)).toEqual([
      'chat.reasoning.effort.off', 'chat.reasoning.effort.on',
    ]);
    setModel(null);
    expect(screen.queryByText('chat.reasoning.fixed')).not.toBeInTheDocument();
    expect(screen.getAllByRole('menuitem')).toHaveLength(3);
    expect(messagesApi.sendMessage).not.toHaveBeenCalled();
  });
});
