import { AlertCircle, CheckCircle2, Loader2, RotateCcw } from "lucide-react";
import { useTranslation } from "react-i18next";

import type { HistoryImportJob } from "@/api/modules/historyImports";
import { Button } from "@/components/ui/button";
import {
  canRetryHistoryImport,
  historyImportProgress,
  historyImportStages,
} from "./historyImportProgress";
import type { HistoryImportSessionModel } from "./useHistoryImportSession";
import type { HistoryImportFlowProps } from "./historyImportSessionTypes";

type JobStatusProps = HistoryImportSessionModel["status"] & {
  job: HistoryImportJob;
  translatedError: string | null;
  confirmationPlacement: HistoryImportFlowProps["confirmationPlacement"];
};

export function ImportJobStatus({
  statusHeadingRef, action, selectionBusy, chooseAgain, resumeImport,
  progressPollingFailed, refreshProgress, progressRefreshBusy, job, translatedError,
  confirmationPlacement,
}: JobStatusProps): JSX.Element {
  const { t } = useTranslation("onboarding");
  const progressRecovery = progressPollingFailed ? (
    <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-border/60 bg-muted/20 px-4 py-3">
      <p role="status" className="text-xs leading-5 text-muted-foreground">
        {t("firstContext.history.ready.progressUnavailable")}
      </p>
      <Button
        type="button"
        size="sm"
        variant="ghost"
        onClick={refreshProgress}
        disabled={progressRefreshBusy}
      >
        {progressRefreshBusy ? (
          <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
        ) : (
          <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
        )}
        {t("firstContext.history.ready.refreshProgress")}
      </Button>
    </div>
  ) : null;

  if (["ready", "running"].includes(job.status) && !job.quick_ready) {
    return (
      <div
        role="status"
        aria-live="polite"
        className="flex min-h-48 flex-col items-center justify-center gap-3 rounded-2xl border border-border/60 bg-card px-6 text-center"
        data-testid="history-import-preparing"
      >
        <Loader2 className="h-5 w-5 animate-spin text-primary" aria-hidden="true" />
        <h4
          ref={statusHeadingRef}
          tabIndex={-1}
          className="text-sm font-semibold text-foreground outline-hidden"
        >
          {t("firstContext.history.preparing.title")}
        </h4>
        <p className="max-w-lg text-xs leading-5 text-muted-foreground">
          {t("firstContext.history.preparing.body")}
        </p>
        {progressRecovery}
      </div>
    );
  }

  if (job.status === "failed" && !job.quick_ready) {
    const jobErrorCode = job.error_code ?? "unknown";
    const jobErrorMessage = t(`firstContext.history.errors.${jobErrorCode}`, {
      defaultValue: t("firstContext.history.errors.unknown"),
    });
    return (
      <div className="space-y-5" data-testid="history-import-failed">
        <div
          role="alert"
          className="rounded-2xl border border-destructive/25 bg-destructive/4.5 p-5 sm:p-6"
        >
          <div className="flex items-start gap-3">
            <AlertCircle
              className="mt-0.5 h-5 w-5 shrink-0 text-destructive"
              aria-hidden="true"
            />
            <div className="min-w-0 flex-1">
              <h4
                ref={statusHeadingRef}
                tabIndex={-1}
                className="text-[15px] font-semibold text-foreground outline-hidden"
              >
                {t("firstContext.history.failed.title")}
              </h4>
              <p className="mt-1 text-sm leading-6 text-foreground/85">
                {jobErrorMessage}
              </p>
              <p className="mt-3 text-xs text-muted-foreground">
                {t("firstContext.history.failed.errorCode", {
                  code: jobErrorCode,
                })}
              </p>
            </div>
          </div>
        </div>
        {translatedError ? (
          <p role="alert" className="text-sm text-destructive">
            {translatedError}
          </p>
        ) : null}
        <div className="flex flex-wrap items-center justify-between gap-3">
          <Button
            type="button"
            variant="ghost"
            onClick={() => void chooseAgain()}
            disabled={action !== null || selectionBusy !== null}
          >
            {action === "delete" ? (
              <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
            ) : (
              <RotateCcw className="h-4 w-4" aria-hidden="true" />
            )}
            {t("firstContext.history.preview.chooseAgain")}
          </Button>
          {confirmationPlacement === "inline" ? (
            <Button
              type="button"
              onClick={() => void resumeImport()}
              disabled={action !== null || selectionBusy !== null}
            >
              {action === "resume" ? (
                <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
              ) : (
                <RotateCcw className="h-4 w-4" aria-hidden="true" />
              )}
              {t("firstContext.history.failed.retry")}
            </Button>
          ) : null}
        </div>
      </div>
    );
  }
  const readyProgress = historyImportProgress(job);
  const stages = historyImportStages(job);
  const complete = job.status === "completed" && readyProgress.fullyTransferred;
  const partial = job.status === "completed" && !readyProgress.fullyTransferred;
  const failed = job.status === "failed";
  const retryable = canRetryHistoryImport(job);
  return (
    <div className="space-y-5" data-testid="history-import-ready">
      <div className="rounded-2xl border border-primary/15 bg-primary/4.5 p-5 sm:p-6">
        <div className="flex items-start gap-3">
          <CheckCircle2 className="mt-0.5 h-5 w-5 shrink-0 text-primary" aria-hidden="true" />
          <div className="min-w-0 flex-1">
            <h4
              ref={statusHeadingRef}
              tabIndex={-1}
              className="text-[15px] font-semibold text-foreground outline-hidden"
            >
              {t(complete ? "firstContext.history.ready.completedTitle" : "firstContext.history.ready.title")}
            </h4>
            <p className="mt-1 text-sm leading-6 text-muted-foreground">
              {complete
                ? t(job.detected_kind === "chat"
                    ? "firstContext.history.ready.completedChat"
                    : "firstContext.history.ready.completed")
                : partial
                  ? t("firstContext.history.ready.partial")
                : failed
                  ? t("firstContext.history.ready.failed")
                  : t("firstContext.history.ready.background")}
            </p>
            <div
              aria-live="polite"
              className="mt-4 space-y-2 rounded-xl border border-primary/10 bg-background/55 px-3.5 py-3 text-xs text-muted-foreground"
            >
              <div className="flex items-center gap-2">
                {stages.source === "saved" ? (
                  <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-primary" aria-hidden="true" />
                ) : stages.source === "paused" ? (
                  <AlertCircle className="h-3.5 w-3.5 shrink-0 text-destructive" aria-hidden="true" />
                ) : (
                  <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-primary" aria-hidden="true" />
                )}
                <span>
                  {t(`firstContext.history.ready.stages.source.${stages.source}`, {
                    saved: readyProgress.savedCount,
                    total: readyProgress.totalCount,
                  })}
                </span>
              </div>
              <div className="flex items-center gap-2">
                {stages.memoryHandoff === "sent" || stages.memoryHandoff === "none" ? (
                  <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-primary" aria-hidden="true" />
                ) : stages.memoryHandoff === "sending" ? (
                  <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-primary" aria-hidden="true" />
                ) : stages.memoryHandoff === "paused" ? (
                  <AlertCircle className="h-3.5 w-3.5 shrink-0 text-destructive" aria-hidden="true" />
                ) : (
                  <span className="h-2 w-2 shrink-0 rounded-full border border-current opacity-45" aria-hidden="true" />
                )}
                <span>
                  {t(`firstContext.history.ready.stages.memoryHandoff.${stages.memoryHandoff}`, {
                    queued: readyProgress.queuedCount,
                    total: readyProgress.projectionTargetCount,
                  })}
                </span>
              </div>
            </div>
          </div>
        </div>
      </div>
      {retryable ? (
        <Button
          type="button"
          variant="outline"
          onClick={() => void resumeImport()}
          disabled={action !== null}
        >
          {action === "resume" ? (
            <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
          ) : (
            <RotateCcw className="h-4 w-4" aria-hidden="true" />
          )}
          {t("firstContext.history.ready.retry")}
        </Button>
      ) : null}
      {progressRecovery}
      {translatedError ? (
        <p role="alert" className="text-sm text-destructive">
          {translatedError}
        </p>
      ) : null}
      <p className="text-xs leading-5 text-muted-foreground">
        {t("firstContext.history.ready.note")}
      </p>
    </div>
  );
}
