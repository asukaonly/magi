import { Textarea } from '@/components/ui/textarea';
import { useEffect, useRef, useState, type Ref } from "react";
import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import {
  AlertCircle,
  ArrowRight,
  BookOpenText,
  ChevronRight,
  Footprints,
  MessageCircleQuestion,
  RefreshCw,
} from "lucide-react";
import { useTranslation } from "react-i18next";
import { cn } from "@/lib/utils";

import type {
  InstallableCatalogMode,
  InstallableItem,
} from "@/api/modules/systemSuggestions";
import { EmptyStateAvailableSources } from "@/components/empty-state/EmptyStateAvailableSources";
import { AppSourceCatalog } from "./AppSourceCatalog";
import { OnboardingScrollPane } from "./OnboardingFrame";
import { useSampleSetup } from "./SampleSetup";
import { Button } from "@/components/ui/button";
import type { PluginInstallDoneInfo } from "@/stores/pluginInstallPanel";
import {
  FIRST_CONTEXT_QUESTION_IDS,
  isFirstContextQuestionId,
  type FirstContextQuestionId,
} from "@/domain/chat/first-context";
import type { MemoryModelStatus } from "./memoryModelStatus";
import HistoryImportFlow, {
  type HistoryImportFlowActionState,
  type HistoryImportFlowHandle,
} from "@/components/history-imports/HistoryImportFlow";
import type { HistoryImportJob } from "@/api/modules/historyImports";
import {
  ONBOARDING_DESCRIPTION_CLASS,
  ONBOARDING_TITLE_CLASS,
  ONBOARDING_FIELD_CLASS,
  ONBOARDING_SECONDARY_ACTION_CLASS,
} from "./onboardingStyles";

export {
  FIRST_CONTEXT_QUESTION_IDS,
  isFirstContextQuestionId,
  type FirstContextQuestionId,
};

export type FirstContextRoute = "choose" | "question" | "history" | "activity";

export function isFirstContextRoute(value: unknown): value is FirstContextRoute {
  return (
    value === "choose" ||
    value === "question" ||
    value === "history" ||
    value === "activity"
  );
}

const KICKER_CLASS = "text-xs font-semibold tracking-[0.08em] text-primary";
const HEADING_CLASS = ONBOARDING_TITLE_CLASS;
const BODY_CLASS = ONBOARDING_DESCRIPTION_CLASS;
const BADGE_CLASS =
  "rounded-full bg-primary/10 px-2.5 py-0.5 text-[11px] font-medium text-primary";

interface RouteOptionCardProps {
  testId: string;
  icon: React.ReactNode;
  title: string;
  body: string;
  meta: string[];
  onSelect: () => void;
}

function RouteOptionCard({
  testId,
  icon,
  title,
  body,
  meta,
  onSelect,
}: RouteOptionCardProps): JSX.Element {
  return (
    <button
      type="button"
      data-testid={testId}
      className="group flex items-center gap-4 rounded-xl bg-card p-5 text-left [@media(max-height:760px)]:py-3 shadow-[inset_0_0_0_1px_hsl(var(--border)/0.62),0_14px_32px_-30px_hsl(var(--shadow-color)/0.28)] transition-[background-color,box-shadow,transform] duration-200 hover:-translate-y-0.5 hover:bg-accent/45 hover:shadow-[inset_0_0_0_1px_hsl(var(--primary)/0.18),0_18px_36px_-30px_hsl(var(--shadow-color)/0.34)] focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 motion-reduce:transform-none motion-reduce:transition-none"
      onClick={onSelect}
    >
      <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-primary/10 text-primary">
        {icon}
      </span>
      <span className="min-w-0 flex-1">
        <span className="block text-[15px] font-semibold leading-6 text-foreground">
          {title}
        </span>
        <span className="mt-1 block text-sm leading-6 text-muted-foreground">
          {body}
        </span>
        <span className="mt-2.5 [@media(max-height:760px)]:mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted-foreground">
          {meta.map((entry, index) => (
            <span key={entry} className="inline-flex items-center gap-2">
              {index > 0 ? (
                <span
                  aria-hidden="true"
                  className="h-0.5 w-0.5 rounded-full bg-current opacity-70"
                />
              ) : null}
              {entry}
            </span>
          ))}
        </span>
      </span>
      <ChevronRight
        className="h-4 w-4 shrink-0 text-muted-foreground/50 transition-all duration-200 group-hover:translate-x-0.5 group-hover:text-primary"
        aria-hidden="true"
      />
    </button>
  );
}

