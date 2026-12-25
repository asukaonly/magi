import {
  defineChatPageSuite,
} from "@/test/chatPageHarness";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { chatMemoryChangesApi, type ChatMemoryReceipt } from "@/api/modules/memory/chatChanges";
import { memoryApi } from "@/api/modules/memory";
import { memoryPortraitSelfApi } from "@/api/modules/memoryPortraitSelf";
import { firstContextEvent, firstContextItem, firstContextPortrait } from "./fixtures/firstContextMemory";

vi.mock("@/api/modules/memory", () => ({ memoryApi: { getL1Events: vi.fn() } }));
vi.mock("@/api/modules/memoryPortraitSelf", () => ({ memoryPortraitSelfApi: { get: vi.fn() } }));
import { ChatPage } from "@/pages/Chat";
import { useConversationStore } from "@/stores/conversation-store";
import { normalizeHistoryMessages } from "@/domain/chat/state";
import { messagesApi, sourcesApi } from "@/api";
import { pluginsApi } from "@/api/modules/plugins";
import { usePluginInstallPanelStore } from "@/stores/pluginInstallPanel";
import { loadFirstChatSourceHandoff } from "@/domain/chat/first-context";
import { APP_EVENTS } from "@/constants/events";
import { centerStorageKey } from "@/runtime/center-storage";

const proposed: ChatMemoryReceipt = { status: 'ready', items: [{
  change_id: 'change', event_id: 'event', version: 'v1', state: 'proposed', kind: 'address',
  text: '', value: 'Asuka', assertion_id: 'name', actions: ['confirm', 'edit', 'dismiss'],
}] };

const connectLabel = 'chat.firstContextContinuation.connect';
async function chooseSource() {
  const catalog = vi.spyOn(pluginsApi, 'getSourceCatalog').mockResolvedValue({
    catalog_mode: 'full',
    items: [{
      plugin_id: 'chrome-history', name: 'Chrome', name_i18n: {}, description: '', description_i18n: {},
      icon: '', installed: false, scope: null, status: 'available',
    }],
  });
  seedFirstContextConversation();
  render(<ChatPage />);
  const button = await screen.findByRole('button', { name: connectLabel });
  expect(catalog).not.toHaveBeenCalled();
  fireEvent.click(button);
  const item = await screen.findByTestId('add-source-item-chrome-history');
  expect(screen.getByTestId('memory-sources-add-sheet')).toContainElement(item);
  expect(catalog).toHaveBeenCalledTimes(1);
  fireEvent.click(within(item).getByRole('button', { name: 'memory.sourcesPage.addSheet.installAndConnect' }));
  const panel = usePluginInstallPanelStore.getState();
  expect(panel).toMatchObject({ open: true, context: 'first_context', pluginId: 'chrome-history', installMode: true });
  expect(loadFirstChatSourceHandoff()).toBeNull();
  if (!panel.onDone) throw new Error('Missing first context connection callback');
  return panel.onDone;
}

const seedFirstContextConversation = (questionId: string | null = "preferred_name", turnId: string | null = "turn-name") => {
  useConversationStore.getState().receiveHistory(
    "session-1",
    normalizeHistoryMessages([
      {
        message_id: "first-context-name",
        message_kind: "user_text",
        role: "user",
        content: "明日香",
        timestamp: 1000,
        turn_id: turnId,
        kind: "user",
        payload: !questionId ? {} : {
          interaction_kind: "first_context_story",
          first_context: {
            question_id: questionId,
            question_text: "希望 Magi 平时怎么称呼你？昵称就可以。",
          },
        },
      },
      {
        message_id: "first-context-name-reply",
        message_kind: "assistant_final",
        role: "assistant",
        content: "好，明日香。",
        timestamp: 1100,
        turn_id: turnId,
        kind: "assistant",
      },
    ]),
  );
};

