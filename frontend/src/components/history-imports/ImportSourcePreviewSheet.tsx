import { useMemo } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { useTranslation } from "react-i18next";

import { InlineLoadError } from "@/components/ui/inline-load-error";
import { PanelStatus } from "@/components/ui/panel-status";
import { createMarkdownComponents } from "@/components/ui/markdown-components";
import { Sheet, SheetBody, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";

import type { useImportSourcePreview } from "./useImportSourcePreview";

const documentPreviewMarkdownComponents = createMarkdownComponents("comfortable");

export function ImportSourcePreviewSheet({ preview }: { preview: ReturnType<typeof useImportSourcePreview> }) {
  const { t, i18n } = useTranslation("onboarding");
  const { source: previewSource, content: sourcePreview, error: sourcePreviewError,
    loading: sourcePreviewLoading, open: openSourcePreview } = preview;
  const messageTimeFormatter = useMemo(
    () =>
      new Intl.DateTimeFormat(i18n.resolvedLanguage ?? i18n.language, {
        month: "short",
        day: "numeric",
        hour: "2-digit",
        minute: "2-digit",
      }),
    [i18n.language, i18n.resolvedLanguage],
  );
  return (
    <Sheet
      open={previewSource !== null}
      onOpenChange={(open) => {
        if (!open) preview.close();
      }}
    >
      <SheetContent size="lg" onCloseAutoFocus={preview.restoreFocus}
        closeLabel={t("firstContext.history.sourcePreview.close")}>
        <SheetHeader>
          <SheetTitle className="truncate">
            {previewSource?.source_name ?? ""}
          </SheetTitle>
          <SheetDescription>
            {t(
              previewSource?.detected_kind === "chat"
                ? "firstContext.history.sourcePreview.conversationDescription"
                : "firstContext.history.sourcePreview.description",
            )}
          </SheetDescription>
        </SheetHeader>
        <SheetBody className="bg-muted/25">
          {sourcePreviewLoading ? (
            <PanelStatus loading className="min-h-40" message={t("firstContext.history.sourcePreview.loading")} />
          ) : sourcePreviewError ? (
            <InlineLoadError
              message={t("firstContext.history.sourcePreview.error")}
              retryLabel={t("firstContext.history.sourcePreview.retry")}
              onRetry={previewSource ? () => void openSourcePreview(previewSource) : undefined}
            />
          ) : sourcePreview ? (
            <div className="mx-auto max-w-[640px] space-y-5">
              {sourcePreview.records.map((record) =>
                sourcePreview.detected_kind === "document" ? (
                  <article
                    key={`${record.session_id}:${record.session_seq}`}
                    className="wrap-break-word border-b border-border/45 pb-5 last:border-b-0 last:pb-0"
                  >
                    <ReactMarkdown
                      remarkPlugins={[remarkGfm]}
                      components={documentPreviewMarkdownComponents}
                    >
                      {record.content}
                    </ReactMarkdown>
                  </article>
                ) : (
                  <article
                    key={`${record.session_id}:${record.session_seq}`}
                    className="wrap-break-word rounded-xl border border-border/50 bg-background px-4 py-3"
                  >
                    <header className="mb-1.5 flex flex-wrap items-center justify-between gap-2">
                      <span className="text-xs font-semibold text-foreground">
                        {record.speaker_name}
                      </span>
                      <time className="text-[11px] text-muted-foreground">
                        {record.timestamp_confidence === "exact"
                          ? messageTimeFormatter.format(new Date(record.event_at * 1000))
                          : record.timestamp_confidence === "inferred"
                            ? t("firstContext.history.sourcePreview.timeApproximate")
                            : t("firstContext.history.sourcePreview.timeMissing")}
                      </time>
                    </header>
                    <p className="whitespace-pre-wrap text-sm leading-6 text-foreground/90">
                      {record.content}
                    </p>
                  </article>
                ),
              )}
              {sourcePreview.truncated ? (
                <p className="border-t border-border/55 pt-4 text-xs leading-5 text-muted-foreground">
                  {t(
                    sourcePreview.detected_kind === "chat"
                      ? "firstContext.history.sourcePreview.conversationTruncated"
                      : "firstContext.history.sourcePreview.truncated",
                  )}
                </p>
              ) : null}
            </div>
          ) : null}
        </SheetBody>
      </SheetContent>
    </Sheet>
  );
}
