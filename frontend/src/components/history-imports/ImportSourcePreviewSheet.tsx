import { useMemo } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Loader2 } from "lucide-react";
import { useTranslation } from "react-i18next";

import { Button } from "@/components/ui/button";
import { createMarkdownComponents } from "@/components/ui/markdown-components";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";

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
      <SheetContent
        side="right"
        onCloseAutoFocus={preview.restoreFocus}
        closeLabel={t("firstContext.history.sourcePreview.close")}
        className="flex w-[min(92vw,720px)] max-w-none flex-col overflow-hidden bg-background sm:max-w-none"
      >
        <SheetHeader className="border-b border-border/55 bg-background/95 pr-16">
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
        <div className="min-h-0 flex-1 overflow-y-auto bg-muted/25 px-6 py-6 sm:px-8">
          {sourcePreviewLoading ? (
            <div
              role="status"
              className="flex min-h-40 items-center justify-center gap-2 text-sm text-muted-foreground"
            >
              <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
              {t("firstContext.history.sourcePreview.loading")}
            </div>
          ) : sourcePreviewError ? (
            <div className="flex min-h-40 flex-col items-center justify-center gap-3 text-center">
              <p role="alert" className="text-sm text-destructive">
                {t("firstContext.history.sourcePreview.error")}
              </p>
              {previewSource ? (
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() => void openSourcePreview(previewSource)}
                >
                  {t("firstContext.history.sourcePreview.retry")}
                </Button>
              ) : null}
            </div>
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
        </div>
      </SheetContent>
    </Sheet>
  );
}
