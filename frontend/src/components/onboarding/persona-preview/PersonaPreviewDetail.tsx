import { PersonaReferenceSummary } from "@/components/personality/authoring/PersonaReferenceSummary";
import { isFreeform } from "@/components/personality/authoring/freeform";
import type { CustomPersonaDraft } from "@/components/personality/authoring/personaCreationModel";
import { Input } from '@/components/ui/input';
import { useRef, type RefObject } from "react";
import { shouldSubmitOnEnter } from '@/utils/keyboard';
import { Loader2, PencilLine } from "lucide-react";
import { useTranslation } from "react-i18next";
import { cn } from "@/lib/utils";
import type { LanguageCode } from "@/api/modules/config";
import type { PersonalityConfig } from "../../../api/modules/personas";
import { PersonaPreviewStarterChips } from "../PersonaPreviewStarterChips";
import { PersonaProfilePanel } from "../PersonaProfilePanel";
import {
  type PresetProfileState,
  type RailItem,
} from "./personaPreviewModel";
import type { PersonaPreviewConversationController } from "./usePersonaPreviewConversation";
import { TypingDots } from "./PersonaPreviewPrimitives";

interface PersonaPreviewDetailProps {
  locale: LanguageCode;
  item?: RailItem;
  mode: "chat" | "profile";
  profileConfig?: PersonalityConfig;
  profileState?: PresetProfileState;
  shouldReduceMotion: boolean;
  transcriptScrollRef: RefObject<HTMLDivElement>;
  conversation: PersonaPreviewConversationController;
  onRetryProfile: () => void;
  onResumeDraft?: () => void;
  onEdit: (
    draft: CustomPersonaDraft,
    forceResearchRefresh?: boolean,
  ) => void;
}

