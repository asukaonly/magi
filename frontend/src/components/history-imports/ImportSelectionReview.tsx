import { ImportSourcePreviewSheet } from "./ImportSourcePreviewSheet";
import { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Eye,
  FileText,
  FolderOpen,
  Loader2,
  Plus,
  Trash2,
  UserRound,
} from "lucide-react";
import { useTranslation } from "react-i18next";

import type { HistoryImportJob } from "@/api/modules/historyImports";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import type { HistoryImportSessionModel } from "./useHistoryImportSession";
import type { HistoryImportFlowProps } from "./historyImportSessionTypes";

const SOURCE_PAGE_SIZE = 50;
type SelectionReviewProps = HistoryImportSessionModel["review"] & {
  job: HistoryImportJob;
  translatedError: string | null;
  confirmationPlacement: HistoryImportFlowProps["confirmationPlacement"];
};

export function ImportSelectionReview({
  statusHeadingRef, isConversationImport, includedSources, selectionBusy, action,
  selectAllSources, invertSourceSelection, toggleSource, selfParticipantIds,
  setSelfParticipantIds, appendNotice, canConfirmSelection, chooseAgain, confirmImport,
  sourcePreview,
  appendMarkdownSelection, job, translatedError, confirmationPlacement,
}: SelectionReviewProps): JSX.Element {
  const { t, i18n } = useTranslation("onboarding");
  const dayFormatter = useMemo(
    () =>
      new Intl.DateTimeFormat(i18n.resolvedLanguage ?? i18n.language, {
        year: "numeric",
        month: "short",
        day: "numeric",
      }),
    [i18n.language, i18n.resolvedLanguage],
  );
  const sourceDateRange = (
    firstEventAt: number,
    lastEventAt: number,
    confidence: string,
  ): string => {
    if (confidence === "unknown") {
      return t("firstContext.history.preview.missingTime");
    }
    if (confidence === "inferred") {
      return t("firstContext.history.preview.approximateTime");
    }
    if (confidence === "file_mtime") {
      return t("firstContext.history.preview.approximateFileTime");
    }
    if (["file_order", "file_mtime", "mixed", "source_order"].includes(confidence)) {
      return t("firstContext.history.preview.approximateOrder");
    }
    const first = dayFormatter.format(new Date(firstEventAt * 1000));
    const last = dayFormatter.format(new Date(lastEventAt * 1000));
    return first === last
      ? first
      : t("firstContext.history.preview.dateRange", { first, last });
  };
  const [sourcePage, setSourcePage] = useState(0);
  const sourcePageJobIdRef = useRef<string | null>(null);
  const totalSourcePages = Math.max(
    1,
    Math.ceil((job?.sources.length ?? 0) / SOURCE_PAGE_SIZE),
  );
  const currentSourcePage = Math.min(sourcePage, totalSourcePages - 1);
  const visibleSources = job?.sources.slice(
    currentSourcePage * SOURCE_PAGE_SIZE,
    (currentSourcePage + 1) * SOURCE_PAGE_SIZE,
  ) ?? [];

  useEffect(() => {
    if (sourcePageJobIdRef.current !== (job?.job_id ?? null)) {
      sourcePageJobIdRef.current = job?.job_id ?? null;
      setSourcePage(0);
      return;
    }
    setSourcePage((current) => Math.min(current, totalSourcePages - 1));
  }, [job?.job_id, totalSourcePages]);
  return (
    <>
      <div className="space-y-5" data-testid="history-import-preview">
        <section className="overflow-hidden rounded-2xl border border-border/65 bg-card">
          <div className="flex flex-col gap-3 border-b border-border/55 px-5 py-4 sm:flex-row sm:items-center sm:justify-between">
            <div className="min-w-0">
              <h4
                ref={statusHeadingRef}
                tabIndex={-1}
                className="text-sm font-semibold text-foreground outline-hidden"
              >
                {t(
                  isConversationImport
                    ? "firstContext.history.preview.chooseConversations"
                    : "firstContext.history.preview.chooseContent",
                )}
              </h4>
              <p className="mt-1 max-w-2xl text-xs leading-5 text-muted-foreground">
                {t(
                  isConversationImport
                    ? "firstContext.history.preview.chooseConversationsBody"
                    : "firstContext.history.preview.chooseContentBody",
                )}
              </p>
            </div>
            <div className="flex shrink-0 flex-wrap items-center gap-1.5">
              <span className="mr-1 text-xs tabular-nums text-muted-foreground">
                {t(
                  isConversationImport
                    ? "firstContext.history.preview.selectedConversations"
                    : "firstContext.history.preview.selectedFiles",
                  {
                  selected: includedSources.length,
                  total: job.sources.length,
                  },
                )}
              </span>
              <Button
                type="button"
                size="sm"
                variant="ghost"
                onClick={() => void selectAllSources()}
                disabled={
                  selectionBusy !== null ||
                  action !== null ||
                  includedSources.length === job.sources.length
                }
              >
                {selectionBusy === "__all__" ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                ) : null}
                {t("firstContext.history.preview.selectAll")}
              </Button>
              <Button
                type="button"
                size="sm"
                variant="ghost"
                onClick={() => void invertSourceSelection()}
                disabled={selectionBusy !== null || action !== null}
              >
                {selectionBusy === "__invert__" ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                ) : null}
                {t("firstContext.history.preview.invertSelection")}
              </Button>
            </div>
          </div>
          <div
            data-testid="history-import-source-list"
            aria-busy={selectionBusy !== null}
            className="divide-y divide-border/45"
          >
            {visibleSources.map((source) => {
              const busy = selectionBusy === source.source_id;
              return (
                <div
                  key={source.source_id}
                  className={`grid grid-cols-[auto_minmax(0,1fr)_auto] items-center gap-3 px-5 py-3 transition-colors duration-150 ${
                    source.included ? "bg-card" : "bg-muted/20"
                  } hover:bg-accent/30`}
                >
                  <label
                    className={`relative flex h-10 w-10 items-center justify-center rounded-lg ${
                      selectionBusy !== null || action !== null
                        ? "cursor-not-allowed"
                        : "cursor-pointer hover:bg-accent/50"
                    }`}
                  >
                    <input
                      type="checkbox"
                      checked={source.included}
                      onChange={() => void toggleSource(source.source_id)}
                      disabled={selectionBusy !== null || action !== null}
                      className={`h-4 w-4 rounded border-border accent-primary ${
                        busy ? "opacity-0" : ""
                      }`}
                      aria-label={t(
                        isConversationImport
                          ? "firstContext.history.preview.includeConversation"
                          : "firstContext.history.preview.includeFile",
                        { name: source.source_name, file: source.source_name },
                      )}
                    />
                    {busy ? (
                      <Loader2
                        className="absolute h-4 w-4 animate-spin text-primary"
                        aria-hidden="true"
                      />
                    ) : null}
                  </label>
                  <div className={`min-w-0 ${source.included ? "" : "opacity-55"}`}>
                    <p className="truncate text-sm font-medium text-foreground">
                      {source.source_name}
                    </p>
                    <p className="mt-0.5 flex flex-wrap items-center gap-x-1.5 text-[11px] text-muted-foreground">
                      <span>
                        {t(`firstContext.history.preview.kind.${source.detected_kind}`)}
                      </span>
                      <span aria-hidden="true">·</span>
                      <span>
                        {sourceDateRange(
                          source.first_event_at,
                          source.last_event_at,
                          source.timestamp_confidence,
                        )}
                      </span>
                    </p>
                  </div>
                  <Button
                    type="button"
                    size="sm"
                    variant="ghost"
                    className="text-muted-foreground hover:text-foreground"
                    onClick={(event) => {
                      void sourcePreview.open(source, event.currentTarget);
                    }}
                    aria-label={t("firstContext.history.preview.previewFile", {
                      file: source.source_name,
                    })}
                  >
                    <Eye className="h-3.5 w-3.5" aria-hidden="true" />
                    {t("firstContext.history.preview.preview")}
                  </Button>
                </div>
              );
            })}
          </div>
          {totalSourcePages > 1 ? (
            <nav
              aria-label={t("firstContext.history.preview.paginationLabel")}
              className="flex items-center justify-between gap-3 border-t border-border/55 px-5 py-3"
            >
              <Button
                type="button"
                size="sm"
                variant="ghost"
                onClick={() => setSourcePage((current) => Math.max(0, current - 1))}
                disabled={currentSourcePage === 0 || action !== null || selectionBusy !== null}
              >
                <ChevronLeft className="h-3.5 w-3.5" aria-hidden="true" />
                {t("firstContext.history.preview.previousPage")}
              </Button>
              <span aria-live="polite" className="text-xs tabular-nums text-muted-foreground">
                {t("firstContext.history.preview.page", {
                  current: currentSourcePage + 1,
                  total: totalSourcePages,
                })}
              </span>
              <Button
                type="button"
                size="sm"
                variant="ghost"
                onClick={() => setSourcePage((current) => Math.min(totalSourcePages - 1, current + 1))}
                disabled={
                  currentSourcePage >= totalSourcePages - 1 ||
                  action !== null ||
                  selectionBusy !== null
                }
              >
                {t("firstContext.history.preview.nextPage")}
                <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
              </Button>
            </nav>
          ) : null}
        </section>

        {isConversationImport && job.warning_summary.total_count > 0 ? (
          <div
            role="status"
            className="flex items-start gap-2 rounded-xl border border-amber-200/70 bg-amber-50/65 px-4 py-3 text-sm leading-6 text-amber-950"
          >
            <AlertCircle
              className="mt-1 h-4 w-4 shrink-0 text-amber-700"
              aria-hidden="true"
            />
            <p>{t("firstContext.history.preview.omittedContentNotice")}</p>
          </div>
        ) : null}

        {isConversationImport ? (
          <section
            aria-labelledby="history-import-identity-title"
            className="overflow-hidden rounded-2xl border border-border/65 bg-card"
          >
            <div className="flex items-start gap-3 border-b border-border/50 px-5 py-4">
              <UserRound className="mt-0.5 h-4 w-4 shrink-0 text-primary" aria-hidden="true" />
              <div>
                <h4
                  id="history-import-identity-title"
                  className="text-sm font-semibold text-foreground"
                >
                  {t("firstContext.history.identity.title")}
                </h4>
                <p className="mt-1 text-xs leading-5 text-muted-foreground">
                  {t("firstContext.history.identity.body")}
                </p>
              </div>
            </div>
            {job.participants.length > 0 ? (
              <div
                role="group"
                aria-labelledby="history-import-identity-title"
                className="grid gap-px bg-border/45 sm:grid-cols-2"
              >
                {job.participants.map((participant) => {
                  const selected = selfParticipantIds.includes(participant.participant_id);
                  return (
                    <button
                      key={participant.participant_id}
                      type="button"
                      role="checkbox"
                      aria-checked={selected}
                      className={`flex min-w-0 items-start gap-3 bg-card px-5 py-4 text-left transition-colors hover:bg-accent/30 focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring ${
                        selected ? "bg-primary/5.5" : ""
                      }`}
                      disabled={action !== null || selectionBusy !== null}
                      onClick={() =>
                        setSelfParticipantIds((current) =>
                          current.includes(participant.participant_id)
                            ? current.filter((id) => id !== participant.participant_id)
                            : [...current, participant.participant_id],
                        )
                      }
                    >
                      <span
                        aria-hidden="true"
                        className={`mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded-full border ${
                          selected ? "border-primary" : "border-muted-foreground/45"
                        }`}
                      >
                        {selected ? <span className="h-2 w-2 rounded-full bg-primary" /> : null}
                      </span>
                      <span className="min-w-0">
                        <span className="block truncate text-sm font-medium text-foreground">
                          {participant.display_name}
                        </span>
                        <span className="mt-0.5 block text-[11px] text-muted-foreground">
                          {t("firstContext.history.identity.messageCount", {
                            count: participant.message_count,
                          })}
                        </span>
                        {participant.sample ? (
                          <span className="mt-1 block line-clamp-1 text-xs text-muted-foreground/80">
                            {participant.sample}
                          </span>
                        ) : null}
                      </span>
                    </button>
                  );
                })}
              </div>
            ) : (
              <p className="px-5 py-4 text-xs text-destructive">
                {t("firstContext.history.identity.empty")}
              </p>
            )}
          </section>
        ) : null}

        {translatedError ? (
          <p role="alert" className="flex items-start gap-2 text-sm text-destructive">
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
            {translatedError}
          </p>
        ) : null}

        {appendNotice ? (
          <p
            role="status"
            className="flex items-center gap-2 text-xs text-muted-foreground"
          >
            <CheckCircle2 className="h-4 w-4 shrink-0 text-primary" aria-hidden="true" />
            {appendNotice.added > 0 && appendNotice.duplicates > 0
              ? t("firstContext.history.preview.appendedWithDuplicates", {
                  added: appendNotice.added,
                  duplicates: appendNotice.duplicates,
                })
              : appendNotice.added > 0
                ? t("firstContext.history.preview.appended", {
                    count: appendNotice.added,
                  })
                : t("firstContext.history.preview.allDuplicates")}
          </p>
        ) : null}

        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2">
            {job.source_type === "markdown" ? (
              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <Button
                    type="button"
                    variant="outline"
                    disabled={action !== null || selectionBusy !== null}
                  >
                    {action === "append" ? (
                      <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                    ) : (
                      <Plus className="h-4 w-4" aria-hidden="true" />
                    )}
                    {t("firstContext.history.preview.continueAdding")}
                    <ChevronDown className="h-3.5 w-3.5 opacity-60" aria-hidden="true" />
                  </Button>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="start" className="min-w-44">
                  <DropdownMenuItem
                    onSelect={() => void appendMarkdownSelection("files")}
                  >
                    <FileText className="h-4 w-4" aria-hidden="true" />
                    {t("firstContext.history.preview.addFiles")}
                  </DropdownMenuItem>
                  <DropdownMenuItem
                    onSelect={() => void appendMarkdownSelection("folder")}
                  >
                    <FolderOpen className="h-4 w-4" aria-hidden="true" />
                    {t("firstContext.history.preview.addFolder")}
                  </DropdownMenuItem>
                </DropdownMenuContent>
              </DropdownMenu>
            ) : null}
            <Button
              type="button"
              variant="ghost"
              onClick={() => void chooseAgain()}
              disabled={action !== null || selectionBusy !== null}
            >
              {action === "delete" ? (
                <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
              ) : (
                <Trash2 className="h-4 w-4" aria-hidden="true" />
              )}
              {t("firstContext.history.preview.chooseAgain")}
            </Button>
          </div>
          {confirmationPlacement === "inline" ? (
            <Button
              type="button"
              size="lg"
              onClick={() => void confirmImport()}
              disabled={!canConfirmSelection || action !== null || selectionBusy !== null}
            >
              {action === "confirm" ? (
                <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
              ) : (
                <CheckCircle2 className="h-4 w-4" aria-hidden="true" />
              )}
              {action === "confirm"
                ? t("firstContext.history.preview.importing")
                : t("firstContext.history.preview.confirm")}
            </Button>
          ) : null}
        </div>
      </div>
      <ImportSourcePreviewSheet preview={sourcePreview} />
    </>
  );
}