interface FirstContextStepProps {
  memoryModelStatus: MemoryModelStatus;
  embeddingModel: string;
  route: FirstContextRoute;
  questionId: FirstContextQuestionId;
  storyDraft: string;
  storySubmitting?: boolean;
  storyLocked?: boolean;
  storySubmitted?: boolean;
  storyError?: string | null;
  onRouteChange: (route: FirstContextRoute) => void;
  onQuestionChange: () => void;
  onStoryDraftChange: (value: string) => void;
  onStoryContinueWithoutConfirmation: () => void;
  historyImportJobId?: string | null;
  historyImportFlowRef?: Ref<HistoryImportFlowHandle>;
  onHistoryImportUpdate: (job: HistoryImportJob | null) => void;
  onHistoryImportActionStateChange?: (
    state: HistoryImportFlowActionState,
  ) => void;
  installableItems?: InstallableItem[];
  installableCatalogMode?: InstallableCatalogMode | null;
  installableLoading?: boolean;
  installableError?: Error | null;
  onRetryInstallable?: () => void;
  connectedPluginIds?: string[];
  onConnectDone: (pluginId: string, info?: PluginInstallDoneInfo) => void;
}

export function FirstContextStep({
  memoryModelStatus,
  embeddingModel,
  route,
  questionId,
  storyDraft,
  storySubmitting = false,
  storyLocked = false,
  storySubmitted = false,
  storyError = null,
  onRouteChange,
  onQuestionChange,
  onStoryDraftChange,
  onStoryContinueWithoutConfirmation,
  historyImportJobId = null,
  historyImportFlowRef,
  onHistoryImportUpdate,
  onHistoryImportActionStateChange,
  installableItems,
  installableCatalogMode,
  installableLoading,
  installableError,
  onRetryInstallable,
  connectedPluginIds = [],
  onConnectDone,
}: FirstContextStepProps): JSX.Element {
  const { t } = useTranslation("onboarding");
  const [catalogOpen, setCatalogOpen] = useState(false);
  const shouldReduceMotion = useReducedMotion() ?? false;
  const storyTextareaRef = useRef<HTMLTextAreaElement | null>(null);
  const routeHeadingRef = useRef<HTMLHeadingElement | null>(null);
  const previousRouteRef = useRef<FirstContextRoute>(route);
  const afterSample = useSampleSetup()?.seen;
  const selectedOff = memoryModelStatus === "selectedOff";
  const memoryModelMissing = memoryModelStatus === "missing";

  useEffect(() => {
    const previousRoute = previousRouteRef.current;
    previousRouteRef.current = route;
    if (previousRoute === route) {
      return;
    }
    window.requestAnimationFrame(() => {
      if (route === "question") {
        storyTextareaRef.current?.focus();
        return;
      }
      routeHeadingRef.current?.focus();
    });
  }, [route]);

  const renderRouteChooser = () => (
    <div className="space-y-6 [@media(max-height:760px)]:space-y-3" data-testid="first-context-route-chooser">
      <div>
        <h1 ref={routeHeadingRef} tabIndex={-1} className={HEADING_CLASS}>
          {t(afterSample ? "firstContext.afterSampleTitle" : "firstContext.title")}
        </h1>
        <p className={BODY_CLASS}>
          {t(afterSample ? "firstContext.afterSampleBody" : "firstContext.body")}
        </p>
      </div>

      <div className="grid w-full grid-cols-1 gap-4 [@media(max-height:760px)]:gap-2.5">
        <RouteOptionCard
          testId="first-context-route-question"
          icon={<MessageCircleQuestion className="h-5 w-5" aria-hidden="true" />}
          title={t("firstContext.routes.question.title")}
          body={t("firstContext.routes.question.body")}
          meta={[
            t("firstContext.routes.optional"),
            t("firstContext.routes.question.meta"),
          ]}
          onSelect={() => onRouteChange("question")}
        />
        <RouteOptionCard
          testId="first-context-route-history"
          icon={<BookOpenText className="h-5 w-5" aria-hidden="true" />}
          title={t("firstContext.routes.history.title")}
          body={t("firstContext.routes.history.body")}
          meta={[
            t("firstContext.routes.optional"),
            t("firstContext.routes.history.meta"),
          ]}
          onSelect={() => onRouteChange("history")}
        />
        <RouteOptionCard
          testId="first-context-route-activity"
          icon={<Footprints className="h-5 w-5" aria-hidden="true" />}
          title={t("firstContext.routes.activity.title")}
          body={t("firstContext.routes.activity.body")}
          meta={[
            t("firstContext.routes.optional"),
            t("firstContext.routes.activity.meta"),
          ]}
          onSelect={() => onRouteChange("activity")}
        />
      </div>

      <p className="text-xs leading-5 text-muted-foreground">
        {t("firstContext.routes.note")}
      </p>
    </div>
  );

  const renderHistoryRoute = () => (
    <div className="space-y-5" data-testid="first-context-history-route">
      <div>
        <h1 ref={routeHeadingRef} tabIndex={-1} className={HEADING_CLASS}>
          {t("firstContext.history.title")}
        </h1>
        <div className="mt-3 flex items-center gap-3">
          <p className={KICKER_CLASS}>{t("firstContext.history.kicker")}</p>
          <span className={BADGE_CLASS}>{t("firstContext.history.badge")}</span>
        </div>
        <p className={BODY_CLASS}>{t("firstContext.history.body")}</p>
      </div>
      <HistoryImportFlow
        anticipateRecall
        ref={historyImportFlowRef}
        initialJobId={historyImportJobId}
        onJobUpdate={onHistoryImportUpdate}
        confirmationPlacement="footer"
        onActionStateChange={onHistoryImportActionStateChange}
      />
    </div>
  );

  const renderQuestionRoute = () => {
    const descriptionId = "first-context-story-description";
    const questionDescriptionId = "first-context-story-question";
    const errorId = storyError ? "first-context-story-error" : undefined;
    const describedBy = [descriptionId, questionDescriptionId, errorId]
      .filter(Boolean)
      .join(" ");
    return (
      <div className="space-y-6" data-testid="first-context-question-route">
        <div>
          <h1 ref={routeHeadingRef} tabIndex={-1} className={HEADING_CLASS}>
            {t("firstContext.story.title")}
          </h1>
          <div className="mt-3 flex items-center gap-3">
            <p className={KICKER_CLASS}>{t("firstContext.story.kicker")}</p>
            <span className={BADGE_CLASS}>{t("firstContext.story.badge")}</span>
          </div>
          <p id={descriptionId} className={BODY_CLASS}>
            {t("firstContext.story.body")}
          </p>
        </div>

        <div className="rounded-2xl bg-muted/45 p-5 shadow-[inset_0_0_0_1px_hsl(var(--border)/0.48)] sm:p-6">
          <div className="flex items-start justify-between gap-4">
            <div className="min-w-0">
              <p
                id={questionDescriptionId}
                className="text-[15px] font-semibold leading-6 text-foreground"
                aria-live="polite"
                data-testid={`first-context-question-${questionId}`}
              >
                {t(`firstContext.story.questions.${questionId}`)}
              </p>
              <p className="mt-1.5 text-xs leading-5 text-muted-foreground">
                {t("firstContext.story.inputHint")}
              </p>
            </div>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              className="h-8 shrink-0 rounded-full px-3 text-xs font-medium text-muted-foreground hover:text-foreground"
              onClick={onQuestionChange}
              disabled={storySubmitting || storyLocked}
            >
              <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
              {t("firstContext.story.changeQuestion")}
            </Button>
          </div>

          <label htmlFor="first-context-story" className="sr-only">
            {t("firstContext.story.inputLabel")}
          </label>
          <Textarea
            ref={storyTextareaRef}
            id="first-context-story"
            data-testid="first-context-story-input"
            rows={2}
            value={storyDraft}
            onChange={(event) => onStoryDraftChange(event.target.value)}
            placeholder={t(`firstContext.story.placeholders.${questionId}`)}
            disabled={storySubmitting || storyLocked}
            aria-invalid={Boolean(storyError)}
            aria-describedby={describedBy || undefined}
            className={cn(
              ONBOARDING_FIELD_CLASS,
              "mt-4 field-sizing-content max-h-48 resize-y px-4 py-3 leading-6 disabled:opacity-60",
              questionId === "preferred_name" ? "min-h-18" : "min-h-24",
            )}
          />
          {storyError ? (
            <p
              id="first-context-story-error"
              role="alert"
              className="mt-2 flex items-start gap-2 text-sm leading-5 text-destructive"
            >
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{storyError}</span>
            </p>
          ) : (
            <p className="mt-2 text-right text-xs text-muted-foreground">
              {t("firstContext.story.shortHint")}
            </p>
          )}
        </div>

        <p className="text-sm leading-6 text-muted-foreground">
          {t("firstContext.story.contextNote")}
        </p>

        {storyLocked && !storySubmitted && storyError ? (
          <div className="flex justify-end">
            <Button
              type="button"
              variant="ghost"
              size="lg"
              data-testid="first-context-story-continue-without-confirmation"
              className={`${ONBOARDING_SECONDARY_ACTION_CLASS} min-h-11 shrink-0`}
              onClick={onStoryContinueWithoutConfirmation}
              disabled={storySubmitting}
            >
              {t("firstContext.story.continueWithoutConfirmation")}
            </Button>
          </div>
        ) : null}
      </div>
    );
  };

  const activityHeading = (
    <div className="space-y-4">
      <div>
        <h1 ref={routeHeadingRef} tabIndex={-1} className={HEADING_CLASS}>
          {t("firstContext.activity.title")}
        </h1>
        <p className={BODY_CLASS}>{t("firstContext.activity.body")}</p>
      </div>

      {memoryModelMissing || selectedOff ? (
        <div
          data-testid="first-context-memory-warning"
          className="flex items-start gap-3 rounded-lg border border-amber-200 bg-amber-50/80 px-3.5 py-3 text-sm text-amber-900 dark:border-amber-900/50 dark:bg-amber-950/30 dark:text-amber-200"
        >
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-amber-600 dark:text-amber-400" />
          <span className="space-y-1">
            <span className="block font-medium">
              {t(selectedOff ? "llmSetup.semanticSearchOff" : "firstContext.memoryWarningTitle")}
            </span>
            <span className="block text-xs leading-5 opacity-80">
              {t(selectedOff ? "llmSetup.selectedEmbeddingOff" : "firstContext.memoryWarningBody", { model: embeddingModel })}
            </span>
          </span>
        </div>
      ) : null}
    </div>
  );

  const hideDeadBrowseAll =
    installableCatalogMode === "installed_only" &&
    (installableItems?.length ?? 0) === 0 &&
    connectedPluginIds.length === 0;

  const renderActivityRoute = () => (
    <div className="flex min-h-0 flex-1 flex-col" data-testid="first-context-activity-route">
      {catalogOpen ? <AppSourceCatalog
        heading={activityHeading}
        connectedPluginIds={connectedPluginIds}
        onBack={() => setCatalogOpen(false)}
        onConnectDone={onConnectDone}
      /> : <OnboardingScrollPane header={activityHeading}>
        <EmptyStateAvailableSources
          variant="first_context"
          showBrowseAll={false}
          panelContext="first_context"
          connectedPluginIds={connectedPluginIds}
          installableItems={installableItems}
          installableCatalogMode={installableCatalogMode}
          installableLoading={installableLoading}
          installableError={installableError}
          onRetryInstallable={onRetryInstallable}
          onConnectDone={onConnectDone}
          onSwitchToQuestion={() => onRouteChange("question")}
          onSwitchToHistory={() => onRouteChange("history")}
        />
        {!hideDeadBrowseAll ? (
          <Button variant="ghost" className="-ml-3 mt-5 gap-2 text-muted-foreground hover:text-foreground" onClick={() => setCatalogOpen(true)}>
            {t("firstContext.catalog.browse")}
            <ArrowRight className="h-4 w-4" aria-hidden="true" />
          </Button>
        ) : null}
      </OnboardingScrollPane>}
    </div>
  );

  return (
    <div className={`flex h-full min-h-0 flex-col ${route === "activity" ? "overflow-hidden" : "overflow-y-auto"}`}>
      <AnimatePresence initial={false} mode="popLayout">
        <motion.div
          key={route}
          initial={shouldReduceMotion ? false : { opacity: 0, y: 10 }}
          animate={{ opacity: 1, y: 0 }}
          exit={shouldReduceMotion ? undefined : { opacity: 0, y: -6 }}
          transition={{
            duration: shouldReduceMotion ? 0 : 0.24,
            ease: [0.22, 1, 0.36, 1],
          }}
          data-testid="first-context-route-content"
          className={`mt-0 flex w-full min-w-0 flex-col ${route === "activity" ? "min-h-0 flex-1" : "mb-auto pb-2"}`}
        >
          {route === "choose"
            ? renderRouteChooser()
            : route === "question"
              ? renderQuestionRoute()
              : route === "history"
                ? renderHistoryRoute()
                : renderActivityRoute()}
        </motion.div>
      </AnimatePresence>
    </div>
  );
}

export default FirstContextStep;