export function PersonaPreviewDetail({
  locale,
  item,
  mode,
  profileConfig,
  profileState,
  shouldReduceMotion,
  transcriptScrollRef,
  conversation,
  onRetryProfile,
  onEdit,
  onResumeDraft,
}: PersonaPreviewDetailProps): JSX.Element {
  const { t } = useTranslation("onboarding");
  const customDraft = item?.customDraft;
  const freeform = customDraft && isFreeform(customDraft.config);
  const composing = useRef(false);
  const composingAdjustment = useRef(false);
  const {
    activeTranscript,
    draft,
    busy,
    adjustmentDraft,
    adjusting,
    adjustmentError,
    showContinuationHint,
    setDraft,
    setAdjustmentDraft,
    send,
    adjustActivePersona,
  } = conversation;

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-3">
      {customDraft && onResumeDraft && (
        <button type="button" className="self-start text-sm text-primary hover:underline" onClick={onResumeDraft}>
          {t("personaPreview.resumeDraft")}
        </button>
      )}
      {customDraft && !onResumeDraft && freeform && (
        <button type="button" onClick={() => onEdit(customDraft)} disabled={busy}
          className="flex items-center gap-1.5 self-start text-sm text-primary hover:underline disabled:opacity-50">
          <PencilLine className="size-4" aria-hidden="true" />
          {t("personaPreview.freeform.edit")}
        </button>
      )}
      {customDraft && !freeform && (!onResumeDraft || customDraft.intent?.reference) && (
        <fieldset disabled={Boolean(onResumeDraft)} className="min-w-0">
          <PersonaReferenceSummary draft={customDraft} onEdit={(refresh) => onEdit(customDraft, refresh)} />
        </fieldset>
      )}

      {mode === "profile" ? (
        profileConfig ? (
          <PersonaProfilePanel
            key={item?.slug}
            config={profileConfig}
          />
        ) : profileState?.status === "error" ? (
          <div
            data-testid="persona-profile-error"
            role="alert"
            className="flex flex-1 flex-col items-center justify-center rounded-lg border border-border/55 bg-background px-6 text-center"
          >
            <p className="text-sm text-muted-foreground">
              {t("personaPreview.profileLoadFailed", {
                name: item?.name || "",
              })}
            </p>
            <button
              type="button"
              className="mt-3 rounded-md border border-border px-3 py-2 text-sm font-medium text-foreground transition-colors hover:bg-muted"
              onClick={onRetryProfile}
            >
              {t("personaPreview.profileRetry")}
            </button>
          </div>
        ) : (
          <div
            data-testid="persona-profile-loading"
            role="status"
            className="flex flex-1 flex-col items-center justify-center rounded-lg border border-border/55 bg-background px-6 text-center"
          >
            <Loader2
              className={cn(
                "h-5 w-5 text-primary",
                !shouldReduceMotion && "animate-spin",
              )}
              aria-hidden="true"
            />
            <p className="mt-3 text-sm text-muted-foreground">
              {t("personaPreview.profileLoading", {
                name: item?.name || "",
              })}
            </p>
          </div>
        )
      ) : (
        <>
          <div
            ref={transcriptScrollRef}
            className="flex-1 overflow-y-auto rounded-xl bg-muted/40 p-4"
          >
            {activeTranscript.length === 0 ? (
              <div className="flex h-full items-center justify-center">
                <p className="max-w-sm text-center text-sm leading-6 text-muted-foreground">
                  {t("personaPreview.emptyHint")}
                </p>
              </div>
            ) : null}
            {activeTranscript.map((turn, index) =>
              turn.kind === "revision-divider" ? (
                <div
                  key={turn.id || `divider-${index}`}
                  data-testid="persona-adjustment-divider"
                  className="my-4 flex items-center gap-3 text-xs text-muted-foreground"
                >
                  <span className="h-px flex-1 bg-border" />
                  <span>
                    {t("personaPreview.adjustment.reanswered")}
                  </span>
                  <span className="h-px flex-1 bg-border" />
                </div>
              ) : (
                <div
                  key={turn.id || index}
                  className={`flex ${turn.reactionEmoji ? "mb-6" : "mb-2"} ${
                    turn.role === "user"
                      ? "justify-end"
                      : "justify-start"
                  }`}
                >
                  <span
                    data-testid={
                      turn.role === "assistant"
                        ? "persona-preview-assistant-bubble"
                        : "persona-preview-user-bubble"
                    }
                    className={`relative inline-block max-w-[80%] whitespace-pre-wrap border border-border/55 bg-card px-4 py-2.5 text-sm text-foreground shadow-xs ${
                      turn.role === "user"
                        ? "rounded-xl rounded-tr-sm"
                        : "rounded-xl rounded-tl-sm"
                    } ${turn.superseded ? "opacity-55" : ""}`}
                  >
                    {turn.role === "assistant" &&
                    turn.content === "" ? (
                      <TypingDots
                        shouldReduceMotion={shouldReduceMotion}
                        label={t("personaPreview.waiting")}
                      />
                    ) : (
                      turn.content
                    )}
                    {turn.reactionEmoji && (
                      <span
                        data-testid="persona-preview-reaction"
                        className="absolute -bottom-4 right-1 rounded-full border border-border/55 bg-card px-1.5 py-0.5 text-sm leading-4 shadow-xs"
                      >
                        {turn.reactionEmoji}
                      </span>
                    )}
                  </span>
                </div>
              ),
            )}
          </div>

          <PersonaPreviewStarterChips locale={locale} onPick={setDraft} />

          {customDraft && !freeform ? (
            <div
              data-testid="persona-adjustment-panel"
              className="rounded-lg border border-border/55 bg-muted/20 p-3"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <div className="text-sm font-medium text-foreground">
                    {t("personaPreview.adjustment.title")}
                  </div>
                  <div className="text-xs text-muted-foreground">
                    {t("personaPreview.adjustment.hint")}
                  </div>
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {(
                    [
                      "shorter",
                      "lessPerformative",
                      "moreNatural",
                    ] as const
                  ).map((key) => (
                    <button
                      key={key}
                      type="button"
                      disabled={adjusting}
                      onClick={() =>
                        setAdjustmentDraft(
                          t(
                            `personaPreview.adjustment.quick.${key}`,
                          ),
                        )
                      }
                      className="rounded-full border border-border px-2.5 py-1 text-xs text-muted-foreground transition-colors hover:bg-muted disabled:opacity-50"
                    >
                      {t(
                        `personaPreview.adjustment.quick.${key}`,
                      )}
                    </button>
                  ))}
                </div>
              </div>
              <div className="mt-2 flex items-center gap-2">
                <Input
                  aria-label={t("personaPreview.adjustment.placeholder")}
                  data-testid="persona-adjustment-input"
                  onCompositionStart={() => { composingAdjustment.current = true; }}
                  onCompositionEnd={() => { composingAdjustment.current = false; }}
                  value={adjustmentDraft}
                  disabled={adjusting}
                  onChange={(event) =>
                    setAdjustmentDraft(event.target.value)
                  }
                  onKeyDown={(event) => {
                    if (shouldSubmitOnEnter(event, composingAdjustment.current)) {
                      event.preventDefault();
                      void adjustActivePersona();
                    }
                  }}
                  placeholder={t(
                    "personaPreview.adjustment.placeholder",
                  )}
                  className="flex-1 text-foreground"
                />
                <button
                  type="button"
                  data-testid="persona-adjustment-submit"
                  disabled={
                    !adjustmentDraft.trim() || adjusting || busy
                  }
                  onClick={() => void adjustActivePersona()}
                  className="rounded-md border border-primary/40 px-3 py-2 text-sm font-medium text-primary transition-colors hover:bg-primary/10 disabled:opacity-50"
                >
                  {adjusting
                    ? t("personaPreview.adjustment.adjusting")
                    : t("personaPreview.adjustment.submit")}
                </button>
              </div>
              {adjustmentError ? (
                <p
                  className="mt-2 text-xs text-destructive"
                  role="alert"
                >
                  {adjustmentError}
                </p>
              ) : null}
            </div>
          ) : null}

          <div className="flex items-center gap-2">
            <Input
              type="text"
              value={draft}
              onCompositionStart={() => { composing.current = true; }}
              onCompositionEnd={() => { composing.current = false; }}
              onChange={(event) => setDraft(event.target.value)}
              placeholder={t(
                "personaPreview.composerPlaceholder",
              )}
              disabled={adjusting}
              className="flex-1 text-foreground"
              onKeyDown={(event) => {
                if (shouldSubmitOnEnter(event, composing.current)) {
                  event.preventDefault();
                  void send();
                }
              }}
            />
            <button
              type="button"
              onClick={() => void send()}
              disabled={
                !draft.trim() || busy || adjusting
              }
              className="rounded-md bg-primary px-4 py-2 text-sm font-medium text-primary-foreground transition hover:bg-primary/90 disabled:opacity-50"
            >
              {t("personaPreview.send")}
            </button>
          </div>

          {showContinuationHint ? (
            <p
              data-testid="persona-preview-continuation-hint"
              className="text-xs text-muted-foreground"
            >
              {t("personaPreview.continuationHint", {
                name: item?.name || "",
              })}
            </p>
          ) : null}
        </>
      )}
    </div>
  );
}
