import {
  defineChatPageSuite,
} from "@/test/chatPageHarness";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it, vi } from "vitest";
import { chatMemoryChangesApi } from "@/api/modules/memory/chatChanges";
import { memoryApi } from "@/api/modules/memory";
import { memoryPortraitSelfApi } from "@/api/modules/memoryPortraitSelf";
import { firstContextEvent, firstContextItem, firstContextPortrait } from "./fixtures/firstContextMemory";

vi.mock("@/api/modules/memory", () => ({ memoryApi: { getL1Events: vi.fn() } }));
vi.mock("@/api/modules/memoryPortraitSelf", () => ({ memoryPortraitSelfApi: { get: vi.fn() } }));
import { ChatPage } from "@/pages/Chat";
import { useConversationStore } from "@/stores/conversation-store";
import { normalizeHistoryMessages } from "@/domain/chat/state";
import { messagesApi } from "@/api";
import { centerStorageKey } from "@/runtime/center-storage";

const seedFirstContextConversation = (questionId: string | null = "preferred_name") => {
  useConversationStore.getState().receiveHistory(
    "session-1",
    normalizeHistoryMessages([
      {
        message_id: "first-context-name",
        message_kind: "user_text",
        role: "user",
        content: "明日香",
        timestamp: 1000,
        turn_id: "turn-name",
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
        turn_id: "turn-name",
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
    vi.mocked(chatMemoryChangesApi.read).mockResolvedValueOnce({ status: 'ready', items: [{
      change_id: 'change', event_id: 'event', version: 'v1', state: 'proposed', kind: 'address',
      text: '', value: 'Asuka', assertion_id: 'name', actions: ['confirm', 'edit', 'dismiss'],
    }] });
    render(<ChatPage />);
    const receipt = await screen.findByTestId(questionId ? 'first-context-memory-preview' : 'chat-memory-feedback');
    expect(screen.getByText('好，明日香。').closest('[data-chat-history-row]')).toContainElement(receipt);
    expect(chatMemoryChangesApi.read).toHaveBeenCalledWith({ sessionId: 'session-1', messageId: 'first-context-name' });
    expect(memoryApi.getL1Events).not.toHaveBeenCalled();
    expect(memoryPortraitSelfApi.get).not.toHaveBeenCalled();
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