defineChatPageSuite("ChatPage first-context continuation", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(memoryApi.getL1Events).mockResolvedValue({ items: [firstContextEvent], total: 1, limit: 1, offset: 0 });
    vi.mocked(memoryPortraitSelfApi.get).mockResolvedValue(firstContextPortrait());
  });

  afterEach(() => {
    usePluginInstallPanelStore.getState().closePanel();
    vi.mocked(pluginsApi.getSourceCatalog).mockRestore?.();
  });

  it('opens the real catalog on demand and previews only the new connection after installation', async () => {
    const finish = await chooseSource();
    const items = ['different-connection', 'new-connection'].map(id => ({
      ...firstContextEvent, event_id: id, source: 'chrome_history', content: 'record-' + id,
      metadata_json: { source_connection_id: id },
    }));
    vi.mocked(memoryApi.getL1Events).mockResolvedValue({ items, total: 2, limit: 3, offset: 0 });
    act(() => finish({ pluginId: 'chrome-history', sourceName: 'chrome_history', connectionId: 'new-connection', firstContextCount: 1 }));
    expect(await screen.findByText('record-new-connection')).toBeVisible();
    expect(screen.queryByText('record-different-connection')).toBeNull();
    expect(screen.queryByTestId('first-context-continuation-offer')).toBeNull();
    expect(loadFirstChatSourceHandoff()?.sessionId).toBe('session-1');
    expect(loadFirstChatSourceHandoff()?.sources).toEqual([
      { pluginId: 'chrome-history', sourceName: 'chrome_history', connectionId: 'new-connection', syncedCount: 1 },
    ]);
    fireEvent.click(screen.getByRole('button', { name: 'chat.firstContextSource.draft' }));
    expect(screen.getByRole('textbox')).toHaveValue('chat.firstContextSource.starterWithTrace');
    expect(messagesApi.sendMessage).not.toHaveBeenCalled();
    act(() => useConversationStore.getState().setCurrentSessionId('session-2'));
    expect(screen.queryByTestId('first-context-source-preview')).toBeNull();
    act(() => useConversationStore.getState().setCurrentSessionId('session-1'));
    expect(await screen.findByText('record-new-connection')).toBeVisible();
  });

  it('ignores a late connection callback once memory clearing begins', async () => {
    const finish = await chooseSource();
    act(() => { window.dispatchEvent(new Event(APP_EVENTS.MEMORY_CLEAR_STARTED)); });
    act(() => finish({ pluginId: 'chrome-history', sourceName: 'chrome_history', connectionId: 'retired' }));
    expect(loadFirstChatSourceHandoff()).toBeNull();
    expect(screen.queryByTestId('first-context-source-preview')).toBeNull();
    expect(messagesApi.sendMessage).not.toHaveBeenCalled();
  });

  it.each(['connected', 'unavailable'])('keeps the shortcut hidden when source status is %s', async status => {
    if (status === 'connected') {
      vi.mocked(sourcesApi.getStatus).mockResolvedValueOnce({ sources: [{
        connection_id: 'connected', connection_display_name: 'Chrome', connection_revision: 1,
        source_name: 'chrome_history', contribution_id: 'history', plugin_id: 'chrome-history',
        display_name: 'Chrome', description: '', fields: [], current_settings: {}, enabled: true,
        sync_mode: 'manual', sync_interval_minutes: 30, storage_mode: 'local', fetch_page_content: false,
        edge_whitelist: [], supports_pull_sync: true,
      }] });
    } else vi.mocked(sourcesApi.getStatus).mockRejectedValueOnce(new Error('unavailable'));
    seedFirstContextConversation();
    render(<ChatPage />);
    await screen.findByTestId('first-context-continuation-offer');
    expect(sourcesApi.getStatus).toHaveBeenCalled();
    expect(screen.queryByRole('button', { name: connectLabel })).toBeNull();
  });

  it('keeps later guided replies free of the first-turn connection prompt', async () => {
    seedFirstContextConversation();
    const first = useConversationStore.getState().messagesBySession['session-1'];
    const next = first.map(message => ({
      ...message, id: 'next-' + message.id, messageId: 'next-' + message.messageId,
      turnId: 'turn-two', timestamp: message.timestamp + 2000,
    }));
    useConversationStore.getState().receiveHistory('session-1', [...first, ...next]);
    render(<ChatPage />);
    await screen.findByTestId('first-context-continuation-offer');
    expect(screen.queryByRole('button', { name: connectLabel })).toBeNull();
    expect(sourcesApi.getStatus).not.toHaveBeenCalled();
  });

  it("preserves a draft when asking about a supported memory without sending", async () => {
    window.localStorage.clear();
    seedFirstContextConversation("easy_topic");
    const user = userEvent.setup();
    render(<ChatPage />);
    const feedback = await screen.findByText(firstContextItem.text);
    expect(screen.getByText('好，明日香。').closest('[data-chat-history-row]')).toContainElement(feedback);
    const input = screen.getByRole('textbox');
    await user.type(input, 'Existing draft');
    await user.click(screen.getByRole('button', { name: 'chat.firstContextMemory.tryRecall' }));
    expect(input).toHaveValue('Existing draft\nchat.firstContextMemory.question');
    expect(messagesApi.sendMessage).not.toHaveBeenCalled();
    expect(memoryApi.getL1Events).toHaveBeenCalledWith(expect.objectContaining({ source_item_id: 'first-context-name' }));
  });

  it.each(["preferred_name", null])("attaches the server receipt only to the matching reply for %s", async (questionId) => {
    seedFirstContextConversation(questionId);
    vi.mocked(chatMemoryChangesApi.read).mockResolvedValueOnce(proposed);
    render(<ChatPage />);
    const receipt = await screen.findByTestId(questionId ? 'first-context-memory-preview' : 'chat-memory-feedback');
    expect(screen.getByText('好，明日香。').closest('[data-chat-history-row]')).toContainElement(receipt);
    expect(chatMemoryChangesApi.read).toHaveBeenCalledWith({ sessionId: 'session-1', messageId: 'first-context-name' });
    expect(memoryApi.getL1Events).not.toHaveBeenCalled();
    expect(memoryPortraitSelfApi.get).not.toHaveBeenCalled();
  });

  it.each([
    ['first-context-name', '明日香'],
    ['first-context-name-reply', '好，明日香。'],
  ])("retires a receipt before deletion of %s settles", async (messageId, text) => {
    seedFirstContextConversation(null);
    vi.mocked(chatMemoryChangesApi.read).mockResolvedValueOnce(proposed);
    let finish!: () => void;
    vi.mocked(messagesApi.deleteMessage).mockImplementationOnce(() => new Promise((resolve) => {
      finish = () => resolve({ success: true, user_id: 'local_user', session_id: 'session-1',
        deleted_message_id: messageId, cleanup_pending: true });
    }));
    render(<ChatPage />);
    await screen.findByTestId('chat-memory-feedback');
    fireEvent.contextMenu(screen.getByText(text));
    fireEvent.click(screen.getByRole('menuitem', { name: 'chat.context.delete' }));
    expect(messagesApi.deleteMessage).toHaveBeenCalledWith('local_user', 'session-1', messageId);
    expect(screen.queryByTestId('chat-memory-feedback')).toBeNull();
    await act(async () => { finish(); });
    expect(screen.queryByText(text)).toBeNull();
    expect(screen.queryByTestId('chat-memory-feedback')).toBeNull();
    expect(chatMemoryChangesApi.read).toHaveBeenCalledTimes(1);
  });

  it("requires a fresh receipt before restoring actions after a failed deletion", async () => {
    seedFirstContextConversation(null);
    vi.mocked(chatMemoryChangesApi.read).mockResolvedValueOnce(proposed).mockResolvedValueOnce({ status: 'empty', items: [] });
    vi.mocked(messagesApi.deleteMessage).mockRejectedValueOnce(new Error('timeout'));
    render(<ChatPage />);
    await screen.findByTestId('chat-memory-feedback');
    fireEvent.contextMenu(screen.getByText('明日香'));
    fireEvent.click(screen.getByRole('menuitem', { name: 'chat.context.delete' }));
    await waitFor(() => expect(chatMemoryChangesApi.read).toHaveBeenCalledTimes(2));
    expect(screen.getByText('明日香')).toBeVisible();
    expect(screen.queryByTestId('chat-memory-feedback')).toBeNull();
  });

  it("will not attach a receipt to adjacent messages without a turn identity", async () => {
    seedFirstContextConversation(null, null);
    render(<ChatPage />);
    expect(await screen.findByText('好，明日香。')).toBeVisible();
    expect(chatMemoryChangesApi.read).not.toHaveBeenCalled();
  });

  it("offers one next question and sends the answer through the same chat", async () => {
    window.localStorage.clear();
    seedFirstContextConversation();
    const user = userEvent.setup();

    render(<ChatPage />);

    expect(
      await screen.findByTestId("first-context-continuation-offer"),
    ).toBeInTheDocument();
    await user.click(
      screen.getByRole("button", {
        name: "chat.firstContextContinuation.continue",
      }),
    );

    const question = await screen.findByTestId(
      "first-context-continuation-question",
    );
    expect(question).toHaveTextContent("firstContext.story.questions.");

    const input = screen.getByRole("textbox");
    await user.type(input, "最近一直在看城市散步路线");
    await user.click(screen.getByRole("button", { name: "chat.send" }));

    await waitFor(() => {
      expect(messagesApi.sendMessage).toHaveBeenCalledWith(
        expect.objectContaining({
          session_id: "session-1",
          message: "最近一直在看城市散步路线",
          interaction_kind: "first_context_story",
          first_context: {
            question_id: expect.stringMatching(
              /^(easy_topic|current_interest|repeating_content)$/,
            ),
            question_text: expect.stringContaining(
              "firstContext.story.questions.",
            ),
          },
        }),
      );
    });
    await waitFor(() => {
      expect(input).toHaveValue("");
    });
    const optimisticAnswer = useConversationStore
      .getState()
      .messagesBySession["session-1"]?.find(
        (message) =>
          message.content === "最近一直在看城市散步路线",
      );
    expect(optimisticAnswer?.payload).toEqual({
      interaction_kind: "first_context_story",
      first_context: expect.objectContaining({
        question_id: expect.stringMatching(
          /^(easy_topic|current_interest|repeating_content)$/,
        ),
      }),
    });
  });

  it("keeps a typed draft through a change of question and dismissal", async () => {
    window.localStorage.clear();
    seedFirstContextConversation();
    const user = userEvent.setup();
    render(<ChatPage />);
    await user.click(await screen.findByRole("button", { name: "chat.firstContextContinuation.continue" }));
    const input = screen.getByRole("textbox");
    await user.type(input, "A thought to keep");
    const row = screen.getByTestId("first-context-continuation-question");
    const initial = row.textContent;
    expect(row).not.toHaveTextContent("inputHint");
    await user.click(screen.getByRole("button", { name: "chat.firstContextContinuation.changeQuestion" }));
    expect(row.textContent).not.toBe(initial);
    expect(input).toHaveValue("A thought to keep");
    await user.click(screen.getByRole("button", { name: "chat.firstContextContinuation.dismiss" }));
    expect(input).toHaveValue("A thought to keep");
    expect(messagesApi.sendMessage).not.toHaveBeenCalled();
  });

  it("keeps a dismissed follow-up hidden after reopening the chat", async () => {
    window.localStorage.clear();
    seedFirstContextConversation();
    const user = userEvent.setup();
    const firstRender = render(<ChatPage />);

    await user.click(
      await screen.findByRole("button", {
        name: "chat.firstContextContinuation.startChat",
      }),
    );
    expect(
      screen.queryByTestId("first-context-continuation-offer"),
    ).not.toBeInTheDocument();

    firstRender.unmount();
    render(<ChatPage />);

    await waitFor(() => {
      expect(
        screen.queryByTestId("first-context-continuation-offer"),
      ).not.toBeInTheDocument();
    });
    expect(
      Object.keys(window.localStorage).some((key) =>
        key.startsWith(centerStorageKey("magi.first-context-continuation:session-1")),
      ),
    ).toBe(true);
  });
});
