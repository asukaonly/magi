import type { PreviewTurn } from "../../../api/modules/chatPreview";
import type { PersonalityConfig, SeedPreview } from "@/api/modules/personas";
import type { CustomPersonaDraft } from "@/components/personality/authoring/personaCreationModel";

export const PREVIEW_GUIDANCE_USER_TURN_COUNT = 5;
export const PREVIEW_HISTORY_TURN_LIMIT = 20;
export const PREVIEW_SEGMENT_SENTINEL = "‖";

export interface PreviewDisplayTurn extends PreviewTurn {
  id?: string;
  kind?: "message" | "revision-divider" | "error";
  reactionEmoji?: string;
  superseded?: boolean;
  streamGroupId?: string;
}

export type TranscriptMap = Record<string, PreviewDisplayTurn[]>;

export interface RailItem {
  slug: string;
  name: string;
  description: string;
  avatar?: string;
  isCustom: boolean;
  config?: PersonalityConfig;
  customDraft?: CustomPersonaDraft;
}

export interface PresetProfileState {
  status: "loading" | "success" | "error";
  config?: PersonalityConfig;
}

export function buildPreviewHistory(
  turns: PreviewDisplayTurn[],
): PreviewTurn[] {
  const history = turns.reduce<PreviewTurn[]>((collapsed, turn) => {
    if (turn.kind === "revision-divider" || turn.kind === "error" || turn.superseded || !turn.content.trim()) {
      return collapsed;
    }
    const previous = collapsed[collapsed.length - 1];
    if (turn.role === "assistant" && previous?.role === "assistant") {
      collapsed[collapsed.length - 1] = {
        role: "assistant",
        content: `${previous.content}\n${turn.content}`,
      };
      return collapsed;
    }
    collapsed.push({ role: turn.role, content: turn.content });
    return collapsed;
  }, []);
  return history.slice(-PREVIEW_HISTORY_TURN_LIMIT);
}

export function splitPreviewReply(content: string): string[] {
  return content
    .split(PREVIEW_SEGMENT_SENTINEL)
    .map((segment) => segment.trim())
    .filter(Boolean);
}

export function buildRailItems(
  previews: SeedPreview[],
  customDrafts: CustomPersonaDraft[],
): RailItem[] {
  return [
    ...[...previews]
      .sort((left, right) => left.order - right.order)
      .map((preview) => ({
        slug: preview.seed_slug,
        name: preview.name,
        description: preview.description,
        avatar: preview.avatar,
        isCustom: false,
      })),
    ...customDrafts.map((draft) => ({
      slug: draft.slug,
      name: draft.name,
      description: draft.description,
      avatar: "",
      isCustom: true,
      config: draft.config,
      customDraft: draft,
    })),
  ];
}
