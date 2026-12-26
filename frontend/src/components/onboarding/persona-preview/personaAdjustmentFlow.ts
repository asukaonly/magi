import { createStableId, type CustomPersonaDraft } from "@/components/personality/authoring/personaCreationModel";
import { adjustmentSample } from "@/components/personality/authoring/adjustmentSample";
import { isReadyPersonaConfig } from "@/utils/personaValidation";
import type { ChatPreviewRequest } from "../../../api/modules/chatPreview";
import type { CommunicationLanguage, LanguageCode, LLMConfig } from "../../../api/modules/config";
import { personasApi } from "../../../api/modules/personas";
import {
  buildPreviewHistory,
  type TranscriptMap,
} from "./personaPreviewModel";
import type { PersonaDraftRegistry } from "./usePersonaDraftRegistry";

interface RunPersonaAdjustmentOptions {
  instruction: string;
  customDraft: CustomPersonaDraft;
  seedSlug: string;
  llmConfig?: LLMConfig;
  locale: LanguageCode;
  communicationLanguage: CommunicationLanguage;
  registry: PersonaDraftRegistry;
  getTranscripts: () => TranscriptMap;
  updateTranscripts: (
    update: (current: TranscriptMap) => TranscriptMap,
  ) => void;
  deliverReply: (
    seedSlug: string,
    streamGroupId: string,
    request: ChatPreviewRequest,
  ) => Promise<void>;
  onInstructionConsumed: () => void;
  isActive: () => boolean;
}

export async function runPersonaAdjustment({
  instruction,
  customDraft,
  seedSlug,
  llmConfig,
  locale,
  communicationLanguage,
  registry,
  getTranscripts,
  updateTranscripts,
  deliverReply,
  onInstructionConsumed,
  isActive,
}: RunPersonaAdjustmentOptions): Promise<void> {
  const currentTurns = getTranscripts()[seedSlug] ?? [];
  let lastUserIndex = currentTurns.length - 1;
  while (lastUserIndex >= 0 && currentTurns[lastUserIndex].role !== "user") lastUserIndex -= 1;
  const lastUser = currentTurns[lastUserIndex];
  const history = buildPreviewHistory(currentTurns.slice(0, lastUserIndex));
  const reply = lastUser?.reactionEmoji ?? buildPreviewHistory(currentTurns.slice(lastUserIndex + 1))
    .map(turn => turn.content).join("\n");
  const response = await personasApi.adjust({
    current_config: customDraft.config,
    instruction,
    target: lastUser ? { sample: adjustmentSample(history, lastUser.content, reply) } : undefined,
    scope: "auto",
    target_language: (customDraft.authoringLocale ?? locale) === "zh" ? "Chinese" : "English",
    intent: customDraft.intent,
    llm_override: llmConfig,
  });
  if (!isActive()) return;
  if (!response.success || !isReadyPersonaConfig(response.data)) {
    throw new Error("Persona adjustment returned no config");
  }
  registry.upsert({
    ...customDraft,
    name: response.data.name || customDraft.name,
    description: response.data.description || customDraft.description,
    config: response.data,
    revision: (customDraft.revision || 1) + 1,
  });
  onInstructionConsumed();

  if (lastUserIndex < 0) return;
  const streamGroupId = createStableId();
  updateTranscripts((current) => {
    const list = current[seedSlug] ?? [];
    return {
      ...current,
      [seedSlug]: [
        ...list.map((turn, index) => {
          if (index === lastUserIndex) return { ...turn, reactionEmoji: undefined };
          return index > lastUserIndex && turn.role === "assistant"
            ? { ...turn, superseded: true }
            : turn;
        }),
        {
          id: createStableId(),
          kind: "revision-divider",
          role: "assistant",
          content: "",
        },
        {
          id: createStableId(),
          role: "assistant",
          content: "",
          streamGroupId,
        },
      ],
    };
  });

  await deliverReply(seedSlug, streamGroupId, {
    persona_override: response.data,
    history,
    message: { role: "user", content: lastUser.content },
    llm_override: llmConfig,
    locale,
    communication_language: communicationLanguage,
  });
}
